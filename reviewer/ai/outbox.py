"""Cola outbox local para envíos diferidos a OCI (§8.1 de docs/judgment_day_ai_design.md).

Mantiene en `data/judgment_outbox/` los resultados de revisiones o feedback cuando
el servidor OCI está caído o sin conexión de red. Se reintenta en el siguiente push o revisión.
"""

from __future__ import annotations

import json
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any


def _get_outbox_dir(outbox_dir: Path | str | None = None) -> Path:
    p = Path("data/judgment_outbox") if outbox_dir is None else Path(outbox_dir)
    p.mkdir(parents=True, exist_ok=True)
    return p


def save_to_outbox(payload: dict[str, Any], outbox_dir: Path | str | None = None) -> Path:
    """Guarda un payload JSON en la cola outbox local."""
    target_dir = _get_outbox_dir(outbox_dir)
    uid = uuid.uuid4().hex[:8]
    timestamp = int(time.time())
    file_path = target_dir / f"outbox_{timestamp}_{uid}.json"

    file_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return file_path


def list_outbox(outbox_dir: Path | str | None = None) -> list[Path]:
    """Lista todos los archivos JSON pendientes en la cola outbox, ordenados cronológicamente."""
    target_dir = _get_outbox_dir(outbox_dir)
    return sorted(target_dir.glob("outbox_*.json"))


def flush_outbox(
    target_url: str,
    token: str,
    outbox_dir: Path | str | None = None,
    http_client: Any = None,
) -> int:
    """Intenta enviar todos los elementos de la cola outbox a OCI.

    Elimina solo aquellos que reciban HTTP 200 o 201.
    Retorna el número de elementos despachados exitosamente.
    """
    pending = list_outbox(outbox_dir)
    if not pending:
        return 0

    headers = {
        "Content-Type": "application/json",
        "X-Orion-Review-Token": token,
        "Authorization": f"Bearer {token}",
    }

    sent_count = 0

    for file_path in pending:
        try:
            content = file_path.read_text(encoding="utf-8")
            payload = json.loads(content)
        except Exception:
            # Archivo corrupto: eliminar o saltar
            continue

        success = False

        if http_client is not None:
            try:
                resp = http_client.post(target_url, json=payload, headers=headers)
                status_code = getattr(resp, "status_code", getattr(resp, "status", 0))
                if status_code in (200, 201):
                    success = True
            except Exception:
                success = False
        else:
            try:
                req_data = json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(target_url, data=req_data, headers=headers, method="POST")  # noqa: S310
                with urllib.request.urlopen(req, timeout=10.0) as resp:  # noqa: S310
                    if resp.status in (200, 201):
                        success = True
            except Exception:
                success = False

        if success:
            try:
                file_path.unlink()
                sent_count += 1
            except Exception:
                pass

    return sent_count
