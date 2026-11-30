from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Set

from tools_schemas import TOOLS_DEFINITIONS as _RAW_TOOLS_DEFINITIONS

logger = logging.getLogger("orionXn.tool_router")

SOCIAL_DOMAINS = (
    "instagram.com",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "threads.net",
    "facebook.com",
    "fb.watch",
    "youtube.com",
    "youtu.be",
    "reddit.com",
)

TOOLS_DEFINITIONS: List[Dict[str, Any]] = list(_RAW_TOOLS_DEFINITIONS)
_CUSTOM_SKILLS_REGISTRY: Dict[str, Dict[str, Any]] = {}

# Herramientas de Sirius: esquema, RBAC, timeout y triggers salen del registro único (navigator/sirius_tools.py).
try:
    from navigator import sirius_registry

    TOOLS_DEFINITIONS.extend(sirius_registry.bot_tool_definitions())
except Exception as _sirius_err:  # el bot debe arrancar aunque Sirius falle al importar
    sirius_registry = None
    logger.error("Registro de Sirius no disponible: %s", _sirius_err)

_SIRIUS_NAMES: Set[str] = {c.name for c in sirius_registry.bot_capabilities()} if sirius_registry else set()

_BASE_TOOLS_DEFINITIONS = list(TOOLS_DEFINITIONS)


def sync_tool_definitions(
    tools_defs: List[Dict[str, Any]],
    custom_skills_registry: Optional[Dict[str, Dict[str, Any]]] = None,
) -> None:
    """Sincroniza definiciones dinámicas y skills personalizados desde tools.py."""
    global TOOLS_DEFINITIONS, _CUSTOM_SKILLS_REGISTRY
    TOOLS_DEFINITIONS = list(tools_defs)
    if custom_skills_registry is not None:
        _CUSTOM_SKILLS_REGISTRY = dict(custom_skills_registry)


# =========================================================================
# 🎯 SELECCIÓN DINÁMICA DE HERRAMIENTAS (DYNAMIC TOOL RETRIEVAL)
# =========================================================================
_FORBIDDEN_TOOLS_LVL1 = frozenset(
    {
        "discord_read_dm_history",
        "discord_list_recent_dms",
        "execute_bash",
        "read_file",
        "write_file",
        "read_hashlines",
        "edit_hashlines",
        "user_governance_block",
        "user_governance_unblock",
        "user_governance_set_model",
        "deadman_checkin",
        "deadman_trigger_manual",
        "discord_leave_server",
        "dispatch_task_to_agy",
        "invoke_coding_agent",
        "start_coding_job",
        "start_idea_pipeline",
        "get_coding_job_status",
        "abort_coding_job",
        "job_mark",
        "job_profile",
        "job_apply",
        "sla_status",
        "briefing",
        "follow_topic",
        "wake_pc",
        "decision_engine",
    }
)

_SHARED_VOICE_FORBIDDEN_TOOLS = frozenset(
    {
        "save_memory",
        "search_memory",
        "oci_search_memory",
        "oci_save_memory",
        "oci_delete_memory",
        "reminder",
        "sla_status",
        "briefing",
        "follow_topic",
        "read_agent_vault_logs",
        "obsidian_search",
        "obsidian_read_note",
        "obsidian_write_note",
        "obsidian_list_folder",
        "obsidian_autolink",
        "obsidian_generate_moc",
        "obsidian_log_daily_chat",
        "obsidian_update_profile",
    }
)


def _is_forbidden_shared_voice_tool(tname: str, perm_level: int, voice_mode: bool) -> bool:
    if not (voice_mode and perm_level >= 1):
        return False
    return tname in _SHARED_VOICE_FORBIDDEN_TOOLS or tname.startswith(("obsidian_", "oci_"))


