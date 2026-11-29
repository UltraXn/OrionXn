"""
💱 OrionXn Deals - Multi-Currency Engine
Maneja tipos de cambio globales en tiempo real con fallback y caché local.
Combina open.er-api.com (10+ divisas mundiales) y mindicador.cl (oficial Banco Central de Chile).
"""

import json
import logging
import time
import urllib.request
from typing import Any, Dict

logger = logging.getLogger("orionXn.deals.currency")

RATES_CACHE_TTL = 3600  # 1 hora de caché
MINDICADOR_CACHE_TTL = 3600

_rates_cache: Dict[str, float] = {}
_rates_last_updated: float = 0

_mindicador_cache: Dict[str, float] = {}
_mindicador_last_updated: float = 0

# Fallback estático de emergencia en caso de caída total de red
FALLBACK_RATES_TO_USD = {
    "USD": 1.0,
    "CLP": 933.0,
    "EUR": 0.86,
    "JPY": 156.0,
    "GBP": 0.74,
    "CHF": 0.81,
    "PLN": 3.71,
    "KRW": 1349.0,
    "CNY": 6.73,
    "INR": 94.5,
    "RUB": 86.6,
}

HEADERS = {"User-Agent": "OrionXn-DealHunter/1.0"}


def get_mindicador_rates() -> Dict[str, float]:
    """Obtiene indicadores oficiales del Banco Central de Chile vía mindicador.cl."""
    global _mindicador_cache, _mindicador_last_updated
    now = time.time()
    if _mindicador_cache and (now - _mindicador_last_updated < MINDICADOR_CACHE_TTL):
        return _mindicador_cache

    try:
        req = urllib.request.Request("https://mindicador.cl/api", headers=HEADERS)
        with urllib.request.urlopen(req, timeout=8) as resp:  # noqa: S310
            data = json.loads(resp.read().decode("utf-8"))
            rates = {
                "dolar": float(data.get("dolar", {}).get("valor", 933.0)),
                "euro": float(data.get("euro", {}).get("valor", 1086.0)),
                "uf": float(data.get("uf", {}).get("valor", 40800.0)),
            }
            _mindicador_cache = rates
            _mindicador_last_updated = now
            return rates
    except Exception as e:
        logger.warning(f"[Currency] Error consultando mindicador.cl: {e}. Usando fallback (backoff 15m).")
        if not _mindicador_cache:
            _mindicador_cache = {"dolar": 933.0, "euro": 1086.0, "uf": 40800.0}
        _mindicador_last_updated = now - MINDICADOR_CACHE_TTL + 900
        return _mindicador_cache


def get_global_rates() -> Dict[str, float]:
    """Obtiene tasas de cambio globales contra USD desde open.er-api.com."""
    global _rates_cache, _rates_last_updated
    now = time.time()
    if _rates_cache and (now - _rates_last_updated < RATES_CACHE_TTL):
        return _rates_cache

    try:
        req = urllib.request.Request("https://open.er-api.com/v6/latest/USD", headers=HEADERS)
        with urllib.request.urlopen(req, timeout=8) as resp:  # noqa: S310
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("result") == "success":
                rates = data.get("rates", {})
                _rates_cache = rates
                _rates_last_updated = now
                return rates
    except Exception as e:
        logger.warning(f"[Currency] Error consultando open.er-api.com: {e}. Usando fallback (backoff 15m).")
        if not _rates_cache:
            _rates_cache = dict(FALLBACK_RATES_TO_USD)
        _rates_last_updated = now - RATES_CACHE_TTL + 900

    return _rates_cache or FALLBACK_RATES_TO_USD


def convert(amount: float, from_curr: str, to_curr: str = "CLP") -> float:
    """
    Convierte un monto entre cualquier par de divisas soportadas.
    Ejemplo: convert(300, 'EUR', 'CLP')
    """
    from_curr = from_curr.upper()
    to_curr = to_curr.upper()

    if from_curr == to_curr:
        return float(amount)

    # Si la conversión involucra USD a CLP, priorizar el Dólar Observado oficial
    if from_curr == "USD" and to_curr == "CLP":
        min_rates = get_mindicador_rates()
        dolar = min_rates.get("dolar")
        if dolar:
            return amount * dolar

    rates = get_global_rates()
    rate_from = rates.get(from_curr, FALLBACK_RATES_TO_USD.get(from_curr, 1.0))
    rate_to = rates.get(to_curr, FALLBACK_RATES_TO_USD.get(to_curr, 1.0))

    # Base es USD: amount in USD = amount / rate_from
    amount_usd = amount / rate_from
    # Convert from USD to target: amount_target = amount_usd * rate_to
    result = amount_usd * rate_to

    # Si el destino es CLP, asegurar que usamos el Dólar Observado para máxima precisión aduanera
    if to_curr == "CLP":
        min_rates = get_mindicador_rates()
        dolar_obs = min_rates.get("dolar")
        if dolar_obs:
            return amount_usd * dolar_obs

    return result


def get_official_dolar() -> float:
    """Devuelve el Dólar Observado vigente."""
    return get_mindicador_rates().get("dolar", 933.0)


def get_currency_summary() -> Dict[str, Any]:
    """Resumen completo de paridades para reporte en Discord."""
    min_rates = get_mindicador_rates()
    rates = get_global_rates()
    dolar_clp = min_rates.get("dolar", 933.0)

    summary: Dict[str, Any] = {
        "dolar_observado": dolar_clp,
        "euro_observado": min_rates.get("euro", 1086.0),
        "uf": min_rates.get("uf", 40800.0),
        "currencies": {},
    }

    for c in ["EUR", "JPY", "GBP", "CHF", "PLN", "KRW", "CNY", "INR", "RUB"]:
        rate_usd = rates.get(c, FALLBACK_RATES_TO_USD.get(c, 1.0))
        # 1 unidad de divisa extranjera en CLP
        val_clp = convert(1.0, c, "CLP")
        summary["currencies"][c] = {
            "per_usd": rate_usd,
            "in_clp": val_clp,
        }

    return summary
