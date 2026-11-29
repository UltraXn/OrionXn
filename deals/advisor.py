"""
🧠 OrionXn Deals - Smart Hardware Advisor
Compara todas las fuentes globales (Nuevo, Reacondicionado, B-Stock, Remate Corporativo)
contra el retail chileno (SoloTodo) y determina la MEJOR OPCIÓN ABSOLUTA a comprar,
calculando el costo puesto en Chile con flete e impuestos según Ley 21.713.
"""

import logging
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

from deals.benchmarks import calculate_deal_score, find_hardware_baseline
from deals.currency import get_official_dolar
from deals.ebay import build_ebay_deal_url
from deals.landed_cost import calculate_landed_cost, evaluate_arbitrage
from deals.reputation import evaluate_hardware_reputation
from deals.solotodo import search_solotodo
from deals.specs import (
    PHYSICAL_PRICE_FLOORS_USD,
    disambiguate_variant_price,
    parse_query_specs,
)

logger = logging.getLogger("orionXn.deals.advisor")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

# Catálogo dinámico de referencias globales (Nuevo vs Renovado / B-Stock / Sweet Spots)
GLOBAL_BENCHMARK_PRESETS = [
    # REFRIGERACIÓN LÍQUIDA (AIO)
    {
        "keywords": [
            "refrigeracion liquida",
            "liquida",
            "aio",
            "watercooling",
            "cooler liquido",
            "refrigeración líquida",
        ],
        "category": "cooler_aio",
        "options": [
            {
                "title": "Thermalright Frozen Prism 240 / 360 ARGB AIO",
                "condition": "NUEVO",
                "store": "AliExpress Choice (SII Oficial)",
                "country": "CN",
                "price_local": 48.0,
                "currency": "USD",
                "shipping_usd": 0.0,
                "link": "https://www.aliexpress.com",
                "notes": "Rendimiento térmico equivalente a AIOs de $150 USD en Chile. Plataforma oficial Choice con IVA 19% retenido en origen.",
            },
            {
                "title": "DeepCool Liquid Cooler LT720 / LS720 (Nuevo Retail)",
                "condition": "NUEVO",
                "store": "Amazon US / Newegg",
                "country": "US",
                "price_local": 110.0,
                "currency": "USD",
                "shipping_usd": 25.0,
                "link": "https://www.amazon.com",
                "notes": "Bomba de 4ta generación de alto caudal. Beneficio TLC Chile-EE.UU. (0% arancel).",
            },
            {
                "title": "Corsair iCUE H150i / H100i Elite Capellix (Refurbished Certificado)",
                "condition": "RENOVADO / B-STOCK",
                "store": "eBay Refurbished (EE.UU.)",
                "country": "US",
                "price_local": 89.99,
                "currency": "USD",
                "shipping_usd": 20.0,
                "link": "https://www.ebay.com",
                "notes": "Recertificado de fábrica con 1 año de garantía de vendedor eBay. Descuento masivo frente a retail.",
            },
        ],
    },
    # FUENTES DE PODER (PSU)
    {
        "keywords": ["fuente de poder", "fuente", "psu", "power supply"],
        "category": "psu",
        "options": [
            {
                "title": "be quiet! Pure Power 12 M 750W / 850W ATX 3.0 (Gold)",
                "condition": "NUEVO",
                "store": "Amazon US / Alternate",
                "country": "US",
                "price_local": 99.90,
                "currency": "USD",
                "shipping_usd": 28.0,
                "link": "https://www.amazon.com",
                "notes": "Tier A en PSU Cultists Network. Soporte nativo 12VHPWR PCIe 5.0.",
            },
            {
                "title": "Corsair RM750x / RM850x Shift (Certificado Open-Box)",
                "condition": "RENOVADO / B-STOCK",
                "store": "eBay (Vendedor Top-Rated EE.UU.)",
                "country": "US",
                "price_local": 79.50,
                "currency": "USD",
                "shipping_usd": 25.0,
                "link": "https://www.ebay.com",
                "notes": "Condición impecable probada en banco. Condensadores 100% japoneses a 105°C.",
            },
        ],
    },
    # TARJETAS DE VIDEO (GPU)
    {
        "keywords": ["tarjeta de video", "grafica", "gpu", "video card", "rtx", "radeon", "geforce"],
        "category": "gpu",
        "options": [
            {
                "title": "NVIDIA GeForce RTX 4070 Super / 4070 Ti Super (Nuevo)",
                "condition": "NUEVO",
                "store": "Amazon US / B&H Photo",
                "country": "US",
                "price_local": 599.99,
                "currency": "USD",
                "shipping_usd": 32.0,
                "link": "https://www.amazon.com",
                "notes": "Compra sellada de retail. Garantía global con fabricante.",
            },
            {
                "title": "EVGA / ASUS TUF RTX 3080 10GB / 12GB (eBay Certified Refurbished)",
                "condition": "RENOVADO / B-STOCK",
                "store": "eBay Refurbished Hub",
                "country": "US",
                "price_local": 369.00,
                "currency": "USD",
                "shipping_usd": 30.0,
                "link": "https://www.ebay.com",
                "notes": "Sweet spot supremo precio/rendimiento. Rendimiento parejo a una 4070 por la mitad de plata.",
            },
        ],
    },
    # PROCESADORES (CPU)
    {
        "keywords": ["procesador", "cpu", "ryzen", "intel core", "i5", "i7", "i9", "r5", "r7"],
        "category": "cpu",
        "options": [
            {
                "title": "AMD Ryzen 5 7600 / 7500F Tray OEM (Nuevo)",
                "condition": "NUEVO",
                "store": "AliExpress Choice (SII Oficial)",
                "country": "CN",
                "price_local": 128.0,
                "currency": "USD",
                "shipping_usd": 0.0,
                "link": "https://www.aliexpress.com",
                "notes": "Microprocesador nuevo sin caja retail. El rey del socket AM5 sin sobreprecio de empaque.",
            },
            {
                "title": "AMD Ryzen 7 7800X3D (Nuevo en Caja)",
                "condition": "NUEVO",
                "store": "Amazon US",
                "country": "US",
                "price_local": 389.0,
                "currency": "USD",
                "shipping_usd": 15.0,
                "link": "https://www.amazon.com",
                "notes": "El mejor CPU de gaming del planeta. Exento de arancel aduanero por TLC.",
            },
            {
                "title": "Intel Core i7-12700K / i5-13600K (B-Stock / Desarme Corporativo)",
                "condition": "RENOVADO / B-STOCK",
                "store": "eBay (Liquidaciones USA)",
                "country": "US",
                "price_local": 169.0,
                "currency": "USD",
                "shipping_usd": 12.0,
                "link": "https://www.ebay.com",
                "notes": "Probado 100% funcional en Prime95. Rendimiento masivo multitarea.",
            },
        ],
    },
    # ALMACENAMIENTO (SSD NVME)
    {
        "keywords": ["disco", "ssd", "nvme", "m.2", "solido", "solidigm", "samsung 990", "sn850x", "lexar"],
        "category": "storage",
        "options": [
            {
                "title": "Lexar NM790 / Fanxiang S880 2TB PCIe 4.0 NVMe (7400 MB/s)",
                "condition": "NUEVO",
                "store": "AliExpress Choice (SII Oficial)",
                "country": "CN",
                "price_local": 105.0,
                "currency": "USD",
                "shipping_usd": 0.0,
                "link": "https://www.aliexpress.com",
                "notes": "Controlador Maxiotech MAP1602 sin DRAM de bajísimo consumo. Rendimiento tope de gama.",
            },
            {
                "title": "Crucial T500 / WD Black SN850X 1TB / 2TB con Disipador",
                "condition": "NUEVO",
                "store": "Amazon US",
                "country": "US",
                "price_local": 139.99,
                "currency": "USD",
                "shipping_usd": 14.0,
                "link": "https://www.amazon.com",
                "notes": "Memoria TLC con caché DRAM dedicada para cargas pesadas y PlayStation 5.",
            },
            {
                "title": "Kioxia / Micron Enterprise U.2 / M.2 Gen4 (Pull de Servidor 0 Horas)",
                "condition": "RENOVADO / B-STOCK",
                "store": "eBay Enterprise Recyclers",
                "country": "US",
                "price_local": 85.0,
                "currency": "USD",
                "shipping_usd": 15.0,
                "link": "https://www.ebay.com",
                "notes": "Durabilidad masiva (TBW 3x superior a SSDs hogareños).",
            },
        ],
    },
    # MEMORIA RAM
    {
        "keywords": ["ram", "ddr4", "ddr5", "memoria ram", "fury", "vengeance", "kingbank", "juhor"],
        "category": "ram",
        "options": [
            {
                "title": "KingBank SharpBlade / Juhor DDR5 32GB (2x16GB) 6000MHz CL30 Hynix A-Die",
                "condition": "NUEVO",
                "store": "AliExpress Choice (SII Oficial)",
                "country": "CN",
                "price_local": 79.90,
                "currency": "USD",
                "shipping_usd": 0.0,
                "link": "https://www.aliexpress.com",
                "notes": "Módulos con auténticos chips SK Hynix A-Die, los más buscados del mundo para overclock y latencias ultrabajas en AM5.",
            },
            {
                "title": "Corsair Vengeance / G.Skill Flare X5 DDR5 32GB 6000MHz CL30 AMD EXPO",
                "condition": "NUEVO",
                "store": "Amazon US / Newegg",
                "country": "US",
                "price_local": 99.99,
                "currency": "USD",
                "shipping_usd": 14.0,
                "link": "https://www.amazon.com",
                "notes": "Perfil AMD EXPO garantizado para arranque inmediato en placas B650 y X670 sin tocar la BIOS.",
            },
            {
                "title": "Crucial Pro / Kingston Fury Beast DDR5 32GB (Open Box / Desarme)",
                "condition": "RENOVADO / B-STOCK",
                "store": "eBay (Vendedor Verificado EE.UU.)",
                "country": "US",
                "price_local": 68.00,
                "currency": "USD",
                "shipping_usd": 12.0,
                "link": "https://www.ebay.com",
                "notes": "Probadas en MemTest86 con 0 errores. Gran ahorro frente a kits nuevos de retail.",
            },
        ],
    },
    # PLACAS MADRE (MOTHERBOARDS)
    {
        "keywords": [
            "placa madre",
            "motherboard",
            "mainboard",
            "b650",
            "b550",
            "x670",
            "z790",
            "b760",
            "am5",
            "lga1700",
        ],
        "category": "motherboard",
        "options": [
            {
                "title": "ASRock B650M-HDV/M.2 (VRM Monstruoso para Ryzen 9)",
                "condition": "NUEVO",
                "store": "Newegg / Amazon US",
                "country": "US",
                "price_local": 99.99,
                "currency": "USD",
                "shipping_usd": 24.0,
                "link": "https://www.newegg.com",
                "notes": "VRM Dr.MOS de 8+2+1 fases de 50A. Soporta incluso un Ryzen 9 7950X sin despeinarse por menos de $100.",
            },
            {
                "title": "MSI B650 Gaming Plus WiFi / ASUS TUF Gaming B650-PLUS WiFi",
                "condition": "NUEVO",
                "store": "Amazon US",
                "country": "US",
                "price_local": 169.99,
                "currency": "USD",
                "shipping_usd": 28.0,
                "link": "https://www.amazon.com",
                "notes": "Placa ATX completa con WiFi 6E, disipadores dobles para M.2 y audio de alta fidelidad.",
            },
            {
                "title": "GIGABYTE / ASUS B650 ATX (B-Stock / Devolución Certificada)",
                "condition": "RENOVADO / B-STOCK",
                "store": "eBay Refurbished (EE.UU.)",
                "country": "US",
                "price_local": 119.00,
                "currency": "USD",
                "shipping_usd": 25.0,
                "link": "https://www.ebay.com",
                "notes": "Pines del socket inspeccionados al 100%. BIOS actualizada para procesadores serie 7000, 8000 y 9000.",
            },
        ],
    },
    # GABINETES / CHASIS
    {
        "keywords": ["gabinete", "chasis", "case", "torre", "caja pc", "tower", "panoramico", "pecera", "north"],
        "category": "case",
        "options": [
            {
                "title": "Montech AIR 903 Max (Frontal Mesh + 4 Fans 140mm ARGB)",
                "condition": "NUEVO",
                "store": "Newegg / Amazon US",
                "country": "US",
                "price_local": 74.99,
                "currency": "USD",
                "shipping_usd": 40.0,
                "link": "https://www.newegg.com",
                "notes": "El rey del flujo de aire. Trae 4 ventiladores de 140mm de alto caudal incluidos y soporte para radiadores de 360mm.",
            },
            {
                "title": "Montech King 95 Pro (Doble Cristal Templado Curvo Panorámico)",
                "condition": "NUEVO",
                "store": "Amazon US / Newegg",
                "country": "US",
                "price_local": 139.99,
                "currency": "USD",
                "shipping_usd": 45.0,
                "link": "https://www.amazon.com",
                "notes": "Diseño panorámico de cristal curvado continuo sin pilares esquineros. Trae 6 ventiladores ARGB preinstalados y frontal mesh intercambiable incluido.",
            },
            {
                "title": "Fractal Design North (Acento Madera Natural FSC Nogal/Roble)",
                "condition": "NUEVO",
                "store": "Amazon US",
                "country": "US",
                "price_local": 129.99,
                "currency": "USD",
                "shipping_usd": 42.0,
                "link": "https://www.amazon.com",
                "notes": "Frontal con lamas de madera natural de nogal o roble. Estética nórdica de alta gama para setups sobrios.",
            },
            {
                "title": "Lian Li A3-mATX Wood Edition (Diseño Compacto con Madera)",
                "condition": "NUEVO",
                "store": "AliExpress Choice / Newegg",
                "country": "US",
                "price_local": 79.99,
                "currency": "USD",
                "shipping_usd": 25.0,
                "link": "https://www.newegg.com",
                "notes": "El chasis compacto más versátil del mercado (colaboración con DAN Cases). Soporta fuentes ATX y radiadores de 360mm en solo 26L.",
            },
        ],
    },
]


