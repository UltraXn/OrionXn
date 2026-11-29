from __future__ import annotations

import asyncio
import binascii
import logging
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    import aiohttp
except ImportError:
    aiohttp = None  # type: ignore[assignment]

try:
    import discord
except ImportError:
    discord = None  # type: ignore[assignment]

import contextlib

import config

logger = logging.getLogger("orionXn.deadman")


# =========================================================================
# 🛡️ SHAMIR'S SECRET SHARING EN GF(256) (ESQUEMA DE CONTINGENCIA K-DE-N)
# =========================================================================
class ShamirSecretSharing:
    """
    Implementación de Shamir's Secret Sharing sobre el campo finito GF(256) [x^8 + x^4 + x^3 + x^2 + 1].
    Permite dividir cualquier clave o texto secreto en 'n' fragmentos, requiriendo un umbral 'k' para su reconstrucción.
    """

    POLYNOMIAL = 0x11D  # Primitive irreducible polynomial for generator 2 in GF(256)

    def __init__(self):
        self.exp = [0] * 512
        self.log = [0] * 256
        x = 1
        for i in range(255):
            self.exp[i] = x
            self.exp[i + 255] = x
            self.log[x] = i
            x <<= 1
            if x >= 256:
                x ^= self.POLYNOMIAL

    def _gf_add(self, a: int, b: int) -> int:
        return a ^ b

    def _gf_mul(self, a: int, b: int) -> int:
        if a == 0 or b == 0:
            return 0
        return self.exp[self.log[a] + self.log[b]]

    def _gf_div(self, a: int, b: int) -> int:
        if b == 0:
            raise ZeroDivisionError("División por cero en GF(256)")
        if a == 0:
            return 0
        return self.exp[self.log[a] - self.log[b] + 255]

    def _eval_poly(self, coeffs: List[int], x: int) -> int:
        res = 0
        for coeff in reversed(coeffs):
            res = self._gf_add(self._gf_mul(res, x), coeff)
        return res

    def split(self, secret: bytes, n: int = 5, k: int = 2) -> List[Tuple[int, bytes]]:
        """Divide un secreto en n fragmentos donde se necesitan al menos k fragmentos para reconstruirlo."""
        if k > n or k < 2:
            raise ValueError("k debe estar entre 2 y n")
        if n > 255:
            raise ValueError("n no puede superar 255")

        shares = [bytearray() for _ in range(n)]
        for byte_val in secret:
            coeffs = [byte_val] + [os.urandom(1)[0] for _ in range(k - 1)]
            for x_idx in range(1, n + 1):
                y_val = self._eval_poly(coeffs, x_idx)
                shares[x_idx - 1].append(y_val)

        return [(idx + 1, bytes(s)) for idx, s in enumerate(shares)]

    def combine(self, shares: List[Tuple[int, bytes]]) -> bytes:
        """Reconstruye el secreto original a partir de k o más fragmentos usando interpolación de Lagrange."""
        if not shares or len(shares) < 2:
            raise ValueError("Se requieren al menos 2 fragmentos para reconstruir")

        k = len(shares)
        length = len(shares[0][1])
        for _, s in shares:
            if len(s) != length:
                raise ValueError("Longitud de fragmentos inconsistente")

        secret = bytearray()
        x_vals = [s[0] for s in shares]

        for byte_idx in range(length):
            y_vals = [s[1][byte_idx] for s in shares]
            secret_byte = 0

            for i in range(k):
                xi, yi = x_vals[i], y_vals[i]
                li = 1
                for j in range(k):
                    if i != j:
                        xj = x_vals[j]
                        num = xj
                        den = self._gf_add(xi, xj)
                        term = self._gf_div(num, den)
                        li = self._gf_mul(li, term)

                secret_byte = self._gf_add(secret_byte, self._gf_mul(yi, li))
            secret.append(secret_byte)

        return bytes(secret)


shamir_engine = ShamirSecretSharing()


