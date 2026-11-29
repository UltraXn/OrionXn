"""
🧠 OrionXn Deals - Component Reputation & Review Engine
Evalúa la calidad real de los componentes de hardware basándose en análisis de laboratorio
y consenso de la comunidad técnica (Cultists Network PSU Tier List, TechPowerUp SSD Database,
Hardware Unboxed VRM Benchmarks, Gamers Nexus Coolers/Cases).

Diferencia entre:
- 💎 GANGA MAESTRA (Tier S/A): Componentes de élite a precio muy competitivo.
- ✅ COMPRA SEGURA (Tier A/B): Confiables, duraderos y recomendados.
- ⚠️ PRECAUCIÓN (Tier C): Calidad ajustada, lotería de piezas o limitaciones térmicas.
- 🚫 CACHIBACHE DETECTADO (Tier F): Componentes peligrosos ("bomba de tiempo"),
  con fallas críticas documentadas o térmicamente inviables.
"""

import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger("orionXn.deals.reputation")

# Constantes de Tiers
TIER_S = "TIER_S"  # 💎 Ganga Maestra / Grado Entusiasta
TIER_A = "TIER_A"  # ✅ Compra Recomendada / Calidad Probada
TIER_B = "TIER_B"  # ⚖️ Presupuesto Seguro / Confiable
TIER_C = "TIER_C"  # ⚠️ Precaución / Lotería de Componentes
TIER_F = "TIER_F"  # 🚫 Cachibache / Riesgo Crítico

TIER_LABELS = {
    TIER_S: ("💎 GANGA MAESTRA", 5.0, "⭐" * 5),
    TIER_A: ("✅ COMPRA RECOMENDADA", 4.5, "⭐⭐⭐⭐½"),
    TIER_B: ("⚖️ PRESUPUESTO SEGURO", 4.0, "⭐⭐⭐⭐"),
    TIER_C: ("⚠️ PRECAUCIÓN / CONDICIONAL", 2.5, "⭐⭐½"),
    TIER_F: ("🚫 CACHIBACHE DETECTADO", 1.0, "⭐"),
}

