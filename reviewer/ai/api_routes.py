"""Rutas de API REST para ingesta de revisiones y feedback (§8 de docs/judgment_day_ai_design.md).

Proporciona los handlers aiohttp para:
- POST /api/review/ingest: Ingesta de revisiones completadas y persistencia en OCI.
- GET /api/review/learnings: Consulta de aprendizajes activos para enriquecer el contexto.
- POST /api/review/feedback: Registro de aceptación/rechazo y actualización de aprendizajes.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from aiohttp import web

from .feedback import FeedbackDB, verify_review_token


def _extract_token(request: web.Request) -> str:
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    token_hdr = request.headers.get("X-Orion-Review-Token", "").strip()
    if token_hdr:
        return token_hdr
    return request.headers.get("X-Orion-Key", "").strip()


def create_review_routes(
    db: FeedbackDB | None = None,
    expected_token: str | None = None,
    discord_notifier: Any = None,
) -> list[web.RouteDef]:
    """Crea las definiciones de ruta aiohttp para el servicio de revisión."""
    feedback_db = db or FeedbackDB()

    async def handle_ingest(request: web.Request) -> web.Response:
        token = _extract_token(request)
        if not verify_review_token(token, expected_token):
            return web.json_response({"error": "unauthorized"}, status=401)

        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "JSON inválido"}, status=400)

        review_data = body.get("review") or {}
        comments = body.get("comments") or []

        review_id = await asyncio.to_thread(feedback_db.record_review, review_data, comments)

        # Notificación opcional a Discord si se suministra el callback/notificador
        if discord_notifier is not None:
            with contextlib.suppress(Exception):
                await discord_notifier(review_data, comments)

        return web.json_response({"status": "ok", "review_id": review_id}, status=201)

    async def handle_learnings(request: web.Request) -> web.Response:
        token = _extract_token(request)
        if not verify_review_token(token, expected_token):
            return web.json_response({"error": "unauthorized"}, status=401)

        repo = request.query.get("repo")
        category = request.query.get("category")

        learnings = await asyncio.to_thread(feedback_db.get_learnings, repo=repo, category=category)
        return web.json_response({"learnings": learnings})

    async def handle_feedback(request: web.Request) -> web.Response:
        token = _extract_token(request)
        if not verify_review_token(token, expected_token):
            return web.json_response({"error": "unauthorized"}, status=401)

        try:
            body = await request.json()
        except Exception:
            return web.json_response({"error": "JSON inválido"}, status=400)

        comment_id = str(body.get("comment_id") or "")
        state = str(body.get("state") or "")
        reason = str(body.get("reason") or "")
        responder = str(body.get("responder") or "Nero")

        if not comment_id or not state:
            return web.json_response({"error": "comment_id y state son obligatorios"}, status=400)

        try:
            updated = await asyncio.to_thread(
                feedback_db.record_feedback,
                comment_id=comment_id,
                state=state,
                reason=reason,
                responder=responder,
            )
            return web.json_response({"status": "ok", "updated": updated})
        except KeyError:
            return web.json_response({"error": f"comentario {comment_id} no encontrado"}, status=404)
        except ValueError as ve:
            return web.json_response({"error": str(ve)}, status=400)

    return [
        web.post("/api/review/ingest", handle_ingest),
        web.get("/api/review/learnings", handle_learnings),
        web.post("/api/review/feedback", handle_feedback),
    ]
