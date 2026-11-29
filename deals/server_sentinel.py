"""
🛰️ OrionXn Deals - Server Sentinel & Minecraft Value Engine
Arquitectura de doble tabla (current_servers vs price_history) en SQLite WAL
con cálculo del Minecraft Value Index (MVI) y verificación atómica de enlaces.
"""

import datetime
import logging
import re
import sqlite3
import time
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from deals.link_verifier import BROWSER_HEADERS, verify_link

logger = logging.getLogger("orionXn.deals.server_sentinel")

DEFAULT_DB_PATH = "data/servers_radar.db"
_wht_backoff_until: float = 0.0


@dataclass
class ServerRecord:
    server_id: str
    provider: str
    name: str
    cpu_model: str
    cpu_cores: int
    single_thread_score: int
    multi_thread_score: int
    ram_gb: int
    storage_type: str  # 'NVMe', 'SSD', 'HDD'
    storage_desc: str
    datacenter: str
    country: str
    price_usd: float
    setup_fee_usd: float
    url: str
    is_in_stock: int = 1
    deal_score: float = 0.0
    mvi_score: float = 0.0


def calculate_mvi(single_thread_score: int, price_usd: float, storage_type: str, datacenter: str) -> float:
    """
    Calcula el Minecraft Value Index (MVI):
    MVI = (SingleThreadPassmark / PrecioUSD) * FactorStorage * FactorLatencia
    """
    if price_usd <= 0:
        return 0.0

    base_ratio = single_thread_score / price_usd

    # 1. Factor Almacenamiento
    st_lower = (storage_type or "").lower()
    if "nvme" in st_lower:
        storage_mult = 1.3
    elif "ssd" in st_lower:
        storage_mult = 1.0
    else:
        storage_mult = 0.35  # Penalización severa para discos mecánicos SATA en Minecraft

    # 2. Factor Latencia a Sudamérica / Chile
    dc_lower = (datacenter or "").lower()
    if any(k in dc_lower for k in ["miami", "mia", "florida"]):
        lat_mult = 1.35  # El estándar de oro: ~95 ms
    elif any(k in dc_lower for k in ["dallas", "dfw", "ashburn", "iad", "virginia", "texas"]):
        lat_mult = 1.15  # Excelente: ~125-135 ms
    elif any(k in dc_lower for k in ["beauharnois", "bhs", "montreal", "canada"]):
        lat_mult = 1.05  # OVH BHS: ~140 ms
    elif any(k in dc_lower for k in ["new york", "nyc", "buffalo", "chicago", "chi"]):
        lat_mult = 1.0
    elif any(k in dc_lower for k in ["los angeles", "la", "california", "oregon", "seattle"]):
        lat_mult = 0.9
    elif any(k in dc_lower for k in ["germany", "france", "europe", "falkenstein", "singapore", "sydney"]):
        lat_mult = 0.4  # Descarte para baja latencia
    else:
        lat_mult = 1.0

    return round(base_ratio * storage_mult * lat_mult, 2)