# =========================================================================
# 1. FUENTES DE PODER (PSU) - Base Cultists Network & Aris (Hardware Busters)
# =========================================================================
PSU_TIERS: List[Dict[str, Any]] = [
    # Tier S / A: Condensadores japoneses 105°C, ripple mínimo, protecciones completas (OVP, OCP, OTP, OPP, SCP, UVP)
    {
        "patterns": [r"rm\d+x", r"rm\d+e", r"rmx\s*shift", r"hx\d+", r"ax\d+"],
        "brand": "Corsair",
        "tier": TIER_A,
        "source": "Cultists Network (Tier A)",
        "verdict": "Referente de la industria. Condensadores 100% japoneses, rizado de voltaje ultra bajo y modo semi-pasivo silencioso.",
        "pros": ["10 años de garantía", "Cables planos / modulares", "Rizado <15mV"],
        "cons": ["Precio más alto que la media"],
    },
    {
        "patterns": [r"focus\s*(?:gx|px)", r"vertex", r"prime\s*(?:gx|tx)"],
        "brand": "Seasonic",
        "tier": TIER_S,
        "source": "Cultists Network (Tier A+)",
        "verdict": "El estándar de oro en fuentes. Topología LLC resonante y diseño interno sin cables para máxima disipación.",
        "pros": ["10-12 años de garantía", "Eficiencia Gold/Platinum real", "Protecciones redundantes"],
        "cons": ["Poco stock local en ofertas"],
    },
    {
        "patterns": [r"mag\s*a\d+gl", r"mpg\s*a\d+g"],
        "brand": "MSI",
        "tier": TIER_A,
        "source": "Hardware Busters / Cultists (Tier A)",
        "verdict": "Nativa ATX 3.0 con conector PCIe 5.0 12V-2x6 reforzado. Excelente regulación de voltaje para tarjetas serie RTX 40/50.",
        "pros": ["ATX 3.0 / PCIe 5.0 nativo", "Cables bicolor para conexión segura", "Eficiencia comprobada"],
        "cons": ["Ventilador audible bajo carga 80%+"],
    },
    {
        "patterns": [r"pure\s*power\s*1[12]", r"dark\s*power", r"straight\s*power"],
        "brand": "be quiet!",
        "tier": TIER_A,
        "source": "Cultists Network (Tier A)",
        "verdict": "Ingeniería alemana ultra silenciosa con ventiladores Silent Wings y certificación Gold/Platinum.",
        "pros": ["Silencio casi absoluto", "Topología estable", "Gran garantía"],
        "cons": ["Cables algo rígidos"],
    },
    {
        "patterns": [r"leadex\s*(?:iii|v|vii)"],
        "brand": "Super Flower",
        "tier": TIER_S,
        "source": "Cultists Network (Tier A+)",
        "verdict": "Fabricante OEM de grado militar. Suministró a EVGA en su época dorada.",
        "pros": ["Calidad de componentes suprema", "Modo ECO térmico"],
        "cons": ["Disponibilidad reducida en retail"],
    },
    # Tier B: Excelente presupuesto en Chile
    {
        "patterns": [r"mag\s*a(?:550|650|750)bn"],
        "brand": "MSI",
        "tier": TIER_B,
        "source": "Cultists Network (Tier B / Budget King)",
        "verdict": "El rey del presupuesto en Chile. Convertidor DC-DC real, 80 Plus Bronze verificado y protecciones completas a bajo costo.",
        "pros": ["Mejor relación precio/calidad <$50.000 CLP", "DC-DC", "Protección OVP/OCP efectiva"],
        "cons": ["Cables no modulares", "Condensadores taiwaneses decentes (no japoneses)"],
    },
    {
        "patterns": [r"mwe\s*bronze\s*v2"],
        "brand": "Cooler Master",
        "tier": TIER_B,
        "source": "Cultists Network (Tier B)",
        "verdict": "Revisión V2 muy estable con topología LLC y ventilador HDB silencioso.",
        "pros": ["Muy duradera", "Buen comportamiento térmico"],
        "cons": ["Asegurarse que sea modelo V2 (la V1 tenía zumbido)"],
    },
    {
        "patterns": [r"pylon\b"],
        "brand": "XPG",
        "tier": TIER_B,
        "source": "Cultists Network (Tier B)",
        "verdict": "Fuente de presupuesto muy respetable con convertidor DC-DC y condensadores de 105°C.",
        "pros": ["Estable", "Silenciosa"],
        "cons": ["Cables tipo ketchup y mostaza en versiones antiguas"],
    },
    # Tier F: CACHIBACHES / PELIGRO ("Bomba de tiempo")
    {
        "patterns": [r"\b(?:w1|w2|bv|ba|n1)\b", r"evga\s*500w?\s*w1", r"evga\s*600w?\s*w1"],
        "brand": "EVGA",
        "tier": TIER_F,
        "source": "Cultists Network (Tier F - Dangerous)",
        "verdict": "⚠️ PELIGRO: Topología de regulación grupal anticuada. Voltajes inestables en línea de 12V y protecciones UVP/OCP ausentes o defectuosas. Puede quemar componentes modernos.",
        "pros": ["Ninguno frente a las alternativas"],
        "cons": ["Riesgo de daño a GPU", "Condensadores chinos de 85°C", "Rizado fuera de especificación ATX"],
    },
    {
        "patterns": [r"kcas\b", r"aerocool\s*kcas"],
        "brand": "Aerocool",
        "tier": TIER_F,
        "source": "Cultists Network (Tier F - 'C4 Meme')",
        "verdict": "🚫 CACHIBACHE SEVERO: Famosa por fallar catastróficamente con sobrecargas. Componentes internos de pésima calidad.",
        "pros": ["Ninguno"],
        "cons": ["Riesgo de cortocircuito e incendio", "Garantía inútil"],
    },
    {
        "patterns": [r"gamemax\s*(?:gp|vp|rgb|clio)", r"\bvp-\d+", r"\bgp-\d+"],
        "brand": "Gamemax",
        "tier": TIER_F,
        "source": "Hardware Busters / Cybenetics Fail Reports",
        "verdict": "🚫 CACHIBACHE DETECTADO: Certificaciones 80 Plus dudosas, incapacidad de entregar la potencia continua declarada a 40°C.",
        "pros": ["Precio ridículamente bajo"],
        "cons": ["Falla prematura de condensadores", "Rizado que degrada silicios"],
    },
    {
        "patterns": [r"smart\s*80\s*white", r"smart\s*rgb\s*(?:500|600|700)", r"litepower"],
        "brand": "Thermaltake",
        "tier": TIER_F,
        "source": "Cultists Network (Tier E/F - Replace Immediately)",
        "verdict": "⚠️ EVITAR: No confundir con Toughpower. La serie Smart White tiene protecciones deficientes y componentes de bajo costo.",
        "pros": ["Marca conocida que confunde al comprador"],
        "cons": ["Componentes de baja vida útil", "Caídas de voltaje bajo carga gaming"],
    },
]