def _filter_allowed_tools(perm_level: int, voice_mode: bool = False) -> List[Dict[str, Any]]:
    """Filtra y deduplica herramientas según RBAC estricto."""
    if isinstance(perm_level, bool) or not isinstance(perm_level, int):
        return []
    if perm_level == 0:
        raw_tools = TOOLS_DEFINITIONS
    elif perm_level == 1:
        raw_tools = [t for t in TOOLS_DEFINITIONS if t.get("function", {}).get("name") not in _FORBIDDEN_TOOLS_LVL1]
        if sirius_registry:
            raw_tools = [
                t for t in raw_tools if sirius_registry.is_allowed(t.get("function", {}).get("name", ""), perm_level)
            ]
    else:
        allowed_names = {
            "web_search",
            "hardware_deal_search",
            "server_auction_search",
            "web_browse_markdown",
            "web_inspect_link",
            "web_screenshot",
            "web_render_dynamic",
            "web_pdf",
            "voice_join",
            "voice_speak",
            "play_anime",
            "obsidian_search",
            "obsidian_read_note",
            "search_memory",
            "code_interpreter",
            "calculator",
            "check_weather",
            "get_current_time",
            "get_available_tools",
            "query_library_docs",
        }
        if sirius_registry:
            allowed_names.update(sirius_registry.names_for_level(perm_level))
        raw_tools = [t for t in TOOLS_DEFINITIONS if t.get("function", {}).get("name") in allowed_names]

    seen_names = set()
    unique_tools = []
    for t in raw_tools:
        tname = t.get("function", {}).get("name")
        if tname and tname not in seen_names and not _is_forbidden_shared_voice_tool(tname, perm_level, voice_mode):
            seen_names.add(tname)
            unique_tools.append(t)
    return unique_tools


def _score_url_intent(name: str, q_lower: str, is_social_url: bool) -> int:
    if is_social_url:
        social_scores = {
            "web_browse_markdown": 260,
            "fast_browser_navigate": 180,
            "web_inspect_link": 150,
        }
        return social_scores.get(name, 0)
    general_scores = {
        "web_browse_markdown": 160,
        "web_inspect_link": 140,
        "fetch_url": 140,
        "fast_browser_navigate": 110,
    }
    if name in general_scores:
        return general_scores[name]
    if name == "discord_inspect_invite" and any(d in q_lower for d in ("discord.gg", "discord.com/invite")):
        return 140
    if "search" in name and "deal" not in name and "hardware" not in name:
        return 35
    return 0


def _score_screen_triggers(name: str, check_fn) -> int:
    screen_triggers = (
        "captura",
        "screenshot",
        "pantallazo",
        "foto",
        "imagen",
        "fotografia",
        "fotografía",
        "render",
        "visualiza",
        "mira la",
        "mira el",
        "revisa la",
        "revisa el",
        "ve la",
        "op.gg",
        "op gg",
        "opgg",
        "github",
        "twitter",
        "x.com",
        "sitio",
        "pagina",
        "página",
        "link",
        "url",
        "reddit",
        "post",
        "artículo",
        "articulo",
        "noticia",
        "hilo",
        "thread",
        "tweet",
        "publicación",
        "publicacion",
        "analiza",
        "analízame",
        "analizame",
        "lee",
        "leer",
        "revisa",
        "revisar",
        "qué dice",
        "que dice",
        "resume",
        "resumen",
    )
    if not check_fn(screen_triggers):
        return 0
    if not (any(k in name for k in ("screenshot", "render", "browse", "search", "inspect")) or name == "fetch_url"):
        return 0
    if check_fn(("captura", "screenshot", "pantallazo", "foto", "render")) and "screenshot" in name:
        return 45
    if "browse" in name:
        return 65
    if "inspect" in name:
        return 50
    if name == "fetch_url":
        return 40
    if "search" in name and "deal" not in name:
        return 30
    return 0


