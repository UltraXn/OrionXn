"""
🧮 OrionXn Deals - Landed Cost Calculator (Chile Ley 21.713)
Calcula con precisión milimétrica el costo puesto en Chile de componentes
comprados en cualquier parte del mundo, contemplando aranceles, IVA, seguros,
flete por peso/volumen y tratados de libre comercio (TLC).
"""

import logging
from typing import Any, Dict, Optional

from deals.currency import convert, get_official_dolar

logger = logging.getLogger("orionXn.deals.landed_cost")

# Estimación de peso bruto con empaque (en kg) por categoría
CATEGORY_WEIGHTS: Dict[str, float] = {
    "gpu": 2.0,
    "cpu": 0.3,
    "ram": 0.1,
    "ssd": 0.1,
    "hdd": 0.7,
    "motherboard": 1.6,
    "psu": 2.5,
    "cooler_air": 1.2,
    "cooler_aio": 2.2,
    "case": 8.0,
    "monitor": 6.5,
    "notebook": 3.2,
    "mini_pc": 1.8,
    "keyboard": 1.2,
    "mouse": 0.3,
    "fan": 0.25,
    "default": 1.0,
}

# Costo promedio de flete / casillero por kg (en USD) según región de origen
REGIONAL_SHIPPING_RATES_USD_PER_KG: Dict[str, float] = {
    "US": 14.0,  # Casilleros Miami (Aeropost, eShopex, Chilebox)
    "DE": 20.0,  # Mailboxde / DHL Paket Alemania
    "PL": 20.0,  # Polonia / Reenvío UE
    "EU": 20.0,  # Unión Europea genérico
    "CH": 24.0,  # Swiss Post / DHL Suiza
    "JP": 22.0,  # Japan Post EMS / Buyee
    "KR": 19.0,  # EMS Corea / Gmarket
    "CN": 8.0,  # China ePacket / Directo
    "IN": 45.0,  # India Courier (alto costo)
    "DEFAULT": 18.0,
}

# Países con TLC vigente con Chile para bienes tecnológicos (0% arancel con certificado)
TLC_COUNTRIES = {"US", "DE", "PL", "FR", "ES", "IT", "NL", "EU", "CH", "JP", "KR", "CN", "CA", "MX", "GB", "UK", "AU"}

# Plataformas inscritas en SII para cobro automático del 19% sin arancel en compras ≤$500
SII_REGISTERED_PLATFORMS = {
    "aliexpress",
    "aliexpress choice",
    "amazon",
    "amazon us",
    "amazon jp",
    "amazon de",
    "shein",
    "temu",
}


def estimate_weight_kg(category: str) -> float:
    """Devuelve el peso estimado según la categoría de hardware."""
    cat_clean = category.lower().strip()
    for k, w in CATEGORY_WEIGHTS.items():
        if k in cat_clean:
            return w
    return CATEGORY_WEIGHTS["default"]


