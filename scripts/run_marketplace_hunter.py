"""
Script ejecutable para Orion Marketplace Hunter (Patrón Jev).
Permite lanzar prospecciones autónomas desde la terminal contra cualquier marketplace.
"""

import argparse
import asyncio
import logging
import sys

# Forzar codificación UTF-8 en terminal de Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from navigator.crawler import HuntSpec, MarketplaceHunter, format_console_table, results_to_json

# Configurar logging legible
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("hunter_cli")


def main():
    parser = argparse.ArgumentParser(description="Orion Marketplace Hunter — Crawler Autónomo de Ofertas")
    parser.add_argument("query", type=str, help="Producto o término a buscar (ej: 'GPU RTX 3090')")
    parser.add_argument("--url", type=str, required=True, help="URL de búsqueda inicial del marketplace")
    parser.add_argument("--max-price", type=float, default=None, help="Precio máximo tolerable")
    parser.add_argument("--min-price", type=float, default=None, help="Precio mínimo para descartar señuelos/cajas")
    parser.add_argument("--currency", type=str, default="CLP", help="Moneda (CLP, USD, EUR, etc.)")
    parser.add_argument("--pages", type=int, default=2, help="Número máximo de páginas a recorrer")
    parser.add_argument("--max-items", type=int, default=30, help="Límite total de items a clasificar")
    parser.add_argument(
        "--negative-keywords",
        nargs="*",
        default=["caja", "repuesto", "falla", "ventilador"],
        help="Palabras clave excluyentes",
    )
    parser.add_argument("--headful", action="store_true", help="Abrir ventana visible del navegador en vez de headless")
    parser.add_argument(
        "--zero-token",
        action="store_true",
        help="Activar inferencia ultra-rápida por logits con Orion 0.5B (~10ms/item)",
    )
    parser.add_argument("--json-out", type=str, default=None, help="Ruta de archivo para guardar resultados en JSON")

    args = parser.parse_args()

    spec = HuntSpec(
        query=args.query,
        max_price=args.max_price,
        min_price=args.min_price,
        currency=args.currency,
        negative_keywords=args.negative_keywords,
    )

    inference_engine = None
    if args.zero_token:
        from navigator.crawler import OrionZeroTokenClassifierEngine

        inference_engine = OrionZeroTokenClassifierEngine()

    hunter = MarketplaceHunter(
        spec=spec,
        start_url=args.url,
        max_pages=args.pages,
        max_items=args.max_items,
        inference_engine=inference_engine,
        headless=not args.headful,
    )

    async def _execute():
        print(f"\n🔍 [HUNTER] Iniciando prospección de '{args.query}'...")
        print(f"🌐 Target: {args.url}")
        print(
            f"💰 Presupuesto máx: ${args.max_price:,.0f} {args.currency}" if args.max_price else "💰 Sin tope de precio"
        )
        print(f"🚫 Exclusiones: {args.negative_keywords}\n")

        summary = await hunter.run()
        if summary.get("status") != "success":
            print(f"\n❌ Error durante la prospección: {summary.get('error')}")
            sys.exit(1)

        results = summary.get("results", [])
        print("\n" + format_console_table(results))
        print("📊 Estadísticas de rendimiento:")
        print(f"   • Tiempo total: {summary['total_time_seconds']}s")
        print(f"   • Velocidad: {summary['items_per_minute']} items/minuto")
        print(f"   • Latencia media de decisión: {summary['avg_latency_ms']}ms")
        print(
            f"   • Oportunidades detectadas: {summary['offers_count']} ofertas, {summary['accepted_count']} guardados\n"
        )

        if args.json_out:
            with open(args.json_out, "w", encoding="utf-8") as f:
                f.write(results_to_json(results))
            print(f"💾 Resultados guardados en {args.json_out}")

    asyncio.run(_execute())


if __name__ == "__main__":
    main()