_MEDIA_KEYWORD_RULES = [
    (
        (
            "anime",
            "episodio",
            "capítulo",
            "capitulo",
            "pon anime",
            "ver anime",
            "solo leveling",
            "jujutsu",
            "one piece",
        ),
        ("anime",),
        55,
    ),
    (
        (
            "voz",
            "llamada",
            "habla",
            "hablar",
            "voice",
            "canal de voz",
            "tts",
            "di en voz",
            "lee en voz",
            "conectate",
            "conéctate",
            "conectar",
            "unete",
            "únete",
            "metete",
            "métete",
            "entra al canal",
            "ven al canal",
            "pásate al canal",
            "pasate al canal",
            "join",
            "desconectate",
            "desconéctate",
        ),
        ("voice", "speak"),
        60,
    ),
    (("pdf", "exporta a pdf", "guarda en pdf", "documento pdf"), ("pdf",), 40),
    (
        (
            "clip",
            "cortar video",
            "recortar video",
            "gif",
            "crea un gif",
            "haz un gif",
            "extrae clip",
            "recorta",
            "recortar",
            "subtitula",
        ),
        ("clipper",),
        65,
    ),
    (
        (
            "youtube",
            "transcribir video",
            "transcripcion video",
            "transcribe el video",
            "subtitulos youtube",
            "subtítulo",
            "subtítulos",
            "yt-transcript",
            "video de youtube",
        ),
        ("youtube_transcript",),
        90,
    ),
]


def _score_intent_web_and_media(name: str, q_lower: str, has_url: bool, is_social_url: bool, check_fn) -> int:
    """Puntúa intenciones relacionadas con navegación, URLs, multimedia y visualización."""
    score = 0
    if has_url:
        score += _score_url_intent(name, q_lower, is_social_url)

    interactive_triggers = (
        "interactua",
        "interactúa",
        "haz click",
        "haz clic",
        "presiona",
        "boton",
        "botón",
        "formulario",
        "rellena",
        "escribe en",
        "filtra",
        "desplegable",
        "dropdown",
        "selecciona",
        "reserva",
        "inicia sesion",
        "login",
        "vuelos",
        "subasta",
        "carrito",
        "comprar",
        "spa",
        "javascript",
        "navega en",
        "navega por",
    )
    if check_fn(interactive_triggers) and "fast_browser_navigate" in name:
        score += 120

    download_triggers = (
        "descarga",
        "descárgame",
        "descargame",
        "bajar",
        "bájame",
        "bajame",
        "extrae el archivo",
        "extrae el documento",
        "guarda el archivo",
        "guardame",
        "descargar",
        "download",
        "extraer pdf",
        "descarga esto",
        "descárgame esto",
        "bajar esto",
    )
    if check_fn(download_triggers):
        if "download" in name:
            score += 160
        elif "browse" in name or "navigate" in name:
            score += 85

    score += _score_screen_triggers(name, check_fn)

    for triggers, targets, pts in _MEDIA_KEYWORD_RULES:
        if check_fn(triggers) and any(t in name for t in targets):
            score += pts

    return score


