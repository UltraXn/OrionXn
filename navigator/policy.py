"""
Motor de Política de Decisiones DOM-First (Sistema 1 + 2 en un solo Roundtrip).
Utiliza el motor de inferencia de OrionXn (OmniRoute / Gemini Flash / Qwen) con salida estructurada JSON.
"""

import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

logger = logging.getLogger("orionXn.sirius.policy")


class NavDecision(BaseModel):
    thought: str = Field(description="Razonamiento conciso de 1 frase.")
    operation: str = Field(
        description="CLICK, TYPE_TEXT, PRESS_ENTER, SELECT, SCROLL_DOWN, SCROLL_UP, WAIT, DONE o BLOCKED."
    )
    target_id: Optional[str] = Field(
        default=None, description="ID del elemento sobre el cual actuar (ej. e1, e2, scroll_down)."
    )
    text_value: Optional[str] = Field(default=None, description="Texto a escribir si la operación es TYPE_TEXT.")
    final_answer: Optional[str] = Field(
        default=None, description="Respuesta final o datos extraídos si operation es DONE."
    )


SYSTEM_PROMPT = """Eres el motor de navegación ultra-rápido de OrionXn.
Tu objetivo es interactuar con una página web viva para cumplir la meta del usuario de forma eficiente y directa.

Reglas de Operación:
1. Analiza la URL actual, el texto visible de la página y la lista de controles interactivos [e1, e2, ...].
2. Elige la acción inmediata que avance hacia el objetivo:
   - CLICK: Para hacer clic en enlaces, botones, pestañas, resultados o checkboxes.
   - TYPE_TEXT: Para escribir en un campo de texto, búsqueda o entrada de datos (especifica 'text_value').
   - PRESS_ENTER: Para presionar la tecla Enter (ej: tras escribir en un buscador).
   - SELECT: Para elegir una opción de un selector o menú.
   - SCROLL_DOWN / SCROLL_UP: Si el contenido o botón necesario aún no es visible en pantalla.
   - WAIT: Si la página está cargando resultados dinámicos o animaciones.
   - DONE: Si el objetivo ya fue cumplido y la información solicitada está visible. Provee 'final_answer'.
   - BLOCKED: Si es imposible avanzar (bloqueo irrecuperable o página rota).
3. Responde ÚNICAMENTE un objeto JSON válido con la siguiente estructura:
{
  "thought": "Explicación breve de 1 frase",
  "operation": "CLICK | TYPE_TEXT | SELECT | SCROLL_DOWN | SCROLL_UP | WAIT | DONE | BLOCKED",
  "target_id": "ID del elemento (ej: e3)",
  "text_value": "texto a ingresar si es TYPE_TEXT o null",
  "final_answer": "resumen con los datos encontrados si es DONE o null"
}
"""


def format_action_space(actions: List[Dict[str, Any]], max_items: int = 40) -> str:
    """Compacta la lista de controles en una tabla concisa para minimizar tokens."""
    lines = []
    count = 0
    for a in actions:
        aid = a.get("id", "")
        kind = a.get("kind", "")
        label = a.get("label", "").replace("\n", " ").strip()
        if not label and kind not in ("textbox", "searchbox", "input"):
            continue
        val = a.get("value", "")
        val_str = f' (valor: "{val}")' if val else ""
        lines.append(f"[{aid}] {kind.upper()} · {label[:60]}{val_str}")
        count += 1
        if count >= max_items:
            break
    return "\n".join(lines)