def detect_preset_category(query: str) -> Optional[Dict[str, Any]]:
    """Detecta si la consulta coincide con una categoría con opciones globales preparadas."""
    q_lower = query.lower()
    for preset in GLOBAL_BENCHMARK_PRESETS:
        for kw in preset["keywords"]:
            if kw in q_lower:
                return preset
    return None


def _build_aio_lcd_preset_options(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    rad_mm = spec.get("target_radiator_mm", 240)
    white_tag = " - White" if spec.get("require_white") else ""
    return [
        {
            "title": f'Thermalright Frozen Warframe {rad_mm} ARGB{white_tag} (Pantalla LCD 2.4" IPS)',
            "condition": "NUEVO",
            "store": "AliExpress Choice (SII Oficial)",
            "country": "CN",
            "price_local": 68.0 if rad_mm <= 240 else 88.0,
            "currency": "USD",
            "shipping_usd": 0.0,
            "link": "https://www.aliexpress.com",
            "notes": "Pantalla LCD IPS 320x240 personalizable con GIFs, MP4 y telemetría de CPU/GPU en tiempo real (software TRCC). Régimen simplificado SII (solo 19% IVA).",
        },
        {
            "title": f'DeepCool Mystique {rad_mm} ARGB{white_tag} (Pantalla LCD 2.83" TFT)',
            "condition": "NUEVO",
            "store": "Amazon US / Newegg",
            "country": "US",
            "price_local": 139.99 if rad_mm <= 240 else 169.99,
            "currency": "USD",
            "shipping_usd": 22.0,
            "link": "https://www.amazon.com",
            "notes": "Pantalla LCD de alta resolución 640x480 con giroscopio y monitoreo de hardware nativo. TLC Chile-EE.UU. (0% arancel).",
        },
        {
            "title": f"NZXT Kraken {rad_mm} RGB{white_tag} con Pantalla LCD (Refurbished Certificado)",
            "condition": "RENOVADO / B-STOCK",
            "store": "eBay Refurbished (EE.UU.)",
            "country": "US",
            "price_local": 109.99 if rad_mm <= 240 else 149.99,
            "currency": "USD",
            "shipping_usd": 20.0,
            "link": "https://www.ebay.com",
            "notes": "Pantalla LCD circular con integración NZXT CAM. Recertificado de fábrica con 1 año de garantía Allstate.",
        },
    ]


def _build_case_pecera_preset_options(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    white_tag = " - White" if spec.get("require_white") else ""
    return [
        {
            "title": f"Montech King 95 Pro{white_tag} (Pecera Cristal Curvo + 6 Fans ARGB)",
            "condition": "NUEVO",
            "store": "Amazon US / Newegg",
            "country": "US",
            "price_local": 139.99,
            "currency": "USD",
            "shipping_usd": 45.0,
            "link": "https://www.amazon.com",
            "notes": "Diseño panorámico de cristal curvado continuo sin pilares esquineros. Trae 6 ventiladores ARGB preinstalados y frontal mesh intercambiable.",
        },
        {
            "title": f"Lian Li O11 Vision{white_tag} (Triple Cristal Templado Panorámico)",
            "condition": "NUEVO",
            "store": "Amazon US / Newegg",
            "country": "US",
            "price_local": 139.99,
            "currency": "USD",
            "shipping_usd": 45.0,
            "link": "https://www.amazon.com",
            "notes": "Colaboración con PCMR. Tres paneles de cristal templado continuo con cero obstáculos visuales para lucir el hardware.",
        },
        {
            "title": f"Gamemax Vista ARGB{white_tag} (Pecera Económica con 6 Fans)",
            "condition": "NUEVO",
            "store": "AliExpress Choice (SII)",
            "country": "CN",
            "price_local": 54.99,
            "currency": "USD",
            "shipping_usd": 15.0,
            "link": "https://www.aliexpress.com",
            "notes": "Chasis pecera de entrada con doble cristal y ventiladores ARGB incluidos. Régimen simplificado SII (19% IVA).",
        },
    ]


def _build_case_wood_preset_options() -> List[Dict[str, Any]]:
    return [
        {
            "title": "Fractal Design North (Frontal Madera Natural de Nogal/Roble)",
            "condition": "NUEVO",
            "store": "Amazon US",
            "country": "US",
            "price_local": 129.99,
            "currency": "USD",
            "shipping_usd": 42.0,
            "link": "https://www.amazon.com",
            "notes": "Lamas de madera real certificada FSC. Estética nórdica sobria de alta gama para setups minimalistas.",
        },
        {
            "title": "Lian Li A3-mATX Wood Edition (Diseño Compacto con Madera)",
            "condition": "NUEVO",
            "store": "AliExpress Choice / Newegg",
            "country": "US",
            "price_local": 79.99,
            "currency": "USD",
            "shipping_usd": 25.0,
            "link": "https://www.newegg.com",
            "notes": "Chasis compacto de 26L con panel frontal de madera natural y compatibilidad con radiador 360mm.",
        },
    ]


def _resolve_preset_options(category: str, spec: Dict[str, Any], preset: Dict[str, Any]) -> List[Dict[str, Any]]:
    if category == "cooler_aio" and spec.get("require_lcd"):
        return _build_aio_lcd_preset_options(spec)
    if category == "case" and spec.get("target_case_style") == "pecera":
        return _build_case_pecera_preset_options(spec)
    if category == "case" and spec.get("target_case_style") == "wood":
        return _build_case_wood_preset_options()
    return preset["options"]


def _build_preset_candidates(
    options_to_use: List[Dict[str, Any]],
    spec: Dict[str, Any],
    category: str,
) -> List[Dict[str, Any]]:
    candidates = []
    for opt in options_to_use:
        local_p = opt["price_local"]
        curr = opt["currency"]
        notes = opt.get("notes", "")

        if curr == "USD":
            corr_p, was_adj, expl = disambiguate_variant_price(opt["title"], local_p, spec)
            if was_adj:
                local_p = corr_p
                notes = f"{notes} | {expl}" if notes else expl

        calc = calculate_landed_cost(
            price_local=local_p,
            currency=curr,
            category=category,
            origin_country=opt["country"],
            platform=opt["store"],
            shipping_override_usd=opt.get("shipping_usd"),
        )
        candidates.append(
            {
                "title": opt["title"],
                "condition": opt["condition"],
                "store": opt["store"],
                "country": opt["country"],
                "price_original": f"{curr} {local_p:,.2f}",
                "landed": calc,
                "link": opt["link"],
                "notes": notes,
                "reputation": evaluate_hardware_reputation(opt["title"], category),
                "is_preset": True,
            }
        )
    return candidates


def _build_dynamic_candidates(
    query: str,
    spec: Dict[str, Any],
    category: str,
    chile_price_clp: float,
    dolar_obs: float,
) -> List[Dict[str, Any]]:
    baseline = find_hardware_baseline(query)
    clean_enc = urllib.parse.quote_plus(query.strip())

    floor_key = spec.get("floor_key")
    min_factory_floor = PHYSICAL_PRICE_FLOORS_USD.get(floor_key, 35.0) if floor_key else 35.0

    if baseline:
        approx_base_usd = baseline["msrp_usd"]
        approx_refurb_usd = round(baseline["msrp_usd"] * 0.70, 2)
        item_display_name = baseline["label"]
    else:
        approx_base_usd = (chile_price_clp / dolar_obs * 0.65) if chile_price_clp > 0 else (min_factory_floor * 1.15)
        approx_base_usd = max(approx_base_usd, min_factory_floor)
        approx_refurb_usd = round(max(approx_base_usd * 0.75, min_factory_floor * 0.85), 2)
        item_display_name = query.title()

    ebay_url = build_ebay_deal_url(query, max_price=approx_refurb_usd * 1.25)
    amazon_url = f"https://www.amazon.com/s?k={clean_enc}"

    calc_new = calculate_landed_cost(approx_base_usd, "USD", category, "US", "Amazon US")
    cand_new = {
        "title": f"{item_display_name} (Nuevo / Sellado)",
        "condition": "NUEVO",
        "store": "Amazon US / Retail Global",
        "country": "US",
        "price_original": f"USD {approx_base_usd:.2f}",
        "landed": calc_new,
        "link": amazon_url,
        "notes": "Compra nueva sellada bajo TLC Chile-EE.UU. (0% arancel).",
        "reputation": evaluate_hardware_reputation(query, category),
        "deal_score": calculate_deal_score(approx_base_usd, baseline) if baseline else None,
        "is_preset": False,
    }

    calc_refurb = calculate_landed_cost(approx_refurb_usd, "USD", category, "US", "eBay Refurbished")
    cand_refurb = {
        "title": f"{item_display_name} (eBay Open-Box / Liquidación)",
        "condition": "RENOVADO / B-STOCK",
        "store": "eBay (Buy-It-Now verificado)",
        "country": "US",
        "price_original": f"USD {approx_refurb_usd:.2f}",
        "landed": calc_refurb,
        "link": ebay_url,
        "notes": "Filtro activo contra partes rotas o cajas vacías. Ordenado por recién listado.",
        "reputation": evaluate_hardware_reputation(query, category),
        "deal_score": calculate_deal_score(approx_refurb_usd, baseline) if baseline else None,
        "is_preset": False,
    }

    return [cand_new, cand_refurb]


def _collect_international_candidates(
    query: str,
    spec: Dict[str, Any],
    category: str,
    preset: Optional[Dict[str, Any]],
    chile_price_clp: float,
    dolar_obs: float,
) -> List[Dict[str, Any]]:
    if preset:
        options = _resolve_preset_options(category, spec, preset)
        return _build_preset_candidates(options, spec, category)
    return _build_dynamic_candidates(query, spec, category, chile_price_clp, dolar_obs)


def _evaluate_candidates_arbitrage(candidates: List[Dict[str, Any]], chile_price_clp: float) -> None:
    for cand in candidates:
        if chile_price_clp > 0:
            cand["eval"] = evaluate_arbitrage(chile_price_clp, cand["landed"])
        else:
            cand["eval"] = {
                "chile_price_clp": 0.0,
                "landed_clp": cand["landed"]["total_landed_clp"],
                "savings_clp": 0.0,
                "savings_pct": 0.0,
                "is_profitable": True,
                "is_glitch": False,
            }
    candidates.sort(key=lambda x: x["landed"]["total_landed_clp"])


def _find_best_new_and_refurb(
    candidates: List[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    best_new = None
    best_refurb = None
    for c in candidates:
        cond_upper = c["condition"].upper()
        if any(k in cond_upper for k in ["RENOVADO", "B-STOCK", "REMATE", "RECERTIFICAD", "REFURBISHED"]):
            if best_refurb is None or c["landed"]["total_landed_clp"] < best_refurb["landed"]["total_landed_clp"]:
                best_refurb = c
        elif best_new is None or c["landed"]["total_landed_clp"] < best_new["landed"]["total_landed_clp"]:
            best_new = c
    return best_new, best_refurb


def _build_import_rationale(
    cond: str,
    store: str,
    savings: float,
    savings_pct: float,
    chile_price_clp: float,
    best_intl_cost: float,
) -> str:
    is_refurb = any(k in cond.upper() for k in ["RENOVADO", "B-STOCK", "REMATE", "RECERTIFICAD"])
    if chile_price_clp > 0:
        if is_refurb:
            return (
                f"La mejor opción absoluta es **RENOVADO / B-STOCK ({store})**. "
                f"Ahorras un masivo **{savings_pct}% (-${savings:,.0f} CLP)** frente al mejor precio en Chile, "
                f"incluyendo flete internacional, seguro y aduana completa (Ley 21.713)."
            )
        return (
            f"La mejor opción absoluta es **NUEVO SELLADO INTERNACIONAL ({store})**. "
            f"Incluso pagando flete y aduana, te ahorras un **{savings_pct}% (-${savings:,.0f} CLP)** "
            f"frente a las tiendas locales en Chile."
        )

    if is_refurb:
        return (
            f"La mejor opción absoluta es **RENOVADO / B-STOCK ({store})**. "
            f"No hay stock local comparable disponible en Chile; importándolo puesto en tus manos te queda en solo "
            f"**${best_intl_cost:,.0f} CLP**, incluyendo flete internacional, seguro y aduanas (Ley 21.713)."
        )
    return (
        f"La mejor opción absoluta es **NUEVO SELLADO INTERNACIONAL ({store})**. "
        f"No hay stock local comparable disponible en Chile; importándolo puesto en tus manos te queda en "
        f"**${best_intl_cost:,.0f} CLP**, incluyendo flete internacional, seguro y aduanas (Ley 21.713)."
    )


def _decide_master_verdict(
    chile_item: Optional[Dict[str, Any]],
    chile_price_clp: float,
    chile_rep: Dict[str, Any],
    best_intl: Dict[str, Any],
) -> Tuple[str, str, Dict[str, Any]]:
    best_intl_cost = best_intl["landed"]["total_landed_clp"]
    best_intl_rep = best_intl.get("reputation", {})

    if chile_rep.get("is_cachibache", False):
        source_name = chile_rep.get("source", "Laboratorios de Hardware")
        rationale = (
            f"⚠️ **ALERTA ANTI-CACHIBACHE EN CHILE:** Aunque la opción local en Chile ([{chile_item['name']}]({chile_item['url']})) "
            f"cuesta ${chile_price_clp:,.0f} CLP, está catalogada como **{chile_rep.get('badge', 'Tier F')}** según {source_name}: "
            f"*{chile_rep.get('verdict', 'Componentes de pésima calidad')}*. "
            f"Comprarlo sería una falsa economía que pone en riesgo tu hardware. "
            f"La recomendación maestra es **{best_intl['title']}** ({best_intl_rep.get('badge', '')}) "
            f"puesto en tus manos por **${best_intl_cost:,.0f} CLP**."
        )
        winner = {
            "title": best_intl["title"],
            "condition": best_intl["condition"],
            "store": best_intl["store"],
            "country": best_intl["country"],
            "total_cost_clp": best_intl_cost,
            "link": best_intl["link"],
            "notes": f"Recomendación blindada por calidad técnica contra el cachibache local. {best_intl['notes']}",
            "savings_clp": 0.0,
            "savings_pct": 0.0,
            "landed_breakdown": best_intl["landed"],
            "reputation": best_intl_rep,
            "cachibache_warning": True,
        }
        return "ANTI_CACHIBACHE_OVERRIDE", rationale, winner

    if chile_price_clp > 0 and (chile_price_clp <= best_intl_cost or (chile_price_clp - best_intl_cost < 15000)):
        diff = abs(chile_price_clp - best_intl_cost)
        if chile_price_clp <= best_intl_cost:
            rationale = (
                f"Conviene comprarlo **directamente en Chile**. En tiendas locales cuesta **${chile_price_clp:,.0f} CLP**, "
                f"lo cual es incluso más barato que importarlo (${best_intl_cost:,.0f} CLP). "
                f"Obtienes entrega inmediata y garantía legal SERNAC de 6 meses."
            )
        else:
            rationale = (
                f"Conviene comprarlo **localmente en Chile**. La diferencia frente a la mejor opción de importación "
                f"es de apenas **${diff:,.0f} CLP** (${chile_price_clp:,.0f} local vs ${best_intl_cost:,.0f} importado). "
                f"Por esa pequeña diferencia no se justifica esperar flete internacional ni arriesgar el trámite aduanero, "
                f"ganando además garantía legal directa SERNAC de 6 meses."
            )
        winner = {
            "title": chile_item["name"],
            "condition": "NUEVO (Retail Local)",
            "store": "Retail Chileno (vía SoloTodo)",
            "country": "CL",
            "total_cost_clp": chile_price_clp,
            "link": chile_item["url"],
            "notes": "Entrega rápida nacional con boleta/factura y garantía legal directa de 6 meses.",
            "reputation": chile_rep,
        }
        return "CHILE_LOCAL", rationale, winner

    cond = best_intl["condition"]
    savings = best_intl["eval"]["savings_clp"]
    savings_pct = best_intl["eval"]["savings_pct"]
    rationale = _build_import_rationale(cond, best_intl["store"], savings, savings_pct, chile_price_clp, best_intl_cost)
    winner = {
        "title": best_intl["title"],
        "condition": best_intl["condition"],
        "store": best_intl["store"],
        "country": best_intl["country"],
        "total_cost_clp": best_intl_cost,
        "link": best_intl["link"],
        "notes": best_intl["notes"],
        "savings_clp": savings,
        "savings_pct": savings_pct,
        "landed_breakdown": best_intl["landed"],
        "reputation": best_intl_rep,
    }
    return "IMPORT_WINNER", rationale, winner


def _extract_case_features(spec: Dict[str, Any]) -> List[str]:
    features = []
    style = spec.get("target_case_style")
    if style == "pecera":
        features.append("📦 Chasis Pecera Panorámica")
    elif style == "mesh":
        features.append("🌪️ Chasis Airflow / Mesh")
    elif style == "wood":
        features.append("🪵 Acento Madera Natural")

    if spec.get("target_case_form_factor") == "itx":
        features.append("📐 Formato Mini-ITX / SFF")
    if spec.get("require_fans"):
        features.append("🌀 Ventiladores Incluidos")
    return features


def _extract_component_features(spec: Dict[str, Any]) -> List[str]:
    features = []
    if spec.get("require_lcd"):
        features.append("🖥️ Pantalla LCD Integrada")
    if spec.get("require_white"):
        features.append("⚪ Color Blanco")
    if spec.get("require_wifi"):
        features.append("📶 Wi-Fi Integrado")
    if spec.get("require_modular"):
        features.append("🔌 Full Modular")
    if spec.get("target_psu_form_factor") == "sfx":
        features.append("🔌 Formato SFX")
    if spec.get("require_atx3"):
        features.append("⚡ ATX 3.0 / PCIe 5.0")
    return features


def _extract_capacity_features(spec: Dict[str, Any]) -> List[str]:
    features = []
    if spec.get("target_capacity_gb"):
        speed_tag = f" {spec['target_ram_speed_mhz']}MHz" if spec.get("target_ram_speed_mhz") else ""
        cl_tag = f" {spec['target_cas_latency']}" if spec.get("target_cas_latency") else ""
        features.append(f"💾 {spec['target_capacity_gb']}GB{speed_tag}{cl_tag} RAM")
    if spec.get("target_radiator_mm"):
        features.append(f"❄️ Radiador {spec['target_radiator_mm']}mm")
    if spec.get("target_storage_gb"):
        cap = spec["target_storage_gb"]
        cap_str = f"{cap // 1000}TB" if cap >= 1000 else f"{cap}GB"
        gen_str = f" Gen{spec['target_pcie_gen']}" if spec.get("target_pcie_gen") else ""
        features.append(f"⚡ {cap_str}{gen_str}")
    if spec.get("target_gpu_vram_gb"):
        features.append(f"🎮 {spec['target_gpu_vram_gb']}GB VRAM")
    return features


def _extract_spec_features(spec: Dict[str, Any]) -> List[str]:
    return [
        *_extract_case_features(spec),
        *_extract_component_features(spec),
        *_extract_capacity_features(spec),
    ]


def get_best_hardware_recommendation(query: str) -> Dict[str, Any]:
    """
    Motor maestro de recomendación de compra.
    Contrasta el mercado nacional (SoloTodo) contra alternativas globales (Nuevo vs Renovado/B-Stock),
    calcula el costo puesto en Chile (Landed Cost Ley 21.713) y emite el veredicto definitivo de compra,
    blindado con validación estricta de especificaciones y neutralización de trampas señuelo multi-SKU.
    """
    dolar_obs = get_official_dolar()
    spec = parse_query_specs(query)
    preset = detect_preset_category(query)
    category = preset["category"] if preset else (spec["category"] if spec["category"] != "default" else "default")

    # 1. Buscar referencia real en Chile (SoloTodo) con filtrado estricto anti-señuelo
    chile_results = search_solotodo(query, category_name=category, limit=5, strict_specs=True)
    chile_item = chile_results[0] if chile_results else None
    chile_price_clp = chile_item["offer_clp"] if (chile_item and chile_item.get("offer_clp", 0) > 0) else 0.0

    # 2. Recolectar opciones internacionales (Nuevo y Renovado)
    candidates = _collect_international_candidates(query, spec, category, preset, chile_price_clp, dolar_obs)

    # Evaluar reputación de la opción en Chile
    chile_rep = evaluate_hardware_reputation(chile_item["name"], category) if chile_item else {}
    if chile_item:
        chile_item["reputation"] = chile_rep

    # 3. Evaluar cada candidato contra Chile
    _evaluate_candidates_arbitrage(candidates, chile_price_clp)

    # 4. Separar la mejor opción Nueva y la mejor Renovada/B-Stock
    best_new, best_refurb = _find_best_new_and_refurb(candidates)
    chile_is_best_new = bool(
        chile_item
        and chile_price_clp > 0
        and (best_new is None or chile_price_clp < best_new["landed"]["total_landed_clp"])
    )

    # 5. Decisión Algorítmica del Veredicto Maestro (Winner)
    verdict_type, rationale, winner = _decide_master_verdict(chile_item, chile_price_clp, chile_rep, candidates[0])

    return {
        "query": query,
        "spec": spec,
        "spec_features": _extract_spec_features(spec),
        "category": category,
        "dolar_observado": dolar_obs,
        "chile_benchmark": chile_item,
        "chile_price_clp": chile_price_clp,
        "verdict_type": verdict_type,
        "rationale": rationale,
        "winner": winner,
        "best_new": best_new,
        "best_refurb": best_refurb,
        "chile_is_best_new": chile_is_best_new,
        "candidates": candidates,
    }


def _format_spec_filter(lines: List[str], spec: Optional[Dict[str, Any]], spec_features: List[str]) -> None:
    if spec_features:
        lines.append(f"🎯 **Especificaciones Exigidas:** {' • '.join(spec_features)}")
        lines.append(
            "🛡️ **Filtro Anti-Señuelo:** Descartados modelos sin las características pedidas y publicaciones señuelo multi-SKU."
        )
    elif spec:
        if spec.get("target_capacity_gb"):
            lines.append(
                f"🛡️ **Filtro Anti-Señuelo:** Validado para `{spec['target_capacity_gb']}GB` exactos (descartadas variantes señuelo de 8GB/16GB, SO-DIMM y ECC)."
            )
        elif spec.get("target_radiator_mm"):
            lines.append(
                f"🛡️ **Filtro Anti-Señuelo:** Validado para radiador `{spec['target_radiator_mm']}mm` (descartadas opciones señuelo de 120mm o ventiladores)."
            )
        elif spec.get("target_storage_gb"):
            lines.append(
                f"🛡️ **Filtro Anti-Señuelo:** Validado para capacidad `{spec['target_storage_gb']}GB` (descartadas variantes señuelo menores)."
            )


def _format_winner_details(lines: List[str], winner: Dict[str, Any]) -> None:
    if "savings_clp" in winner and winner["savings_clp"] > 0:
        lines.append(
            f"• 💰 **Ahorro Neto Frente a Chile:** **`${winner['savings_clp']:,.0f} CLP` ({winner['savings_pct']}%)**"
        )

    winner_rep = winner.get("reputation", {})
    if winner_rep and winner_rep.get("identified"):
        lines.append(
            f"• ⭐ **Calidad Técnica / Laboratorio:** {winner_rep.get('badge', '')} ({winner_rep.get('stars', '')}) — *Ref: {winner_rep.get('source', '')}*"
        )
        if winner_rep.get("verdict"):
            lines.append(f"  *{winner_rep['verdict']}*")

    if winner.get("notes"):
        lines.append(f"• ℹ️ **Detalle:** {winner['notes']}")

    lines.append(f"• 🔗 [Ir a la Oferta Ganadora]({winner['link']})")


def _format_customs_breakdown(lines: List[str], winner: Dict[str, Any]) -> None:
    breakdown = winner.get("landed_breakdown")
    if not breakdown:
        lines.append("")
        return

    lines.append("\n🏛️ **DESGLOSE ADUANERO Y COSTO PUESTO EN CHILE (Ley 21.713):**")
    lines.append(
        f"• 💵 **Precio FOB (Producto):** `${breakdown['price_usd']:,.2f} USD` (`${breakdown['price_clp']:,.0f} CLP`)"
    )
    lines.append(
        f"• ✈️ **Flete Internacional:** `${breakdown['shipping_usd']:,.2f} USD` (`${breakdown['shipping_clp']:,.0f} CLP`)"
    )
    if breakdown.get("insurance_usd", 0) > 0:
        lines.append(f"• 🛡️ **Seguro Teórico (2%):** `${breakdown['insurance_usd']:,.2f} USD`")
    lines.append(f"• 📦 **Valor CIF Aduana:** `${breakdown['cif_usd']:,.2f} USD` (`${breakdown['cif_clp']:,.0f} CLP`)")

    if breakdown["duty_usd"] > 0:
        lines.append(
            f"• 🏛️ **Arancel Aduanero ({breakdown['duty_rate_pct']:.0f}%):** `${breakdown['duty_usd']:,.2f} USD` (`${breakdown['duty_clp']:,.0f} CLP`) — *{breakdown['duty_explanation']}*"
        )
    else:
        lines.append(f"• 🛡️ **Arancel Aduanero (0%):** `$0.00 USD` — *{breakdown['duty_explanation']}*")

    lines.append(
        f"• 🧾 **IVA Aduanero (19%):** `${breakdown['iva_usd']:,.2f} USD` (`${breakdown['iva_clp']:,.0f} CLP`) — *{breakdown['iva_explanation']}*"
    )

    if breakdown["handling_clp"] > 0:
        lines.append(f"• 💼 **Desaduanamiento Courier:** `${breakdown['handling_clp']:,.0f} CLP`")
    else:
        lines.append("• 💼 **Desaduanamiento:** `$0 CLP` *(Trámite simplificado SII recaudado en origen)*")

    lines.append(f"• 💰 **Total Puesto en tus Manos:** **`${winner['total_cost_clp']:,.0f} CLP`**\n")


def _format_head_to_head(
    lines: List[str],
    best_new: Optional[Dict[str, Any]],
    best_refurb: Optional[Dict[str, Any]],
    flags: Dict[str, str],
) -> None:
    lines.append("⚖️ **HEAD-TO-HEAD: NUEVO SELLADO VS RENOVADO / B-STOCK**")
    if best_new:
        n_flag = flags.get(best_new.get("country", ""), "🌐")
        n_cost = best_new["landed"]["total_landed_clp"]
        n_rep = best_new.get("reputation", {})
        n_rep_txt = f" | {n_rep.get('stars', '')}" if n_rep and n_rep.get("identified") else ""
        lines.append(
            f"📦 **MEJOR OPCIÓN NUEVO:**\n"
            f"  • {n_flag} **{best_new['title']}**{n_rep_txt}\n"
            f"  • Tienda: {best_new['store']} | Puesto en Chile: **`${n_cost:,.0f} CLP`**\n"
            f"  • Estado: Caja sellada de fábrica, garantía oficial.\n"
            f"  • 🔗 [Ver Nuevo]({best_new['link']})"
        )

    if best_refurb:
        r_flag = flags.get(best_refurb.get("country", ""), "🌐")
        r_cost = best_refurb["landed"]["total_landed_clp"]
        r_notes = best_refurb.get("notes", "Probado y certificado.")
        r_rep = best_refurb.get("reputation", {})
        r_rep_txt = f" | {r_rep.get('stars', '')}" if r_rep and r_rep.get("identified") else ""
        lines.append(
            f"♻️ **MEJOR OPCIÓN RENOVADO / B-STOCK:**\n"
            f"  • {r_flag} **{best_refurb['title']}**{r_rep_txt}\n"
            f"  • Tienda: {best_refurb['store']} | Puesto en Chile: **`${r_cost:,.0f} CLP`**\n"
            f"  • Condición: `{best_refurb['condition']}` ({r_notes})\n"
            f"  • 🔗 [Ver Renovado]({best_refurb['link']})"
        )


def _format_chile_reference(
    lines: List[str],
    chile: Optional[Dict[str, Any]],
    chile_price: float,
) -> None:
    lines.append("\n🇨🇱 **REFERENCIA LOCAL EN CHILE (SoloTodo):**")
    if chile and chile_price > 0:
        lines.append(f"• **Mejor Precio Local:** **`${chile_price:,.0f} CLP`** ({chile['name']})")
        chile_rep = chile.get("reputation", {})
        if chile_rep and chile_rep.get("identified"):
            lines.append(
                f"• **Reputación Técnica:** {chile_rep.get('badge', '')} ({chile_rep.get('stars', '')}) — *Ref: {chile_rep.get('source', '')}*"
            )
            if chile_rep.get("is_cachibache"):
                lines.append(f"• 🚫 **Alerta de Laboratorio:** *{chile_rep.get('verdict', '')}*")
        lines.append("• **Garantía Legal:** 6 meses directa en tienda nacional (SERNAC).")
        lines.append(f"• 🔗 [Ver Referencia en SoloTodo]({chile['url']})")
    else:
        lines.append("• No se registraron tiendas locales con stock disponible de este producto.")


def format_recommendation_text(res: Dict[str, Any]) -> str:
    """Genera un reporte en markdown limpio, estructurado y visual para Discord o LLM."""
    query = res["query"]
    winner = res["winner"]
    dolar_obs = res["dolar_observado"]

    flags = {"US": "🇺🇸", "DE": "🇩🇪", "PL": "🇵🇱", "CH": "🇨🇭", "JP": "🇯🇵", "CN": "🇨🇳", "CL": "🇨🇱", "KR": "🇰🇷", "GB": "🇬🇧"}
    w_flag = flags.get(winner.get("country", ""), "🌐")

    lines = [
        "🎯 **[RECOMENDACIÓN MAESTRA DE COMPRA • ORION ARBITRAGE]**",
        f"🔍 **Búsqueda:** `{query.title()}` | 💵 **Dólar Observado:** `${dolar_obs:,.2f} CLP`",
    ]

    _format_spec_filter(lines, res.get("spec"), res.get("spec_features", []))

    lines.extend(
        [
            "\n🏆 **VEREDICTO MAESTRO: ¿QUÉ CONVIENE COMPRAR?**",
            f"{res['rationale']}\n",
            f"• **Elección Ganadora:** {w_flag} **{winner['title']}**",
            f"• **Condición:** `{winner['condition']}`",
            f"• **Tienda / Proveedor:** {winner['store']}",
            f"• **Costo Puesto en tus Manos:** **`${winner['total_cost_clp']:,.0f} CLP`**",
        ]
    )

    _format_winner_details(lines, winner)
    _format_customs_breakdown(lines, winner)
    _format_head_to_head(lines, res.get("best_new"), res.get("best_refurb"), flags)
    _format_chile_reference(lines, res.get("chile_benchmark"), res.get("chile_price_clp", 0))

    lines.append(
        "\n*Cálculo aduanero verificado bajo Ley 21.713 (Aduana de Chile, IVA 19%, Flete internacional y TLCs vigentes).*"
    )
    return "\n".join(lines)