_DEVICE_KEYWORD_RULES = [
    (("bateria", "batería", "battery", "carga del celular", "nivel de carga"), ("battery",), 60),
    (("sonar", "sirena", "alarma fisica", "alarma física", "panico", "pánico", "despertar"), ("alarm", "sonar"), 55),
    (
        ("habla en el cel", "hablar en el celular", "di en el telefono", "di en el teléfono", "pronuncia en termux"),
        ("device_speak",),
        55,
    ),
    (("foto remota", "saca una foto", "toma una foto", "camara remota", "cámara remota"), ("device_photo",), 55),
    (
        (
            "donde esta mi telefono",
            "dónde está mi teléfono",
            "donde esta el cel",
            "dónde está el cel",
            "ubica mi celular",
            "gps",
        ),
        ("location", "find_my_phone"),
        55,
    ),
    (
        (
            "donde esta",
            "dónde está",
            "donde esta mi movil",
            "encuentra mi celular",
            "ubica mi celular",
            "rastrea",
            "rastrear",
            "find_my_phone",
            "perdido",
            "robado",
            "robaron",
        ),
        ("phone",),
        80,
    ),
    (
        (
            "habla por mi telefono",
            "hablar por celular",
            "altavoz",
            "sirena",
            "alarma movil",
            "sonar movil",
            "sonar telefono",
        ),
        ("speaker",),
        80,
    ),
    (
        (
            "agy",
            "antigravity",
            "termux",
            "kali",
            "ide",
            "pc",
            "workstation",
            "celular",
            "movil",
            "móvil",
            "encola",
            "encolar",
            "encolalo",
            "encólalo",
            "encolala",
            "encólala",
            "despacha",
            "despachar",
            "despáchale",
            "despachale",
            "directiva",
            "delega",
            "delegar",
            "instrucciones a",
            "dile a",
            "manda a",
            "mandale a",
            "mándale a",
            "pasa a",
            "pásale a",
            "pasale a",
            "ordena a",
            "ordénale a",
            "ordenale a",
            "tarea a",
            "tarea para",
            "comunícale a",
            "comunicale a",
            "avísale a",
            "avisale a",
            "avisa a",
            "notifica a",
            "notifícale a",
            "habla con",
            "hablale a",
            "háblale a",
            "mensaje a",
            "seguridad",
            "auditoría",
            "auditoria",
            "auditar",
            "revisar orion",
            "revisión de orion",
            "ejecuta en",
            "corre en",
            "escanea en",
            "nodo",
            "reporte de termux",
            "reporte de agy",
        ),
        ("agy", "dispatch", "task"),
        150,
    ),
    (
        (
            "osint",
            "fuga",
            "fugas",
            "cve",
            "vulnerabilidad",
            "vulnerabilidades",
            "certificados ssl",
            "recon",
            "radar de seguridad",
        ),
        ("osint",),
        120,
    ),
    (
        (
            "sandbox",
            "test pr",
            "prueba pr",
            "probar pr",
            "evaluar pr",
            "evalua pr",
            "evalúa pr",
            "revisar repo",
            "pull request",
            "bandit",
            "ruff",
            "merge",
        ),
        ("sandbox",),
        120,
    ),
    (
        (
            "cura",
            "curar",
            "sanar",
            "sre",
            "heal",
            "repara servidor",
            "arregla servidor",
            "autohealer",
            "diagnostica caida",
            "caída",
            "caida",
            "libera ram",
            "limpia swap",
        ),
        ("healer",),
        65,
    ),
]


def _score_intent_device_and_mesh(name: str, check_fn) -> int:
    """Puntúa intenciones asociadas al nodo móvil, enjambre AGY y telemetría de hardware."""
    score = 0
    for triggers, targets, pts in _DEVICE_KEYWORD_RULES:
        if check_fn(triggers) and any(t in name for t in targets):
            score += pts
    return score


