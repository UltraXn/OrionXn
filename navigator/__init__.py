"""
Orion DOM-Navigator: Navegación web autónoma ultra-rápida basada en DOM indexado.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .agent import FastDOMNavigator, fast_browser_navigate
    from .cdp_client import CDPClient, find_browser_executable
    from .crawler import (
        ClassifyResult,
        FastClassifier,
        HuntSpec,
        Listing,
        MarketplaceHunter,
        OrionZeroTokenClassifierEngine,
        extract_listings_from_html,
        format_console_table,
        results_to_discord_embeds,
        results_to_json,
    )
    from .policy import NavDecision, choose_action

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "CDPClient": (".cdp_client", "CDPClient"),
    "find_browser_executable": (".cdp_client", "find_browser_executable"),
    "choose_action": (".policy", "choose_action"),
    "NavDecision": (".policy", "NavDecision"),
    "FastDOMNavigator": (".agent", "FastDOMNavigator"),
    "fast_browser_navigate": (".agent", "fast_browser_navigate"),
    "Listing": (".crawler", "Listing"),
    "HuntSpec": (".crawler", "HuntSpec"),
    "ClassifyResult": (".crawler", "ClassifyResult"),
    "FastClassifier": (".crawler", "FastClassifier"),
    "OrionZeroTokenClassifierEngine": (".crawler", "OrionZeroTokenClassifierEngine"),
    "MarketplaceHunter": (".crawler", "MarketplaceHunter"),
    "extract_listings_from_html": (".crawler", "extract_listings_from_html"),
    "format_console_table": (".crawler", "format_console_table"),
    "results_to_json": (".crawler", "results_to_json"),
    "results_to_discord_embeds": (".crawler", "results_to_discord_embeds"),
}

__all__ = [
    "CDPClient",
    "ClassifyResult",
    "FastClassifier",
    "FastDOMNavigator",
    "HuntSpec",
    "Listing",
    "MarketplaceHunter",
    "NavDecision",
    "OrionZeroTokenClassifierEngine",
    "choose_action",
    "extract_listings_from_html",
    "fast_browser_navigate",
    "find_browser_executable",
    "format_console_table",
    "results_to_discord_embeds",
    "results_to_json",
]


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    mod = importlib.import_module(mod_name, __name__)
    value = getattr(mod, attr_name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