def build_messages(goal: str, page_state: Dict[str, Any], history: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Prompt de System 2: sistema + estado de la página + historial reciente."""
    url = page_state.get("url", "")
    title = page_state.get("title", "")
    text_snippet = page_state.get("text", "")[:1200]
    actions_table = format_action_space(page_state.get("actions", []))

    history_summary = [
        f"Paso {h.get('step')}: {h.get('operation')} en {h.get('target_id')} ({h.get('action')}) -> {h.get('status')}"
        for h in history[-3:]
    ]
    hist_text = "\n".join(history_summary) if history_summary else "Ninguno (inicio de sesión)."

    user_prompt = f"""--- OBJETIVO ---
{goal}

--- ESTADO DE LA PÁGINA ---
URL: {url}
Título: {title}

Texto Visible:
{text_snippet}

--- CONTROLES INTERACTIVOS DISPONIBLES ---
{actions_table}

--- HISTORIAL RECIENTE ---
{hist_text}

¿Cuál es la siguiente acción? Responde en JSON."""

    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user_prompt}]


def parse_decision(raw_response: str) -> NavDecision:
    """Convierte la respuesta del modelo en NavDecision (JSON directo, en bloque ``` o incrustado)."""
    clean_json = (raw_response or "").strip()
    if "```json" in clean_json:
        clean_json = clean_json.split("```json")[1].split("```")[0].strip()
    elif "```" in clean_json:
        clean_json = clean_json.split("```")[1].split("```")[0].strip()

    try:
        data = json.loads(clean_json)
        return NavDecision(**data)
    except Exception:
        # Intento con regex
        match = re.search(r"\{.*\}", raw_response or "", re.DOTALL)
        if match:
            try:
                data = json.loads(match.group(0))
                return NavDecision(**data)
            except Exception:
                pass

        logger.warning(f"⚠️ [Policy] No se pudo parsear JSON. Respuesta cruda: {(raw_response or '')[:200]}")
        return NavDecision(thought="No se pudo interpretar la respuesta del modelo.", operation="WAIT")


async def choose_action(
    goal: str,
    page_state: Dict[str, Any],
    history: List[Dict[str, Any]],
    inference_engine: Optional[Any] = None,
    forced_provider: Optional[str] = None,
) -> NavDecision:
    """Envía el estado de la página al modelo a través de OmniRoute/Orion y retorna la decisión estructurada."""
    messages = build_messages(goal, page_state, history)

    # Inferencia vía engine de Orion o fallback directo
    raw_response = ""
    try:
        if inference_engine is None:
            from inference import engine

            inference_engine = engine

        res = await inference_engine.chat_completion(
            messages=messages, temperature=0.1, max_tokens=600, forced_provider=forced_provider
        )
        if isinstance(res, dict):
            raw_response = res.get("choices", [{}])[0].get("message", {}).get("content", "")
        elif isinstance(res, str):
            raw_response = res
    except Exception as e:
        logger.error(f"❌ [Policy] Error en llamada a inferencia: {e}")
        return NavDecision(thought=f"Fallo en inferencia: {str(e)[:100]}", operation="BLOCKED")

    return parse_decision(raw_response)


# Instancia singleton perezosa del motor DirectNavPolicy (System 1 local)
_DIRECT_POLICY_SINGLETON = None
# Si la carga falla (sin GPU, sin f:\ai-lab en OCI), no se reintenta en cada paso
_DIRECT_POLICY_FAILED = False


def get_direct_nav_policy():
    """Obtiene o inicializa el motor DirectNavPolicy en local (rutas configurables con SIRIUS_S1_LAB / SIRIUS_S1_ADAPTER)."""
    global _DIRECT_POLICY_SINGLETON, _DIRECT_POLICY_FAILED
    if _DIRECT_POLICY_SINGLETON is None and not _DIRECT_POLICY_FAILED:
        try:
            import os
            import sys

            ai_lab_path = os.environ.get("SIRIUS_S1_LAB", r"f:\ai-lab")
            adapter_path = os.environ.get("SIRIUS_S1_ADAPTER", os.path.join(ai_lab_path, "models", "orion-nav-slot-v2"))
            if ai_lab_path not in sys.path:
                sys.path.insert(0, ai_lab_path)
            from direct_nav_policy import DirectNavPolicy

            _DIRECT_POLICY_SINGLETON = DirectNavPolicy(
                base_model_name="Qwen/Qwen2.5-Coder-0.5B-Instruct", adapter_path=adapter_path
            )
            logger.info("⚡ [Policy] Motor System 1 DirectNavPolicy (v2) cargado en GPU.")
        except Exception as e:
            _DIRECT_POLICY_FAILED = True
            logger.warning(f"⚠️ [Policy] No se pudo cargar DirectNavPolicy local: {e}")
            return None
    return _DIRECT_POLICY_SINGLETON


async def choose_action_hybrid(
    goal: str,
    page_state: Dict[str, Any],
    history: List[Dict[str, Any]],
    inference_engine: Optional[Any] = None,
    forced_provider: Optional[str] = None,
    min_confidence: float = 0.25,
) -> Tuple[NavDecision, str]:
    """
    Ruta Híbrida:
    - Intenta primero System 1 (Direct Logits, 0 tokens, sub-200ms en local).
    - Si la confianza es baja o no está disponible, delega a System 2 (OmniRoute / Gemini Flash).
    Retorna (NavDecision, "SYSTEM_1_DIRECT" | "SYSTEM_2_GENERATIVE").
    """
    direct_policy = get_direct_nav_policy()
    if direct_policy is not None:
        try:
            res = direct_policy.predict_action(goal, page_state, history)
            if res.confidence >= min_confidence:
                decision = NavDecision(
                    thought=f"[DirectLogits {res.winner.slot}] Confianza: {res.confidence:.1%}, GPU Fwd: {res.inference_ms:.1f}ms",
                    operation=res.winner.action_type,
                    target_id=res.winner.target_id,
                    text_value=res.winner.text_value,
                )
                logger.info(
                    f"⚡ [System 1] Acción {decision.operation} en {decision.target_id} ({res.confidence:.1%}) en {res.inference_ms:.1f}ms"
                )
                return decision, "SYSTEM_1_DIRECT"
            else:
                logger.info(
                    f"🔄 [System 1 ➔ 2] Confianza {res.confidence:.1%} < {min_confidence:.1%}. Escalando a System 2..."
                )
        except Exception as e:
            logger.warning(f"⚠️ [Policy] Error en System 1 Direct Logits: {e}. Fallback a System 2.")

    # Fallback a System 2
    decision = await choose_action(goal, page_state, history, inference_engine, forced_provider)
    return decision, "SYSTEM_2_GENERATIVE"