class DeadManSentinel:
    """
    Centinela Autónomo Dead Man's Switch (30 Días con Alertas Escalonadas):
    - Check-in pasivo automático ante cualquier interacción del Creador (Nivel 0).
    - Alerta preventiva a los 25 días (5 días restantes).
    - Alerta crítica a las 24 horas restantes.
    - Día 30: Traspaso de roles en Discord, despacho de DMs cifrados y sincronización con Cloudflare Workers.
    """

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or (config.DATA_DIR / "deadman_state.db")
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._init_db()

    def _init_db(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(str(self.db_path), timeout=30.0) as conn:
            cur = conn.cursor()
            try:
                cur.execute("PRAGMA journal_mode=WAL;")
                cur.execute("PRAGMA busy_timeout = 30000;")
            except Exception:
                pass
            cur.execute("""
                CREATE TABLE IF NOT EXISTS dms_state (
                    id INTEGER PRIMARY KEY,
                    last_heartbeat REAL,
                    last_source TEXT,
                    warned_25d INTEGER DEFAULT 0,
                    warned_24h INTEGER DEFAULT 0,
                    triggered INTEGER DEFAULT 0,
                    vacation_until REAL DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            # Asegurar fila inicial
            cur.execute("SELECT COUNT(*) FROM dms_state")
            if cur.fetchone()[0] == 0:
                now_ts = time.time()
                cur.execute(
                    """
                    INSERT INTO dms_state (id, last_heartbeat, last_source, warned_25d, warned_24h, triggered, vacation_until)
                    VALUES (1, ?, 'initial_setup', 0, 0, 0, 0)
                """,
                    (now_ts,),
                )
            conn.commit()

    def record_heartbeat(self, user_id: int, source: str = "discord_message") -> bool:
        """Registra un latido de vida y renueva el contador a 30 días."""
        if user_id not in config.ADMIN_USER_IDS:
            return False

        now_ts = time.time()
        with sqlite3.connect(str(self.db_path), timeout=30.0) as conn:
            cur = conn.cursor()
            cur.execute(
                """
                UPDATE dms_state
                SET last_heartbeat = ?,
                    last_source = ?,
                    warned_25d = 0,
                    warned_24h = 0,
                    triggered = 0,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = 1
            """,
                (now_ts, source),
            )
            conn.commit()

        logger.info(f"💚 [DeadMan Heartbeat] Check-in registrado por Creador (ID: {user_id}) vía {source}.")

        # Sincronización asíncrona con Cloudflare Worker si está configurado
        if config.DEADMAN_WORKER_API_URL:
            sync_task = asyncio.create_task(self._sync_with_cloudflare_worker(source))
            self._background_tasks.add(sync_task)
            sync_task.add_done_callback(self._background_tasks.discard)

        return True

    def set_vacation(self, user_id: int, days: int = 14) -> str:
        """Activa el modo vacaciones para pausar el temporizador durante X días."""
        if user_id not in config.ADMIN_USER_IDS:
            return "❌ Solo el Creador puede activar el modo vacaciones."
        vac_ts = time.time() + (days * 86400)
        with sqlite3.connect(str(self.db_path), timeout=30.0) as conn:
            cur = conn.cursor()
            cur.execute("UPDATE dms_state SET vacation_until = ? WHERE id = 1", (vac_ts,))
            conn.commit()
        vac_dt = datetime.fromtimestamp(vac_ts).strftime("%Y-%m-%d %H:%M")
        logger.info(f"🏖️ [DMS Vacaciones] Modo vacaciones activado por {days} días (hasta {vac_dt}).")
        return f"🏖️ **Modo Vacaciones Activado:** Temporizador pausado hasta el `{vac_dt}` ({days} días)."

    def cancel_vacation(self, user_id: int) -> str:
        """Cancela el modo vacaciones y reactiva el temporizador a 30 días."""
        if user_id not in config.ADMIN_USER_IDS:
            return "❌ Solo el Creador puede cancelar el modo vacaciones."
        now_ts = time.time()
        with sqlite3.connect(str(self.db_path), timeout=30.0) as conn:
            cur = conn.cursor()
            cur.execute("UPDATE dms_state SET vacation_until = 0, last_heartbeat = ? WHERE id = 1", (now_ts,))
            conn.commit()
        logger.info("🏖️ [DMS Vacaciones] Modo vacaciones cancelado. Temporizador reanudado.")
        return "🟢 **Modo Vacaciones Cancelado:** Temporizador reanudado y renovado a 30 días."

    async def simulate_dry_run(self, bot: discord.Client, user_id: int) -> str:
        """Ejecuta una simulación completa (Dry-Run) enviando el paquete de contingencia exclusivamente al Creador."""
        if user_id not in config.ADMIN_USER_IDS:
            return "❌ Solo el Creador puede ejecutar simulaciones Dry-Run."
        try:
            creator_user = bot.get_user(user_id) or await bot.fetch_user(user_id)
            if not creator_user:
                return "❌ No se pudo localizar al usuario del Creador."

            dms_note_path = config.VAULT_DIR / "30-Memoria-IA" / "DeadManSwitch.md"
            dms_content = "Instrucciones de prueba: Bóveda de contingencia operativa."
            if dms_note_path.exists():
                with contextlib.suppress(Exception):
                    dms_content = dms_note_path.read_text(encoding="utf-8")[:1800]

            embed = discord.Embed(
                title="🧪 [SIMULADOR DRY-RUN] PROTOCOLO DEAD MAN'S SWITCH",
                description=(
                    "⚠️ **ESTO ES UNA SIMULACIÓN DE PRUEBA.**\n"
                    "En caso de inactividad real de 30 días, este es el paquete confidencial que recibirán tus beneficiarios designados:\n\n"
                    f"```markdown\n{dms_content}\n```"
                ),
                color=0x00FFCC,
                timestamp=datetime.now(),
            )
            embed.add_field(
                name="Beneficiarios Autorizados",
                value=f"{len(config.TRUSTED_USER_IDS)} contactos designados",
                inline=True,
            )
            embed.add_field(name="Rol a Traspasar", value=f"`{config.DEADMAN_BENEFICIARY_ROLE_NAME}`", inline=True)
            embed.set_footer(text="Prueba completada sin alertas a terceros.")

            dm_channel = creator_user.dm_channel or await creator_user.create_dm()
            await dm_channel.send(embed=embed)
            logger.info(f"🧪 [DMS Dry-Run] Simulación enviada exitosamente al Creador ({user_id}).")
            return "✅ **Simulación Dry-Run exitosa:** Paquete de prueba enviado a tu MD."
        except Exception as e:
            return f"❌ Error ejecutando Dry-Run: {e!s}"

    async def _sync_with_cloudflare_worker(self, source: str):
        if not config.DEADMAN_WORKER_API_URL:
            return
        url = f"{config.DEADMAN_WORKER_API_URL.rstrip('/')}/api/checkin"
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {config.DEADMAN_SECRET_KEY}"}
        payload = {"source": f"orionxn_bot_{source}", "timestamp": int(time.time())}
        try:
            async with (
                aiohttp.ClientSession() as session,
                session.post(url, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=8)) as resp,
            ):
                if resp.status in (200, 204):
                    logger.info("☁️ [DeadMan Sync] Heartbeat sincronizado con Cloudflare Worker con éxito.")
        except Exception as e:
            logger.debug(f"Aviso sync Cloudflare Worker DMS: {e}")

    def get_status(self) -> Dict[str, Any]:
        with sqlite3.connect(str(self.db_path), timeout=30.0) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT last_heartbeat, last_source, warned_25d, warned_24h, triggered, vacation_until FROM dms_state WHERE id = 1"
            )
            row = cur.fetchone()

        if not row:
            return {"status": "error", "message": "Estado no inicializado"}

        last_ts, source, w25, w24, trig, vac_until = row
        now_ts = time.time()

        # Modo vacaciones
        if vac_until > now_ts:
            vac_dt = datetime.fromtimestamp(vac_until).strftime("%Y-%m-%d %H:%M")
            return {
                "status": "vacation",
                "label": f"🏖️ Modo Vacaciones Activo (Pausa hasta {vac_dt})",
                "last_heartbeat": datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d %H:%M:%S"),
                "source": source,
            }

        elapsed_sec = now_ts - last_ts
        interval_sec = config.DEADMAN_INTERVAL_DAYS * 86400
        remaining_sec = max(0, interval_sec - elapsed_sec)

        days_rem = remaining_sec / 86400
        hours_rem = (remaining_sec % 86400) / 3600

        if trig:
            label = "🛑 DISPARADO / PROTOCOLO EJECUTADO"
            st_code = "triggered"
        elif days_rem <= 1.0:
            label = f"🚨 CRÍTICO: Quedan {hours_rem:.1f} horas sin check-in"
            st_code = "critical"
        elif days_rem <= 5.0:
            label = f"⚠️ ADVERTENCIA PREVENTIVA: Quedan {days_rem:.1f} días restantes"
            st_code = "warning"
        else:
            label = f"🟢 ACTIVO & SEGURO: {days_rem:.1f} días restantes ({hours_rem:.0f}h)"
            st_code = "healthy"

        return {
            "status": st_code,
            "label": label,
            "days_remaining": round(days_rem, 2),
            "hours_remaining": round(hours_rem, 1),
            "last_heartbeat": datetime.fromtimestamp(last_ts).strftime("%Y-%m-%d %H:%M:%S"),
            "source": source,
            "triggered": bool(trig),
            "warned_25d": bool(w25),
            "warned_24h": bool(w24),
        }

    def _set_dms_state_flag(self, flag: str) -> None:
        queries = {
            "warned_25d": "UPDATE dms_state SET warned_25d = 1 WHERE id = 1",
            "warned_24h": "UPDATE dms_state SET warned_24h = 1 WHERE id = 1",
            "triggered": "UPDATE dms_state SET triggered = 1 WHERE id = 1",
        }
        query = queries.get(flag)
        if not query:
            return
        with sqlite3.connect(str(self.db_path), timeout=30.0) as conn:
            conn.execute(query)
            conn.commit()

    async def _check_deadman_timer(self, bot: discord.Client):
        if not config.DEADMAN_ENABLED:
            return

        status = self.get_status()
        if status.get("status") == "vacation" or status.get("triggered"):
            return

        days_rem = status.get("days_remaining", 30)

        # 1. Alerta a los 25 días (5 días restantes)
        if days_rem <= 5.0 and not status.get("warned_25d"):
            logger.warning("🚨 [DMS Alerta 25d] Enviando aviso preventivo al Creador...")
            await self._send_admin_warning(
                bot,
                title="⚠️ ADVERTENCIA PREVENTIVA DEAD MAN'S SWITCH (5 DÍAS RESTANTES)",
                desc=f"No se ha registrado actividad en **25 días**. Quedan **{days_rem:.1f} días** para el disparo automático del protocolo de contingencia.\n\nPara renovar el contador envía cualquier mensaje o usa `!deadman checkin`.",
                color=0xFFAA00,
            )
            await asyncio.to_thread(self._set_dms_state_flag, "warned_25d")

        # 2. Alerta crítica a las 24 horas restantes
        if days_rem <= 1.0 and not status.get("warned_24h"):
            logger.error("🚨 [DMS Alerta 24h] Enviando aviso crítico de máxima urgencia al Creador...")
            await self._send_admin_warning(
                bot,
                title="🚨 ALERTA CRÍTICA: DEAD MAN'S SWITCH EXPIRA EN MENOS DE 24 HORAS",
                desc=f"⚠️ **ATENCIÓN INMEDIATA:** El interruptor de contingencia se activará en **{status.get('hours_remaining')} horas**.\n\nSe despacharán las llaves y cartas a los beneficiarios autorizados si no se confirma vida.",
                color=0xFF0000,
            )
            await asyncio.to_thread(self._set_dms_state_flag, "warned_24h")

        # 3. Disparo de protocolo (Día 30 alcanzado)
        if days_rem <= 0 and not status.get("triggered"):
            logger.critical(
                "🛑 [DMS ACTIVACIÓN] 30 días de inactividad confirmados. Ejecutando protocolo de contingencia..."
            )
            await self._execute_handover_protocol(bot)
            await asyncio.to_thread(self._set_dms_state_flag, "triggered")

    async def _send_admin_warning(
        self, bot: discord.Client, title: str, desc: str, color: int, view: Optional[discord.ui.View] = None
    ):
        embed = discord.Embed(title=title, description=desc, color=color, timestamp=datetime.now())
        embed.set_footer(text="OrionXn Sentinel • Dead Man's Switch Protocol")

        for admin_id in config.ADMIN_USER_IDS:
            await self._send_single_admin_dms(bot, admin_id, embed, view)

    def split_contingency_secret(self, secret_text: str, n: int = 5, k: int = 2) -> List[Tuple[int, str]]:
        """Divide un texto secreto en n fragmentos hexadecimales con umbral k."""
        raw_bytes = secret_text.encode("utf-8")
        shares = shamir_engine.split(raw_bytes, n=n, k=k)
        return [(idx, binascii.hexlify(data).decode("ascii")) for idx, data in shares]

    def reconstruct_contingency_secret(self, hex_shares: List[Tuple[int, str]]) -> str:
        """Reconstruye el texto original a partir de k fragmentos hexadecimales."""
        parsed_shares = [(idx, binascii.unhexlify(hex_data)) for idx, hex_data in hex_shares]
        raw_bytes = shamir_engine.combine(parsed_shares)
        return raw_bytes.decode("utf-8", errors="replace")

    def get_status_summary(self) -> str:
        st = self.get_status()
        return st.get("label", "Desconocido")

    async def _execute_handover_protocol(self, bot: discord.Client):
        """Ejecuta el traspaso de roles en Discord y el despacho de fragmentos Shamir k-de-n a beneficiarios de Nivel 1."""
        logger.info("⚡ Ejecutando traspaso de roles en Discord y despacho de contingencia...")

        # 1. Asignar rol de beneficiario en los servidores compartidos a la lista unificada
        for guild in bot.guilds:
            role = discord.utils.get(guild.roles, name=config.DEADMAN_BENEFICIARY_ROLE_NAME)
            if not role:
                try:
                    role = await guild.create_role(
                        name=config.DEADMAN_BENEFICIARY_ROLE_NAME,
                        color=discord.Color.gold(),
                        mentionable=True,
                        reason="Dead Man's Switch Automatic Contingency Activation",
                    )
                except Exception as e:
                    logger.error(f"No se pudo crear rol DMS en {guild.name}: {e}")

            if role:
                for trusted_id in config.TRUSTED_USER_IDS:
                    member = guild.get_member(trusted_id)
                    if member:
                        try:
                            await member.add_roles(role, reason="Dead Man's Switch Activated")
                            logger.info(f"✓ Rol '{role.name}' asignado a {member.name} en {guild.name}")
                        except Exception as e:
                            logger.error(f"Error asignando rol a {trusted_id}: {e}")

        # 2. Despachar Fragmentos Shamir (k-de-n) exclusivamente a beneficiarios Nivel 1 (Máxima Confianza)
        dms_note_path = config.VAULT_DIR / "30-Memoria-IA" / "DeadManSwitch.md"
        dms_content = (
            "Instrucciones de contingencia: Contacta a los administradores designados para coordinar el acceso."
        )
        if dms_note_path.exists():
            try:
                with open(dms_note_path, encoding="utf-8") as f:
                    dms_content = f.read()[:2000]
            except Exception:
                pass

        beneficiaries = (
            list(config.LEVEL1_MAX_TRUST_USER_IDS)
            if getattr(config, "LEVEL1_MAX_TRUST_USER_IDS", [])
            else list(config.TRUSTED_USER_IDS)
        )
        n_shares = max(len(beneficiaries), 2)
        # Umbral seguro: Si hay 3 o más beneficiarios, se requieren al menos 3 (o la mitad) para reconstruir
        k_threshold = min(3, n_shares) if n_shares >= 3 else 2

        try:
            shares = self.split_contingency_secret(dms_content, n=n_shares, k=k_threshold)
        except Exception as split_err:
            logger.error(f"Error dividiendo secreto con Shamir: {split_err}")
            shares = [(i + 1, dms_content) for i in range(len(beneficiaries))]

        for idx, trusted_id in enumerate(beneficiaries):
            await self._dispatch_single_shamir_share(bot, trusted_id, idx, shares, n_shares, k_threshold)


# Instancia global del centinela
deadman_sentinel = DeadManSentinel()
