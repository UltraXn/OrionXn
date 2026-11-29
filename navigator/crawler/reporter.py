"""
Generador de reportes de prospección para Orion Marketplace Crawler.
Soporta tablas de consola formateadas, exportación JSON y Discord Embeds listos para enviar.
"""

import json
from typing import Any, Dict, List

from .classifier import ClassifyResult


def format_console_table(results: List[ClassifyResult], max_items: int = 25) -> str:
    """Genera una tabla visual en ASCII para la terminal."""
    if not results:
        return "No se procesaron listings."

    accepted = [r for r in results if r.action in ("SAVE", "OFFER", "MESSAGE")]
    discarded = [r for r in results if r.action == "DISCARD"]

    avg_lat = sum(r.latency_ms for r in results) / len(results) if results else 0.0

    lines = [
        "=" * 90,
        " 🐺 ORION SIRIUS — THE HYPER-FAST DEAL HOUND (<15ms)",
        f" Total procesados: {len(results)} | Aceptados: {len(accepted)} | Descartados: {len(discarded)} | Latencia media: {avg_lat:.1f}ms",
        "=" * 90,
        f"{'ACCIÓN':<8} | {'SCORE':<5} | {'PRECIO':<12} | {'TÍTULO':<40} | {'LATENCIA'}",
        "-" * 90,
    ]

    for r in results[:max_items]:
        l = r.listing
        price_str = f"${l.price:,.0f} {l.currency}" if l.price is not None else "N/A"
        short_title = (l.title[:37] + "...") if len(l.title) > 40 else l.title
        action_icon = "🔥 OFFER" if r.action == "OFFER" else ("✅ SAVE" if r.action == "SAVE" else "❌ DROP")
        lines.append(
            f"{action_icon:<8} | {r.overall_score:0.2f}  | {price_str:<12} | {short_title:<40} | {r.latency_ms:.0f}ms"
        )

    if len(results) > max_items:
        lines.append(f"... y {len(results) - max_items} artículos más.")

    lines.append("=" * 90)
    return "\n".join(lines)


def results_to_json(results: List[ClassifyResult], indent: int = 2) -> str:
    """Serializa la lista de resultados a formato JSON estructurado."""
    payload = [
        {
            "id": r.listing.id,
            "title": r.listing.title,
            "price": r.listing.price,
            "currency": r.listing.currency,
            "url": r.listing.url,
            "seller": r.listing.seller,
            "location": r.listing.location,
            "action": r.action,
            "overall_score": r.overall_score,
            "criteria_scores": r.criteria_scores,
            "reason": r.reason,
            "suggested_offer": r.suggested_offer,
            "suggested_message": r.suggested_message,
            "latency_ms": round(r.latency_ms, 1),
            "stage": r.stage,
        }
        for r in results
    ]
    return json.dumps(payload, indent=indent, ensure_ascii=False)


def results_to_discord_embeds(results: List[ClassifyResult], query: str, limit: int = 5) -> List[Dict[str, Any]]:
    """Genera embeds de Discord para los mejores hallazgos (OFFER o SAVE)."""
    valuable = [r for r in results if r.action in ("OFFER", "SAVE")]
    valuable.sort(key=lambda x: x.overall_score, reverse=True)

    embeds = []
    for r in valuable[:limit]:
        l = r.listing
        price_str = f"${l.price:,.0f} {l.currency}" if l.price is not None else "Consultar"
        offer_str = f"${r.suggested_offer:,.0f} {l.currency}" if r.suggested_offer else "N/A"

        color = 0x00FF88 if r.action == "OFFER" else 0x00D2FF  # Verde para offer, cian para save

        fields = [
            {"name": "💰 Precio Publicado", "value": price_str, "inline": True},
            {"name": "🎯 Score / Confianza", "value": f"{r.overall_score * 100:.0f}%", "inline": True},
            {"name": "⚡ Latencia", "value": f"{r.latency_ms:.0f}ms ({r.stage})", "inline": True},
        ]

        if r.action == "OFFER" and r.suggested_offer:
            fields.append({"name": "🤝 Oferta Sugerida", "value": offer_str, "inline": True})

        if r.suggested_message:
            fields.append({"name": "💬 Mensaje Recomendado", "value": f"```{r.suggested_message}```", "inline": False})

        fields.append({"name": "🔍 Dictamen", "value": r.reason, "inline": False})

        embed = {
            "title": f"{'🔥 Oportunidad Inmediata' if r.action == 'OFFER' else '✅ Hallazgo Guardado'}: {l.title[:80]}",
            "url": l.url or "https://google.com",
            "color": color,
            "fields": fields,
            "footer": {"text": f"🐺 Orion Sirius (Deal Hound) • Búsqueda: '{query}' • ID: {l.id}"},
        }

        if l.image_url:
            embed["thumbnail"] = {"url": l.image_url}

        embeds.append(embed)

    return embeds
