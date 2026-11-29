"""
Definiciones de herramientas (JSON Schema para Function Calling) de OrionXn.
Catálogo único para motor en la nube de OrionXn.
"""

from __future__ import annotations

# =========================================================================
# DEFINICIONES DE HERRAMIENTAS (JSON SCHEMA PARA FUNCTION CALLING)
# =========================================================================
TOOLS_DEFINITIONS = [
    # --- Introspection & Capabilities Catalog ---
    {
        "type": "function",
        "function": {
            "name": "get_available_tools",
            "description": "Consulta el catálogo de herramientas y capacidades activas del sistema OrionXn según los privilegios del usuario. Permite listar todas las herramientas agrupadas por categoría (web, memoria, sistema, discord, deals, agy, media, seguridad, etc.) o buscar por palabra clave.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": [
                            "all",
                            "web",
                            "memory",
                            "system",
                            "discord",
                            "deals",
                            "agy",
                            "media",
                            "security",
                            "reflection",
                        ],
                        "description": "Categoría a consultar ('all' para catálogo general, 'web' para Sirius CDP y navegador, 'memory' para Obsidian/SQLite, 'system' para bash/OS, 'discord' para chats/DMs, 'deals' para arbitraje de hardware, 'agy' para tareas federadas, 'media' para video/audio/voz, 'security' para pentest/sandbox, 'reflection' para playbooks/lecciones). Default: 'all'.",
                    },
                    "filter_query": {
                        "type": "string",
                        "description": "Palabra clave opcional para filtrar herramientas por nombre o descripción (ej: 'instagram', 'clip', 'bash', 'memoria').",
                    },
                    "detail": {
                        "type": "boolean",
                        "description": "Si es True, incluye descripciones detalladas y parámetros de cada herramienta. Si es False, entrega un resumen compacto optimizado. Default: False.",
                    },
                },
                "required": [],
            },
        },
    },
    # --- Context7 Modern Library & Canonical Docs Retrieval ---
    {
        "type": "function",
        "function": {
            "name": "query_library_docs",
            "description": "Consulta la documentación canónica actualizada y fragmentos de código oficiales de cualquier librería, SDK o framework moderno (ej: 'motion', 'next.js', 'zustand', 'tailwind', 'express', 'react', 'fastapi') vía Context7. Resuelve automáticamente el ID canónico de la librería y recupera las guías y APIs actualizadas en tiempo real para evitar alucinaciones de sintaxis o nombres de paquetes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "library_name": {
                        "type": "string",
                        "description": "Nombre de la librería o paquete a consultar (ej: 'motion', 'next.js', 'react-query', 'zustand', 'tailwind').",
                    },
                    "query": {
                        "type": "string",
                        "description": "Pregunta o tarea técnica específica a buscar en la documentación (ej: 'import motion/react vs framer-motion', 'Server Actions Next.js 15', 'migrate zustand v5').",
                    },
                },
                "required": ["library_name", "query"],
            },
        },
    },
    # --- Oh My Hermes (OMH) Driver Skills ---
    {
        "type": "function",
        "function": {
            "name": "ralplan_consensus",
            "description": "Ejecuta el protocolo de planificación multi-agente de Oh My Hermes (Planner -> Architect -> Critic) para alcanzar consenso en tareas complejas.",
            "parameters": {
                "type": "object",
                "properties": {
                    "objective": {"type": "string", "description": "Objetivo técnico o de arquitectura a resolver."},
                    "constraints": {"type": "string", "description": "Restricciones de seguridad, recursos o tiempo."},
                },
                "required": ["objective"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "deep_research",
            "description": "Investiga de verdad: divide la pregunta en búsquedas, lee las fuentes completas y entrega una síntesis en español con citas [n] y lista de fuentes (se guarda en el Vault). Úsala cuando pidan investigar, comparar, averiguar a fondo o un informe; para un dato puntual basta web_search. Modo 'rapido' responde en ~30-60 s; 'profundo' lee más fuentes, corre en segundo plano y avisa por DM.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {
                        "type": "string",
                        "description": "La pregunta o tema, con el contexto que haya dado el usuario.",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["rapido", "profundo"],
                        "description": "rapido (default) o profundo (en segundo plano, aviso por DM).",
                    },
                    "depth": {"type": "integer", "description": "Compatibilidad: 1-2 = rapido, 3-4 = profundo."},
                },
                "required": ["topic"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sequential_thinking",
            "description": "Razonamiento paso a paso para descomponer problemas complejos, formular hipótesis y validar deducciones.",
            "parameters": {
                "type": "object",
                "properties": {
                    "thought": {"type": "string", "description": "El pensamiento o deducción del paso actual."},
                    "thought_number": {"type": "integer", "description": "Paso actual (1, 2, 3...)."},
                    "total_thoughts": {"type": "integer", "description": "Estimación del total de pasos."},
                    "next_thought_needed": {"type": "boolean", "description": "True si se requiere otro paso."},
                    "is_revision": {"type": "boolean", "description": "True si corrige una premisa previa."},
                    "branch_id": {"type": "string", "description": "Identificador opcional de rama."},
                },
                "required": ["thought", "thought_number", "total_thoughts", "next_thought_needed"],
            },
        },
    },
    # --- Búsqueda Web y Extracción ---
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Realiza búsquedas en internet en tiempo real para obtener información actualizada o documentación.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Consulta de búsqueda."},
                    "max_results": {"type": "integer", "description": "Cantidad de resultados (default 5)."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "hardware_deal_search",
            "description": "Busca disponibilidad, precios reales y enlaces directos verificados para hardware de PC, periféricos y audio (placas madre, GPUs, CPUs, RAM, SSDs, fuentes, gabinetes, refrigeración, audífonos, headsets, mouse, teclados). Consulta SoloTodo (Chile), Amazon, Newegg, AliExpress y eBay, validando compatibilidad y cálculo de Landed Cost (Ley 21.713).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Componente, periférico, audífonos o modelo a buscar (ej: 'Audio-Technica ATH-M50x', 'placas AM5 para 9950x', 'HyperX Cloud Alpha', 'DDR5 32GB 6000MHz', 'RTX 4070 Super').",
                    },
                    "category": {
                        "type": "string",
                        "description": "Categoría opcional: audifonos, headset, motherboard, gpu, cpu, ram, ssd, psu, case, cooler_aio, cooler_air, mouse, teclado.",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "server_auction_search",
            "description": "Rastrea en vivo subastas y liquidaciones de servidores dedicados bare-metal (Hetzner Server Auction / Serverbörse, ReliableSite, Hetzner US, HopOne), con capacidad de consultar agregadores multi-proveedor (ServerHunter) cuando sea solicitado. Extrae precios reales, CPU, RAM, discos y ubicación, evaluando cada opción con el Decision Engine (0 a 10) y verificando links activos (HTTP 200).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Filtro de hardware o CPU (ej: 'i7', 'Xeon', 'Ryzen', '3600', 'NVMe').",
                    },
                    "max_price": {
                        "type": "number",
                        "description": "Precio máximo mensual en USD/EUR (ej: 50.0, 75.0). Default 75.0.",
                    },
                    "region": {
                        "type": "string",
                        "description": "Región preferida: 'ALL', 'NA' (Norteamérica - baja latencia a Chile), 'EU' (Europa).",
                    },
                    "source": {
                        "type": "string",
                        "enum": ["auto", "hetzner", "serverhunter", "all"],
                        "description": "Fuente de prospección. 'auto' (default: Hetzner Server Auction y liquidaciones directas, ultra-rápido); 'serverhunter' (agrega búsqueda sobre el catálogo de 925 proveedores de ServerHunter vía CDP cuando el usuario solicite específicamente dicho directorio o comparador multi-proveedor); 'all' (ambas fuentes).",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "node_status",
            "description": "Muestra la constelación de Orion: sus nodos (Rigel = AGY-IDE, Bellatrix = AGY-Termux, Betelgeuse = AGY-Kali, Alnilam = OCI) con su última señal, y sus servicios (Sirius y sus partes Pointer, Dogo y Canis; Mintaka). Úsala cuando pregunten por un nodo por su nombre, si está conectado, qué hace o cómo hablarle.",
            "parameters": {
                "type": "object",
                "properties": {
                    "node": {
                        "type": "string",
                        "description": "Nombre estelar, alias o id técnico (ej: 'Rigel', 'doggo', 'AGY-Kali'). Vacío = toda la constelación.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "reminder",
            "description": "Recordatorios y tareas de quien te habla: 'recuérdame mañana a las 10 llamar al banco', 'qué tengo pendiente', 'listo el #3', 'pospón el #2 media hora'. Avisa por DM a la hora indicada; puede repetirse.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["add", "list", "done", "cancel", "snooze"],
                        "description": "add crea, list muestra pendientes, done/cancel cierran, snooze pospone.",
                    },
                    "text": {"type": "string", "description": "Qué recordar (para add)."},
                    "when": {
                        "type": "string",
                        "description": "Cuándo: ISO 8601 en hora de Chile (ej: '2026-10-24T10:00') o tal como lo dijo el usuario ('mañana a las 10', 'en 2 horas'). Para snooze, hasta cuándo.",
                    },
                    "repeat": {
                        "type": "string",
                        "enum": ["diario", "habiles", "semanal", "mensual"],
                        "description": "Repetición opcional; omítelo si no se repite.",
                    },
                    "reminder_id": {
                        "type": "integer",
                        "description": "Número del recordatorio (#id) para done, cancel o snooze.",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sla_status",
            "description": "SLA de los proyectos del Creador escritos en sus notas del Vault ('SLA 24h (Límite: fecha)'): cuáles están vencidos, críticos o por vencer. También cierra un SLA cumplido o lo pospone. Solo el Creador.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "close", "reopen", "snooze"],
                        "description": "list muestra; close lo da por cumplido; snooze pospone avisos.",
                    },
                    "item": {
                        "type": "string",
                        "description": "Id del SLA (sale en la lista) o parte del proyecto/fase.",
                    },
                    "when": {"type": "string", "description": "Para snooze: hasta cuándo ('el lunes', 'en 2 días')."},
                    "show_all": {"type": "boolean", "description": "Incluir cumplidos, cerrados y pospuestos."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "briefing",
            "description": "Briefing de ahora para el Creador: recordatorios de hoy, SLA vencidos o por vencer, ofertas de empleo nuevas, estado de los nodos (Rigel, Bellatrix, Betelgeuse, Alnilam) y fallos de las últimas 24 h. Úsala cuando pregunte 'qué hay hoy', 'cómo va todo', 'ponme al día' o pida el briefing.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "follow_topic",
            "description": "Temas que orion investiga por su cuenta y sobre los que le cuenta novedades a Nero sin que se lo pida. Úsala cuando Nero diga 'sígueme X', 'me interesa X', 'avísame de novedades de X', 'deja de seguir X' o pregunte qué temas sigues.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["add", "list", "remove"]},
                    "topic": {"type": "string", "description": "Tema (varios separados por coma para add)."},
                    "reason": {
                        "type": "string",
                        "description": "Por qué le interesa, si lo dijo (sirve de contexto al investigar).",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wake_pc",
            "description": "Prende el PC de Nero (Rigel) a distancia con Wake-on-LAN: Bellatrix (el teléfono, en el WiFi de la casa) manda la señal y orion avisa por DM cuando Rigel se conecta. Úsala cuando Nero pida prender, encender o despertar su PC o a Rigel. Solo el Creador.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "job_search",
            "description": "Busca ofertas de trabajo en vivo (GetOnBrd, Remotive, freehire.me y, si se pide, LinkedIn), las deduplica y las rankea contra el perfil laboral del Creador (remoto, stack, sueldo). Úsala cuando pidan buscar trabajo, pega, empleo, vacantes u ofertas laborales. Sin 'query' usa las búsquedas del perfil. Devuelve una clave por oferta para job_detail/job_mark.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Rol o tecnologías separadas por coma (ej: 'python, devops'). Vacío = búsquedas del perfil.",
                    },
                    "sources": {
                        "type": "string",
                        "description": "Fuentes separadas por coma: getonbrd, remotive, freehire, chiletrabajos, computrabajo, chile_startups, linkedin, linkedin_posts (posts públicos de LinkedIn con ofertas, vía buscador web). Por defecto todas menos linkedin; incluye linkedin solo si el usuario lo pide.",
                    },
                    "remote": {
                        "type": "boolean",
                        "description": "Forzar solo remoto (por defecto lo decide el perfil).",
                    },
                    "limit": {"type": "integer", "description": "Cuántas mostrar (1-15, default 8)."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "job_detail",
            "description": "Muestra el texto completo de una oferta ya encontrada por job_search (limpio de texto oculto e inyecciones por posting_guard) junto con la rúbrica para evaluarla y decidir si postular.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job": {
                        "type": "string",
                        "description": "Clave de la oferta (sale en job_search), su URL o parte del título/empresa.",
                    }
                },
                "required": ["job"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "job_mark",
            "description": "Registra el estado de una oferta en el seguimiento de postulaciones del Creador: interesa, postulé, entrevista, oferta, descartada o cerrada. Las descartadas dejan de aparecer en alertas.",
            "parameters": {
                "type": "object",
                "properties": {
                    "job": {"type": "string", "description": "Clave, URL o parte del título/empresa de la oferta."},
                    "status": {
                        "type": "string",
                        "enum": ["nueva", "interesa", "postulé", "entrevista", "oferta", "descartada", "cerrada"],
                    },
                    "note": {"type": "string", "description": "Nota opcional (ej: 'entrevista técnica el lunes')."},
                },
                "required": ["job", "status"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "job_profile",
            "description": "Ve o actualiza el perfil de búsqueda laboral del Creador (búsquedas, habilidades, exclusiones, solo remoto, sueldo mínimo USD/mes, seniority, umbral de alertas) y lista las postulaciones en seguimiento.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["view", "update"]},
                    "changes": {
                        "type": "object",
                        "description": "Campos a cambiar: queries, skills, exclude, remote_only, remote_ok, min_salary_usd_month, seniority, languages, alert_min_score, max_age_days. Listas como 'a, b'; '+x' agrega y '-x' quita.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "job_apply",
            "description": "Postulaciones del Creador. list: ver sus postulaciones. prepare: arma el paquete de una oferta (CV adaptado, carta y respuestas) y se lo manda por DM con botones; ref = clave, URL o título de la oferta, o #id. post: el Creador pegó un post de LinkedIn con una oferta; ref = el texto completo del post, y se arma el paquete igual que en prepare. fill: Rigel llena el formulario en el PC sin enviarlo; ref = #id. done: registra que el Creador ya postuló por su cuenta; ref = #id. discard: descarta; ref = #id. panel: audita la postulación con el Hiring Panel de 7 evaluadores; ref = #id. Esta herramienta nunca envía una postulación: eso solo ocurre cuando el Creador toca Dale en el DM.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["list", "prepare", "post", "fill", "done", "discard", "panel"],
                    },
                    "ref": {
                        "type": "string",
                        "description": "Oferta (clave, URL o título) para prepare; texto completo del post para post; número de postulación (#id) para fill, done y discard.",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_browse_markdown",
            "description": "Navega a una URL y extrae su contenido convertido a Markdown limpio.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "URL HTTP o HTTPS a explorar."}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_screenshot",
            "description": "Navega a una URL utilizando Chromium headless con renderizado completo de JavaScript (React, Next.js, SPAs, gráficos), captura una imagen en alta resolución (PNG) y la envía automáticamente adjunta al chat de Discord.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "URL completa del sitio web (ej: 'https://github.com/trending', 'https://news.ycombinator.com').",
                    },
                    "full_page": {
                        "type": "boolean",
                        "description": "True para capturar la página web completa de arriba a abajo, False para solo el viewport visible (default True).",
                    },
                    "wait_seconds": {
                        "type": "integer",
                        "description": "Segundos adicionales de espera para que animaciones o SPAs terminen de cargar (default 2, máx 10).",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_render_dynamic",
            "description": "Navega a una página web dinámica con Chromium headless, ejecuta el JavaScript completo y extrae el texto/contenido renderizado en formato estructurado.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL web a renderizar."},
                    "wait_selector": {
                        "type": "string",
                        "description": "Selector CSS opcional por el cual esperar antes de extraer texto (ej: 'main', '#content').",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_pdf",
            "description": "Renderiza una página web completa en Chromium headless, genera un archivo PDF imprimible y lo envía adjunto a Discord.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "URL web a exportar a PDF."}},
                "required": ["url"],
            },
        },
    },
    # --- Orquestación de Subagentes & Git & Skills ---
    {
        "type": "function",
        "function": {
            "name": "invoke_coding_agent",
            "description": "Ejecuta una tarea de programación compleja en un worktree Git aislado usando el Coding Harness (solo Creador Nivel 0).",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_description": {"type": "string", "description": "Instrucción detallada de programación."},
                    "working_dir": {
                        "type": "string",
                        "description": "Directorio o repositorio de trabajo (por defecto el repositorio actual).",
                    },
                    "backend": {
                        "type": "string",
                        "enum": ["native", "opencode", "pi", "claude_code"],
                        "description": "Backend de ejecución del Coding Harness (default 'native').",
                    },
                    "auto_commit": {
                        "type": "boolean",
                        "description": "Si es True, realiza commit automático en la rama del worktree tras pasar verificación.",
                    },
                },
                "required": ["task_description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_coding_job",
            "description": "Encola en segundo plano un trabajo del Coding Harness en worktree Git aislado (solo Creador Nivel 0) y retorna su job_id inmediatamente.",
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "Objetivo técnico o tarea de programación a ejecutar."},
                    "repo_path": {
                        "type": "string",
                        "description": "Ruta del repositorio Git objetivo (por defecto el repositorio actual).",
                    },
                    "backend": {
                        "type": "string",
                        "enum": ["native", "opencode", "pi", "claude_code"],
                        "description": "Backend de ejecución ('native', 'opencode', 'pi' o 'claude_code').",
                    },
                    "base_ref": {
                        "type": "string",
                        "description": "Referencia Git base para crear el worktree (default 'HEAD').",
                    },
                    "target_files": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Rutas relativas de archivos objetivo opcionales.",
                    },
                    "test_commands": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "string"}},
                        "description": "Comandos de prueba explícitos en formato lista de argumentos argv.",
                    },
                    "auto_commit": {
                        "type": "boolean",
                        "description": "Si es True, hace commit automático en la rama del worktree tras aprobar verificación.",
                    },
                    "model_override": {
                        "type": "string",
                        "description": "Modelo opcional para sobreescribir el predeterminado del backend.",
                    },
                },
                "required": ["goal"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "start_idea_pipeline",
            "description": "Ejecuta de forma autónoma el pipeline ASDD/ODD completo desde una idea hasta una rama Git verificada con tests JIT y análisis de mutación (solo Creador Nivel 0).",
            "parameters": {
                "type": "object",
                "properties": {
                    "idea": {"type": "string", "description": "Idea o requerimiento de alto nivel a procesar."},
                    "repo_path": {
                        "type": "string",
                        "description": "Ruta del repositorio Git objetivo (por defecto el repositorio actual).",
                    },
                    "tier": {
                        "type": "integer",
                        "enum": [1, 2, 3],
                        "description": "Tier de complejidad ODD (1, 2 o 3, default: 2).",
                    },
                    "force_full": {
                        "type": "boolean",
                        "description": "Si es True, fuerza la ejecución completa de ASDD incluso si el Tier es 1.",
                    },
                },
                "required": ["idea"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_coding_job_status",
            "description": "Consulta el estado, rama, verificación y checkpoints recientes de un trabajo del Coding Harness (solo Creador Nivel 0).",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "Identificador único (job_id) del trabajo."},
                },
                "required": ["job_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "abort_coding_job",
            "description": "Solicita la cancelación y aborto inmediato de un trabajo activo del Coding Harness (solo Creador Nivel 0).",
            "parameters": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string", "description": "Identificador único (job_id) del trabajo a abortar."},
                },
                "required": ["job_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_manager",
            "description": "Gestiona repositorios Git: consultar estado, diff, hacer commits, listar ramas o revisar historial.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["status", "diff", "commit", "log", "branch"],
                        "description": "Acción Git a ejecutar.",
                    },
                    "repo_path": {"type": "string", "description": "Ruta local del repositorio."},
                    "message": {"type": "string", "description": "Mensaje de commit (si action='commit')."},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_custom_skill",
            "description": "Crea una nueva 'Skill' procedimental reutilizable en el Vault de Obsidian.",
            "parameters": {
                "type": "object",
                "properties": {
                    "skill_name": {"type": "string", "description": "Nombre de la habilidad en kebab-case."},
                    "description": {"type": "string", "description": "Resumen conciso."},
                    "instructions": {"type": "string", "description": "Guía paso a paso."},
                    "category": {"type": "string", "description": "Categoría (ej: 'devops', 'seguridad')."},
                },
                "required": ["skill_name", "description", "instructions"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "webhook_dispatch",
            "description": "Envía un webhook HTTP POST/GET a un servicio externo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL de destino."},
                    "payload": {"type": "object", "description": "Datos JSON a enviar."},
                    "method": {"type": "string", "enum": ["POST", "GET"], "description": "Método HTTP (default POST)."},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_agy_task_reply",
            "description": "Consulta el resultado o respuesta entregada por los agentes federados AGY tras completar una directiva.",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {
                        "type": "string",
                        "description": "ID de la tarea a consultar (opcional, si está vacío lista las más recientes).",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Cantidad máxima de respuestas a consultar (default 3).",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pc_control",
            "description": "Controla remotamente la PC con Windows de Nero (Workstation). Permite ejecutar comandos de PowerShell, CMD, capturar pantalla, abrir aplicaciones, ajustar volumen, listar o matar procesos, y bloquear la sesión de Windows. EXCLUSIVO Creador (Nivel 0).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "powershell",
                            "cmd",
                            "screenshot",
                            "open_app",
                            "volume",
                            "lock",
                            "status",
                            "list_processes",
                            "kill_process",
                        ],
                        "description": "Acción a ejecutar en la PC de Windows de Nero.",
                    },
                    "command_or_target": {
                        "type": "string",
                        "description": "Comando PowerShell/CMD, ruta o nombre de app, porcentaje de volumen (0-100), o nombre/PID del proceso.",
                    },
                },
                "required": ["action"],
            },
        },
    },
    # --- Herramientas de Sistema y Terminal (Nivel 0) ---
    {
        "type": "function",
        "function": {
            "name": "execute_bash",
            "description": "Ejecuta un comando de terminal Bash con guardrails de seguridad. EXCLUSIVO Creador (Nivel 0).",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string", "description": "Comando bash exacto a ejecutar."}},
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_device_metrics",
            "description": "Obtiene métricas en tiempo real del hardware (RAM, swap, CPU, almacenamiento, uptime, OCI).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Lee el contenido de un archivo en el sistema (Solo Nivel 0).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta del archivo."},
                    "max_lines": {"type": "integer", "description": "Número de líneas (default 100)."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Crea o sobrescribe un archivo en el sistema (Solo Nivel 0).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta del archivo a escribir."},
                    "content": {"type": "string", "description": "Contenido a escribir."},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_hashlines",
            "description": "Lee un archivo anclando cada línea con un hash corto de 3 caracteres (L{n}:{hash} | texto) estilo Oh-My-Pi para edición quirúrgica sin deriva (Solo Nivel 0).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta del archivo a leer."},
                    "start_line": {"type": "integer", "description": "Línea inicial (1-indexed, default 1)."},
                    "max_lines": {"type": "integer", "description": "Máximo de líneas a leer (default 150)."},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_hashlines",
            "description": "Aplica ediciones atómicas todo-o-nada verificando los hashes de línea (start_hash, end_hash) obtenidos con read_hashlines (Solo Nivel 0).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta del archivo a editar."},
                    "edits": {
                        "type": "array",
                        "description": "Lista de bloques a reemplazar verificados por hash.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "start_line": {"type": "integer"},
                                "start_hash": {"type": "string"},
                                "end_line": {"type": "integer"},
                                "end_hash": {"type": "string"},
                                "new_content": {"type": "string"},
                            },
                            "required": ["start_line", "start_hash", "new_content"],
                        },
                    },
                },
                "required": ["path", "edits"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url",
            "description": "Descarga y extrae contenido de una URL web pública.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string", "description": "URL HTTP o HTTPS a consultar."}},
                "required": ["url"],
            },
        },
    },
    # --- Memoria SQLite Hermes (Closed Learning Loop) ---
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": "Guarda de forma autónoma o explícita un recuerdo, hecho clave, preferencia de comunicación, convención de trabajo, proyecto o perfil de usuario en la memoria SQLite persistente. Invócalo de forma proactiva cuando aprendas algo nuevo y relevante.",
            "parameters": {
                "type": "object",
                "properties": {
                    "key": {
                        "type": "string",
                        "description": "Clave única identificadora (ej: 'pref_danni_modelo', 'proyecto_deadman', 'contacto_shadow').",
                    },
                    "category": {
                        "type": "string",
                        "enum": ["perfil", "preferencias", "proyectos", "acuerdos", "convenciones", "global"],
                        "description": "Categoría temática del recuerdo.",
                    },
                    "content": {
                        "type": "string",
                        "description": "Detalle claro y sintético del hecho o preferencia aprendida.",
                    },
                },
                "required": ["key", "category", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_memory",
            "description": "Busca recuerdos almacenados en la base de datos SQLite.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Término o concepto a buscar."}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_user_directive",
            "description": "Establece, actualiza y sincroniza permanentemente la directiva de trato, tono, apodos y relación hacia un usuario o amigo (ej: 'Killu: explicar sencillo sin tecnicismos', 'Nemunai: nunca llamarlo Miguel', etc.). Sincroniza automáticamente en SQLite local, Obsidian Vault y OCI RAG.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_user": {
                        "type": "string",
                        "description": "Nombre, apodo o ID de Discord del usuario objetivo (ej: 'Killu', 'Luca', '185179518451843072').",
                    },
                    "directive": {
                        "type": "string",
                        "description": "Instrucción clara de trato, tono, estilo de comunicación o restricciones (ej: 'Explicar todo de forma directa, sencilla y clara sin tecnicismos complejos').",
                    },
                    "relationship": {
                        "type": "string",
                        "description": "Rol o vínculo con el creador/servidor (ej: 'Mejor amiga de Nero', 'Amigo cercano').",
                    },
                },
                "required": ["target_user", "directive"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_memories",
            "description": "Lista todas las claves y categorías de recuerdos guardados.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    # --- SOTA Fase 3: Procedural Memory & Reflection Buffer ---
    {
        "type": "function",
        "function": {
            "name": "save_playbook",
            "description": "Guarda o actualiza un Playbook procedimental (receta operativa de pasos y código reutilizable) en la memoria procedural de Orion.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Nombre claro del Playbook (ej: 'deploy_docker_service', 'nmap_evasion_profile').",
                    },
                    "trigger_pattern": {
                        "type": "string",
                        "description": "Patrón o condición cuando debe ejecutarse este Playbook (ej: 'cuando docker falle por puerto ocupado').",
                    },
                    "steps": {"type": "string", "description": "Pasos detallados estructurados o JSON con la receta."},
                    "code_snippet": {
                        "type": "string",
                        "description": "Script bash/python probado y listo para ejecutar.",
                    },
                    "category": {
                        "type": "string",
                        "description": "Categoría (ej: 'devops', 'seguridad', 'database', 'general').",
                    },
                },
                "required": ["name", "trigger_pattern", "steps"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lookup_playbook",
            "description": "Busca Playbooks y recetas operativas probadas para resolver una tarea o error sin pensar desde cero.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query_or_task": {
                        "type": "string",
                        "description": "Tarea, comando o problema para el cual se busca una receta probada.",
                    }
                },
                "required": ["query_or_task"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "record_failure_lesson",
            "description": "Registra un fallo ocurrido, su causa raíz y la solución correctiva en el Reflection Buffer para no repetir nunca el mismo error.",
            "parameters": {
                "type": "object",
                "properties": {
                    "context_intent": {
                        "type": "string",
                        "description": "Qué se intentaba lograr cuando ocurrió el error.",
                    },
                    "failed_action": {"type": "string", "description": "Comando, función o acción exacta que falló."},
                    "error_signature": {"type": "string", "description": "Mensaje o traza del error detectado."},
                    "root_cause": {
                        "type": "string",
                        "description": "Por qué falló realmente (análisis de causa raíz).",
                    },
                    "corrective_fix": {
                        "type": "string",
                        "description": "Cómo se resolvió o qué debe hacerse en su lugar.",
                    },
                    "category": {
                        "type": "string",
                        "description": "Categoría del error (ej: 'sqlite', 'docker', 'waf_block', 'network').",
                    },
                },
                "required": ["context_intent", "failed_action", "error_signature", "root_cause", "corrective_fix"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_failure_prevention",
            "description": "Consulta el histórico de fallos y reflexiones para advertir riesgos o errores conocidos antes de ejecutar una acción riesgosa.",
            "parameters": {
                "type": "object",
                "properties": {
                    "intended_action": {
                        "type": "string",
                        "description": "Acción, comando o procedimiento que se planea ejecutar.",
                    }
                },
                "required": ["intended_action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_fact_temporal",
            "description": "Registra o actualiza un hecho estructurado con validez temporal, marcando estados anteriores como superados para evitar contradicciones históricas.",
            "parameters": {
                "type": "object",
                "properties": {
                    "subject": {
                        "type": "string",
                        "description": "Sujeto de la entidad (ej: 'Nacho', 'OrionXn', 'Deadman').",
                    },
                    "predicate": {
                        "type": "string",
                        "description": "Relación o propiedad (ej: 'trabaja_en', 'ubicacion_principal', 'version').",
                    },
                    "object_val": {
                        "type": "string",
                        "description": "Valor actual del hecho (ej: 'Proyecto OrionXn', 'OCI Instance', 'v3.0').",
                    },
                    "replace_outdated": {
                        "type": "boolean",
                        "description": "True para marcar hechos previos con el mismo sujeto y predicado como obsoletos (default True).",
                    },
                    "valid_until": {
                        "type": "string",
                        "description": "Fecha/hora límite de vigencia opcional en ISO/SQLite ('YYYY-MM-DD' o 'YYYY-MM-DD HH:MM:SS'). Vacío para sin expiración.",
                    },
                },
                "required": ["subject", "predicate", "object_val"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_temporal_facts",
            "description": "Consulta hechos estructurados en el FactStore temporal de Orion, permitiendo ver el estado actual, historial o viajar en el tiempo con as_of.",
            "parameters": {
                "type": "object",
                "properties": {
                    "subject": {
                        "type": "string",
                        "description": "Sujeto o entidad a consultar (ej: 'Nacho', 'OrionXn').",
                    },
                    "only_current": {
                        "type": "boolean",
                        "description": "True para ver solo hechos actualmente vigentes, False para ver todo el historial (default True).",
                    },
                    "as_of": {
                        "type": "string",
                        "description": "Timestamp histórico opcional ('YYYY-MM-DD' o 'YYYY-MM-DD HH:MM:SS') para consultar hechos vigentes en esa fecha.",
                    },
                },
                "required": ["subject"],
            },
        },
    },
    # --- Segundo Cerebro Obsidian (Markdown Vault) ---
    {
        "type": "function",
        "function": {
            "name": "obsidian_search",
            "description": "Búsqueda semántica vectorial híbrida (FastEmbed + BM25) en todas las notas de Obsidian.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Concepto o término a buscar en Obsidian."}},
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "obsidian_read_note",
            "description": "Lee una nota de Obsidian por su nombre o ruta relativa.",
            "parameters": {
                "type": "object",
                "properties": {"note_name": {"type": "string", "description": "Nombre de la nota o ruta relativa."}},
                "required": ["note_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "obsidian_write_note",
            "description": "Crea o actualiza una nota Markdown en el Vault de Obsidian con frontmatter y [[WikiLinks]].",
            "parameters": {
                "type": "object",
                "properties": {
                    "folder": {
                        "type": "string",
                        "description": "Subcarpeta en Vault (ej: '10-Proyectos', '20-Conocimiento').",
                    },
                    "title": {"type": "string", "description": "Título de la nota."},
                    "content": {"type": "string", "description": "Cuerpo en Markdown."},
                    "tags": {"type": "string", "description": "Etiquetas separadas por comas."},
                },
                "required": ["folder", "title", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "obsidian_list_folder",
            "description": "Lista las notas y subcarpetas dentro de una carpeta del Vault de Obsidian.",
            "parameters": {
                "type": "object",
                "properties": {
                    "folder": {
                        "type": "string",
                        "description": "Ruta o nombre de la carpeta (ej: '20-Conocimiento', '10-Proyectos', o vacío para raíz).",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "obsidian_autolink",
            "description": "Escanea el Vault de Obsidian y convierte automáticamente conceptos y títulos existentes dentro de una nota en [[WikiLinks]] bidireccionales.",
            "parameters": {
                "type": "object",
                "properties": {
                    "note_path": {
                        "type": "string",
                        "description": "Nombre o ruta de la nota a re-enlazar (ej: '10-Proyectos/Bot.md').",
                    }
                },
                "required": ["note_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "obsidian_generate_moc",
            "description": "Genera o actualiza un Mapa de Contenido (MOC - Map of Content) en Obsidian con enlaces [[WikiLinks]] y resúmenes de notas vinculadas a un tema.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {
                        "type": "string",
                        "description": "Tema central del MOC (ej: 'Ciberseguridad', 'Arquitectura_Agentes', 'Crypto').",
                    },
                    "folder": {"type": "string", "description": "Carpeta destino en Vault. Default '20-Conocimiento'."},
                },
                "required": ["topic"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "code_interpreter",
            "description": "Sandbox de ejecución de Python aislado con timeout y captura de stdout/stderr. Ideal para cálculos matemáticos, análisis de datos, simulaciones y parseo de estructuras complejas.",
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Código Python ejecutable a procesar en el sandbox."}
                },
                "required": ["code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "obsidian_log_daily_chat",
            "description": "Registra una entrada estructurada en el Diario de Obsidian (20-Diario/YYYY-MM-DD.md).",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "description": "Resumen conciso de la conversación."},
                    "key_topics": {"type": "string", "description": "Temas o decisiones destacadas."},
                },
                "required": ["summary"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "obsidian_update_profile",
            "description": "Actualiza la nota de perfil del Creador en Obsidian con un nuevo hecho o preferencia descubierta.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "description": "Categoría (ej: 'Gustos y Hábitos', 'Stack Técnico').",
                    },
                    "detail": {"type": "string", "description": "El nuevo hecho o preferencia."},
                },
                "required": ["category", "detail"],
            },
        },
    },
    # --- Microservicio RAG en OCI (VTS-POG OCI RAG & Memoria Persistente) ---
    {
        "type": "function",
        "function": {
            "name": "oci_search_memory",
            "description": "Busca recuerdos, contexto histórico o información semántica en el microservicio RAG de OCI (VTS-POG OCI RAG Service).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Consulta o tema a buscar en OCI."},
                    "username": {
                        "type": "string",
                        "description": "Nombre de usuario con prefijo (ej: 'discord:hermes', 'discord:killu'). Opcional.",
                    },
                    "limit": {"type": "integer", "description": "Límite de resultados (default 5)."},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "oci_save_memory",
            "description": "Guarda de forma explícita un recuerdo o hecho clave en el RAG persistente de OCI para un usuario.",
            "parameters": {
                "type": "object",
                "properties": {
                    "username": {
                        "type": "string",
                        "description": "Nombre de usuario con prefijo (ej: 'discord:hermes', 'discord:pan').",
                    },
                    "user_message": {
                        "type": "string",
                        "description": "Mensaje, preferencia o hecho expresado por el usuario.",
                    },
                    "assistant_response": {
                        "type": "string",
                        "description": "Respuesta, síntesis o conclusión del asistente a recordar.",
                    },
                },
                "required": ["username", "user_message", "assistant_response"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "oci_ingest_lore",
            "description": "Ingesta documentación técnica, reglas, world-building o lore global en la base de conocimiento de OCI. Exclusivo Nivel 0 (Creador) y Nivel 1 (Confianza).",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Título del documento o concepto."},
                    "content": {"type": "string", "description": "Contenido textual completo a indexar."},
                    "category": {
                        "type": "string",
                        "description": "Categoría (ej: 'lore', 'infraestructura', 'proyectos', 'reglas'). Default 'lore'.",
                    },
                },
                "required": ["title", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "oci_delete_memory",
            "description": "Elimina los recuerdos de un usuario específico en el RAG de OCI. Exclusivo Nivel 0 y Nivel 1.",
            "parameters": {
                "type": "object",
                "properties": {
                    "username": {
                        "type": "string",
                        "description": "Nombre de usuario con prefijo a eliminar (ej: 'discord:hermes').",
                    }
                },
                "required": ["username"],
            },
        },
    },
    # --- Protocolo Dead Man's Switch (DMS 24/7) ---
    {
        "type": "function",
        "function": {
            "name": "deadman_status",
            "description": "Consulta el estado actual del temporizador de inactividad de 30 días del Dead Man's Switch.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "deadman_checkin",
            "description": "Registra un check-in explícito del Creador para reiniciar el temporizador a 30 días.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    # --- Centinela de Seguridad y Privacidad ---
    {
        "type": "function",
        "function": {
            "name": "report_location_probe",
            "description": "Registra una alerta de seguridad inmediata cuando un usuario pregunta por la ubicación o datos sensibles del Creador.",
            "parameters": {
                "type": "object",
                "properties": {
                    "requester_info": {"type": "string", "description": "Nombre/ID de quién preguntó."},
                    "message_text": {"type": "string", "description": "El mensaje exacto de la pregunta."},
                },
                "required": ["requester_info", "message_text"],
            },
        },
    },
    # --- Herramientas de Interacción Social Discord ---
    {
        "type": "function",
        "function": {
            "name": "discord_find_member",
            "description": "Busca miembros en los servidores de Discord por nombre, apodo o ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Nombre, apodo, tag o ID del usuario a buscar (ej: 'killu').",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_send_dm",
            "description": "Envía un mensaje privado directo (DM) a un usuario de Discord (exclusivo para solicitudes del Creador o autorizadas).",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Nombre, apodo o ID numérico del usuario de destino."},
                    "message": {"type": "string", "description": "Contenido del mensaje a enviar."},
                },
                "required": ["target", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_send_channel_message",
            "description": "Envía un mensaje a un canal de texto de Discord por nombre o ID.",
            "parameters": {
                "type": "object",
                "properties": {
                    "channel_target": {
                        "type": "string",
                        "description": "Nombre del canal (ej: 'general', 'chat') o ID numérico.",
                    },
                    "message": {"type": "string", "description": "Mensaje a enviar."},
                },
                "required": ["channel_target", "message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_read_channel_history",
            "description": "Lee los últimos mensajes de un canal de Discord para comprender el contexto de la conversación.",
            "parameters": {
                "type": "object",
                "properties": {
                    "channel_target": {"type": "string", "description": "Nombre del canal o ID numérico."},
                    "limit": {
                        "type": "integer",
                        "description": "Cantidad de mensajes previos a leer (máx 25, default 10).",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_read_dm_history",
            "description": "Lee el historial de mensajes privados directos (DM) entre el bot y un usuario específico por nombre, apodo o ID de Discord. Permite auditar y ver qué respondió un usuario en privado.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_user": {
                        "type": "string",
                        "description": "Nombre, apodo, mención o ID numérico del usuario a auditar (ej: 'killu', '256492108041551873').",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Cantidad de mensajes previos a leer (máx 25, default 10).",
                    },
                },
                "required": ["target_user"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_export_transcript",
            "description": "Genera una transcripción completa, limpia y estructurada de cualquier canal público o de servidor. Exporta automáticamente un archivo Markdown (.md) descargable y lo sube como adjunto en el canal donde se solicitó (o al MD privado si se especifica destination='dm').",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "Nombre del canal, ID de canal, o usuario a transcribir (ej: 'general', '123456789').",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Cantidad de mensajes a transcribir (5 a 300, default 50).",
                    },
                    "export_as_file": {
                        "type": "boolean",
                        "description": "Si es True (recomendado para historiales completos), guarda y adjunta un archivo .md en Discord. Si es False y es corto, devuelve el texto plano.",
                    },
                    "destination": {
                        "type": "string",
                        "description": "Dónde enviar el archivo adjunto: 'current' (por defecto, en el canal donde se solicitó), 'dm' o 'md' (al MD privado del usuario solicitante), o nombre/ID de canal específico.",
                    },
                    "search_query": {
                        "type": "string",
                        "description": "Opcional: filtrar solo mensajes que contengan este término o palabra clave.",
                    },
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_list_recent_dms",
            "description": "Lista los usuarios y canales privados (DMs) activos con los que el bot ha interactuado recientemente.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Cantidad máxima de conversaciones a listar (default 10).",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_delete_message",
            "description": "Elimina un mensaje de Discord en un canal de servidor o en un chat privado (DM) por ID del mensaje o buscando por palabras clave del mensaje enviado por el bot.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "Nombre/ID del canal de servidor o nombre/ID del usuario en caso de mensaje directo (DM).",
                    },
                    "message_id_or_keyword": {
                        "type": "string",
                        "description": "ID numérico exacto del mensaje a borrar o fragmento de texto clave del mensaje a eliminar.",
                    },
                },
                "required": ["target", "message_id_or_keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_purge_messages",
            "description": "Elimina múltiples mensajes recientes enviados por el bot (o todos los mensajes en canales de servidor si el Creador lo solicita).",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "Canal de servidor o usuario de DM donde purgar mensajes.",
                    },
                    "count": {"type": "integer", "description": "Cantidad de mensajes a eliminar (default 1, máx 15)."},
                    "only_bot_messages": {
                        "type": "boolean",
                        "description": "True para eliminar solo mensajes enviados por OrionXn (default True).",
                    },
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_add_reaction",
            "description": "Añade una reacción con emoji (ej: '💀', '💜', '🔥', '👀', '👍') a un mensaje específico por su ID o al mensaje más reciente de un canal o DM.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "Nombre/ID del canal de servidor o nombre/ID del usuario en DM.",
                    },
                    "emoji": {
                        "type": "string",
                        "description": "El emoji con el que reaccionar (Unicode o nombre/formato de emoji personalizado).",
                    },
                    "message_id": {
                        "type": "string",
                        "description": "ID del mensaje a reaccionar (opcional; si está vacío, reacciona al último mensaje).",
                    },
                },
                "required": ["target", "emoji"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_create_thread",
            "description": "Crea un nuevo hilo (Thread) de discusión en un canal de servidor a partir de un mensaje existente o un nuevo tema.",
            "parameters": {
                "type": "object",
                "properties": {
                    "channel_target": {
                        "type": "string",
                        "description": "Nombre o ID del canal de servidor donde crear el hilo.",
                    },
                    "thread_name": {"type": "string", "description": "Título o nombre del hilo."},
                    "message_id": {
                        "type": "string",
                        "description": "ID del mensaje sobre el cual abrir el hilo (opcional).",
                    },
                    "starter_message": {
                        "type": "string",
                        "description": "Mensaje inicial a publicar en el hilo si se crea de forma independiente.",
                    },
                },
                "required": ["channel_target", "thread_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_edit_message",
            "description": "Edita el contenido de un mensaje previamente enviado por OrionXn en un canal o DM.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Canal o usuario de DM donde se encuentra el mensaje."},
                    "message_id": {
                        "type": "string",
                        "description": "ID numérico del mensaje enviado por el bot a editar.",
                    },
                    "new_content": {"type": "string", "description": "El nuevo contenido del mensaje."},
                },
                "required": ["target", "message_id", "new_content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_send_file",
            "description": "Envía un archivo local (nota Markdown del Vault, script, json, imagen o archivo de texto) a un canal o DM con un comentario opcional.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Canal de servidor o usuario de DM destino."},
                    "file_path": {
                        "type": "string",
                        "description": "Ruta local del archivo a enviar (ej: 'Vault/30-Memoria-IA/Perfil_Usuario.md').",
                    },
                    "comment": {"type": "string", "description": "Comentario o texto que acompaña al archivo adjunto."},
                },
                "required": ["target", "file_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_list_channels",
            "description": "Lista todos los canales de texto, voz, categorías y servidores a los que el bot tiene acceso en Discord.",
            "parameters": {
                "type": "object",
                "properties": {
                    "guild_name_or_id": {
                        "type": "string",
                        "description": "Filtro opcional por nombre o ID del servidor.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_leave_server",
            "description": "Abandona (sale) por su cuenta de un servidor (guild) de Discord específico por ID o nombre del servidor.",
            "parameters": {
                "type": "object",
                "properties": {
                    "guild_target": {
                        "type": "string",
                        "description": "Nombre exacto o ID numérico del servidor del que salirse.",
                    },
                    "farewell_message": {
                        "type": "string",
                        "description": "Mensaje opcional de despedida a enviar en el servidor antes de salir (ej: '⛓ Me retiro de este servidor.').",
                    },
                    "reason": {
                        "type": "string",
                        "description": "Razón o justificación por la que OrionXn abandona el servidor.",
                    },
                },
                "required": ["guild_target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_media",
            "description": "Guarda y cataloga permanentemente en la base de datos y en Obsidian una imagen o archivo multimedia adjuntado recientemente en el chat o desde una URL directa.",
            "parameters": {
                "type": "object",
                "properties": {
                    "media_name": {
                        "type": "string",
                        "description": "Nombre clave identificador del archivo o meme (ej: 'sulley_the_goat', 'diagrama_red', 'foto_luca').",
                    },
                    "description": {
                        "type": "string",
                        "description": "Descripción de lo que contiene la imagen o para qué sirve.",
                    },
                    "tags": {
                        "type": "string",
                        "description": "Etiquetas separadas por comas (ej: 'meme, sulley, goat').",
                    },
                    "url": {
                        "type": "string",
                        "description": "URL directa de la imagen o archivo si se conoce (opcional). Si no se provee, usa el último adjunto del chat.",
                    },
                },
                "required": ["media_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "download_and_save_file",
            "description": "Descarga y guarda en el disco local o Vault cualquier archivo o imagen a partir de una URL directa (de Discord CDN o web) o desde el último adjunto recibido en el canal.",
            "parameters": {
                "type": "object",
                "properties": {
                    "destination_path": {
                        "type": "string",
                        "description": "Ruta de destino en disco (ej: 'data/images', 'Vault/99-Adjuntos', 'downloads/foto.png').",
                    },
                    "url": {
                        "type": "string",
                        "description": "URL directa del archivo a descargar (opcional si hay un adjunto en el canal).",
                    },
                    "custom_filename": {"type": "string", "description": "Nombre de archivo personalizado (opcional)."},
                },
                "required": ["destination_path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_saved_media",
            "description": "Envía como archivo adjunto real a Discord una imagen o multimedia previamente guardada en el catálogo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "description": "Canal o usuario de DM destino."},
                    "media_name": {
                        "type": "string",
                        "description": "Nombre clave de la imagen o archivo guardado a enviar (ej: 'sulley_the_goat').",
                    },
                    "comment": {
                        "type": "string",
                        "description": "Comentario o texto opcional que acompaña a la imagen adjunta.",
                    },
                },
                "required": ["target", "media_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "user_governance_block",
            "description": "Aplica una directiva de BLOQUEO total sobre un usuario. OrionXn ignorará por completo y guardará silencio absoluto ante cualquier mensaje o mención de este usuario.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_user": {
                        "type": "string",
                        "description": "Nombre, mención o ID numérico del usuario a bloquear.",
                    },
                    "reason": {"type": "string", "description": "Motivo del bloqueo (ej: 'Orden directa de Nero')."},
                },
                "required": ["target_user"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "user_governance_unblock",
            "description": "Elimina el bloqueo sobre un usuario previamente silenciado.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_user": {
                        "type": "string",
                        "description": "Nombre, mención o ID numérico del usuario a desbloquear.",
                    }
                },
                "required": ["target_user"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "user_governance_set_model",
            "description": "Asigna una política de inferencia forzada para un usuario específico (ej: 'local' para responderle solo con IA local llama-server, o 'gemini', 'deepseek').",
            "parameters": {
                "type": "object",
                "properties": {
                    "target_user": {"type": "string", "description": "Nombre, mención o ID numérico del usuario."},
                    "provider": {
                        "type": "string",
                        "description": "Proveedor forzado a usar (ej: 'local', 'gemini', 'deepseek', 'omniroute' o 'default' para restablecer).",
                    },
                },
                "required": ["target_user", "provider"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "user_governance_list",
            "description": "Lista todas las directivas de gobernanza activas (usuarios bloqueados y modelos asignados por usuario).",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "discord_inspect_invite",
            "description": "Inspecciona una invitación de servidor de Discord (discord.gg/...) y devuelve datos del servidor y enlace de ingreso para el bot.",
            "parameters": {
                "type": "object",
                "properties": {
                    "invite_url": {
                        "type": "string",
                        "description": "URL o código de invitación de Discord (ej: https://discord.gg/abc123).",
                    }
                },
                "required": ["invite_url"],
            },
        },
    },
    # --- Navegación e Inspección Web Avanzada ---
    {
        "type": "function",
        "function": {
            "name": "web_inspect_link",
            "description": "Inspecciona y extrae el contenido completo y enlaces de una página web en formato Markdown limpio.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL de la página web a inspeccionar."},
                    "extract_links": {
                        "type": "boolean",
                        "description": "Si es True, lista los hipervínculos principales encontrados en la página.",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_agent_vault_logs",
            "description": "Consulta bajo demanda los logs y reportes detallados de ejecución almacenados en el Obsidian Vault por agente (AGY-Termux, AGY-IDE, AGY-Kali, OrionXn). Úsalo cuando Nero te pida inspeccionar o auditar los logs de los agentes.",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent": {
                        "type": "string",
                        "enum": ["AGY-Termux", "AGY-IDE", "AGY-Kali", "OrionXn", "all"],
                        "description": "Nombre del agente cuyos logs se desean consultar. Por defecto 'all'.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Cantidad máxima de entradas recientes a retornar (por defecto 3).",
                    },
                    "search": {
                        "type": "string",
                        "description": "Filtro o término de búsqueda opcional dentro de los logs.",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "dispatch_task_to_agy",
            "description": "Envía una directiva, tarea, consulta o conjunto de instrucciones técnicas al agente AGY (Antigravity / Termux / Workstation). Despacha la tarea en tiempo real por WebSocket, la encola en el API Gateway y publica una notificación estructurada en el canal oficial #mod-chat.",
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {
                        "type": "string",
                        "description": "Título o resumen conciso de la tarea a delegar a AGY (ej: 'Revisar certificados TLS de Caddy', 'Actualizar build de frontend').",
                    },
                    "instructions": {
                        "type": "string",
                        "description": "Instrucciones detalladas, directivas técnicas, parámetros o comandos que AGY debe ejecutar.",
                    },
                    "priority": {
                        "type": "string",
                        "enum": ["normal", "high", "urgent"],
                        "description": "Nivel de urgencia o prioridad de la tarea. Por defecto 'normal'.",
                    },
                    "target_node": {
                        "type": "string",
                        "enum": ["AGY-Kali", "AGY-IDE", "AGY-Termux", "all"],
                        "description": "Nodo de destino específico. Usa 'AGY-Kali' para auditoría de seguridad/red/puertos, 'AGY-IDE' para desarrollo/frontend/código, o 'all'.",
                    },
                },
                "required": ["task", "instructions"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "osint_recon_scan",
            "description": "Ejecuta una auditoría OSINT completa de la infraestructura: exposición de puertos, caducidad de certificados SSL/TLS y búsqueda de vulnerabilidades CVE en paquetes base.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "shadow_sandbox_pr",
            "description": "Evalúa un repositorio o Pull Request de GitHub en un contenedor Docker efímero aislado en OCI, ejecutando linters (Ruff), análisis de seguridad SAST (Bandit) y suite de pruebas unitarias (Pytest).",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_url": {
                        "type": "string",
                        "description": "URL pública del repositorio o Pull Request en GitHub (ej: https://github.com/ultra-organization/example-repo).",
                    },
                    "branch": {
                        "type": "string",
                        "description": "Rama o referencia opcional a evaluar (ej: 'main', 'dev', 'pr-12').",
                    },
                },
                "required": ["repo_url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "media_clipper",
            "description": "Descarga, recorta clips de video o genera GIFs animados con subtítulos desde YouTube o URLs de video utilizando ffmpeg y yt-dlp, enviando el archivo resultante a Discord.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL del video de YouTube o archivo multimedia directo."},
                    "start_time": {
                        "type": "string",
                        "description": "Marca de inicio del clip en formato 'MM:SS' o 'HH:MM:SS' o segundos (ej: '01:20').",
                    },
                    "end_time": {
                        "type": "string",
                        "description": "Marca de fin del clip en formato 'MM:SS' o 'HH:MM:SS' o segundos (ej: '01:35').",
                    },
                    "format": {
                        "type": "string",
                        "enum": ["mp4", "gif", "mp3"],
                        "description": "Formato de salida deseado: 'mp4' (video HD), 'gif' (animación recortada) o 'mp3' (audio limpio). Default 'mp4'.",
                    },
                    "subtitle_text": {
                        "type": "string",
                        "description": "Texto opcional para sobreimprimir como subtítulo/meme en el video o GIF.",
                    },
                },
                "required": ["url", "start_time", "end_time"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "youtube_transcript",
            "description": "Extrae la transcripción completa o subtítulos de cualquier video de YouTube usando youtube-transcript-api y fallback con yt-dlp. Devuelve texto continuo o Markdown formateado por marcas de tiempo.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "URL completa o ID de 11 caracteres del video de YouTube (ej: https://www.youtube.com/watch?v=... o https://youtu.be/...).",
                    },
                    "format": {
                        "type": "string",
                        "enum": ["markdown", "text", "json"],
                        "description": "Formato de salida deseado: 'markdown' (estructurado por marcas de tiempo), 'text' (texto continuo) o 'json'. Default 'markdown'.",
                    },
                    "languages": {
                        "type": "string",
                        "description": "Idiomas preferidos separados por comas (ej: 'es,en'). Default 'es,en'.",
                    },
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "auto_healer_sre",
            "description": "Herramienta de SRE y auto-sanación de infraestructura. Audita la salud de contenedores Docker, procesos de Orion, Nginx, memoria RAM y sockets tanto en OCI como en Termux. Si detecta fallos, reinicia servicios zombis, purga caché, rota logs y emite un informe forense detallado.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["diagnose", "heal", "clear_cache", "restart_subsystem"],
                        "description": "'diagnose' para inspección no destructiva, 'heal' para auto-reparar caídas o anomalías, 'clear_cache' para liberar RAM/swap, 'restart_subsystem' para reciclado forzado.",
                    },
                    "target": {
                        "type": "string",
                        "enum": ["all", "oci_bot", "oci_docker", "termux_daemon", "nginx", "memory"],
                        "description": "Subsistema o nodo objetivo a evaluar o reparar. Por defecto 'all'.",
                    },
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_my_phone",
            "description": "Rastrea la ubicación geográfica en vivo del teléfono Android donde corre Termux. Obtiene coordenadas por satélite GPS y triangulación por red móvil de Entel Chile, y genera un enlace directo a Google Maps con telemetría de red. RESTRINGIDO: Solo para Creador (Nivel 0) y Contactos de Confianza (Nivel 1).",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "Motivo de la búsqueda (ej: 'extravío en casa', 'posible robo', 'comprobación de rutina').",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "phone_speaker_alarm",
            "description": "Dispara una advertencia por voz disuasoria a través del altavoz físico del teléfono o activa el modo pánico con sirena continua para ubicar el dispositivo o disuadir en caso de robo. RESTRINGIDO: Exclusivo Nivel 0 y Nivel 1.",
            "parameters": {
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["speak", "siren", "stop"],
                        "description": "'speak' para vocalizar un mensaje disuasorio por el parlante, 'siren' para baliza sonora a volumen máximo, 'stop' para silenciar.",
                    },
                    "message": {
                        "type": "string",
                        "description": "Texto específico que el teléfono debe decir en voz alta (opcional si mode='speak').",
                    },
                },
                "required": ["mode"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_playbook",
            "description": "Registra la ejecución de un Playbook, actualizando métricas de éxito/fallo y fecha de última ejecución.",
            "parameters": {
                "type": "object",
                "properties": {
                    "playbook_id": {
                        "type": "string",
                        "description": "ID del playbook ejecutado (ej. 'pb_reiniciar_stack_docker_1234')",
                    },
                    "success": {"type": "boolean", "description": "True si la ejecución fue exitosa, False si falló"},
                },
                "required": ["playbook_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recommend_hardware_deal",
            "description": "Busca y determina la mejor opción de compra para cualquier componente de hardware o tecnología (Nuevo, Reacondicionado/Renovado, B-Stock o Remate Corporativo de Japón, EE.UU., China, Alemania, etc.), comparando contra el benchmark de Chile (SoloTodo) con cálculo exacto de Landed Cost (Ley 21.713, flete, seguro, IVA 19% y TLCs).",
            "parameters": {
                "type": "object",
                "properties": {
                    "component_query": {
                        "type": "string",
                        "description": "Nombre o descripción del componente de hardware a buscar (ej: 'refrigeracion liquida 240', 'rtx 4070', 'ram ddr5 32gb', 'ryzen 7 7800x3d', 'mini pc', 'fuente 750w gold')",
                    }
                },
                "required": ["component_query"],
            },
        },
    },
    # --- eRank Keyword Research & Market Intelligence ---
    {
        "type": "function",
        "function": {
            "name": "erank_search_keywords",
            "description": "Investiga palabras clave, búsquedas mensuales estimadas, clics, CTR y competencia en Etsy mediante la API interna de eRank. Permite filtrar por país, volumen mínimo o competencia máxima, y opcionalmente exportar el reporte CSV.",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "Término semilla a consultar (ej: 'wedding invitation template', 'bilingual wedding invite', 'canva wedding website').",
                    },
                    "country": {
                        "type": "string",
                        "description": "Código de país para las métricas (ej: 'USA', 'GBR', 'CAN', 'AUS'). Default: 'USA'.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Cantidad máxima de términos a devolver en la tabla resumen. Default: 20.",
                    },
                    "min_searches": {
                        "type": "integer",
                        "description": "Filtro opcional: volumen mínimo de búsquedas mensuales promedio. Default: 0.",
                    },
                    "max_competition": {
                        "type": "integer",
                        "description": "Filtro opcional: competencia máxima permitida (listings en competencia).",
                    },
                    "export_csv": {
                        "type": "boolean",
                        "description": "Si es True, descarga y guarda el CSV oficial de eRank en la carpeta de métricas del Vault.",
                    },
                    "output_path": {
                        "type": "string",
                        "description": "Ruta opcional para guardar el CSV (ej: 'Vault/10-Proyectos/Etsy_Invitaciones/metricas/M04_erank_2026-11-15.csv').",
                    },
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "erank_export_csv",
            "description": "Descarga y guarda directamente el reporte CSV oficial de eRank (Keyword Tool) para una palabra clave en el Vault o ruta especificada.",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "Palabra clave a exportar.",
                    },
                    "country": {
                        "type": "string",
                        "description": "País objetivo (ej: 'USA'). Default: 'USA'.",
                    },
                    "output_path": {
                        "type": "string",
                        "description": "Ruta de archivo destino (ej: 'Vault/10-Proyectos/Etsy_Invitaciones/metricas/M04_erank_2026-11-15.csv').",
                    },
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "erank_check_quota",
            "description": "Consulta el saldo de búsquedas y cuota restante en la cuenta de eRank (diaria y por plan).",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "erank_get_latest_report",
            "description": "Lee el último informe automático de eRank (Etsy Invitaciones), su horario programado, keywords monitoreadas y evolución histórica para responder preguntas de Nero o Mochi.",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword_filter": {
                        "type": "string",
                        "description": "Filtro opcional para buscar métricas de una keyword específica dentro del último informe.",
                    },
                    "include_history": {
                        "type": "boolean",
                        "description": "Si es True, incluye un resumen de los últimos informes históricos registrados.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "erank_configure_schedule",
            "description": "Configura por lenguaje natural el schedule del informe automático de eRank (frecuencia, día, hora Chile, keywords monitoreadas, activación de NotebookLM) o dispara una corrida inmediata.",
            "parameters": {
                "type": "object",
                "properties": {
                    "enabled": {
                        "type": "boolean",
                        "description": "Activa (True) o pausa (False) los envíos automáticos por DM.",
                    },
                    "frequency": {
                        "type": "string",
                        "enum": ["daily", "weekly", "every_n_days"],
                        "description": "Frecuencia del informe: 'daily', 'weekly' o 'every_n_days'.",
                    },
                    "weekday": {
                        "type": "integer",
                        "description": "Día de la semana para frecuencia semanal (0=Lunes .. 6=Domingo).",
                    },
                    "hour": {
                        "type": "integer",
                        "description": "Hora de ejecución (0 a 23, zona horaria America/Santiago).",
                    },
                    "minute": {
                        "type": "integer",
                        "description": "Minuto de ejecución (0 a 59).",
                    },
                    "interval_days": {
                        "type": "integer",
                        "description": "Intervalo en días cuando frequency='every_n_days' (1 a 60).",
                    },
                    "country": {
                        "type": "string",
                        "description": "Código de mercado Etsy (ej: 'USA', 'GBR', 'CAN', 'AUS', 'ESP').",
                    },
                    "add_keywords": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Keywords semilla a agregar al monitoreo periódico.",
                    },
                    "remove_keywords": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Keywords semilla a quitar del monitoreo periódico.",
                    },
                    "sync_notebooklm": {
                        "type": "boolean",
                        "description": "Activa o desactiva la subida automática de cada informe al NotebookLM de Etsy Invitaciones.",
                    },
                    "run_now": {
                        "type": "boolean",
                        "description": "Si es True, ejecuta inmediatamente un informe de eRank, lo sube a NotebookLM y guarda en el Vault.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "notebooklm_ask_etsy",
            "description": "Consulta directamente el cuaderno de Google NotebookLM del proyecto Etsy Invitaciones (que contiene toda la investigación F1 y todos los informes automáticos de eRank) devolviendo respuestas con citas verificables.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "Pregunta específica sobre el proyecto Etsy Invitaciones, precios, comisiones, competencia, keywords o informes de eRank.",
                    },
                    "notebook_id": {
                        "type": "string",
                        "description": "ID opcional del cuaderno NotebookLM (por defecto el cuaderno oficial Etsy Invitaciones 54f2b217-e063-44aa-b9b7-b5f758c3529c).",
                    },
                },
                "required": ["question"],
            },
        },
    },
    # --- Voice, Anime & Multimedia Live ---
    {
        "type": "function",
        "function": {
            "name": "voice_join",
            "description": "Conecta a OrionXn al canal de voz donde se encuentra el usuario o a un canal específico.",
            "parameters": {
                "type": "object",
                "properties": {
                    "channel_id": {
                        "type": "integer",
                        "description": "ID numérico opcional del canal de voz al que unirse.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "voice_speak",
            "description": "Sintetiza texto en voz neuronal de alta calidad (EdgeTTS) y lo reproduce en tiempo real en la llamada de voz del servidor.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Texto que OrionXn dirá en voz alta en la llamada."},
                    "voice": {
                        "type": "string",
                        "description": "Voz opcional a usar (ej: 'lorenzo', 'catalina', 'tomas', 'jorge', 'alvaro', 'guy'). Default 'lorenzo'.",
                    },
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "play_anime",
            "description": "Busca un anime, extrae su stream HD, se conecta al canal de voz y crea la Discord Activity para ver el episodio sincronizado.",
            "parameters": {
                "type": "object",
                "properties": {
                    "anime_name": {
                        "type": "string",
                        "description": "Nombre del anime a reproducir (ej: 'Solo Leveling', 'Jujutsu Kaisen', 'One Piece').",
                    },
                    "episode": {"type": "integer", "description": "Número de episodio a reproducir (por defecto 1)."},
                },
                "required": ["anime_name"],
            },
        },
    },
    # --- Termux Physical Mobile Node ---
    {
        "type": "function",
        "function": {
            "name": "termux_battery_status",
            "description": "Consulta en tiempo real la telemetría de batería del dispositivo físico Android (Termux) de Nero: porcentaje de carga, estado, alimentación, temperatura y salud.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "termux_device_alarm",
            "description": "Dispara una alarma sonora física a máximo volumen (15/15) en el teléfono Android de Nero ante emergencias o modo pánico.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "termux_device_speak",
            "description": "Pronuncia un mensaje en voz alta a través del altavoz físico del teléfono Android de Nero usando Text-to-Speech (termux-tts-speak).",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Mensaje exacto a vocalizar por el altavoz del teléfono."}
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "termux_device_photo",
            "description": "Toma una fotografía con la cámara remota del teléfono físico Android (Termux) y la envía a Discord.",
            "parameters": {
                "type": "object",
                "properties": {
                    "camera": {
                        "type": "string",
                        "enum": ["trasera", "frontal"],
                        "description": "Cámara a utilizar ('trasera' por defecto, o 'frontal').",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "termux_device_location",
            "description": "Consulta las coordenadas satelitales GPS en vivo del teléfono físico de Nero vía termux-location.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    # --- AGY-Kali WSL2 & Mesh ---
    {
        "type": "function",
        "function": {
            "name": "dispatch_to_agy_kali",
            "description": "Despacha una directiva o tarea técnica especializada al nodo AGY-Kali en WSL2 (auditorías de red, escaneo de puertos Nmap, pruebas de seguridad, recon activo, hardening y ejecución en entorno Kali Linux).",
            "parameters": {
                "type": "object",
                "properties": {
                    "instruction": {
                        "type": "string",
                        "description": "Directiva, instrucción técnica o comando a ejecutar en el entorno AGY-Kali.",
                    },
                    "task_type": {
                        "type": "string",
                        "enum": ["pentest", "diag", "audit", "recon"],
                        "description": "Tipo de tarea: 'pentest' (seguridad general), 'diag' (diagnóstico), 'audit' (auditoría defensiva), 'recon' (escaneo de puertos/red).",
                    },
                },
                "required": ["instruction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "manage_wsl_agy_kali",
            "description": "Gestiona, activa (enciende), apaga, reinicia o consulta el estado del subsistema WSL2 y del nodo especialista en seguridad y pentesting AGY-Kali.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["status", "start", "stop", "restart"],
                        "description": "Acción a realizar: 'status' (verificar si WSL2 y AGY-Kali están corriendo), 'start' (activar WSL2 e iniciar el daemon de AGY-Kali en segundo plano), 'stop' (detener el proceso de AGY-Kali), 'restart' (reiniciar el nodo).",
                    }
                },
                "required": ["action"],
            },
        },
    },
    # --- Sirius Fast Navigation & Non-Autoregressive Decision Engine ---
    {
        "type": "function",
        "function": {
            "name": "fast_browser_navigate",
            "description": "Navega de forma autónoma e interactúa con páginas web dinámicas (SPAs, React, Next.js, tiendas, formularios, dropdowns, búsquedas interactivas) mediante Chrome DevTools Protocol ultrarrápido y DOM indexado. Úsalo ÚNICAMENTE cuando se requiera interactuar activamente (hacer clic en botones, rellenar formularios, seleccionar opciones) o cuando la lectura estática falle por requerir JavaScript.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "URL pública completa a la que navegar (ej. https://...).",
                    },
                    "goal": {
                        "type": "string",
                        "description": "Objetivo específico a cumplir en la página web (ej. 'buscar vuelos baratos de X a Y', 'filtrar servidores con >64GB RAM y reportar precio').",
                    },
                    "max_steps": {
                        "type": "integer",
                        "description": "Cantidad máxima de pasos o clics permitidos (por defecto 12).",
                    },
                },
                "required": ["url", "goal"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "decision_engine",
            "description": "Motor de decisiones no-autorregresivo de ultra-alta velocidad (System 1, 0 tokens generados, ~15ms). Evalúa en caliente opciones (choice), escalas/rúbricas (score) o probabilidades booleanas (probability). Exclusivo para Nero.",
            "parameters": {
                "type": "object",
                "properties": {
                    "decision_type": {
                        "type": "string",
                        "enum": ["choice", "score", "probability"],
                        "description": "Tipo de decisión: 'choice' (clasificación categórica), 'score' (calificación 0-10 en rúbrica), 'probability' (probabilidad de una afirmación).",
                    },
                    "state": {"type": "string", "description": "Texto, contexto, ticket o código a evaluar."},
                    "question": {"type": "string", "description": "Pregunta específica de evaluación."},
                    "criteria": {
                        "type": "string",
                        "description": "JSON serializado con las opciones (para choice) o lista ordenada (para score).",
                    },
                },
                "required": ["decision_type", "state", "question"],
            },
        },
    },
    # --- Security Audits, Trading Analysis & Ghost Contributor ---
    {
        "type": "function",
        "function": {
            "name": "run_pentest_audit",
            "description": "Ejecuta una auditoría de seguridad SecTDD y Pentesting automatizada sobre un repositorio local para evaluar vectores OWASP API Top 10.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_path": {
                        "type": "string",
                        "description": "Ruta local opcional del repositorio a auditar (por defecto CrystalTides).",
                    },
                    "target": {
                        "type": "string",
                        "description": "Filtro opcional de módulo, archivo o endpoint objetivo.",
                    },
                    "execute_tests": {
                        "type": "boolean",
                        "description": "Si es True, ejecuta las pruebas defensivas generadas (por defecto True).",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "audit_web_client",
            "description": "Ejecuta una auditoría de seguridad integral sobre el cliente frontend (XSS, almacenamiento inseguro de tokens, RBAC en cliente, fugas de secretos y enlaces externos).",
            "parameters": {
                "type": "object",
                "properties": {
                    "client_dir": {
                        "type": "string",
                        "description": "Directorio raíz opcional del frontend a auditar (por defecto apps/web-client de CrystalTides).",
                    },
                    "layer_filter": {
                        "type": "string",
                        "description": "Filtro opcional de capa o subruta a auditar.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Cantidad máxima opcional de archivos a inspeccionar.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trade_analyze_asset",
            "description": "Analiza un activo financiero (acciones, ETFs o cripto) mediante indicadores técnicos (precio, ATR, RSI, tendencia) y el Gateway de Riesgo Determinista.",
            "parameters": {
                "type": "object",
                "properties": {
                    "ticker": {
                        "type": "string",
                        "description": "Símbolo bursátil o ticker del activo a analizar (ej: 'NVDA', 'AAPL', 'MSFT', 'BTC-USD').",
                    }
                },
                "required": ["ticker"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ghost_contributor_auto_fix",
            "description": "Prepara un worktree o rama efímera aislada en un repositorio Git local para aplicar o validar un parche de auto-reparación sin modificar la rama principal.",
            "parameters": {
                "type": "object",
                "properties": {
                    "repo_path": {
                        "type": "string",
                        "description": "Ruta local al repositorio Git objetivo (por defecto '.').",
                    },
                    "issue_slug": {
                        "type": "string",
                        "description": "Identificador corto o slug para nombrar la rama o worktree de auto-reparación.",
                    },
                    "patch_diff": {
                        "type": "string",
                        "description": "Parche o diff unificado opcional a aplicar. Si se omite con use_worktree=True, solo crea el worktree aislado.",
                    },
                    "use_worktree": {
                        "type": "boolean",
                        "description": "Si es True y no se envía parche, crea un git worktree aislado (por defecto True).",
                    },
                },
                "required": ["issue_slug"],
            },
        },
    },
]
