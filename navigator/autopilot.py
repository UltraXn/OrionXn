"""
Piloto automático de Sirius (estilo LAYA): observar → decidir → actuar, paso a paso.

Cada paso se decide por la vía más barata que sirva:
  1. rules:    reglas deterministas (p. ej. Enter tras escribir en un buscador). 0 ms, 0 tokens.
  2. s1:       DirectNavPolicy local (Qwen 0.5B por logits, GPU). Se usa si su confianza
               supera SIRIUS_S1_MIN_CONF y la acción apunta a un control que existe.
  3. sampling: (solo MCP) el LLM del propio cliente (Rigel) vía MCP sampling, si lo soporta.
  4. s2:       LLM vía el motor de inferencia de Orion (choose_action).
  5. handoff:  (solo MCP) si no hay ningún LLM disponible, run_goal se detiene con
               status "needs_decision" y el snapshot, para que el cliente siga con sirius_act.

Cada decisión queda como span kind="decision" (name = ruta) con su confianza y operación,
así `!sirius stats` muestra el % de pasos resueltos sin LLM y la latencia de cada ruta.
"""

import asyncio
import inspect
import logging
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

import telemetry
from navigator.cdp_client import CDPClient
from navigator.policy import NavDecision, choose_action, format_action_space, get_direct_nav_policy
from navigator.recorder import StepTransition, TrajectoryRecorder

logger = logging.getLogger("orionXn.sirius.autopilot")

SNAPSHOT_SCRIPT = (Path(__file__).parent / "snapshot.js").read_text(encoding="utf-8")

OPERATIONS = ("CLICK", "TYPE_TEXT", "PRESS_ENTER", "SELECT", "SCROLL_DOWN", "SCROLL_UP", "WAIT", "DONE", "BLOCKED")
_PSEUDO_TARGETS = {"scroll_down", "scroll_up", "wait"}
_SEARCH_HINTS = ("search", "buscar", "busca", "query", "q")

Sampler = Callable[[str, Dict[str, Any], List[Dict[str, Any]]], Awaitable[Optional[NavDecision]]]


class NeedsDecision(Exception):
    """Ningún decisor pudo resolver el paso y el llamador pidió devolver el control (handoff)."""


_INFERENCE_OK: Optional[bool] = None


def _inference_available() -> bool:
    """¿Se puede usar el motor de inferencia de Orion en este proceso? (se comprueba una vez)"""
    global _INFERENCE_OK
    if _INFERENCE_OK is None:
        try:
            import inference  # noqa: F401
            _INFERENCE_OK = True
        except Exception as e:
            logger.warning("⚠️ [Autopilot] Motor de inferencia de Orion no disponible: %s", e)
            _INFERENCE_OK = False
    return _INFERENCE_OK


def _s1_enabled() -> bool:
    return os.environ.get("SIRIUS_S1", "1").strip().lower() not in ("0", "off", "false", "no")


def _s1_min_confidence() -> float:
    try:
        return float(os.environ.get("SIRIUS_S1_MIN_CONF", "0.25"))
    except ValueError:
        return 0.25


# --- Observar ---------------------------------------------------------------------------

async def snapshot(cdp: CDPClient) -> Dict[str, Any]:
    """Estado de la página con controles indexados (e1, e2…). Guarda los controles en la pestaña para `act`."""
    state = await cdp.evaluate(SNAPSHOT_SCRIPT)
    if not isinstance(state, dict):
        raise RuntimeError("La página no devolvió un snapshot (¿sigue cargando?)")
    cdp.sirius_actions = {a["id"]: a for a in state.get("actions", []) if a.get("id")}
    return state


def compact(state: Dict[str, Any], max_actions: int = 60) -> Dict[str, Any]:
    """Versión corta del snapshot para devolver a un LLM (MCP)."""
    return {
        "url": state.get("url"),
        "title": state.get("title"),
        "text": (state.get("text") or "")[:1500],
        "actions": format_action_space(state.get("actions", []), max_items=max_actions).splitlines(),
        "omitted_actions": state.get("omitted_actions", 0),
    }


# --- Actuar -------------------------------------------------------------------------------