_OPS_KEYWORD_RULES = [
    (
        (
            "elimina",
            "eliminar",
            "borra",
            "borrar",
            "purga",
            "purgar",
            "delete",
            "remove",
            "limpia mensajes",
            "quitar mensajes",
        ),
        ("delete", "purge"),
        35,
    ),
    (
        (
            "conversacion",
            "conversaciones",
            "charla",
            "charlas",
            "dm",
            "dms",
            "privado",
            "hablaste",
            "hablamos",
            "historial",
            "transcripc",
        ),
        ("dm", "history", "transcript"),
        25,
    ),
    (("nota", "notas", "vault", "obsidian", "cerebro", "apuntes", "wiki"), ("obsidian",), 60),
    (
        (
            "escribe nota",
            "escribir nota",
            "crea nota",
            "crear nota",
            "guarda en obsidian",
            "guardar en obsidian",
            "escribe una nota",
            "crear una nota",
            "escribe en obsidian",
        ),
        ("obsidian_write_note",),
        100,
    ),
    (("mensaje", "canal", "servidor", "discord", "pin", "reacción", "reaccion", "hilo"), ("discord",), 15),
    (("deadman", "hombre muerto", "centinela", "checkin", "check-in", "vacaciones"), ("deadman",), 20),
    (("bash", "terminal", "comando"), ("execute_bash",), 160),
    (("bash", "terminal", "comando", "ejecuta", "servidor", "linux", "sh"), ("bash",), 20),
    (("código", "codigo", "calcula", "calcular", "python", "script", "math"), ("interpreter", "calculator"), 15),
    (("plan", "arquitectura", "consenso", "ralplan", "complejo", "diseño", "diseno"), ("ralplan", "sequential"), 15),
    (
        ("pentest", "pentesting", "sectdd", "owasp", "auditoria de codigo", "auditoría de código"),
        ("pentest_audit",),
        130,
    ),
    (
        (
            "audit_web_client",
            "auditoria frontend",
            "auditoría frontend",
            "auditar frontend",
            "web-client",
            "web client",
        ),
        ("audit_web_client",),
        130,
    ),
    (
        (
            "trading",
            "ticker",
            "accion",
            "acción",
            "bolsa",
            "nvda",
            "aapl",
            "analizar activo",
            "analisis financiero",
            "análisis financiero",
        ),
        ("trade_analyze",),
        130,
    ),
    (("ghost contributor", "worktree", "auto fix", "autofix", "auto-fix"), ("ghost_contributor",), 130),
    (("wsl", "wsl2", "agy-kali"), ("agy_kali",), 60),
    (
        (
            "decision_engine",
            "motor de decision",
            "motor de decisión",
            "evalua opciones",
            "evalúa opciones",
            "probabilidad booleana",
            "rubrica",
            "rúbrica",
        ),
        ("decision_engine",),
        120,
    ),
    (
        (
            "comprar",
            "compra",
            "precio",
            "precios",
            "hardware",
            "componente",
            "componentes",
            "refrigeracion",
            "refrigeración",
            "cooler",
            "aio",
            "liquida",
            "líquida",
            "grafica",
            "gráfica",
            "gpu",
            "tarjeta de video",
            "rtx",
            "rx ",
            "procesador",
            "cpu",
            "ryzen",
            "intel core",
            "placa madre",
            "motherboard",
            "ram",
            "ddr4",
            "ddr5",
            "ssd",
            "nvme",
            "disco",
            "fuente de poder",
            "psu",
            "audifonos",
            "audifono",
            "audífonos",
            "audífono",
            "headset",
            "headsets",
            "auriculares",
            "auricular",
            "headphones",
            "gabinete",
            "monitor",
            "pantalla",
            "mini pc",
            "reacondicionado",
            "renovado",
            "b-stock",
            "ganga",
            "oferta",
            "solotodo",
            "landed cost",
            "aliexpress",
            "importar",
        ),
        ("hardware", "deal"),
        110,
    ),
    (
        (
            "erank",
            "etsy",
            "keyword",
            "keywords",
            "palabras clave",
            "palabra clave",
            "volumen de búsqueda",
            "volumen de busqueda",
            "volumen de ventas",
            "nicho",
            "nichos",
            "tags de etsy",
            "etags",
            "listing",
            "listings",
            "competencia etsy",
            "seo etsy",
            "informe erank",
            "reporte erank",
            "schedule erank",
            "programar erank",
            "horario erank",
            "invitaciones",
        ),
        ("erank",),
        120,
    ),
    (
        (
            "notebooklm",
            "notebook lm",
            "cuaderno etsy",
            "cuaderno de etsy",
            "cuaderno de invitaciones",
            "investigacion etsy",
            "investigación etsy",
            "etsy invitaciones",
        ),
        ("notebooklm", "erank_get_latest_report"),
        140,
    ),
]


def _score_auction_and_catalog(name: str, check_fn) -> int:
    score = 0
    auction_triggers = (
        "servidor",
        "servidores",
        "subasta",
        "subastas",
        "hetzner",
        "serverhunter",
        "dedicado",
        "dedicados",
        "bare metal",
        "bare-metal",
        "auction",
        "serverbörse",
        "serverborse",
        "reliablesite",
        "hosting dedicado",
    )
    if check_fn(auction_triggers):
        if name == "server_auction_search":
            score += 250
        elif "deal" in name:
            score += 80

    tool_catalog_triggers = (
        "herramienta",
        "herramientas",
        "tool",
        "tools",
        "capacidad",
        "capacidades",
        "habilidad",
        "habilidades",
        "qué puedes hacer",
        "que puedes hacer",
        "qué sabes hacer",
        "que sabes hacer",
        "qué herramientas",
        "que herramientas",
        "cuáles herramientas",
        "cuales herramientas",
        "lista de herramientas",
        "consultar herramientas",
        "repertorio",
        "skills",
        "qué funciones",
        "que funciones",
    )
    if check_fn(tool_catalog_triggers) and name == "get_available_tools":
        score += 300
    return score


