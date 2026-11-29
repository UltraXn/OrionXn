"""
Harvester Autónomo de Trayectorias de Navegación Web (Orion-Nav Harvesting Pipeline).

Ejecuta lotes de misiones guiadas por objetivos específicos sobre dominios representativos
(Wikis, Documentación técnica, Catálogos, Búsquedas) usando el modelo profesor (Gemini / Groq),
registrando automáticamente todas las transiciones (S, A, R) en formato JSONL para fine-tuning.
"""

import argparse
import asyncio
import logging
import os
import sys
import time
from typing import Any, Dict, List

# Forzar UTF-8 en stdout de Windows
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("nav_harvester")

from navigator.agent import FastDOMNavigator

SEED_MISSIONS: List[Dict[str, str]] = [
    # 1. Wikis & Conocimiento Estructurado (15 misiones)
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Inteligencia_artificial",
        "goal": "Localiza y haz clic en el enlace hacia 'Aprendizaje profundo' o 'Red neuronal artificial' y extrae el párrafo introductorio.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Computaci%C3%B3n_cu%C3%A1ntica",
        "goal": "Busca y haz clic en el concepto de 'Cúbit' (qubit) y resume su principio fundamental en una frase.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Rust_(lenguaje_de_programaci%C3%B3n)",
        "goal": "Encuentra en el artículo la sección o enlace sobre 'Seguridad de memoria' o 'Borrow checker' y extrae cómo previene carreras de datos.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/N%C3%BAcleo_(inform%C3%A1tica)",
        "goal": "Navega hacia el enlace de 'Sistema operativo' o 'Monolítico' y extrae la función primordial del kernel.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Red_neuronal_artificial",
        "goal": "Localiza el enlace a 'Retropropagaci%C3%B3n' (backpropagation) y extrae qué algoritmo matemático utiliza para calcular gradientes.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Criptograf%C3%ADa_asim%C3%A9trica",
        "goal": "Encuentra la mención a 'RSA' o 'Curva elíptica' y extrae la diferencia entre clave pública y privada.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Algoritmo_de_Dijkstra",
        "goal": "Localiza la sección de complejidad temporal y extrae el costo computacional con colas de prioridad.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/ARPANET",
        "goal": "Localiza el enlace a 'Internet' o 'TCP/IP' y extrae en qué año se realizó la primera conexión formal.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Principio_de_incertidumbre_de_Heisenberg",
        "goal": "Encuentra la fórmula o enunciado que relaciona la posición y el momento lineal y resume su significado.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Relatividad_general",
        "goal": "Localiza la sección de 'Ondas gravitacionales' o 'Agujero negro' y extrae qué entidad predice la curvatura del espaciotiempo.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Agujero_negro",
        "goal": "Navega hacia el enlace de 'Horizonte de sucesos' y extrae la velocidad necesaria para escapar de dicha región.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Sinapsis",
        "goal": "Localiza la diferencia entre sinapsis química y eléctrica y resume el rol de los neurotransmisores.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Test_de_Turing",
        "goal": "Encuentra la sección sobre la 'Habitación china' de John Searle y extrae su objeción principal a la IA fuerte.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Base_de_datos_relacional",
        "goal": "Localiza la explicación de las propiedades 'ACID' y extrae qué significa la 'A' de atomicidad.",
    },
    {
        "category": "wiki",
        "url": "https://es.wikipedia.org/wiki/Compilador",
        "goal": "Navega hacia la fase de 'Análisis sintáctico' o 'AST' y extrae qué estructura genera.",
    },
    # 2. Documentación y Especificaciones Técnicas (15 misiones)
    {
        "category": "docs",
        "url": "https://developer.mozilla.org/es/docs/Web/API/Document/querySelector",
        "goal": "Examina la página de sintaxis de querySelector y extrae el valor que retorna cuando no se encuentra ninguna coincidencia.",
    },
    {
        "category": "docs",
        "url": "https://developer.mozilla.org/es/docs/Web/API/Fetch_API/Using_Fetch",
        "goal": "Localiza en la guía cómo verificar si la respuesta fue exitosa usando 'response.ok'.",
    },
    {
        "category": "docs",
        "url": "https://developer.mozilla.org/es/docs/Web/API/Window/localStorage",
        "goal": "Busca el límite aproximado de almacenamiento disponible para localStorage por dominio.",
    },
    {
        "category": "docs",
        "url": "https://developer.mozilla.org/es/docs/Web/API/EventTarget/addEventListener",
        "goal": "Localiza en los parámetros la opción 'once' o 'passive' y extrae para qué se utiliza 'passive: true'.",
    },
    {
        "category": "docs",
        "url": "https://docs.python.org/3/library/asyncio-task.html",
        "goal": "Localiza en la documentación la función 'asyncio.gather' y extrae una breve descripción de su propósito.",
    },
    {
        "category": "docs",
        "url": "https://docs.python.org/3/library/json.html",
        "goal": "Examina la firma de 'json.loads' y extrae qué tipo de dato debe recibir en el parámetro 's'.",
    },
    {
        "category": "docs",
        "url": "https://docs.python.org/3/library/dataclasses.html",
        "goal": "Localiza el decorador @dataclass y extrae qué parámetros por defecto genera (como __init__ y __repr__).",
    },
    {
        "category": "docs",
        "url": "https://docs.python.org/3/library/subprocess.html",
        "goal": "Localiza la función 'subprocess.run' y extrae qué parámetro se debe pasar para capturar la salida de texto (capture_output o text).",
    },
    {
        "category": "docs",
        "url": "https://docs.python.org/3/library/pathlib.html",
        "goal": "Busca el método para leer contenido de archivo como texto directamente ('read_text').",
    },
    {
        "category": "docs",
        "url": "https://docs.python.org/3/library/typing.html",
        "goal": "Localiza 'Optional' o 'Union' y extrae la equivalencia sintáctica moderna en Python 3.10+ con el operador bitwise pipe '|'.",
    },
    {
        "category": "docs",
        "url": "https://developer.mozilla.org/es/docs/Web/CSS/CSS_Grid_Layout",
        "goal": "Localiza la propiedad 'grid-template-columns' y extrae qué hace la unidad de fracción 'fr'.",
    },
    {
        "category": "docs",
        "url": "https://developer.mozilla.org/es/docs/Web/HTTP/Status",
        "goal": "Busca el código de estado HTTP 429 y extrae qué significa y qué cabecera suele acompañarlo.",
    },
    {
        "category": "docs",
        "url": "https://docs.python.org/3/library/sqlite3.html",
        "goal": "Localiza la sección de transacciones o el comando execute y extrae cómo parametrizar valores con '?' para evitar inyecciones.",
    },
    {
        "category": "docs",
        "url": "https://developer.mozilla.org/es/docs/Web/Security/Same-origin_policy",
        "goal": "Localiza los tres componentes que definen un origen web: protocolo, host y puerto.",
    },
    {
        "category": "docs",
        "url": "https://developer.mozilla.org/es/docs/Web/HTTP/CORS",
        "goal": "Encuentra la mención a las solicitudes preflight y extrae qué método HTTP se utiliza (OPTIONS).",
    },
    # 3. Búsqueda y Portales de Información (DuckDuckGo) (15 misiones)
    {
        "category": "search",
        "url": "https://html.duckduckgo.com/html/?q=nvidia+geforce+rtx+3080+ti+specifications",
        "goal": "Localiza en los resultados un enlace técnico oficial o de benchmark y extrae la cantidad de memoria VRAM de la RTX 3080 Ti.",
    },
    {
        "category": "search",
        "url": "https://html.duckduckgo.com/html/?q=sqlite+wal+mode+checkpoint+truncate",
        "goal": "Examina los resultados y extrae el comando PRAGMA exacto para truncar el archivo WAL de SQLite.",
    },
    {
        "category": "search",
        "url": "https://html.duckduckgo.com/html/?q=docker+multi+stage+build+best+practices",
        "goal": "Localiza en los resultados la recomendación sobre el uso de la imagen 'scratch' o 'alpine' para reducir el tamaño final.",
    },
    {
        "category": "search",
        "url": "https://html.duckduckgo.com/html/?q=tokio+tungstenite+websocket+client+rust",
        "goal": "Encuentra en docs.rs o crates.io la función para conectarse como cliente asíncrono ('connect_async').",
    },
    {
        "category": "search",
        "url": "https://html.duckduckgo.com/html/?q=http3+quic+udp+port+443",
        "goal": "Localiza en los resultados qué protocolo de capa de transporte utiliza HTTP/3 en sustitución de TCP.",
    },
    {
        "category": "search",
        "url": "https://html.duckduckgo.com/html/?q=owasp+top+10+api+security+risks+bfla+idor",
        "goal": "Extrae de los resultados la diferencia o definición de BFLA (Broken Function Level Authorization) vs BOLA/IDOR.",
    },
    {
        "category": "search",
        "url": "https://html.duckduckgo.com/html/?q=llama+cpp+gpu+layers+offload+n_gpu_layers",
        "goal": "Encuentra qué valor se pasa a n_gpu_layers (ej: 99 o -1) para enviar todas las capas a la VRAM en llama.cpp.",
    },
    {
        "category": "search",
        "url": "https://html.duckduckgo.com/html/?q=qwen+2.5+coder+architecture+context+length",
        "goal": "Extrae de la ficha de HuggingFace o anuncio oficial la longitud máxima de contexto soportada por Qwen 2.5 Coder (hasta 128k).",
    },
    {
        "category": "search",
        "url": "https://html.duckduckgo.com/html/?q=zero+trust+architecture+nist+sp+800+207",
        "goal": "Localiza el principio central de NIST SP 800-207: 'nunca confiar, siempre verificar'.",
    },
    {
        "category": "search",
        "url": "https://html.duckduckgo.com/html/?q=fastembed+baai+bge+small+en+dimensions",
        "goal": "Extrae la dimensión del vector de salida del modelo BAAI/bge-small-en-v1.5 (384 dimensiones).",
    },
]