# =========================================================================
# 2. ALMACENAMIENTO (SSDs NVMe) - Base TechPowerUp & NewMaxx
# =========================================================================
SSD_TIERS: List[Dict[str, Any]] = [
    # Tier S: Élite Gen4/Gen5 con DRAM o controladoras de máxima eficiencia
    {
        "patterns": [r"nm790\b", r"lexar\s*nm790"],
        "brand": "Lexar",
        "tier": TIER_S,
        "source": "TechPowerUp / Tom's Hardware (Editor's Choice)",
        "verdict": "💎 LA GANGA MAESTRA GEN4: Controlador Maxio MAP1602A de 12nm (no requiere disipador masivo, ultra frío) con memorias YMTC 232L 3D TLC. Rinde a 7400 MB/s superando a discos que duplican su precio.",
        "pros": ["Temperatura bajísima (<55°C)", "Lectura 7400 MB/s real", "Gran durabilidad TBW"],
        "cons": ["DRAM-less (usa HMB de 64MB de la RAM del sistema de forma impecable)"],
    },
    {
        "patterns": [r"sn850x\b", r"wd\s*black\s*sn850x"],
        "brand": "Western Digital",
        "tier": TIER_S,
        "source": "TechPowerUp (Top Tier Gen4)",
        "verdict": "Uno de los SSDs más rápidos y estables del mundo. Controlador propietario WD + DRAM DDR4 + TLC BiCS5.",
        "pros": ["Rendimiento consistente sin caídas", "DRAM dedicada", "Ideal para PS5 y cargas pesadas"],
        "cons": ["Precio premium"],
    },
    {
        "patterns": [r"990\s*pro\b", r"samsung\s*990\s*pro"],
        "brand": "Samsung",
        "tier": TIER_A,
        "source": "Tom's Hardware / AnandTech",
        "verdict": "Velocidades tope de línea con DRAM LPDDR4. (Actualizar firmware en Samsung Magician para evitar degradación prematura de SMART).",
        "pros": ["Lectura/escritura aleatoria líder", "Software Magician"],
        "cons": ["Precio elevado", "Historial de bugs de firmware ya parchados"],
    },
    {
        "patterns": [r"kc3000\b", r"fury\s*renegade"],
        "brand": "Kingston",
        "tier": TIER_S,
        "source": "TechPowerUp (Legendary Pick)",
        "verdict": "Controlador Phison E18 de 8 canales + DRAM DDR4 + TLC Micron de 176 capas. Un tanque indestructible.",
        "pros": ["TBW descomunal (1.6PB en 2TB)", "DRAM dedicada", "Velocidad constante"],
        "cons": ["Requiere buen disipador térmico de la placa madre"],
    },
    # Tier B: Buen rendimiento presupuesto
    {
        "patterns": [r"sn770\b", r"wd\s*black\s*sn770"],
        "brand": "Western Digital",
        "tier": TIER_A,
        "source": "NewMaxx (Best Budget Gen4)",
        "verdict": "El rey indiscutido del presupuesto Gen4 DRAM-less. Rendimiento en juegos casi idéntico al SN850X.",
        "pros": ["Excelente controlador WD", "Muy frío y confiable"],
        "cons": ["Sin DRAM física (HMB)"],
    },
    {
        "patterns": [r"sn580\b", r"wd\s*blue\s*sn580"],
        "brand": "Western Digital",
        "tier": TIER_B,
        "source": "TechPowerUp",
        "verdict": "SSD de entrada confiable PCIe 4.0 a 4150 MB/s. Seguro y con garantía oficial WD.",
        "pros": ["Muy económico", "Confiabilidad de marca"],
        "cons": ["Velocidades de gama de entrada"],
    },
    # Tier C / F: Precaución y Cachibaches
    {
        "patterns": [r"\bnv2\b", r"kingston\s*nv2"],
        "brand": "Kingston",
        "tier": TIER_C,
        "source": "TechPowerUp / Reddit Hardware / LTT",
        "verdict": "⚠️ LOTERÍA DE COMPONENTES: Kingston cambia componentes sin aviso. Unas unidades vienen con TLC rápido y otras con QLC de bajísima velocidad que cae a 40 MB/s tras llenar la caché. Úsalo solo para juegos livianos.",
        "pros": ["Muy barato en Chile"],
        "cons": ["Lotería QLC vs TLC", "Caídas drásticas de velocidad", "TBW bajo"],
    },
    {
        "patterns": [r"goldenfir", r"somnambulist", r"kingspec\b(?!\s*xg)", r"xraydisk"],
        "brand": "Genérico AliExpress",
        "tier": TIER_F,
        "source": "Análisis de laboratorio de chips reciclados",
        "verdict": "🚫 CACHIBACHE DETECTADO: Utiliza memorias NAND desoldadas y recicladas de smartphones y pendrives. Alta tasa de muerte súbita y pérdida total de datos en 3-6 meses.",
        "pros": ["Precio irrisorio"],
        "cons": ["Pérdida irreversible de datos", "Cero control de calidad", "Sin caché"],
    },
]