def get_db_connection(db_path: str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Crea una conexión SQLite en modo WAL con timeout de 30s."""
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=30000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.row_factory = sqlite3.Row
    return conn


def init_db(db_path: str = DEFAULT_DB_PATH, auto_seed: bool = True) -> sqlite3.Connection:
    """Inicializa el esquema de doble tabla para Server Sentinel."""
    conn = get_db_connection(db_path)
    with conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS current_servers (
                server_id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                name TEXT NOT NULL,
                cpu_model TEXT NOT NULL,
                cpu_cores INTEGER NOT NULL,
                single_thread_score INTEGER NOT NULL,
                multi_thread_score INTEGER NOT NULL,
                ram_gb INTEGER NOT NULL,
                storage_type TEXT NOT NULL,
                storage_desc TEXT,
                datacenter TEXT NOT NULL,
                country TEXT NOT NULL,
                price_usd REAL NOT NULL,
                setup_fee_usd REAL NOT NULL,
                url TEXT NOT NULL,
                deal_score REAL DEFAULT 0.0,
                mvi_score REAL DEFAULT 0.0,
                is_in_stock INTEGER DEFAULT 1,
                last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS price_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                server_id TEXT NOT NULL,
                provider TEXT NOT NULL,
                old_price_usd REAL,
                new_price_usd REAL NOT NULL,
                change_type TEXT NOT NULL,
                timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_servers_mvi ON current_servers(mvi_score DESC);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_servers_price ON current_servers(price_usd ASC);")

    # Auto-sembrar servidores canónicos verificados si la tabla está vacía y se solicita
    if auto_seed:
        seed_canonical_verified_servers(db_path)
    return conn


def seed_canonical_verified_servers(db_path: str = DEFAULT_DB_PATH):
    """Siembra los servidores verificados en Norteamérica bajo $50 USD."""
    canonical_servers = [
        ServerRecord(
            server_id="hetzner_us_ax41_ashburn",
            provider="Hetzner US",
            name="AX41-NVMe",
            cpu_model="AMD Ryzen 5 3600",
            cpu_cores=6,
            single_thread_score=2600,
            multi_thread_score=17800,
            ram_gb=64,
            storage_type="NVMe",
            storage_desc="2x 512GB NVMe PCIe",
            datacenter="Ashburn, VA",
            country="US",
            price_usd=43.50,
            setup_fee_usd=0.0,
            url="https://www.hetzner.com/dedicated-rootserver/matrix-ax/",
            is_in_stock=1,
        ),
        ServerRecord(
            server_id="hop_one_ryzen_3600_pa",
            provider="Hop One Networks",
            name="Ryzen 5 3600 Bare-Metal",
            cpu_model="AMD Ryzen 5 3600",
            cpu_cores=6,
            single_thread_score=2600,
            multi_thread_score=17800,
            ram_gb=64,
            storage_type="NVMe",
            storage_desc="1x 1TB NVMe + IPMI",
            datacenter="Philadelphia, PA",
            country="US",
            price_usd=49.95,
            setup_fee_usd=0.0,
            url="https://www.webhostingtalk.com/showthread.php?t=1963305",
            is_in_stock=1,
        ),
        ServerRecord(
            server_id="reliablesite_miami_clearance",
            provider="ReliableSite",
            name="Miami Clearance Bare-Metal",
            cpu_model="Intel Core i7-8700 / i7-9700K",
            cpu_cores=6,
            single_thread_score=2850,
            multi_thread_score=13500,
            ram_gb=64,
            storage_type="NVMe",
            storage_desc="1TB NVMe + Rapid Deploy",
            datacenter="Miami, FL",
            country="US",
            price_usd=49.00,
            setup_fee_usd=0.0,
            url="https://www.reliablesite.net/dedicated-servers/",
            is_in_stock=1,
        ),
    ]
    for s in canonical_servers:
        upsert_server(db_path, s)


def upsert_server(db_path: str, server: ServerRecord) -> str:
    """
    Inserta o actualiza un servidor en current_servers y registra eventos en price_history.
    Retorna: 'NEW_LISTING', 'PRICE_DROP', 'RESTOCKED', 'OUT_OF_STOCK' o 'UNMODIFIED'.
    """
    conn = get_db_connection(db_path)
    change_type = "UNMODIFIED"

    # Calcular MVI
    server.mvi_score = calculate_mvi(
        single_thread_score=server.single_thread_score,
        price_usd=server.price_usd,
        storage_type=server.storage_type,
        datacenter=server.datacenter,
    )

    with conn:
        cursor = conn.cursor()
        cursor.execute("SELECT price_usd, is_in_stock FROM current_servers WHERE server_id = ?", (server.server_id,))
        row = cursor.fetchone()

        now = datetime.datetime.now(datetime.timezone.utc).isoformat()

        if row is None:
            # Nuevo listado
            change_type = "NEW_LISTING"
            cursor.execute(
                """
                INSERT INTO current_servers (
                    server_id, provider, name, cpu_model, cpu_cores,
                    single_thread_score, multi_thread_score, ram_gb,
                    storage_type, storage_desc, datacenter, country,
                    price_usd, setup_fee_usd, url, deal_score, mvi_score,
                    is_in_stock, last_updated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    server.server_id,
                    server.provider,
                    server.name,
                    server.cpu_model,
                    server.cpu_cores,
                    server.single_thread_score,
                    server.multi_thread_score,
                    server.ram_gb,
                    server.storage_type,
                    server.storage_desc,
                    server.datacenter,
                    server.country,
                    server.price_usd,
                    server.setup_fee_usd,
                    server.url,
                    server.deal_score,
                    server.mvi_score,
                    server.is_in_stock,
                    now,
                ),
            )
            cursor.execute(
                """
                INSERT INTO price_history (server_id, provider, old_price_usd, new_price_usd, change_type, timestamp)
                VALUES (?, ?, NULL, ?, ?, ?)
            """,
                (server.server_id, server.provider, server.price_usd, change_type, now),
            )

        else:
            old_price = float(row["price_usd"])
            old_stock = int(row["is_in_stock"])

            if server.price_usd < old_price:
                change_type = "PRICE_DROP"
            elif server.is_in_stock == 1 and old_stock == 0:
                change_type = "RESTOCKED"
            elif server.is_in_stock == 0 and old_stock == 1:
                change_type = "OUT_OF_STOCK"

            cursor.execute(
                """
                UPDATE current_servers SET
                    provider = ?, name = ?, cpu_model = ?, cpu_cores = ?,
                    single_thread_score = ?, multi_thread_score = ?, ram_gb = ?,
                    storage_type = ?, storage_desc = ?, datacenter = ?, country = ?,
                    price_usd = ?, setup_fee_usd = ?, url = ?, deal_score = ?,
                    mvi_score = ?, is_in_stock = ?, last_updated = ?
                WHERE server_id = ?
            """,
                (
                    server.provider,
                    server.name,
                    server.cpu_model,
                    server.cpu_cores,
                    server.single_thread_score,
                    server.multi_thread_score,
                    server.ram_gb,
                    server.storage_type,
                    server.storage_desc,
                    server.datacenter,
                    server.country,
                    server.price_usd,
                    server.setup_fee_usd,
                    server.url,
                    server.deal_score,
                    server.mvi_score,
                    server.is_in_stock,
                    now,
                    server.server_id,
                ),
            )

            if change_type != "UNMODIFIED":
                cursor.execute(
                    """
                    INSERT INTO price_history (server_id, provider, old_price_usd, new_price_usd, change_type, timestamp)
                    VALUES (?, ?, ?, ?, ?, ?)
                """,
                    (server.server_id, server.provider, old_price, server.price_usd, change_type, now),
                )

    conn.close()
    return change_type