async def harvest_mission(
    mission: Dict[str, str], max_steps: int = 8, headless: bool = True, provider: str = "groq"
) -> Dict[str, Any]:
    logger.info(f"🌾 [Harvester] Iniciando misión ({mission['category']}): {mission['url']}")
    logger.info(f"🎯 [Harvester] Objetivo: {mission['goal']}")

    navigator = FastDOMNavigator(
        start_url=mission["url"],
        goal=mission["goal"],
        max_steps=max_steps,
        headless=headless,
        forced_provider=provider,
        record_trajectory=True,
    )

    t0 = time.time()
    result = await navigator.run()
    elapsed = time.time() - t0

    status = result.get("status")
    steps_count = len(result.get("history", []))
    logger.info(f"🏁 [Harvester] Misión finalizada: {status} en {elapsed:.2f}s ({steps_count} pasos)")
    return {
        "category": mission["category"],
        "url": mission["url"],
        "status": status,
        "elapsed_seconds": round(elapsed, 2),
        "steps_count": steps_count,
        "success": status == "completed",
        "final_answer": result.get("final_answer"),
    }


async def run_harvester(
    category_filter: str = "all", limit: int = 3, max_steps: int = 8, headless: bool = True, provider: str = "groq"
):
    filtered_missions = [m for m in SEED_MISSIONS if category_filter == "all" or m["category"] == category_filter][
        :limit
    ]

    print("\n" + "=" * 75)
    print(f"🌾 HARVESTER AUTÓNOMO DE TRAYECTORIAS WEB — {len(filtered_missions)} MISIONES")
    print(f"• Filtro: {category_filter} | Proveedor Profesor: {provider} | Headless: {headless}")
    print("=" * 75 + "\n")

    summary = []
    success_count = 0

    for idx, mission in enumerate(filtered_missions, 1):
        print(f"\n--- [LOTE {idx}/{len(filtered_missions)}] ---")
        res = await harvest_mission(mission, max_steps=max_steps, headless=headless, provider=provider)
        summary.append(res)
        if res["success"]:
            success_count += 1
        # Pausa breve entre misiones para higiene de sockets CDP y rate limits
        await asyncio.sleep(2.0)

    print("\n" + "=" * 75)
    print("📊 RESUMEN DE COSECHA (HARVESTING REPORT):")
    print(f"• Total Misiones Ejecutadas: {len(summary)}")
    print(f"• Exitosas (Trayectorias Válidas Registradas): {success_count}/{len(summary)}")
    print(f"• Tasa de Éxito: {(success_count / len(summary) * 100) if summary else 0:.1f}%")
    print("=" * 75)

    traj_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "trajectories")
    success_file = os.path.join(traj_dir, "successful_trajectories.jsonl")
    if os.path.exists(success_file):
        with open(success_file, encoding="utf-8") as f:
            lines = f.readlines()
        print(f"💾 Archivo de entrenamiento acumulado: {success_file} ({len(lines)} trayectorias listas)")

    return summary


def main():
    parser = argparse.ArgumentParser(description="Harvester de trayectorias de navegación web para OrionXn")
    parser.add_argument(
        "--category", choices=["all", "wiki", "docs", "search"], default="all", help="Categoría de semillas"
    )
    parser.add_argument("--limit", type=int, default=2, help="Límite de misiones a cosechar")
    parser.add_argument("--max-steps", type=int, default=8, help="Pasos máximos por misión")
    parser.add_argument("--headed", action="store_true", help="Abrir navegador visible (no-headless)")
    parser.add_argument(
        "--provider", choices=["groq", "gemini", "omniroute"], default="omniroute", help="Proveedor profesor"
    )

    args = parser.parse_args()
    asyncio.run(
        run_harvester(
            category_filter=args.category,
            limit=args.limit,
            max_steps=args.max_steps,
            headless=not args.headed,
            provider=args.provider,
        )
    )


if __name__ == "__main__":
    main()