# =========================================================================
# 3. PLACAS MADRE (MOTHERBOARDS / VRM) - Base Hardware Unboxed
# =========================================================================
MOBO_TIERS: List[Dict[str, Any]] = [
    # Tier S / A: VRM robusto capaz de sostener Ryzen 7/9 o Intel i7/i9 sin throttling
    {
        "patterns": [r"b650m\s*pro\s*rs", r"b650\s*pro\s*rs"],
        "brand": "ASRock",
        "tier": TIER_S,
        "source": "Hardware Unboxed (Best Value B650)",
        "verdict": "💎 LA REINA CALIDAD/PRECIO AM5: VRM de 8+2+1 fases DrMOS de 50A con disipadores de aluminio masivos. Sostiene un Ryzen 9 7950X a <65°C de VRM. Incluye slot M.2 PCIe 5.0.",
        "pros": ["VRM insuperable en su precio", "M.2 PCIe 5.0", "BIOS estable"],
        "cons": ["Estética plateada/blanca que puede no combinar con todo"],
    },
    {
        "patterns": [r"b650\s*gaming\s*plus", r"mag\s*b650\s*tomahawk"],
        "brand": "MSI",
        "tier": TIER_A,
        "source": "Hardware Unboxed",
        "verdict": "VRM de 12+2+1 fases de 75A. Soporte térmico impecable y arranque rápido de memorias DDR5 con Memory Context Restore.",
        "pros": ["VRM de nivel entusiasta", "Gran conectividad trasera", "Audio ALC4080/897 aislado"],
        "cons": ["Tiempos de boot inicial largos si no se actualiza BIOS"],
    },
    {
        "patterns": [r"b650\s*eagle\s*ax", r"b650\s*gaming\s*x\s*ax"],
        "brand": "Gigabyte",
        "tier": TIER_A,
        "source": "Hardware Unboxed",
        "verdict": "Excelente distribución de fases y conectividad WiFi 6E nativa a precio muy contenido.",
        "pros": ["WiFi 6E integrado", "VRM fresco", "Q-Flash Plus fácil"],
        "cons": ["Software RGB Fusion cuestionable"],
    },
    # Tier C / F: VRM anémico / Throttling térmico
    {
        "patterns": [r"prime\s*b650m-k", r"prime\s*b650m-a", r"prime\s*b650-plus"],
        "brand": "ASUS",
        "tier": TIER_C,
        "source": "Hardware Unboxed (VRM Thermal Disaster Test)",
        "verdict": "⚠️ ADVERTENCIA TÉRMICA: Fases discretas sin DrMOS y disipadores insuficientes. En pruebas de Hardware Unboxed, el VRM alcanzó 105°C-112°C con CPUs de 8+ núcleos, provocando thermal throttling severo.",
        "pros": ["Marca conocida"],
        "cons": ["VRM a más de 100°C", "Throttling en CPUs de 105W+", "Peor calidad/precio en B650"],
    },
    {
        "patterns": [r"a620m\b", r"a620\b"],
        "brand": "Varios",
        "tier": TIER_C,
        "source": "Hardware Unboxed",
        "verdict": "⚠️ LIMITADA: Chipset A620 sin soporte para overclock de CPU y con límites de PPT a 65W en muchos modelos. Solo válida para Ryzen 5 7500F/7600.",
        "pros": ["Muy barata para saltar a DDR5"],
        "cons": ["Sin PCIe 5.0", "VRM débil para futuros upgrades de CPU"],
    },
]