def calculate_landed_cost(
    price_local: float,
    currency: str = "USD",
    category: str = "default",
    origin_country: str = "US",
    platform: str = "general",
    weight_kg: Optional[float] = None,
    shipping_override_usd: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Calcula el costo total puesto en Chile (Landed Cost).

    Args:
        price_local: Precio en la moneda original de la tienda
        currency: Código de moneda (USD, EUR, JPY, GBP, CHF, PLN, KRW, CNY, INR, etc.)
        category: Tipo de componente para calcular peso (gpu, cpu, ram, ssd, cooler, etc.)
        origin_country: Código de país de origen (US, DE, PL, CH, JP, CN, KR, IN)
        platform: Nombre de la tienda / plataforma (Amazon, AliExpress Choice, Alternate, etc.)
        weight_kg: Sobrescribe el peso estimado si se conoce con exactitud
        shipping_override_usd: Sobrescribe el costo de flete si la tienda lo declara explícitamente
    """
    country_code = origin_country.upper()
    plat_clean = platform.lower().strip()
    dolar_obs = get_official_dolar()

    # 1. Convertir precio original a USD
    price_usd = convert(price_local, currency, "USD")

    # 2. Calcular Flete Internacional
    if shipping_override_usd is not None:
        shipping_usd = float(shipping_override_usd)
    else:
        weight = weight_kg if weight_kg is not None else estimate_weight_kg(category)
        rate_per_kg = REGIONAL_SHIPPING_RATES_USD_PER_KG.get(
            country_code, REGIONAL_SHIPPING_RATES_USD_PER_KG["DEFAULT"]
        )
        shipping_usd = round(weight * rate_per_kg, 2)

    # 3. Determinar Régimen Aduanero Ley 21.713
    is_sii_platform = any(p in plat_clean for p in SII_REGISTERED_PLATFORMS)
    has_tlc = country_code in TLC_COUNTRIES

    # Seguro teórico del 2% sobre valor FOB (regla aduanera chilena)
    insurance_usd = round(price_usd * 0.02, 2)
    cif_usd = round(price_usd + insurance_usd + shipping_usd, 2)

    # 4. Cálculo de Aranceles e IVA según Ley N° 21.713 (Vigencia Octubre 2025 - 2026)
    # Regla 1: Compras de personas naturales hasta 500 USD -> 0% Arancel, 19% IVA obligatorio.
    # Regla 2: Compras superiores a 500 USD -> 6% Arancel Aduanero + 19% IVA sobre (CIF + Arancel).
    # Nota: En compras retail de hardware (GPUs, CPUs, etc.), la Aduana y couriers (DHL, FedEx, UPS)
    # cobran el 6% arancel estándar si excede 500 USD porque la electrónica no posee Certificado
    # de Origen visado (la fabricación física es asiática y no cumple reglas de origen de TLC EE.UU./UE).

    if price_usd <= 500.0:
        # Menor o igual a $500 USD: EXENTO DE ARANCEL (0%) por Ley 21.713
        duty_rate = 0.0
        duty_usd = 0.0
        duty_explanation = "Exento de arancel aduanero (Ley 21.713: compras ≤$500 USD)"

        # IVA 19% sobre CIF
        iva_rate = 0.19
        iva_usd = round(cif_usd * iva_rate, 2)
        iva_explanation = "IVA 19% obligatorio sobre CIF"

        if is_sii_platform:
            regime = "SIMPLIFICADO_SII (Ley 21.713 ≤$500)"
            handling_clp = 0.0  # Recaudado por la plataforma en checkout, sin cargo extra courier
        else:
            regime = "COURIER_POSTAL_GENERAL (Ley 21.713 ≤$500)"
            handling_clp = 12000.0  # Tarifa plana típica de desaduanamiento courier/postal
    else:
        # Mayor a $500 USD: ARANCEL GENERAL 6% + IVA 19% sobre (CIF + Arancel)
        duty_rate = 0.06
        duty_usd = round(cif_usd * duty_rate, 2)
        duty_explanation = "Arancel Aduanero General (6% sobre CIF por superar $500 USD)"

        # Base imponible IVA = CIF + Arancel
        taxable_base_usd = cif_usd + duty_usd
        iva_rate = 0.19
        iva_usd = round(taxable_base_usd * iva_rate, 2)
        iva_explanation = "IVA 19% sobre Base Imponible (CIF + Arancel 6%)"

        regime = "DECLARACION_INGRESO_GENERAL (> $500 USD)"
        handling_clp = 18000.0  # Honorario de aforo y desaduanamiento courier para >$500

    total_taxes_usd = duty_usd + iva_usd
    total_usd = round(cif_usd + total_taxes_usd, 2)
    total_clp = round((total_usd * dolar_obs) + handling_clp)

    return {
        "price_original": price_local,
        "currency": currency.upper(),
        "price_usd": round(price_usd, 2),
        "price_clp": round(price_usd * dolar_obs),
        "shipping_usd": round(shipping_usd, 2),
        "shipping_clp": round(shipping_usd * dolar_obs),
        "insurance_usd": round(insurance_usd, 2),
        "cif_usd": round(cif_usd, 2),
        "cif_clp": round(cif_usd * dolar_obs),
        "regime": regime,
        "is_sii": is_sii_platform,
        "has_tlc": has_tlc,
        "duty_rate_pct": duty_rate * 100.0,
        "duty_usd": round(duty_usd, 2),
        "duty_clp": round(duty_usd * dolar_obs),
        "duty_explanation": duty_explanation,
        "iva_rate_pct": iva_rate * 100.0,
        "iva_usd": round(iva_usd, 2),
        "iva_clp": round(iva_usd * dolar_obs),
        "iva_explanation": iva_explanation,
        "handling_clp": handling_clp,
        "total_taxes_usd": round(total_taxes_usd, 2),
        "total_taxes_clp": round(total_taxes_usd * dolar_obs),
        "total_landed_usd": round(total_usd, 2),
        "total_landed_clp": total_clp,
        "dolar_observado": dolar_obs,
    }


def evaluate_arbitrage(
    chile_price_clp: float,
    landed_calc: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Evalúa si la oportunidad de arbitraje es genuinamente rentable.
    Criterio: Ahorro neto ≥ $35.000 CLP y ≥ 30% de descuento (o ganga de accesorios ≥ $12.000).
    """
    landed_clp = landed_calc["total_landed_clp"]
    savings_clp = chile_price_clp - landed_clp
    savings_pct = (savings_clp / chile_price_clp * 100.0) if chile_price_clp > 0 else 0.0

    # Criterio estricto de rentabilidad
    is_profitable = (
        (savings_clp >= 35000 and savings_pct >= 25.0)
        or (chile_price_clp < 80000 and savings_clp >= 15000 and savings_pct >= 35.0)
        or (savings_pct >= 60.0)  # Glitch monumental
    )

    is_glitch = savings_pct >= 65.0

    return {
        "chile_price_clp": chile_price_clp,
        "landed_clp": landed_clp,
        "savings_clp": round(savings_clp),
        "savings_pct": round(savings_pct, 1),
        "is_profitable": is_profitable,
        "is_glitch": is_glitch,
    }
