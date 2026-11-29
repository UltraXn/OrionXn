"""Identidad del interlocutor por Snowflake ID.

El apodo de Discord (display name) es decorativo: nunca decide quién habla ni qué permisos
tiene. Aquí vive el formato único de los turnos de usuario (`<user_turn>`) y las reglas para
no confundir un alias corto o parcial con una mención.
"""

from __future__ import annotations

import re
from typing import Iterable

# Alias de una sola palabra más cortos que esto ("Pan", "Sol", "Rey") chocan con palabras
# comunes del español; solo se resuelven por @mención de Discord, nunca por texto plano.
MIN_ALIAS_LEN = 4

_TURN_TAG = re.compile(r"<(/?)user_turn", re.IGNORECASE)


def _attr(value: object) -> str:
    return str(value).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


def render_user_turn(user_id: int, author_name: str, canonical_name: str, level: int, text: str) -> str:
    """Envuelve un mensaje con su autor. `author_id` es la identidad; los nombres son solo etiquetas."""
    body = _TURN_TAG.sub(r"&lt;\1user_turn", text)  # nadie puede cerrar su turno ni abrir uno ajeno
    return (
        f'<user_turn author_id="{user_id}" author_name="{_attr(author_name)}" '
        f'canonical_name="{_attr(canonical_name)}" level="{level}">\n{body}\n</user_turn>'
    )


def build_roster(identities: dict, members: Iterable = ()) -> dict[int, set[str]]:
    """Nombres con los que se conoce a cada persona: registro de identidades más miembros del servidor."""
    roster: dict[int, set[str]] = {}
    for uid, ident in identities.items():
        roster.setdefault(uid, set()).update([ident.get("canonical_name", ""), *ident.get("aliases", [])])
    for member in members:
        uid = getattr(member, "id", None)
        if isinstance(uid, int):
            roster.setdefault(uid, set()).update(
                str(n) for n in (getattr(member, "display_name", None), getattr(member, "name", None)) if n
            )
    return roster


def shadowed_by_longer_name(text: str, span: tuple[int, int], owner_id: int, roster: dict[int, set[str]]) -> bool:
    """True si el alias hallado en `span` es en realidad parte del nombre más largo de otra persona."""
    start, end = span
    alias = text[start:end].lower()
    for uid, names in roster.items():
        if uid == owner_id:
            continue
        for name in names:
            if len(name) <= len(alias) or alias not in name.lower():
                continue
            for m in re.finditer(re.escape(name), text, re.IGNORECASE):
                if m.start() <= start and end <= m.end():
                    return True
    return False


def borrowed_names(display_name: str, owner_id: int, identities: dict) -> list[tuple[int, str]]:
    """Otras personas registradas cuyo nombre aparece como palabra completa en un apodo.

    Devuelve (id, nombre canónico) de cada una. Sirve para cualquier moda de apodos del servidor
    ("Killu-Zeta", "Gatito-Nero") sin listas de prefijos escritas a mano.
    """
    found = []
    for uid, ident in identities.items():
        if uid == owner_id:
            continue
        canonical = ident.get("canonical_name", "")
        for name in (canonical, *ident.get("aliases", [])):
            if len(name) >= MIN_ALIAS_LEN and re.search(
                rf"(?<!\w){re.escape(name)}(?!\w)", display_name, re.IGNORECASE
            ):
                found.append((uid, canonical))
                break
    return found