# =========================================================================
# 4. REFRIGERACIÓN (COOLERS & AIOS) - Base Gamers Nexus & Hardware Canucks
# =========================================================================
COOLER_TIERS: List[Dict[str, Any]] = [
    # Tier S / A: Rendimiento legendario
    {
        "patterns": [r"phantom\s*spirit\s*120", r"peerless\s*assassin\s*120"],
        "brand": "Thermalright",
        "tier": TIER_S,
        "source": "Gamers Nexus / Hardware Canucks (Best Cooler Ever Made)",
        "verdict": "💎 EL REY INDISCUTIDO DEL ENFRIAMIENTO: Doble torre con 6/7 heatpipes de tecnología AGHP. Rinde exactamente igual o mejor que un Noctua NH-D15 de $110 USD costando apenas $35 USD.",
        "pros": ["Rendimiento térmico imbatible por dólar", "Cero riesgo de fugas", "Ventiladores PWM silenciosos"],
        "cons": ["Requiere medir altura en gabinetes compactos (157mm)"],
    },
    {
        "patterns": [r"frozen\s*warframe", r"frozen\s*prism", r"aqua\s*elite"],
        "brand": "Thermalright",
        "tier": TIER_S,
        "source": "Análisis de laboratorio de AIOs 2024/2025",
        "verdict": '💎 GANGA MAESTRA LÍQUIDA: Bomba de 3300 RPM ultra silenciosa y radiador de aletas micro-densas. En la versión Warframe añade pantalla LCD IPS de 2.4" a un tercio del precio de un NZXT Kraken.',
        "pros": ["Pantalla LCD IPS real a precio imbatible", "Bomba confiable", "Tubos mallados"],
        "cons": ["Software de personalización en inglés/chino"],
    },
    {
        "patterns": [r"liquid\s*freezer\s*iii"],
        "brand": "Arctic",
        "tier": TIER_S,
        "source": "Gamers Nexus / Tom's Hardware",
        "verdict": "El AIO con mejor disipación pura del mercado. Radiador extra grueso de 38mm y ventilador VRM integrado en el cabezal.",
        "pros": ["Rendimiento térmico descomunal", "Enfría el VRM de la placa", "6 años de garantía"],
        "cons": ["Radiador de 38mm requiere verificar espacio superior en el gabinete"],
    },
    # Tier F: Cachibaches de refrigeración
    {
        "patterns": [r"\b120mm\s*aio\b", r"refrigeracion\s*liquida\s*120", r"cooler\s*liquido\s*120", r"aio\s*120"],
        "brand": "Varios",
        "tier": TIER_F,
        "source": "Gamers Nexus ('Never Buy a 120mm AIO')",
        "verdict": "🚫 CACHIBACHE / PÉSIMA INVERSIÓN: Un AIO de 120mm disipa MENOS calor que un cooler por aire de $18.000 CLP, cuesta el triple y agrega bomba ruidosa con riesgo de fugas y muerte a los 2 años.",
        "pros": ["Ninguno"],
        "cons": ["Rendimiento inferior al aire", "Bomba propensa a cavitación", "Ruido molesto"],
    },
]

