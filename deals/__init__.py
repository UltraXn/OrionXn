"""
🌐 OrionXn Deals & Arbitrage Package
"""

from deals.advisor import format_recommendation_text, get_best_hardware_recommendation
from deals.currency import convert, get_currency_summary, get_official_dolar
from deals.landed_cost import calculate_landed_cost, evaluate_arbitrage
from deals.scanners import find_profitable_arbitrage_deals, scan_alternate_de, scan_kakaku_jp, scan_reddit_us
from deals.solotodo import get_cheapest_in_chile, search_solotodo

__all__ = [
    "calculate_landed_cost",
    "convert",
    "evaluate_arbitrage",
    "find_profitable_arbitrage_deals",
    "format_recommendation_text",
    "get_best_hardware_recommendation",
    "get_cheapest_in_chile",
    "get_currency_summary",
    "get_official_dolar",
    "scan_alternate_de",
    "scan_kakaku_jp",
    "scan_reddit_us",
    "search_solotodo",
]
