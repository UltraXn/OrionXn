"""
Submódulo Crawler / Hunter para Orion DOM-Navigator.
Implementa prospección autónoma y clasificación en lote a velocidad sobrehumana (Patrón Jev).
"""

from .extractor import Listing, extract_listings_from_html, detect_site
from .classifier import HuntSpec, ClassifyResult, FastClassifier, OrionZeroTokenClassifierEngine
from .hunt import MarketplaceHunter
from .reporter import format_console_table, results_to_json, results_to_discord_embeds

# 🐺 Orion Sirius — The Autonomous Deal Hound
OrionSirius = MarketplaceHunter

__all__ = [
    "Listing",
    "extract_listings_from_html",
    "detect_site",
    "HuntSpec",
    "ClassifyResult",
    "FastClassifier",
    "OrionZeroTokenClassifierEngine",
    "MarketplaceHunter",
    "OrionSirius",
    "format_console_table",
    "results_to_json",
    "results_to_discord_embeds",
]