def get_best_minecraft_deals(
    db_path: str, max_price: float = 50.0, min_single_thread: int = 2500, target_region: str = "NA"
) -> List[Dict[str, Any]]:
    """
    Recupera las mejores ofertas para Minecraft ordenadas por MVI Score descendente.
    Aplica el filtro estricto anti-Xeons y verificación de precios.
    """
    conn = get_db_connection(db_path)
    with conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT * FROM current_servers
            WHERE price_usd <= ?
              AND single_thread_score >= ?
              AND is_in_stock = 1
            ORDER BY mvi_score DESC
        """,
            (max_price, min_single_thread),
        )
        rows = [dict(r) for r in cursor.fetchall()]
    conn.close()
    return rows


# =========================================================================
# Heurísticas de Hardware y Parsers de Feeds (WHT, LowEndTalk, Hetzner)
# =========================================================================

CPU_BENCHMARK_PROFILES = [
    # AMD Ryzen Zen 5 / Zen 4
    (re.compile(r"Ryzen\s*9\s*(?:9950X|9900X)", re.I), "AMD Ryzen 9 9900/9950X", 16, 4700, 55000),
    (re.compile(r"Ryzen\s*7\s*(?:7800X3D|7700X|7700)", re.I), "AMD Ryzen 7 7700X/7800X3D", 8, 4200, 36000),
    (re.compile(r"Ryzen\s*5\s*(?:7600X|7600)", re.I), "AMD Ryzen 5 7600X", 6, 4100, 28000),
    # AMD Ryzen Zen 3
    (re.compile(r"Ryzen\s*9\s*(?:5950X|5900X)", re.I), "AMD Ryzen 9 5900X/5950X", 12, 3500, 39000),
    (re.compile(r"Ryzen\s*7\s*(?:5800X3D|5800X|5700X|5700)", re.I), "AMD Ryzen 7 5700X/5800X", 8, 3400, 26000),
    (re.compile(r"Ryzen\s*5\s*(?:5600X|5600|5500)", re.I), "AMD Ryzen 5 5600X", 6, 3200, 21500),
    # AMD Ryzen Zen 2
    (re.compile(r"Ryzen\s*7\s*(?:3800X|3700X)", re.I), "AMD Ryzen 7 3700X", 8, 2700, 22500),
    (re.compile(r"Ryzen\s*5\s*(?:3600X|3600)", re.I), "AMD Ryzen 5 3600", 6, 2600, 17800),
    # Intel Core 12th - 14th Gen
    (re.compile(r"i9-1[34]\d{3}[K]?", re.I), "Intel Core i9 13th/14th Gen", 24, 4700, 54000),
    (re.compile(r"i7-1[34]\d{3}[K]?", re.I), "Intel Core i7 13th/14th Gen", 16, 4500, 46000),
    (re.compile(r"i5-1[34]\d{3}[K]?", re.I), "Intel Core i5 13th/14th Gen", 14, 4200, 35000),
    (re.compile(r"i9-12900[K]?", re.I), "Intel Core i9-12900K", 16, 4000, 40000),
    (re.compile(r"i7-12700[K]?", re.I), "Intel Core i7-12700K", 12, 3900, 34000),
    (re.compile(r"i5-12[46]00[K]?", re.I), "Intel Core i5-12600K", 10, 3500, 24000),
    # Intel Core 8th - 10th Gen
    (re.compile(r"i7-10700[K]?", re.I), "Intel Core i7-10700K", 8, 3000, 19000),
    (re.compile(r"i7-9700[K]?", re.I), "Intel Core i7-9700K", 8, 2850, 14500),
    (re.compile(r"i7-8700[K]?", re.I), "Intel Core i7-8700K", 6, 2700, 13500),
    (re.compile(r"i7-7700[K]?", re.I), "Intel Core i7-7700K", 4, 2550, 9700),
    # Intel Xeon E (Workstation/High-Clock)
    (re.compile(r"Xeon\s*E-2[23]\d{2}[G]?", re.I), "Intel Xeon E-2200/2300 Series", 6, 2750, 15000),
]

NA_LOCATION_KEYWORDS = [
    "miami",
    "mia",
    "florida",
    "ashburn",
    "virginia",
    "iad",
    "dallas",
    "dfw",
    "texas",
    "chicago",
    "beauharnois",
    "bhs",
    "montreal",
    "toronto",
    "canada",
    "new york",
    "nyc",
    "new jersey",
    "philadelphia",
    "los angeles",
    "seattle",
    "oregon",
    "california",
    "us",
    "usa",
    "pa",
    "fl",
    "tx",
    "va",
    "il",
    "ny",
    "nj",
]

EXCLUDE_LOCATION_KEYWORDS = [
    "germany",
    "falkenstein",
    "france",
    "europe",
    "helsinki",
    "london",
    "uk",
    "paris",
    "roubaix",
    "singapore",
    "sydney",
    "tokyo",
    "australia",
    "asia",
    "finland",
]


def _is_disallowed_location(combined: str, require_na: bool) -> bool:
    if not require_na:
        return False
    if any(bad in combined for bad in EXCLUDE_LOCATION_KEYWORDS):
        return True
    return not any(good in combined for good in NA_LOCATION_KEYWORDS)


def _match_cpu_profile(combined: str, min_single_thread: int) -> Optional[Tuple[str, int, int, int]]:
    if any(k in combined for k in ["e5-26", "e5-24", "x5650", "e3-12", "dual xeon", "xeon silver"]):
        return None
    for pattern, model_name, cores, st_score, mt_score in CPU_BENCHMARK_PROFILES:
        if pattern.search(combined):
            if st_score >= min_single_thread:
                return (model_name, cores, st_score, mt_score)
            return None
    return None


def _extract_price_usd(text_content: str, max_price: float) -> Optional[float]:
    price_matches = re.findall(r"\$\s*(\d+(?:\.\d{2})?)\s*(?:/|\b)(?:mo|month|m)?", text_content, re.I)
    if not price_matches:
        return None
    try:
        valid_prices = [float(p) for p in price_matches if 15.0 <= float(p) <= max_price]
        return min(valid_prices) if valid_prices else None
    except Exception:
        return None


def _detect_storage(combined: str) -> Tuple[str, str]:
    if "nvme" in combined:
        return ("NVMe", "NVMe SSD PCIe")
    if "ssd" in combined:
        return ("SSD", "SATA SSD")
    return ("HDD", "SATA HDD")


def _detect_datacenter(combined: str) -> str:
    for dc in [
        "Miami",
        "Ashburn",
        "Dallas",
        "Chicago",
        "Beauharnois",
        "Montreal",
        "Philadelphia",
        "New York",
        "Los Angeles",
    ]:
        if dc.lower() in combined:
            return dc
    return "North America"


def extract_server_from_text(
    title: str,
    text: str,
    url: str,
    require_na: bool = True,
    max_price: float = 50.0,
    min_single_thread: int = 2500,
) -> Optional[ServerRecord]:
    """
    Analiza título y descripción de un anuncio de hosting para extraer una oferta válida
    de servidor dedicado apto para Minecraft Java Edition.
    """
    combined = f"{title} {text}".lower()

    if _is_disallowed_location(combined, require_na):
        return None

    matched_cpu = _match_cpu_profile(combined, min_single_thread)
    if not matched_cpu:
        return None

    cpu_model, cpu_cores, single_thread_score, multi_thread_score = matched_cpu

    price_usd = _extract_price_usd(f"{title} {text}", max_price)
    if price_usd is None:
        return None

    ram_match = re.search(r"(\d+)\s*(?:GB|G)\s*(?:DDR\d|RAM|ECC)?", f"{title} {text}", re.I)
    ram_gb = int(ram_match.group(1)) if ram_match else 32

    storage_type, storage_desc = _detect_storage(combined)
    datacenter = _detect_datacenter(combined)

    provider_match = re.match(r"^\[(.*?)\]", title.strip())
    provider = provider_match.group(1) if provider_match else "WHT Community"

    server_slug = re.sub(r"[^a-zA-Z0-9_]", "_", f"{provider}_{cpu_model}_{datacenter}_{int(price_usd)}").lower()
    is_ca = any(loc in combined for loc in ("canada", "montreal", "beauharnois"))

    record = ServerRecord(
        server_id=server_slug,
        provider=provider,
        name=f"{cpu_model} Dedicated",
        cpu_model=cpu_model,
        cpu_cores=cpu_cores,
        single_thread_score=single_thread_score,
        multi_thread_score=multi_thread_score,
        ram_gb=ram_gb,
        storage_type=storage_type,
        storage_desc=f"{ram_gb}GB RAM + {storage_desc}",
        datacenter=datacenter,
        country="CA" if is_ca else "US",
        price_usd=price_usd,
        setup_fee_usd=0.0,
        url=url,
        is_in_stock=1,
    )

    record.mvi_score = calculate_mvi(
        single_thread_score=record.single_thread_score,
        price_usd=record.price_usd,
        storage_type=record.storage_type,
        datacenter=record.datacenter,
    )

    return record


def _fetch_wht_xml() -> Optional[str]:
    global _wht_backoff_until
    now_ts = time.time()
    if now_ts < globals().get("_wht_backoff_until", 0.0):
        return None
    feed_url = "https://www.webhostingtalk.com/external.php?type=RSS2&forumids=36"
    req = urllib.request.Request(feed_url, headers=BROWSER_HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            return resp.read().decode("utf-8", errors="ignore")
    except Exception as e:
        if "403" in str(e):
            _wht_backoff_until = now_ts + 21600  # 6h cooldown ante bloqueo Cloudflare 403
            logger.warning("[ServerSentinel] RSS de WHT protegido por Cloudflare (403). Pausando WHT por 6h.")
        else:
            _wht_backoff_until = now_ts + 1800
            logger.warning(f"[ServerSentinel] Error descargando RSS de WHT: {e}")
        return None


def parse_wht_rss(
    db_path: str = DEFAULT_DB_PATH,
    xml_content: Optional[str] = None,
    verify_urls: bool = False,
    require_na: bool = True,
    max_price: float = 50.0,
) -> List[Dict[str, Any]]:
    """
    Descarga o procesa el feed RSS de WebHostingTalk Dedicated Hosting Offers.
    Extrae ofertas aptas para Minecraft, verifica enlaces si se solicita y las upserta en la base de datos.
    Retorna eventos significativos (NEW_LISTING, PRICE_DROP, etc.).
    """
    if xml_content is None:
        xml_content = _fetch_wht_xml()
        if not xml_content:
            return []

    events = []
    try:
        root = ET.fromstring(xml_content)
        for item in root.findall(".//item"):
            title = item.findtext("title") or ""
            link = item.findtext("link") or ""
            desc = item.findtext("description") or ""

            server = extract_server_from_text(
                title=title, text=desc, url=link, require_na=require_na, max_price=max_price
            )

            if not server:
                continue

            # Verificación atómica de pre-flight si está habilitada
            if verify_urls:
                v_res = verify_link(server.url, target_region="NA" if require_na else None)
                if not v_res.get("is_valid"):
                    logger.warning(f"[ServerSentinel] URL descartada por Verifier ({v_res.get('error')}): {server.url}")
                    continue
                server.url = str(v_res.get("final_url") or server.url)

            change_type = upsert_server(db_path, server)
            if change_type in ("NEW_LISTING", "PRICE_DROP", "RESTOCKED"):
                events.append({"change_type": change_type, "server": server})

    except Exception as e:
        logger.error(f"[ServerSentinel] Error parseando XML de WHT: {e}")

    return events


def parse_hetzner_market(
    db_path: str = DEFAULT_DB_PATH,
    json_data: Optional[List[Dict[str, Any]]] = None,
    target_country: str = "US",
    max_price: float = 50.0,
) -> List[Dict[str, Any]]:
    """
    Procesa listados del inventario de Hetzner (Hetzner US / Matrix o Server Auction)
    filtrando unidades en la región objetivo que cumplan con los umbrales de Minecraft.
    """
    if json_data is None:
        return []

    events = []
    for item in json_data:
        try:
            cpu_name = item.get("cpu", "")
            price = float(item.get("price", 999.0))
            country = item.get("country", "")
            datacenter = item.get("datacenter", "Ashburn, VA")

            if target_country and country.upper() != target_country.upper():
                continue
            if price > max_price:
                continue

            record = extract_server_from_text(
                title=f"[Hetzner US] {cpu_name} - {item.get('ram_gb', 64)}GB RAM - ${price:.2f}/mo",
                text=f"Hetzner US bare-metal in {datacenter}. CPU {cpu_name}, RAM {item.get('ram_gb', 64)}GB, {item.get('storage_desc', 'NVMe')}, ${price:.2f}",
                url=item.get("url", "https://www.hetzner.com/dedicated-rootserver/matrix-ax/"),
                require_na=(target_country == "US"),
                max_price=max_price,
            )

            if record:
                change = upsert_server(db_path, record)
                if change in ("NEW_LISTING", "PRICE_DROP", "RESTOCKED"):
                    events.append({"change_type": change, "server": record})
        except Exception as e:
            logger.debug(f"[ServerSentinel] Error procesando item de Hetzner: {e}")

    return events
