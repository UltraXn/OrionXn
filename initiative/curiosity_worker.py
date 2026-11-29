"""Worker de investigación silenciosa en segundo plano para semillas de curiosidad.

Consume semillas de curiosity_queue, despacha la investigación de forma autónoma
(DuckDuckGo / Tavily / LLM) y redacta notas estructuradas en el Vault sin enviar spam
ni interrumpir a Nero en Discord.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable, Optional, Union

from initiative.curiosity import get_pending_curiosity, mark_curiosity_status

logger = logging.getLogger("orionXn.initiative.curiosity_worker")

ResearchFn = Callable[[str, str], Awaitable[str]]
VAULT_SUBDIR = Path("20-Conocimiento") / "Investigaciones"


def _slug(text: str) -> str:
    cleaned = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    cleaned = re.sub(r"[^\w\s-]", "", cleaned).strip()
    return re.sub(r"\s+", " ", cleaned)[:70] or "curiosidad"


async def _default_research(question: str, context: str) -> str:
    from research.tool import research

    return await research(question, "rapido", permission_level=0, context=context)


class CuriosityWorker:
    def __init__(
        self,
        research_fn: Optional[ResearchFn] = None,
        vault_dir: Optional[Union[Path, str]] = None,
        db_path: Optional[Union[Path, str]] = None,
    ):
        self.research_fn = research_fn or _default_research
        if vault_dir is not None:
            self.vault_dir = Path(vault_dir)
        else:
            try:
                import config

                self.vault_dir = Path(config.VAULT_DIR)
            except Exception:
                self.vault_dir = Path(__file__).resolve().parent.parent / "Vault"
        self.db_path = db_path

    def _save_note(self, topic: str, context: str, report_text: str, now: datetime) -> Path:
        folder = self.vault_dir / VAULT_SUBDIR
        folder.mkdir(parents=True, exist_ok=True)
        base_slug = _slug(topic)
        path = folder / f"{now:%Y-%m-%d} - {base_slug}.md"
        i = 2
        while path.exists():
            path = folder / f"{now:%Y-%m-%d} - {base_slug} ({i}).md"
            i += 1

        topic_clean = topic.replace('"', "'")
        context_clean = context.replace('"', "'")
        front = (
            "---\n"
            "tipo: investigacion_curiosidad\n"
            f"fecha: {now:%Y-%m-%d %H:%M:%S}\n"
            f'topico: "{topic_clean}"\n'
            f'contexto: "{context_clean}"\n'
            "tags: [curiosidad, investigacion, orion]\n"
            "---\n\n"
        )
        content = f"{front}# {topic}\n\n> Contexto de origen: {context}\n\n{report_text}\n"
        path.write_text(content, encoding="utf-8")
        return path

    async def process_next(self) -> int:
        """Procesa la siguiente semilla pendiente. Devuelve 1 si investigó o 0 si estaba vacía."""
        pending = get_pending_curiosity(limit=1, db_path=self.db_path)
        if not pending:
            return 0

        item = pending[0]
        item_id = item["id"]
        topic = item["topic"]
        context = item.get("context", "")

        mark_curiosity_status(item_id, "investigating", db_path=self.db_path)
        logger.info("🔬 [CuriosityWorker] Investigando silenciosamente #%d: '%s'...", item_id, topic)

        now = datetime.now()
        try:
            report_text = await self.research_fn(topic, context)
            note_path = self._save_note(topic, context, report_text, now)
            mark_curiosity_status(item_id, "investigated", obsidian_note_path=str(note_path), db_path=self.db_path)
            logger.info("✅ [CuriosityWorker] Investigada semilla #%d guardada en: %s", item_id, note_path)
            return 1
        except Exception as e:
            logger.warning("❌ [CuriosityWorker] Falló investigación para #%d: %s", item_id, e)
            mark_curiosity_status(item_id, "failed", db_path=self.db_path)
            return 0
