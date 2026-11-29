"""
🎯 OrionXn Deals - Hardware Baselines & Deal Score Engine
Matriz canónica de precios de referencia (MSRP global y Fair Market Value)
para componentes de alta demanda, junto con el motor de cálculo de Deal Score (Tier S/A/B/C/F).
"""

import re
from typing import Any, Dict, Optional

# Matriz canónica de hardware de alta demanda
# Cada entrada contiene:
# - patterns: regexes o keywords para match
# - msrp_usd: MSRP oficial de lanzamiento / referencia retail global
# - chile_ref_clp: Precio promedio de referencia en retail chileno
# - category: Categoría aduanera y técnica
# - label: Nombre formal del componente
HARDWARE_BASELINES = [
    # --- PROCESADORES AMD AM5 (Zen 5 & Zen 4) ---
    {
        "patterns": [r"\b9950x\b", r"\bryzen\s*9\s*9950x\b"],
        "label": "AMD Ryzen 9 9950X (16C/32T AM5)",
        "category": "cpu",
        "msrp_usd": 649.0,
        "chile_ref_clp": 720000.0,
    },
    {
        "patterns": [r"\b9900x\b", r"\bryzen\s*9\s*9900x\b"],
        "label": "AMD Ryzen 9 9900X (12C/24T AM5)",
        "category": "cpu",
        "msrp_usd": 499.0,
        "chile_ref_clp": 560000.0,
    },
    {
        "patterns": [r"\b9800x3d\b", r"\bryzen\s*7\s*9800x3d\b"],
        "label": "AMD Ryzen 7 9800X3D (8C/16T 3D V-Cache AM5)",
        "category": "cpu",
        "msrp_usd": 479.0,
        "chile_ref_clp": 540000.0,
    },
    {
        "patterns": [r"\b9700x\b", r"\bryzen\s*7\s*9700x\b"],
        "label": "AMD Ryzen 7 9700X (8C/16T AM5)",
        "category": "cpu",
        "msrp_usd": 359.0,
        "chile_ref_clp": 410000.0,
    },
    {
        "patterns": [r"\b9600x\b", r"\bryzen\s*5\s*9600x\b"],
        "label": "AMD Ryzen 5 9600X (6C/12T AM5)",
        "category": "cpu",
        "msrp_usd": 279.0,
        "chile_ref_clp": 320000.0,
    },
    {
        "patterns": [r"\b7800x3d\b", r"\bryzen\s*7\s*7800x3d\b"],
        "label": "AMD Ryzen 7 7800X3D (8C/16T 3D V-Cache AM5)",
        "category": "cpu",
        "msrp_usd": 449.0,
        "chile_ref_clp": 490000.0,
    },
    {
        "patterns": [r"\b7950x3d\b", r"\bryzen\s*9\s*7950x3d\b"],
        "label": "AMD Ryzen 9 7950X3D (16C/32T 3D V-Cache AM5)",
        "category": "cpu",
        "msrp_usd": 699.0,
        "chile_ref_clp": 760000.0,
    },
    {
        "patterns": [r"\b7900x\b", r"\bryzen\s*9\s*7900x\b"],
        "label": "AMD Ryzen 9 7900X (12C/24T AM5)",
        "category": "cpu",
        "msrp_usd": 429.0,
        "chile_ref_clp": 480000.0,
    },
    {
        "patterns": [r"\b7600x\b", r"\bryzen\s*5\s*7600x\b"],
        "label": "AMD Ryzen 5 7600X (6C/12T AM5)",
        "category": "cpu",
        "msrp_usd": 229.0,
        "chile_ref_clp": 250000.0,
    },
    {
        "patterns": [r"\b7500f\b", r"\bryzen\s*5\s*7500f\b"],
        "label": "AMD Ryzen 5 7500F (6C/12T AM5 Tray)",
        "category": "cpu",
        "msrp_usd": 155.0,
        "chile_ref_clp": 175000.0,
    },
    # --- PROCESADORES AMD AM4 ---
    {
        "patterns": [r"\b5800x3d\b", r"\bryzen\s*7\s*5800x3d\b"],
        "label": "AMD Ryzen 7 5800X3D (8C/16T AM4)",
        "category": "cpu",
        "msrp_usd": 329.0,
        "chile_ref_clp": 380000.0,
    },
    {
        "patterns": [r"\b5700x3d\b", r"\bryzen\s*7\s*5700x3d\b"],
        "label": "AMD Ryzen 7 5700X3D (8C/16T AM4)",
        "category": "cpu",
        "msrp_usd": 229.0,
        "chile_ref_clp": 250000.0,
    },
    # --- PROCESADORES INTEL ---
    {
        "patterns": [r"\b14900k\b", r"\bi9-14900k\b", r"\bcore\s*i9\s*14900k\b"],
        "label": "Intel Core i9-14900K (24C/32T LGA1700)",
        "category": "cpu",
        "msrp_usd": 589.0,
        "chile_ref_clp": 670000.0,
    },
    {
        "patterns": [r"\b14700k\b", r"\bi7-14700k\b", r"\bcore\s*i7\s*14700k\b"],
        "label": "Intel Core i7-14700K (20C/28T LGA1700)",
        "category": "cpu",
        "msrp_usd": 409.0,
        "chile_ref_clp": 470000.0,
    },
    {
        "patterns": [r"\b14600k\b", r"\bi5-14600k\b", r"\bcore\s*i5\s*14600k\b"],
        "label": "Intel Core i5-14600K (14C/20T LGA1700)",
        "category": "cpu",
        "msrp_usd": 319.0,
        "chile_ref_clp": 360000.0,
    },
    # --- TARJETAS GRÁFICAS NVIDIA GEFORCE RTX 40 ---
    {
        "patterns": [r"\brtx\s*4090\b", r"\bgeforce\s*rtx\s*4090\b"],
        "label": "NVIDIA GeForce RTX 4090 24GB",
        "category": "gpu",
        "msrp_usd": 1599.0,
        "chile_ref_clp": 2100000.0,
    },
    {
        "patterns": [r"\brtx\s*4080\s*super\b"],
        "label": "NVIDIA GeForce RTX 4080 Super 16GB",
        "category": "gpu",
        "msrp_usd": 999.0,
        "chile_ref_clp": 1250000.0,
    },
    {
        "patterns": [r"\brtx\s*4070\s*ti\s*super\b"],
        "label": "NVIDIA GeForce RTX 4070 Ti Super 16GB",
        "category": "gpu",
        "msrp_usd": 799.0,
        "chile_ref_clp": 980000.0,
    },
    {
        "patterns": [r"\brtx\s*4070\s*super\b"],
        "label": "NVIDIA GeForce RTX 4070 Super 12GB",
        "category": "gpu",
        "msrp_usd": 599.0,
        "chile_ref_clp": 740000.0,
    },
    {
        "patterns": [r"\brtx\s*4070\b"],
        "label": "NVIDIA GeForce RTX 4070 12GB",
        "category": "gpu",
        "msrp_usd": 549.0,
        "chile_ref_clp": 670000.0,
    },
    {
        "patterns": [r"\brtx\s*4060\s*ti\s*16gb\b"],
        "label": "NVIDIA GeForce RTX 4060 Ti 16GB",
        "category": "gpu",
        "msrp_usd": 449.0,
        "chile_ref_clp": 530000.0,
    },
    {
        "patterns": [r"\brtx\s*4060\s*ti\b"],
        "label": "NVIDIA GeForce RTX 4060 Ti 8GB",
        "category": "gpu",
        "msrp_usd": 379.0,
        "chile_ref_clp": 440000.0,
    },
    {
        "patterns": [r"\brtx\s*4060\b"],
        "label": "NVIDIA GeForce RTX 4060 8GB",
        "category": "gpu",
        "msrp_usd": 299.0,
        "chile_ref_clp": 350000.0,
    },
    # --- TARJETAS GRÁFICAS AMD RADEON RX 7000 ---
    {
        "patterns": [r"\brx\s*7900\s*xtx\b"],
        "label": "AMD Radeon RX 7900 XTX 24GB",
        "category": "gpu",
        "msrp_usd": 949.0,
        "chile_ref_clp": 1150000.0,
    },
    {
        "patterns": [r"\brx\s*7900\s*xt\b"],
        "label": "AMD Radeon RX 7900 XT 20GB",
        "category": "gpu",
        "msrp_usd": 749.0,
        "chile_ref_clp": 890000.0,
    },
    {
        "patterns": [r"\brx\s*7800\s*xt\b"],
        "label": "AMD Radeon RX 7800 XT 16GB",
        "category": "gpu",
        "msrp_usd": 499.0,
        "chile_ref_clp": 620000.0,
    },
    # --- MEMORIAS RAM DDR5 ---
    {
        "patterns": [r"\bddr5\s*64gb\b", r"\b64gb\s*ddr5\b"],
        "label": "Kit RAM DDR5 64GB (2x32GB) 6000MHz CL30",
        "category": "ram",
        "msrp_usd": 199.0,
        "chile_ref_clp": 250000.0,
    },
    {
        "patterns": [r"\bddr5\s*32gb\b", r"\b32gb\s*ddr5\b"],
        "label": "Kit RAM DDR5 32GB (2x16GB) 6000MHz CL30",
        "category": "ram",
        "msrp_usd": 104.0,
        "chile_ref_clp": 135000.0,
    },
    # --- ALMACENAMIENTO SSD NVME PCIE 4.0 / 5.0 ---
    {
        "patterns": [r"\b4tb\s*nvme\b", r"\bssd\s*4tb\b", r"\b4tb\s*ssd\b"],
        "label": "SSD NVMe M.2 4TB PCIe 4.0 TLC (7000+ MB/s)",
        "category": "ssd",
        "msrp_usd": 259.0,
        "chile_ref_clp": 330000.0,
    },
    {
        "patterns": [r"\b2tb\s*nvme\b", r"\bssd\s*2tb\b", r"\b2tb\s*ssd\b"],
        "label": "SSD NVMe M.2 2TB PCIe 4.0 TLC (7000+ MB/s)",
        "category": "ssd",
        "msrp_usd": 139.0,
        "chile_ref_clp": 175000.0,
    },
]


