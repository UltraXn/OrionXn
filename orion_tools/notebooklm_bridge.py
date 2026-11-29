"""Async bridge to the local `notebooklm` CLI (notebooklm-py).

Allows OrionXn to upload eRank research reports/CSVs into Google NotebookLM
and query the notebook with grounded citations without shell interpolation.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("orionXn.notebooklm_bridge")

DEFAULT_ETSY_NOTEBOOK_ID = os.getenv(
    "ERANK_NOTEBOOKLM_ID",
    "54f2b217-e063-44aa-b9b7-b5f758c3529c",
)
NOTEBOOK_URL_TEMPLATE = "https://notebook.google.com/notebook/{notebook_id}"


def resolve_notebooklm_executable() -> Optional[str]:
    """Find the `notebooklm` CLI binary on PATH or in `~/.local/bin`."""
    env_bin = os.getenv("NOTEBOOKLM_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin

    found = shutil.which("notebooklm")
    if found:
        return found

    home_bin = Path.home() / ".local" / "bin"
    for candidate in ("notebooklm.exe", "notebooklm"):
        path = home_bin / candidate
        if path.is_file():
            return str(path)
    return None


def notebook_url(notebook_id: str = DEFAULT_ETSY_NOTEBOOK_ID) -> str:
    return NOTEBOOK_URL_TEMPLATE.format(notebook_id=notebook_id)


def _utf8_env() -> Dict[str, str]:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    if not env.get("NOTEBOOKLM_HOME"):
        repo_nlm = Path(__file__).resolve().parent.parent / "data" / "notebooklm"
        if (repo_nlm / "profiles" / "default" / "storage_state.json").is_file():
            env["NOTEBOOKLM_HOME"] = str(repo_nlm)
    return env


def _parse_json_stdout(raw: str) -> Optional[Dict[str, Any]]:
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else {"data": parsed}
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(text[start : end + 1])
                return parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                return None
    return None


async def _run_notebooklm(args: List[str], timeout: float = 60.0) -> Dict[str, Any]:
    exe = resolve_notebooklm_executable()
    if not exe:
        return {
            "ok": False,
            "error": "CLI `notebooklm` no encontrado en PATH ni en ~/.local/bin.",
        }

    try:
        proc = await asyncio.create_subprocess_exec(
            exe,
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_utf8_env(),
        )
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        return {"ok": False, "error": f"Timeout ({int(timeout)}s) esperando respuesta de NotebookLM."}
    except Exception as exc:
        return {"ok": False, "error": f"Error lanzando `notebooklm`: {exc}"}

    stdout = stdout_b.decode("utf-8", errors="replace").strip()
    stderr = stderr_b.decode("utf-8", errors="replace").strip()

    if proc.returncode != 0:
        detail = stderr or stdout or f"exit code {proc.returncode}"
        return {"ok": False, "error": f"NotebookLM CLI falló: {detail[:400]}"}

    parsed = _parse_json_stdout(stdout)
    return {"ok": True, "json": parsed, "stdout": stdout, "stderr": stderr}


async def add_source_file(
    file_path: str | Path,
    notebook_id: str = DEFAULT_ETSY_NOTEBOOK_ID,
    title: Optional[str] = None,
    timeout: float = 60.0,
) -> Dict[str, Any]:
    """Upload a local Markdown/CSV/PDF file to NotebookLM as a source."""
    path = Path(file_path).resolve()
    if not path.is_file():
        return {"ok": False, "error": f"Archivo no encontrado para subir a NotebookLM: {path}"}

    args = [
        "source",
        "add",
        "-n",
        notebook_id,
        "--type",
        "file",
        "--json",
        "--request-timeout",
        str(max(15, int(timeout - 5))),
    ]
    if title:
        args.extend(["--title", title])
    args.append(str(path))

    res = await _run_notebooklm(args, timeout=timeout)
    if not res.get("ok"):
        return res

    payload = res.get("json") or {}
    source_obj = payload.get("source") if isinstance(payload.get("source"), dict) else payload
    source_id = source_obj.get("id") or source_obj.get("source_id")
    source_title = source_obj.get("title") or title or path.name

    return {
        "ok": True,
        "notebook_id": notebook_id,
        "source_id": source_id,
        "title": source_title,
        "url": notebook_url(notebook_id),
    }


async def ask_notebook(
    question: str,
    notebook_id: str = DEFAULT_ETSY_NOTEBOOK_ID,
    timeout: float = 60.0,
) -> Dict[str, Any]:
    """Ask NotebookLM a grounded question against all sources in the notebook."""
    q = (question or "").strip()
    if not q:
        return {"ok": False, "error": "La pregunta para NotebookLM no puede estar vacía."}

    args = [
        "ask",
        "-n",
        notebook_id,
        "--json",
        "--request-timeout",
        str(max(15, int(timeout - 5))),
        q,
    ]
    res = await _run_notebooklm(args, timeout=timeout)
    if not res.get("ok"):
        return res

    payload = res.get("json") or {}
    answer = payload.get("answer") or payload.get("response") or res.get("stdout", "")
    references = payload.get("references") or payload.get("citations") or []

    return {
        "ok": True,
        "notebook_id": notebook_id,
        "answer": str(answer).strip(),
        "references": references if isinstance(references, list) else [],
        "conversation_id": payload.get("conversation_id"),
        "url": notebook_url(notebook_id),
    }
