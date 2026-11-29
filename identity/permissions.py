"""Permisos por Snowflake ID.

Fuente única de quién es el Creador, quién está protegido y qué nivel dan las listas de
`config.py`. El nivel nunca se deduce de un texto libre (rol, relación, apodo).
"""

from __future__ import annotations

from typing import Optional

import config

# Subagentes oficiales de Nero (AGY-Termux): mismo trato que un administrador
OFFICIAL_AGENT_IDS = frozenset({1538873319183355925, 1539012055712145510})


def is_creator(user_id: object) -> bool:
    return user_id == config.CREATOR_ID


def is_protected(user_id: object) -> bool:
    """Creador, administradores y subagentes oficiales: nivel 0 y nunca bloqueables."""
    return is_creator(user_id) or user_id in config.ADMIN_USER_IDS or user_id in OFFICIAL_AGENT_IDS


def static_level(user_id: object) -> Optional[int]:
    """Nivel según las listas de `config.py`; None si el ID no está en ninguna."""
    if is_protected(user_id):
        return 0
    if user_id in config.RESTRICTED_USER_IDS:
        return 4
    if user_id in config.LEVEL1_MAX_TRUST_USER_IDS:
        return 1
    if user_id in config.LEVEL2_TRUST_USER_IDS:
        return 2
    return None


def vault_level(raw: object) -> int:
    """Nivel declarado en una ficha del Vault (`nivel_acceso`). Solo vale 1 a 4; lo demás es 3.

    Una ficha nunca concede nivel 0, y si falta el campo o es inválido se da el mínimo privilegio.
    """
    try:
        level = int(str(raw).strip())
    except (TypeError, ValueError):
        return 3
    return level if level in (1, 2, 3, 4) else 3
