import logging
import re
from typing import List

logger = logging.getLogger("orionXn.initiative.vault_janitor")


class VaultJanitor:
    """
    Conserje del Segundo Cerebro (Vault Janitor).
    Identifica oportunidades de interconexión con [[Wikilinks]] respetando
    escrupulosamente bloques de código, frontmatter YAML y enlaces preexistentes.
    """

    def clean_prose(self, content: str) -> str:
        """Elimina YAML frontmatter, bloques de código e inline code para analizar solo texto libre."""
        text = content

        # 1. Eliminar Frontmatter YAML al inicio
        if text.startswith("---"):
            text = re.sub(r"^---\s*\n.*?\n---\s*\n?", "", text, flags=re.DOTALL)

        # 2. Eliminar bloques de código cercados (```...```)
        text = re.sub(r"```.*?```", "", text, flags=re.DOTALL)

        # 3. Eliminar código inline (`...`)
        text = re.sub(r"`[^`\n]+`", "", text)

        # 4. Eliminar enlaces wiki ya existentes ([[...]])
        text = re.sub(r"\[\[.*?\]\]", "", text)

        return text

    def find_link_opportunities(self, content: str, known_titles: List[str]) -> List[str]:
        if not content or not known_titles:
            return []

        clean_text = self.clean_prose(content)
        suggestions: List[str] = []

        for title in known_titles:
            title_clean = title.strip()
            if not title_clean or len(title_clean) < 2:
                continue
            # Búsqueda con límite de palabra exacto
            pattern = rf"\b{re.escape(title_clean)}\b"
            if re.search(pattern, clean_text, flags=re.IGNORECASE):
                suggestions.append(title_clean)

        return suggestions
