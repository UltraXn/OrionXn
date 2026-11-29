"""
🐺 ORION SIRIUS — The Autonomous Deal Hound (Patrón Jev + Rust + Orion 0.5B).
Rastreador de ofertas y liquidaciones en marketplaces a velocidad sobrehumana (<15ms por item).
"""

import argparse
import asyncio
import logging
import sys

# Forzar UTF-8 en stdout/stderr en Windows
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from navigator.crawler import (
    HuntSpec,
    OrionSirius,
    OrionZeroTokenClassifierEngine,
    format_console_table,
    results_to_json,
)

# Configuración de logging con estilo
logging.basicConfig(level=logging.INFO, format="%(asctime)s [🐺 SIRIUS] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("sirius")


def main():
    parser = argparse.ArgumentParser(description="🐺 ORION SIRIUS — The Hyper-Fast Autonomous Deal Hound (<15ms/item)")
    parser.add_argument("query", type=str, help="Objetivo o presa a cazar (ej: 'GPU RTX 3090')")
    parser.add_argument("--url", type=str, required=True, help="URL de búsqueda inicial del marketplace")
    parser.add_argument("--max-price", type=float, default=None, help="Precio máximo tolerable")
    parser.add_argument(
        "--min-price", type=float, default=None, help="Precio mínimo para descartar señuelos/cajas vacías"
    )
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
        help="Activar modo DEOS: Inferencia por logits con Orion 0.5B (~10ms/item en GPU)",
    )
    parser.add_argument("--json-out", type=str, default=None, help="Ruta de archivo para exportar resultados en JSON")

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
        logger.info("⚡ Activando motor Zero-Token Orion 0.5B (Direct Logit Engine)")
        inference_engine = OrionZeroTokenClassifierEngine()

    hound = OrionSirius(
        spec=spec,
        start_url=args.url,
        max_pages=args.pages,
        max_items=args.max_items,
        inference_engine=inference_engine,
        headless=not args.headful,
    )

    async def _hunt():
        print("\n" + "=" * 80)
        print(f"🐺 [ORION SIRIUS] Sabueso liberado a la caza de: '{args.query}'")
        print(f"🌐 Territorio: {args.url}")
        print(
            f"💰 Presupuesto: ${args.max_price:,.0f} {args.currency}" if args.max_price else "💰 Presupuesto: Ilimitado"
        )
        print(f"🚫 Descarte Inmediato: {args.negative_keywords}")
        print(f"⚡ Modo Motor: {'DEOS Zero-Token (Orion 0.5B)' if args.zero_token else 'Heurístico / Flash'}")
        print("=" * 80 + "\n")

        summary = await hound.run()
        if summary.get("status") != "success":
            print(f"\n❌ Falla durante la cacería: {summary.get('error')}")
            sys.exit(1)

        results = summary.get("results", [])
        print("\n" + format_console_table(results))
        print("📊 Estadísticas de Rendimiento de Sirius:")
        print(f"   • Tiempo total: {summary['total_time_seconds']}s")
        print(f"   • Velocidad de rastreo: {summary['items_per_minute']} presas/minuto")
        print(f"   • Latencia media de decisión: {summary['avg_latency_ms']}ms")
        print(
            f"   • Oportunidades capturadas: {summary['offers_count']} ofertas, {summary['accepted_count']} guardadas\n"
        )

        if args.json_out:
            with open(args.json_out, "w", encoding="utf-8") as f:
                f.write(results_to_json(results))
            print(f"💾 Presas registradas en {args.json_out}")

    asyncio.run(_hunt())


if __name__ == "__main__":
    main()