def find_hardware_baseline(query_or_title: str) -> Optional[Dict[str, Any]]:
    """
    Busca la referencia de mercado oficial (MSRP y precio de referencia en Chile)
    para un componente a partir de su nombre o modelo.
    """
    q = query_or_title.lower()
    for item in HARDWARE_BASELINES:
        for pat in item["patterns"]:
            if re.search(pat, q, re.IGNORECASE):
                return item
    return None


def calculate_deal_score(price_usd: float, baseline: Dict[str, Any]) -> Dict[str, Any]:
    """
    Calcula el Deal Score respecto al MSRP de mercado y clasifica en Tiers:
    - TIER S: Descuento >= 35% (Ganga Brígida / Posible Price Glitch)
    - TIER A: Descuento 25% - 34.9% (Ofertón Destacado)
    - TIER B: Descuento 15% - 24.9% (Buen Precio)
    - TIER C: Descuento 0% - 14.9% (Precio Estándar de Mercado)
    - TIER F: Sobreprecio (< 0%)
    """
    msrp = baseline["msrp_usd"]
    if msrp <= 0:
        return {
            "tier": "TIER_C",
            "tier_badge": "⚪ TIER C",
            "tier_name": "Precio Estándar",
            "discount_pct": 0.0,
            "savings_usd": 0.0,
            "is_extreme_deal": False,
        }

    savings_usd = round(msrp - price_usd, 2)
    discount_pct = round((savings_usd / msrp) * 100.0, 1)

    if discount_pct >= 35.0:
        tier = "TIER_S"
        badge = "🔥 TIER S"
        name = "GANGA BRÍGIDA / PRICE GLITCH"
        extreme = True
    elif discount_pct >= 25.0:
        tier = "TIER_A"
        badge = "⭐ TIER A"
        name = "Ofertón Destacado"
        extreme = False
    elif discount_pct >= 15.0:
        tier = "TIER_B"
        badge = "👍 TIER B"
        name = "Buen Precio"
        extreme = False
    elif discount_pct >= 0.0:
        tier = "TIER_C"
        badge = "⚪ TIER C"
        name = "Precio Estándar"
        extreme = False
    else:
        tier = "TIER_F"
        badge = "⛔ TIER F"
        name = "Sobreprecio / Inflado"
        extreme = False

    return {
        "tier": tier,
        "tier_badge": badge,
        "tier_name": name,
        "discount_pct": discount_pct,
        "savings_usd": savings_usd,
        "msrp_usd": msrp,
        "is_extreme_deal": extreme,
    }
