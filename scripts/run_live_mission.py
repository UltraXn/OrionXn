import asyncio
import logging
import sys

# Forzar UTF-8 en stdout de Windows
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("live_mission")

from navigator.agent import FastDOMNavigator


async def run_mission_a():
    print("\n" + "=" * 70)
    print("🚀 [MISIÓN A] NAVEGACIÓN PROFUNDA EN DOM MASIVO: WIKIPEDIA")
    print("=" * 70)
    url = "https://es.wikipedia.org/wiki/Inteligencia_artificial"
    goal = (
        "Encuentra en el artículo el enlace a 'Red neuronal artificial' o 'Aprendizaje profundo', "
        "haz clic en él para navegar al nuevo artículo y extrae el párrafo introductorio con la definición."
    )

    nav = FastDOMNavigator(start_url=url, goal=goal, max_steps=8, headless=True)
    res = await nav.run()

    print("\n📊 RESULTADO MISIÓN A:")
    print(f"• Estado: {res.get('status')}")
    print(f"• URL Final: {res.get('url')}")
    print(f"• Título: {res.get('title')}")
    print(f"• Tiempo Transcurrido: {res.get('elapsed_seconds')}s")
    print(f"• Pasos Ejecutados: {len(res.get('history', []))}")
    print(f"\n📝 RESPUESTA EXTRAÍDA:\n{res.get('final_answer')}")
    return res


async def run_mission_b():
    print("\n" + "=" * 70)
    print("🚀 [MISIÓN B] E-COMMERCE DEAL FINDER: EBAY (ASTRO A50 GEN 5)")
    print("=" * 70)
    url = "https://html.duckduckgo.com/html/?q=site:ebay.com+astro+a50+gen+5"
    goal = (
        "Analiza los resultados de búsqueda de los auriculares Astro A50 Gen 5 en eBay. "
        "Examina los enlaces y títulos de eBay, extrae las opciones disponibles con sus precios aproximados, "
        "condiciones y recomendaciones de compra para obtenerlos al mejor precio."
    )

    nav = FastDOMNavigator(start_url=url, goal=goal, max_steps=8, headless=True, forced_provider="groq")
    res = await nav.run()

    print("\n📊 RESULTADO MISIÓN B:")
    print(f"• Estado: {res.get('status')}")
    print(f"• URL Final: {res.get('url')}")
    print(f"• Título: {res.get('title')}")
    print(f"• Tiempo Transcurrido: {res.get('elapsed_seconds')}s")
    print(f"• Pasos Ejecutados: {len(res.get('history', []))}")
    print(f"\n🛒 MEJORES DEALS ENCONTRADOS:\n{res.get('final_answer')}")
    return res


async def main():
    target = sys.argv[1] if len(sys.argv) > 1 else "all"
    if target in ("a", "all"):
        await run_mission_a()
    if target in ("b", "all"):
        await run_mission_b()


if __name__ == "__main__":
    asyncio.run(main())