_CAREER_TRIGGERS = (
    "trabajo",
    "empleo",
    "pega",
    "vacante",
    "vacantes",
    "oferta laboral",
    "ofertas laborales",
    "oferta de trabajo",
    "ofertas de trabajo",
    "postular",
    "postulación",
    "postulacion",
    "postulé",
    "getonbrd",
    "get on board",
    "remotive",
    "freehire",
    "job",
    "jobs",
    "hiring",
    "contratando",
    "busca pega",
    "cambiarme de pega",
    "entrevista laboral",
    "currículum",
    "curriculum",
    "cv",
    "postula",
    "postúlame",
    "postulaciones",
    "carta de presentación",
    "we're hiring",
    "estamos buscando",
    "buscamos",
    "post de linkedin",
)


def _score_career_intent(name: str, check_fn) -> int:
    """Búsqueda laboral (careers/): gana a las de hardware cuando la 'oferta' es de trabajo."""
    if not name.startswith("job_") or not check_fn(_CAREER_TRIGGERS):
        return 0
    return {"job_search": 300, "job_apply": 150, "job_detail": 120, "job_mark": 90, "job_profile": 90}.get(name, 0)


_NODE_TRIGGERS = (
    "rigel",
    "bellatrix",
    "betelgeuse",
    "alnilam",
    "mintaka",
    "sirius canis",
    "canis",
    "dogo",
    "doggo",
    "nodo",
    "nodos",
    "constelación",
    "constelacion",
    "malla",
    "conectado",
    "en línea",
    "en linea",
)


_WAKE_TRIGGERS = (
    "prende el pc",
    "prende mi pc",
    "prender el pc",
    "prender mi pc",
    "enciende el pc",
    "enciende mi pc",
    "encender el pc",
    "encender mi pc",
    "prende el computador",
    "enciende el computador",
    "despierta a rigel",
    "prende a rigel",
    "enciende a rigel",
    "wake on lan",
    "wake-on-lan",
)


def _score_node_intent(name: str, check_fn) -> int:
    """Constelación (nodes/): preguntas por un nodo por su nombre o por el estado de la malla."""
    if name == "wake_pc":
        return 300 if check_fn(_WAKE_TRIGGERS) else 0
    return 250 if name == "node_status" and check_fn(_NODE_TRIGGERS) else 0


_REMINDER_TRIGGERS = (
    "recuérdame",
    "recuerdame",
    "recordar",
    "recordatorio",
    "recordatorios",
    "avísame",
    "avisame",
    "pendiente",
    "pendientes",
    "tarea",
    "tareas",
    "alarma",
    "pospón",
    "pospon",
    "posponer",
)
_SLA_TRIGGERS = ("sla", "plazo", "plazos", "vencido", "vencidos", "vence", "fecha límite", "fecha limite", "deadline")


_RESEARCH_TRIGGERS = (
    "investiga",
    "investigar",
    "investigación",
    "investigacion",
    "a fondo",
    "averigua",
    "averiguar",
    "compara",
    "comparar",
    "comparativa",
    "informe",
    "reporte",
    "research",
    "profundiza",
)


def _score_research_intent(name: str, check_fn) -> int:
    """Investigación real (research/): gana a web_search cuando piden investigar o comparar."""
    return 260 if name == "deep_research" and check_fn(_RESEARCH_TRIGGERS) else 0


_BRIEFING_TRIGGERS = (
    "briefing",
    "ponme al día",
    "ponme al dia",
    "qué hay hoy",
    "que hay hoy",
    "cómo va todo",
    "como va todo",
    "resumen del día",
    "resumen del dia",
    "novedades de hoy",
    "qué me perdí",
    "que me perdi",
)
_FOLLOW_TRIGGERS = (
    "sígueme",
    "sigueme",
    "sigue el tema",
    "sigue los temas",
    "me interesa",
    "avísame de novedades",
    "avisame de novedades",
    "deja de seguir",
    "temas que sigues",
    "qué temas sigues",
    "que temas sigues",
)