# =========================================================================
# 5. GABINETES (PC CASES) - Base Gamers Nexus Airflow Testing
# =========================================================================
CASE_TIERS: List[Dict[str, Any]] = [
    # Tier S / A: Airflow de élite y acabados premium
    {
        "patterns": [r"air\s*903\s*(?:max|base)"],
        "brand": "Montech",
        "tier": TIER_S,
        "source": "Gamers Nexus (Best Overall Budget Case)",
        "verdict": "💎 LA GANGA MAESTRA EN GABINETES: Frontal de malla ultra porosa de alto flujo. La versión MAX incluye 4 ventiladores PWM de 140mm (3 ARGB + 1 trasero) con hub integrado. Supera térmicamente a gabinetes de $150 USD.",
        "pros": [
            "4 fans de 140mm incluidos (ahorro de $35.000 CLP)",
            "Soporta radiador 360mm",
            "Espacio para GPUs de 400mm",
        ],
        "cons": ["Diseño sobrio y funcional, sin extravagancias"],
    },
    {
        "patterns": [r"king\s*95\s*(?:pro)?\b"],
        "brand": "Montech",
        "tier": TIER_S,
        "source": "KitGuru / Hardware Canucks",
        "verdict": "💎 LA MEJOR PECERA PANORÁMICA: Cristal curvo de grado automotriz sin pilares esquineros. Incluye panel frontal mesh intercambiable y la versión PRO trae 6 ventiladores ARGB pre-instalados.",
        "pros": ["Doble panel (curvo o mesh)", "6 fans preinstalados", "Chasis de acero robusto"],
        "cons": ["Voluminoso y pesado (dual chamber)"],
    },
    {
        "patterns": [r"lancool\s*216"],
        "brand": "Lian Li",
        "tier": TIER_A,
        "source": "Gamers Nexus (Airflow King)",
        "verdict": "Dos ventiladores frontales masivos de 160mm. Flujo de aire de referencia absoluta para CPUs y GPUs de alto consumo.",
        "pros": ["Flujo de aire extremo", "Gestión de cables ejemplar"],
        "cons": ["Precio superior"],
    },
    {
        "patterns": [r"fractal\s*north"],
        "brand": "Fractal Design",
        "tier": TIER_A,
        "source": "Hardware Canucks / Gamers Nexus",
        "verdict": "Diseño icónico con lamas de madera natural de nogal o roble. Estética sobria para espacios profesionales y de diseño.",
        "pros": ["Madera real certificada FSC", "Calidad de construcción sueca"],
        "cons": ["Precio elevado", "No incluye ventiladores traseros"],
    },
    {
        "patterns": [r"o11\s*(?:dynamic|vision|evo)"],
        "brand": "Lian Li",
        "tier": TIER_A,
        "source": "Consenso entusiasta global",
        "verdict": "El pionero del diseño dual chamber y cristal templado continuo. Acabados impecables de aluminio y vidrio.",
        "pros": ["Estética de vitrina de museo", "Facilidad extrema de armado"],
        "cons": ["Viene con CERO ventiladores de fábrica (costo extra)"],
    },
    # Tier C / F: Hornos térmicos y cajas sin ventilación
    {
        "patterns": [r"acrilico\s*cerrado", r"vidrio\s*frontal\s*sin\s*toma", r"gabinete\s*oficina"],
        "brand": "Genéricos",
        "tier": TIER_F,
        "source": "Gamers Nexus Case Testing",
        "verdict": "🚫 CACHIBACHE TÉRMICO ('HORNO'): Frontal de plástico o vidrio sellado sin tomas de aire laterales. Hace que la GPU opere a 85°C+ con ventiladores al 100% de ruido por falta de oxígeno.",
        "pros": ["Precio bajo"],
        "cons": ["Temperaturas desastrosas", "Ruido insoportable", "Láminas de 0.4mm que vibran"],
    },
]

