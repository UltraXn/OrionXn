"""
🐺 SIRIUS POINTER — The Universal Autonomous Reconnaissance Agent
Rastreo y prospección autónoma para cualquier objetivo en la web.
"""

import argparse
import asyncio
import json
import logging
import sys

# Forzar UTF-8 en stdout/stderr en Windows
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from navigator.pointer import SiriusPointerEngine

logging.basicConfig(level=logging.INFO, format="%(asctime)s [🧭 POINTER] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("sirius.pointer")


def format_results_table(results: list, query_info: dict) -> str:
    if not results:
        return "⚠️ No se encontraron presas que cumplan con los criterios."

    lines = []
    lines.append("=" * 90)
    lines.append(f"🧭 PRESAS CAPTURADAS POR SIRIUS POINTER ({len(results)} resultados)")
    lines.append(f"🎯 Objetivo: '{query_info.get('target_subject')}' | Modo: {query_info.get('mode')}")
    if query_info.get("max_price"):
        lines.append(f"💰 Presupuesto Límite: ${query_info['max_price']:,.2f} {query_info.get('currency')}")
    lines.append("=" * 90)

    for i, item in enumerate(results, 1):
        price_str = f"${item['price']:,.2f} {item['currency']}" if item.get("price") is not None else "N/A"
        lines.append(f"[{i:02d}] {item['title'][:70]}")
        lines.append(f"     💵 Valor/Precio: {price_str} | Tipo: {item.get('item_type')}")
        lines.append(f"     🔗 Enlace: {item['url']}")
        snippet = item.get("snippet", "").replace("\n", " ")[:100]
        if snippet:
            lines.append(f"     📝 Detalle: {snippet}...")
        lines.append("-" * 90)

    return "\n".join(lines)


async def async_main():
    parser = argparse.ArgumentParser(description="🐺 SIRIUS POINTER — Universal Reconnaissance & Hunter Agent")
    parser.add_argument(
        "query", type=str, help="Orden o consulta en lenguaje natural (ej: 'dedicados i7 en USA bajo 45 usd')"
    )
    parser.add_argument("--sources", type=int, default=3, help="Número máximo de fuentes o dominios a infiltrar")
    parser.add_argument("--items", type=int, default=15, help="Límite máximo de presas a retornar")
    parser.add_argument(
        "--dogo", action="store_true", help="Activar a Sirius Dogo para morder y auditar carritos/stock"
    )
    parser.add_argument("--headful", action="store_true", help="Navegar con ventana visible en vez de headless")
    parser.add_argument("--json", action="store_true", help="Imprimir salida en formato JSON estructurado")

    args = parser.parse_args()

    engine = SiriusPointerEngine(headless=not args.headful)
    report = await engine.point(
        command_or_query=args.query, max_sources=args.sources, max_items=args.items, hand_off_to_dogo=args.dogo
    )

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print("\n" + format_results_table(report.get("results", []), report.get("query", {})))
        print("\n📊 Métricas de Operación:")
        print(f"   • Fuentes rastreadas: {len(report.get('sources_visited', []))}")
        print(f"   • Total presas extraídas: {report.get('total_extracted')}")
        print(f"   • Presas aceptadas post-filtro: {report.get('total_accepted')}")
        print(f"   • Tiempo de cacería: {report.get('execution_time_seconds')}s")

        if report.get("dogo_audits"):
            print(f"\n🦷 Auditorías de Carrito realizadas por Sirius Dogo: {len(report['dogo_audits'])}")
            for d in report["dogo_audits"]:
                print(f"   - {d['url']} -> Resumen: {d.get('dogo_audit', {}).get('title')}")


def main():
    asyncio.run(async_main())


if __name__ == "__main__":
    main()
