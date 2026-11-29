"""
Auto-Registro y Ciclo de Vida de Entidades de Usuarios Recurrentes en OrionXn.

Rastrea interacciones de usuarios en Discord (texto y voz). Cuando un usuario
alcanza un umbral de recurrencia (por defecto 3 interacciones), genera automáticamente
su ficha de Persona en Obsidian (Vault/30-Memoria-IA/Personas/) y lo registra como
entidad en la memoria persistente para que Orion lo reconozca de forma personalizada.
"""

import json
import logging
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Tuple

import config

logger = logging.getLogger("orionXn.entity_auto_registry")

AUTO_ENTITY_THRESHOLD = int(getattr(config, "AUTO_ENTITY_THRESHOLD", 3))

# Prefijos conocidos de clanes o tags comunes
CLAN_PREFIX_REGEX = re.compile(r"^(?:Killu-|[a-zA-Z0-9]+[_\-|])\s*", re.IGNORECASE)


def get_personas_dir() -> Path:
    p_dir = config.VAULT_DIR / "30-Memoria-IA" / "Personas"
    p_dir.mkdir(parents=True, exist_ok=True)
    return p_dir


def _connect_db() -> sqlite3.Connection:
    from tools import HERMES_DB_PATH

    conn = sqlite3.connect(str(HERMES_DB_PATH), timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL")
    init_user_interaction_table(conn)
    return conn


def init_user_interaction_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_interaction_stats (
            user_id INTEGER PRIMARY KEY,
            display_name TEXT,
            canonical_name TEXT DEFAULT '',
            interaction_count INTEGER DEFAULT 1,
            first_seen_at REAL,
            last_seen_at REAL,
            is_entity_registered INTEGER DEFAULT 0,
            detected_topics TEXT DEFAULT '[]',
            detected_aliases TEXT DEFAULT '[]'
        );
        """
    )
    conn.commit()


def sanitize_filename(name: str) -> str:
    """Genera un nombre de archivo seguro para Obsidian (sin caracteres especiales)."""
    clean = re.sub(r'[\\/*?:"<>|]', "", name).strip()
    clean = re.sub(r"\s+", "_", clean)
    return clean or "Usuario_Desconocido"


def clean_display_name(raw_name: str) -> Tuple[str, str]:
    """
    Desambigua y limpia el display_name.
    Retorna: (canonical_name, primary_call_name)
    Ejemplo: 'Killu-Pan de chorizo' -> ('Pan de chorizo', 'Pan')
    """
    if not raw_name:
        return "Amigo", "Amigo"

    name_no_brackets = re.sub(r"\[[^\]]*\]|\([^\)]*\)", "", raw_name).strip()
    name_no_clan = CLAN_PREFIX_REGEX.sub("", name_no_brackets).strip()
    canonical = name_no_clan or name_no_brackets or raw_name

    # Remover sufijos o tags tipo #abyss
    if "#" in canonical:
        canonical = canonical.split("#")[0].strip()

    # Obtener nombre de llamada primario (primera palabra relevante)
    parts = canonical.split()
    primary = parts[0] if parts else canonical
    # Si la primera palabra es un artículo o prefijo corto, tomar dos palabras si aplica
    if len(parts) > 1 and parts[0].lower() in ("pan", "el", "la", "don", "doña", "lord"):
        primary = f"{parts[0]} {parts[1]}"

    return canonical, primary


def record_user_interaction(
    user_id: int,
    display_name: str,
    message_text: str = "",
) -> Dict[str, Any]:
    """
    Registra una interacción de usuario y evalúa si corresponde auto-registrarlo como entidad.
    """
    # Excluir al Creador (Nero ya tiene ficha estática raíz) o bots/IDs inválidos
    if not user_id or user_id == config.CREATOR_ID:
        return {"status": "creator_skipped"}

    now = time.time()
    canonical, primary_call = clean_display_name(display_name)

    try:
        with _connect_db() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT interaction_count, is_entity_registered, detected_aliases, detected_topics, canonical_name
                FROM user_interaction_stats WHERE user_id = ?
                """,
                (user_id,),
            )
            row = cur.fetchone()

            if row:
                count = row[0] + 1
                is_reg = bool(row[1])
                try:
                    aliases = json.loads(row[2])
                except Exception:
                    aliases = []
                try:
                    topics = json.loads(row[3])
                except Exception:
                    topics = []
                stored_canonical = row[4] or canonical

                if display_name and display_name not in aliases:
                    aliases.append(display_name)
                if canonical and canonical not in aliases:
                    aliases.append(canonical)

                cur.execute(
                    """
                    UPDATE user_interaction_stats
                    SET interaction_count = ?, last_seen_at = ?, display_name = ?,
                        detected_aliases = ?, canonical_name = ?
                    WHERE user_id = ?
                    """,
                    (count, now, display_name, json.dumps(aliases, ensure_ascii=False), stored_canonical, user_id),
                )
                conn.commit()
            else:
                count = 1
                is_reg = False
                aliases = [display_name]
                if canonical != display_name:
                    aliases.append(canonical)
                topics = []
                stored_canonical = canonical

                cur.execute(
                    """
                    INSERT INTO user_interaction_stats
                    (user_id, display_name, canonical_name, interaction_count, first_seen_at, last_seen_at, is_entity_registered, detected_topics, detected_aliases)
                    VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)
                    """,
                    (
                        user_id,
                        display_name,
                        canonical,
                        1,
                        now,
                        now,
                        json.dumps(topics),
                        json.dumps(aliases, ensure_ascii=False),
                    ),
                )
                conn.commit()

            # Evaluar promoción si aún no está registrado como entidad
            if not is_reg:
                # Comprobar si ya existe una ficha manual previa en Obsidian
                from orion_bot import load_known_user_identities

                known = load_known_user_identities()
                if user_id in known:
                    # Ya existe en identidades, marcar registrado en DB
                    cur.execute(
                        "UPDATE user_interaction_stats SET is_entity_registered = 1 WHERE user_id = ?", (user_id,)
                    )
                    conn.commit()
                    return {"status": "already_registered", "user_id": user_id, "count": count}

                # Si alcanza el umbral de recurrencia, promoverlo a entidad
                if count >= AUTO_ENTITY_THRESHOLD:
                    promoted = promote_user_to_entity(
                        user_id=user_id,
                        display_name=display_name,
                        canonical_name=stored_canonical,
                        primary_call_name=primary_call,
                        aliases=aliases,
                        interaction_count=count,
                    )
                    cur.execute(
                        "UPDATE user_interaction_stats SET is_entity_registered = 1 WHERE user_id = ?", (user_id,)
                    )
                    conn.commit()
                    return {"status": "promoted_to_entity", "user_id": user_id, "entity": promoted}

            return {"status": "recorded", "user_id": user_id, "count": count, "is_registered": is_reg}

    except Exception as e:
        logger.exception("Error registrando interacción de usuario %s: %s", user_id, e)
        return {"status": "error", "error": str(e)}