def _score_initiative_intent(name: str, check_fn) -> int:
    """Motor de iniciativa (initiative/): briefing a pedido y temas que orion sigue."""
    if name == "briefing" and check_fn(_BRIEFING_TRIGGERS):
        return 280
    if name == "follow_topic" and check_fn(_FOLLOW_TRIGGERS):
        return 280
    return 0


def _score_reminder_intent(name: str, check_fn) -> int:
    """Recordatorios y SLA (reminders/)."""
    if name == "reminder" and check_fn(_REMINDER_TRIGGERS):
        return 280
    if name == "sla_status" and check_fn(_SLA_TRIGGERS):
        return 280
    return 0


def _score_custom_skill_intent(name: str, q_lower: str) -> int:
    if name not in _CUSTOM_SKILLS_REGISTRY:
        return 0
    c_meta = _CUSTOM_SKILLS_REGISTRY[name].get("metadata", {})
    if any(ik.lower() in q_lower for ik in c_meta.get("intent_keywords", [])):
        return 70
    return 0


def _score_intent_ops_and_deals(name: str, q_lower: str, check_fn) -> int:
    """Puntúa operaciones de Discord, Obsidian, Deadman, acuerdos comerciales y subastas."""
    score = 0
    for triggers, targets, pts in _OPS_KEYWORD_RULES:
        if check_fn(triggers) and any(t in name for t in targets):
            score += pts

    if (
        check_fn(
            (
                "busca",
                "buscar",
                "noticia",
                "google",
                "web",
                "internet",
                "investiga",
                "averigua",
                "quien es",
                "qué es",
                "que es",
            )
        )
        and "search" in name
        and "deal" not in name
    ):
        score += 20

    score += _score_auction_and_catalog(name, check_fn)
    score += _score_career_intent(name, check_fn)
    score += _score_node_intent(name, check_fn)
    score += _score_reminder_intent(name, check_fn)
    score += _score_research_intent(name, check_fn)
    score += _score_initiative_intent(name, check_fn)
    score += _score_custom_skill_intent(name, q_lower)
    return score