def _center(action: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    rect = action.get("rect")
    if not rect:
        return None
    return rect["x"] + rect["w"] / 2, rect["y"] + rect["h"] / 2


async def act(cdp: CDPClient, decision: NavDecision, actions: Optional[Dict[str, Dict[str, Any]]] = None) -> None:
    """Ejecuta una decisión sobre la pestaña. `actions` es el mapa del último snapshot."""
    actions = actions if actions is not None else getattr(cdp, "sirius_actions", {})
    op = decision.operation
    target = actions.get(decision.target_id or "", {})

    if op == "CLICK":
        point = _center(target)
        if point:
            await cdp.click(*point)
        elif decision.target_id == "scroll_down":
            await cdp.scroll(500)
        elif decision.target_id == "scroll_up":
            await cdp.scroll(-500)
        elif decision.target_id and decision.target_id not in _PSEUDO_TARGETS:
            raise ValueError(f"El control '{decision.target_id}' no está en el último snapshot")
        else:
            await asyncio.sleep(0.5)
    elif op == "TYPE_TEXT":
        point = _center(target)
        if point:
            await cdp.click(*point)
            await asyncio.sleep(0.05)
        if decision.text_value:
            await cdp.insert_text(decision.text_value)
    elif op == "PRESS_ENTER":
        await cdp.press_enter()
    elif op == "SCROLL_DOWN":
        await cdp.scroll(560)
    elif op == "SCROLL_UP":
        await cdp.scroll(-560)
    elif op == "WAIT":
        await asyncio.sleep(1.0)
    elif op not in OPERATIONS:
        raise ValueError(f"Operación desconocida: {op}")
    # Pausa breve para hidratación y micro-animaciones
    await asyncio.sleep(0.15)


# --- Decidir --------------------------------------------------------------------------------

def _rules(goal: str, state: Dict[str, Any], history: List[Dict[str, Any]]) -> Optional[NavDecision]:
    """Reglas deterministas: solo casos sin ambigüedad."""
    # 1. Regla léxica determinista: intenciones explícitas sobre un control visible
    candidate_actions = [
        a for a in state.get("actions", [])
        if (a.get("kind") in ("click", "link", "button") or a.get("role") in ("link", "button"))
        and (a.get("label") or a.get("text"))
    ]

    quoted = [q.strip() for q in re.findall(r"['\"“«]([^'\"”»]+)['\"”»]", goal) if q.strip()]

    matched_actions = []
    for a in candidate_actions:
        label = (a.get("label") or a.get("text") or "").strip()
        if not label:
            continue

        # Coincidencia con mención entrecomillada exacta
        quoted_match = any(q.lower() == label.lower() for q in quoted)

        # Coincidencia con intención explícita (haz clic en X, click en X, presiona X, abre X)
        intent_pattern = (
            r"(?:\b(?:haz\s+clic\s+en|hacer\s+clic\s+en|click\s+en|clic\s+en|click\s+on|"
            r"presiona(?:r)?(?:\s+en)?|pulsa(?:r)?(?:\s+en)?|press(?:\s+on)?|"
            r"abre|abrir|open)\s+(?:el\s+|la\s+|los\s+|las\s+|the\s+)?(?:enlace\s+|botón\s+|boton\s+|link\s+|button\s+)?(?:de\s+|del\s+)?['\"]?"
            + re.escape(label)
            + r"['\"]?(?:\b|$|\s))"
        )
        intent_match = bool(re.search(intent_pattern, goal, re.IGNORECASE))

        if quoted_match or intent_match:
            matched_actions.append(a)

    if len(matched_actions) == 1:
        match = matched_actions[0]
        return NavDecision(
            thought=f"Regla léxica: coincidencia unívoca con '{match.get('label')}'",
            operation="CLICK",
            target_id=match.get("id"),
        )

    # 2. Regla de envío: Enter tras escribir en un buscador
    if not history:
        return None
    last = history[-1]
    if last.get("operation") == "TYPE_TEXT" and last.get("status") == "success":
        role = (last.get("role") or "").lower()
        label = (last.get("action") or "").lower()
        if role == "searchbox" or any(h == w for w in label.replace(":", " ").split() for h in _SEARCH_HINTS):
            return NavDecision(thought="Regla: enviar la búsqueda recién escrita.", operation="PRESS_ENTER")
    return None


def _valid_target(decision: NavDecision, state: Dict[str, Any]) -> bool:
    if decision.operation not in OPERATIONS:
        return False
    if decision.operation in ("CLICK", "TYPE_TEXT", "SELECT"):
        ids = {a.get("id") for a in state.get("actions", [])}
        return decision.target_id in ids or decision.target_id in _PSEUDO_TARGETS
    return True


async def _decide_s1(
    goal: str,
    state: Dict[str, Any],
    history: List[Dict[str, Any]],
    cached_state: Optional[Any] = None,
) -> Optional[Tuple[NavDecision, float]]:
    if not _s1_enabled():
        return None
    policy = await asyncio.to_thread(get_direct_nav_policy)
    if policy is None:
        return None
    try:
        try:
            sig = inspect.signature(policy.predict_action)
            accepts_cached = "cached_state" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
        except (ValueError, TypeError):
            accepts_cached = False

        if accepts_cached:
            res = await asyncio.to_thread(policy.predict_action, goal, state, history, cached_state=cached_state)
        else:
            res = await asyncio.to_thread(policy.predict_action, goal, state, history)
    except Exception as e:
        logger.warning("⚠️ [Autopilot] S1 falló: %s. Paso a S2.", e)
        return None
    decision = NavDecision(
        thought=f"[S1 {res.winner.slot}] confianza {res.confidence:.0%} en {res.inference_ms:.0f}ms",
        operation=res.winner.action_type,
        target_id=res.winner.target_id,
        text_value=res.winner.text_value,
    )
    return decision, float(res.confidence)


async def decide(
    goal: str,
    state: Dict[str, Any],
    history: List[Dict[str, Any]],
    *,
    inference_engine: Optional[Any] = None,
    forced_provider: Optional[str] = None,
    sampler: Optional[Sampler] = None,
    handoff: bool = False,
    cached_state: Optional[Any] = None,
) -> Tuple[NavDecision, str, Optional[float]]:
    """Devuelve (decisión, ruta, confianza S1). Ruta: rules | s1 | sampling | s2. Con handoff puede lanzar NeedsDecision."""
    ruled = _rules(goal, state, history)
    if ruled is not None:
        return ruled, "rules", None

    s1 = await _decide_s1(goal, state, history, cached_state=cached_state)
    confidence = None
    if s1 is not None:
        decision, confidence = s1
        if confidence >= _s1_min_confidence() and _valid_target(decision, state):
            return decision, "s1", confidence
        logger.info("🔄 [Autopilot] S1 %.0f%% (%s %s): escalo a S2", confidence * 100, decision.operation, decision.target_id)

    if sampler is not None:
        try:
            sampled = await sampler(goal, state, history)
        except Exception as e:
            logger.warning("⚠️ [Autopilot] MCP sampling falló: %s. Paso a S2.", e)
            sampled = None
        if sampled is not None:
            return sampled, "sampling", confidence

    if handoff and inference_engine is None and not _inference_available():
        raise NeedsDecision("No hay LLM disponible en este proceso para decidir el paso.")
    decision = await choose_action(goal, state, history, inference_engine=inference_engine, forced_provider=forced_provider)
    if handoff and decision.operation == "BLOCKED" and decision.thought.startswith("Fallo en inferencia"):
        raise NeedsDecision(decision.thought)
    return decision, "s2", confidence


# --- Bucle completo ---------------------------------------------------------------------------

def _recorder_action(decision: NavDecision) -> str:
    return {
        "CLICK": f"CLICK {decision.target_id}",
        "TYPE_TEXT": f"TYPE {decision.target_id} {decision.text_value or ''}",
        "SCROLL_DOWN": "SCROLL down",
        "SCROLL_UP": "SCROLL up",
    }.get(decision.operation, decision.operation)


def _once_failing(sampler: Sampler) -> Sampler:
    """Si el sampling falla una vez (cliente sin canal de vuelta, p. ej. protocolo MCP 2026-07-28), no se reintenta en esta meta."""
    off = False

    async def wrapped(goal: str, state: Dict[str, Any], history: List[Dict[str, Any]]) -> Optional[NavDecision]:
        nonlocal off
        if off:
            return None
        try:
            return await sampler(goal, state, history)
        except Exception as e:
            off = True
            logger.warning("⚠️ [Autopilot] MCP sampling no disponible (%s); sigo sin él en esta meta.", e)
            return None
    return wrapped


async def run_goal(
    cdp: CDPClient,
    url: Optional[str],
    goal: str,
    max_steps: int = 12,
    *,
    inference_engine: Optional[Any] = None,
    forced_provider: Optional[str] = None,
    recorder: Optional[TrajectoryRecorder] = None,
    sampler: Optional[Sampler] = None,
    handoff: bool = False,
) -> Dict[str, Any]:
    """
    Cumple `goal` en la pestaña dada. Si `url` viene, navega primero (la validación con el guard
    es del llamador). Devuelve status: completed | blocked | max_steps_reached | needs_decision.
    """
    t0 = time.monotonic()
    history: List[Dict[str, Any]] = []
    paths: Counter = Counter()
    state: Dict[str, Any] = {}
    cached_state: Optional[Any] = None
    last_url: Optional[str] = None
    traj_id = recorder.start_trajectory(goal=goal, start_url=url or "") if recorder else None
    if sampler is not None:
        sampler = _once_failing(sampler)

    def finish(status: str, answer: Optional[str], error: Optional[str] = None) -> Dict[str, Any]:
        if recorder and traj_id:
            recorder.complete_trajectory(traj_id, success=status == "completed", final_url=state.get("url"), final_answer=answer)
        telemetry.annotate(steps=len(history), **{f"steps_{k}": v for k, v in paths.items()})
        result = {
            "status": status,
            "goal": goal,
            "final_answer": answer,
            "url": state.get("url"),
            "title": state.get("title"),
            "steps": len(history),
            "decision_paths": dict(paths),
            "history": history,
            "elapsed_seconds": round(time.monotonic() - t0, 2),
        }
        if error:
            result["error"] = error
        return result

    if url:
        await cdp.navigate(url, timeout=15.0)
        await cdp.wait_until_stable(max_wait=2.0)

    for step in range(1, max_steps + 1):
        step_t0 = time.monotonic()
        try:
            state = await snapshot(cdp)
        except Exception as e:
            logger.warning("⚠️ [Autopilot] Snapshot falló en el paso %d: %s", step, e)
            await asyncio.sleep(0.5)
            continue

        curr_url = state.get("url")
        if (cached_state is None or curr_url != last_url) and _s1_enabled():
            policy = await asyncio.to_thread(get_direct_nav_policy)
            if policy is not None and hasattr(policy, "prefill_page_state"):
                try:
                    cached_state = await asyncio.to_thread(policy.prefill_page_state, state)
                    last_url = curr_url
                except Exception as e:
                    logger.warning("⚠️ [Autopilot] prefill_page_state falló: %s", e)
                    cached_state = None
            else:
                last_url = curr_url

        span = telemetry.start_span("decision", "pending", step=step)
        try:
            decision, path, confidence = await decide(
                goal, state, history, inference_engine=inference_engine, forced_provider=forced_provider,
                sampler=sampler, handoff=handoff, cached_state=cached_state,
            )
        except NeedsDecision as e:
            span.name = "handoff"
            span.end(status="fallback")
            paths["handoff"] += 1
            result = finish("needs_decision", None, str(e))
            result["snapshot"] = compact(state)
            return result
        span.name = path
        span.set(decision_path=path, s1_confidence=confidence, operation=decision.operation)
        span.end()
        paths[path] += 1
        logger.info("🧠 [Autopilot] Paso %d [%s] %s %s | %s", step, path, decision.operation, decision.target_id or "", decision.thought)

        if decision.operation == "DONE":
            history.append({"step": step, "operation": "DONE", "decision_path": path, "thought": decision.thought, "status": "completed"})
            return finish("completed", decision.final_answer or decision.thought)
        if decision.operation == "BLOCKED":
            return finish("blocked", None, decision.thought)

        target = getattr(cdp, "sirius_actions", {}).get(decision.target_id or "", {})
        try:
            await act(cdp, decision)
            if decision.operation in ("CLICK", "PRESS_ENTER", "SELECT"):
                await cdp.wait_until_stable(max_wait=2.0)  # puede haber navegado
            status = "success"
        except Exception as e:
            logger.error("❌ [Autopilot] Error ejecutando %s: %s", decision.operation, e)
            status = f"error: {str(e)[:80]}"

        history.append({
            "step": step,
            "operation": decision.operation,
            "target_id": decision.target_id,
            "action": target.get("label", decision.target_id or "Acción"),
            "role": target.get("role"),
            "text_typed": decision.text_value,
            "thought": decision.thought,
            "decision_path": path,
            "status": status,
        })
        if recorder and traj_id:
            recorder.record_step(traj_id, StepTransition(
                step_index=step - 1,
                url=state.get("url", ""),
                dom_elements=state.get("actions", []),
                action=_recorder_action(decision),
                raw_action={
                    "op": decision.operation,
                    "target_id": decision.target_id,
                    "value": decision.text_value,
                    "thought": decision.thought,
                    "decision_path": path,
                    "s1_confidence": confidence,
                    "trace_id": telemetry.current_trace_id(),
                },
                latency_ms=round((time.monotonic() - step_t0) * 1000, 2),
            ))

    return finish("max_steps_reached", "Se alcanzó el límite de pasos sin completar la meta en su totalidad.")