# =========================================================================
# 6. MEMORIA RAM (IC DIE QUALITY)
# =========================================================================
RAM_TIERS: List[Dict[str, Any]] = [
    {
        "patterns": [
            r"6000.*cl30",
            r"6000mhz\s*cl30",
            r"hynix\s*a-die",
            r"kingbank\s*sharpblade",
            r"asgard\s*valkyrie",
        ],
        "brand": "Hynix A-Die",
        "tier": TIER_S,
        "source": "Buildzoid / Actually Hardcore Overclocking",
        "verdict": "💎 EL 'SWEET SPOT' DE DDR5: Chips SK Hynix A-die con latencia CL30 a 6000MHz. Es la combinación perfecta para el controlador de memoria de AMD Ryzen 7000/9000 (relación 1:1 FCLK).",
        "pros": ["Estabilidad perfecta con EXPO", "Margen de overclock hasta 7200+", "Sub-timings ajustados"],
        "cons": ["Ninguno"],
    },
    {
        "patterns": [r"5200.*cl40", r"4800.*cl40", r"micron\s*die"],
        "brand": "Micron Gen 1",
        "tier": TIER_C,
        "source": "Hardware Unboxed Memory Scaling Tests",
        "verdict": "⚠️ MEMORIA OBSOLETA: Chips de primera generación con latencias lentas. Pierde entre 10% y 15% de FPS en juegos comparado con kits 6000 CL30.",
        "pros": ["Baratas"],
        "cons": ["Pérdida de rendimiento en juegos", "Nulo margen de overclock"],
    },
]


def _resolve_reputation_pools(cat_lower: str) -> List[List[Dict[str, Any]]]:
    if any(k in cat_lower for k in ["psu", "fuente"]):
        return [PSU_TIERS]
    if any(k in cat_lower for k in ["ssd", "almacenamiento", "disco"]):
        return [SSD_TIERS]
    if any(k in cat_lower for k in ["motherboard", "placa", "placa_madre"]):
        return [MOBO_TIERS]
    if any(k in cat_lower for k in ["cooler", "refrigeracion", "aio", "disipador"]):
        return [COOLER_TIERS]
    if any(k in cat_lower for k in ["case", "gabinete", "chasis"]):
        return [CASE_TIERS]
    if any(k in cat_lower for k in ["ram", "memoria"]):
        return [RAM_TIERS]
    return [PSU_TIERS, SSD_TIERS, MOBO_TIERS, COOLER_TIERS, CASE_TIERS, RAM_TIERS]


def _match_reputation_entry(t_lower: str, pools: List[List[Dict[str, Any]]]) -> Optional[Dict[str, Any]]:
    for pool in pools:
        for entry in pool:
            if any(re.search(pat, t_lower) for pat in entry["patterns"]):
                tier = entry["tier"]
                badge, score, stars = TIER_LABELS.get(tier, ("COMPRA ESTÁNDAR", 3.0, "⭐⭐⭐"))
                return {
                    "identified": True,
                    "matched_brand": entry.get("brand", "Genérico"),
                    "tier": tier,
                    "badge": badge,
                    "score": score,
                    "stars": stars,
                    "source": entry.get("source", "Consenso Técnico"),
                    "verdict": entry.get("verdict", ""),
                    "pros": entry.get("pros", []),
                    "cons": entry.get("cons", []),
                    "is_cachibache": (tier == TIER_F),
                }
    return None


def _build_default_reputation() -> Dict[str, Any]:
    return {
        "identified": False,
        "matched_brand": "Estándar",
        "tier": TIER_B,
        "badge": "⚖️ CALIDAD ESTÁNDAR",
        "score": 3.5,
        "stars": "⭐⭐⭐½",
        "source": "Especificaciones de Fabricante",
        "verdict": "Componente estándar de mercado. Sin fallas críticas registradas en laboratorios.",
        "pros": ["Cumple especificaciones base"],
        "cons": ["Verificar revisiones específicas del modelo"],
        "is_cachibache": False,
    }


def evaluate_hardware_reputation(title: str, category: str = "default") -> Dict[str, Any]:
    """
    Evalúa un producto por su título y categoría contra las bases de conocimiento técnico de laboratorio.
    Retorna información de Tier, Veredicto de la comunidad, Pros, Cons y Alerta de Cachibache.
    """
    pools = _resolve_reputation_pools(category.lower())
    matched = _match_reputation_entry(title.lower(), pools)
    return matched if matched is not None else _build_default_reputation()