def _get_default_tools(allowed_tools: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    default_names = {
        "web_search",
        "hardware_deal_search",
        "obsidian_search",
        "obsidian_read_note",
        "sequential_thinking",
        "code_interpreter",
    }
    return [t for t in allowed_tools if t.get("function", {}).get("name") in default_names]


def _score_single_tool(
    tool: Dict[str, Any],
    words: Set[str],
    q_lower: str,
    has_url: bool,
    is_social_url: bool,
    check_intent: Any,
) -> int:
    fn = tool.get("function", {})
    name = fn.get("name", "").lower()
    desc = fn.get("description", "").lower()
    desc_words = set(re.findall(r"\w+", desc))

    score = 0
    for w in words:
        if w in name:
            score += 10
        if w in desc_words:
            score += 3

    score += _score_intent_web_and_media(name, q_lower, has_url, is_social_url, check_intent)
    score += _score_intent_device_and_mesh(name, check_intent)
    score += _score_intent_ops_and_deals(name, q_lower, check_intent)
    if name in _SIRIUS_NAMES and sirius_registry:
        score += sirius_registry.intent_score(name, check_intent)
    return score


def retrieve_relevant_tools(
    query: str, perm_level: int = 0, top_k: int = 6, voice_mode: bool = False
) -> Optional[List[Dict[str, Any]]]:
    """
    Selección Dinámica de Herramientas (Dynamic Tool Retrieval):
    1. Si perm_level >= 3 -> Retorna None (sin herramientas para usuarios no autorizados).
    2. Filtra por permisos de nivel (Nivel 0: Todas; Nivel 1: Excluye destructivas/privadas).
    3. En llamada de voz compartida (voice_mode=True y perm_level >= 1), excluye herramientas privadas/vault/memoria.
    4. Clasifica y puntúa las herramientas permitidas según la intención de la consulta.
    5. Retorna las top_k herramientas más relevantes (reduciendo el consumo de tokens en un 80%).
    """
    if (
        isinstance(perm_level, bool)
        or not isinstance(perm_level, int)
        or perm_level >= 3
        or isinstance(top_k, bool)
        or not isinstance(top_k, int)
        or top_k <= 0
    ):
        return None

    allowed_tools = _filter_allowed_tools(perm_level, voice_mode=voice_mode)

    if not query or len(query.strip()) < 3:
        return _get_default_tools(allowed_tools)

    STOPWORDS = {
        "de",
        "la",
        "el",
        "los",
        "las",
        "un",
        "una",
        "unos",
        "unas",
        "con",
        "por",
        "para",
        "del",
        "al",
        "que",
        "y",
        "o",
        "en",
        "es",
        "su",
        "sus",
        "https",
        "http",
        "www",
        "com",
        "net",
        "org",
        "esta",
        "este",
        "estos",
        "estas",
        "esto",
        "eso",
        "aquello",
        "aquel",
        "aquella",
        "aquellos",
        "aquellas",
        "cuándo",
        "cuando",
        "cómo",
        "como",
        "dónde",
        "donde",
        "cuál",
        "cual",
        "quién",
        "quien",
        "qué",
        "por qué",
        "porque",
    }
    q_lower = query.lower()
    raw_words = set(re.findall(r"\w+", q_lower))
    words = {w for w in raw_words if len(w) >= 3 and w not in STOPWORDS}

    def check_intent(triggers: list) -> bool:
        """Verifica intenciones respetando límites de palabra para tokens cortos para evitar falsos positivos."""
        for k in triggers:
            if len(k) <= 4:
                if re.search(rf"\b{re.escape(k)}\b", q_lower):
                    return True
            else:
                if k in q_lower:
                    return True
        return False

    is_social_url = any(sd in q_lower for sd in SOCIAL_DOMAINS)
    has_url = bool(re.search(r"https?://\S+|www\.\S+", query, re.IGNORECASE))

    scored_tools = [
        (_score_single_tool(tool, words, q_lower, has_url, is_social_url, check_intent), tool) for tool in allowed_tools
    ]

    scored_tools.sort(key=lambda x: x[0], reverse=True)
    selected = [t for s, t in scored_tools[:top_k] if s > 0]
    return selected[:top_k] if selected else None


def get_stable_cloud_tools(perm_level: int = 0) -> Optional[List[Dict[str, Any]]]:
    """
    Retorna el conjunto canónico y estable de herramientas ordenadas alfabéticamente
    para el nivel de permisos dado. Al ser 100% determinista e inmutable entre peticiones,
    permite a los proveedores de nube (Gemini, Claude, DeepSeek, OpenRouter) cachear permanentemente
    el esquema de herramientas (Prompt Caching), reduciendo costes de entrada hasta en un 90%
    y garantizando un hash de prefijo idéntico.
    """
    if isinstance(perm_level, bool) or not isinstance(perm_level, int) or perm_level >= 3:
        return None

    if perm_level == 0:
        allowed_tools = list(TOOLS_DEFINITIONS)
    elif perm_level == 1:
        allowed_tools = [t for t in TOOLS_DEFINITIONS if t.get("function", {}).get("name") not in _FORBIDDEN_TOOLS_LVL1]
    else:
        # Nivel 2: Solo herramientas de consulta seguras
        allowed_names = {
            "web_search",
            "web_browse_markdown",
            "web_inspect_link",
            "web_screenshot",
            "web_render_dynamic",
            "web_pdf",
            "voice_join",
            "voice_speak",
            "play_anime",
            "obsidian_search",
            "obsidian_read_note",
            "search_memory",
            "code_interpreter",
            "calculator",
            "check_weather",
            "get_current_time",
            "get_available_tools",
        }
        allowed_tools = [t for t in TOOLS_DEFINITIONS if t.get("function", {}).get("name") in allowed_names]

    # Ordenamiento alfabético determinista por nombre de función para garantizar hash de caché idéntico
    return sorted(allowed_tools, key=lambda t: t.get("function", {}).get("name", ""))
