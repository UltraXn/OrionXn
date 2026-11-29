import logging
import re
from typing import Any, Dict, List

logger = logging.getLogger("orionXn.initiative.info_diet")

SLOP_PATTERNS = [
    r"\bsponsored\b",
    r"\bbuy our course\b",
    r"\bclick here\b",
    r"\baffiliate\b",
    r"\bpromoted\b",
    r"\b10 ways\b",
    r"\bwill change the world\b",
    r"\byou won't believe\b",
]


class InfoDietCurator:
    """
    Curador de Dieta de Información Asíncrona (Async Information Diet).
    Filtra slop de marketing / clickbait y prioriza lanzamientos técnicos,
    optimizaciones de rendimiento y avisos críticos de seguridad (CVEs).
    """

    def is_slop(self, text: str) -> bool:
        t_lower = text.lower()
        return any(re.search(pat, t_lower) for pat in SLOP_PATTERNS)

    def compute_score(self, title: str, snippet: str) -> int:
        combined = f"{title} {snippet}".lower()
        score = 10

        # Máxima prioridad: Seguridad crítica / CVEs
        if any(w in combined for w in ("cve-", "vulnerability", "remote code execution", "rce", "security advisory")):
            score += 50

        # Alta prioridad: Releases técnicos y benchmarks
        if any(w in combined for w in ("release", "changelog", "benchmark", "reduction", "onnx", "fastembed")):
            score += 30

        # Prioridad técnica general
        if any(w in combined for w in ("memory", "latency", "performance", "sqlite", "docker", "kernel")):
            score += 10

        return score

    def filter_and_rank(self, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        curated = []
        for item in items:
            title = item.get("title", "")
            snippet = item.get("snippet", "")
            if self.is_slop(f"{title} {snippet}"):
                logger.debug("Slop descartado: %s", title)
                continue

            score = self.compute_score(title, snippet)
            item_copy = dict(item)
            item_copy["score"] = score
            curated.append(item_copy)

        curated.sort(key=lambda x: x["score"], reverse=True)
        return curated
