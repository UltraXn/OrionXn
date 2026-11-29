"""Despacho neutral hacia nodos AGY/Rigel por WebSocket y cola de polling."""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger("orionXn.orion_tools.rigel_dispatch")


async def dispatch_task_ws_and_queue(
    api_cog: Any,
    payload: dict[str, Any],
    target_node: str,
) -> tuple[bool, bool]:
    """Despacha una tarea en tiempo real por WebSocket y la encola en ApiGateway."""
    ws_dispatched = False
    queued = False
    active_ws = tuple(getattr(api_cog, "active_ws_clients", set()))
    for ws in active_ws:
        if not ws.closed:
            node_id = getattr(ws, "node_id", None)
            if target_node == "all" or not node_id or node_id.lower() == target_node.lower():
                try:
                    await ws.send_json({"type": "dispatch_task", "task": payload})
                    ws_dispatched = True
                except Exception as e:
                    logger.debug(f"Error enviando por WS a AGY: {e}")
    if hasattr(api_cog, "pending_tasks_for_agy"):
        await api_cog.pending_tasks_for_agy.put(payload)
        queued = True
    if hasattr(api_cog, "pending_tasks_list"):
        api_cog.pending_tasks_list.append(payload)
    return ws_dispatched, queued