def promote_user_to_entity(
    user_id: int,
    display_name: str,
    canonical_name: str,
    primary_call_name: str,
    aliases: List[str],
    interaction_count: int,
) -> Dict[str, Any]:
    """
    Genera la ficha Markdown en Obsidian Vault (Personas/) y sincroniza la entidad.
    """
    personas_dir = get_personas_dir()
    safe_name = sanitize_filename(canonical_name)
    file_path = personas_dir / f"{safe_name}.md"

    # Evitar sobreescribir fichas manuales si existieran con otro nombre pero mismo ID
    today_str = datetime.now().strftime("%Y-%m-%d")
    clean_aliases = list(dict.fromkeys(a for a in aliases if a))

    md_content = f"""---
tipo: persona
categoria: comunidad_recurrente
nombre: "{canonical_name}"
primary_call_name: "{primary_call_name}"
alias: {clean_aliases}
discord_id: "{user_id}"
nivel_acceso: 3
rol: Usuario Recurrente / Comunidad
estado: Activo
tags: [persona, recurrente, comunidad, auto-registrado]
actualizado: {today_str}
---

# 👤 {canonical_name}

## 📋 Perfil & Metadatos
- **Nombre Canónico:** {canonical_name}
- **Discord ID:** `{user_id}`
- **Frecuencia:** Interlocutor habitual ({interaction_count} interacciones registradas)
- **Nivel RBAC:** `Nivel 3` (Comunidad / Usuario Recurrente)

---

## 🎯 Directivas de Trato & Comunicación
1. **Cómo dirigirte a él/ella:** `{primary_call_name}`
2. **Tono General:** Cercano, afable y reconociendo su presencia habitual en la sala/servidor sin tratarlo como un extraño.
3. **Seguridad:** Mantener las normas de Nivel 3 (sin acceso a OCI, scripts ni comandos protegidos).
"""

    try:
        file_path.write_text(md_content, encoding="utf-8")
        logger.info(
            f"👤 [AutoEntityRegistry] Entidad de usuario auto-registrada: '{canonical_name}' -> {file_path.name}"
        )

        # Refrescar caché de identidades dinámicas de inmediato
        try:
            from orion_bot import load_known_user_identities

            load_known_user_identities(force_refresh=True)
        except Exception as ref_err:
            logger.debug(f"Aviso refrescando identidades tras auto-registro: {ref_err}")

        # Registrar en la base de datos hermes_memory.db
        try:
            from tools import tool_save_memory

            tool_save_memory(
                key=f"user_{user_id}_entidad_autoregistrada",
                category="perfil",
                content=f"[{canonical_name} | ID: {user_id}]: Usuario recurrente auto-registrado con {interaction_count} interacciones. Nombre de llamada: '{primary_call_name}'.",
                permission_level=0,
                scope="global",
            )
        except Exception as db_err:
            logger.debug(f"Aviso guardando memoria de entidad en DB: {db_err}")

        return {
            "user_id": user_id,
            "canonical_name": canonical_name,
            "primary_call_name": primary_call_name,
            "file": str(file_path),
            "interaction_count": interaction_count,
        }

    except Exception as e:
        logger.error("Error creando archivo de persona para %s: %s", canonical_name, e)
        raise
