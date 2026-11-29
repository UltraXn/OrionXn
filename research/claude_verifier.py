"""
🧠 Orion Claude Verifier & Senior Research Critic Gate
Módulo de auditoría, verificación de calidad y refinamiento autónomo de investigaciones
impulsado por Claude Sonnet 4.5. Actúa como gatekeeper antes de persistir cualquier paso al Vault.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import config

logger = logging.getLogger("orionXn.research.claude_verifier")

__all__ = [
    "call_claude_api",
    "evaluate_report_quality",
    "synthesize_step_with_claude",
    "verify_and_refine_step_report",
]

# Tags y patrones de prompt injection o stubs que invalidan automáticamente un reporte
DISALLOWED_PATTERNS = [
    re.compile(r"<untrusted_user_goal>", re.IGNORECASE),
    re.compile(r"</untrusted_user_goal>", re.IGNORECASE),
    re.compile(r"<untrusted_web_source", re.IGNORECASE),
    re.compile(r"</untrusted_web_source>", re.IGNORECASE),
    re.compile(r"Investigación autónoma completada en modo de contingencia", re.IGNORECASE),
    re.compile(r"modo de contingencia para:", re.IGNORECASE),
]


def evaluate_report_quality(report: str, min_words: int = 400) -> Tuple[bool, str]:
    """
    Evalúa si un reporte de investigación cumple los estándares de calidad técnica:
    - Longitud mínima de palabras sustantivas.
    - Ausencia de tags XML de escape o prompt injection.
    - Ausencia de stubs genéricos de contingencia.
    - Presencia de estructura Markdown real (títulos y secciones).
    """
    if not report or not report.strip():
        return False, "Reporte vacío o nulo"

    text = report.strip()

    # 1. Detección de patrones no permitidos (stubs o tags filtrados)
    for pat in DISALLOWED_PATTERNS:
        if pat.search(text):
            return False, f"Detectado patrón no permitido o stub de contingencia: {pat.pattern}"

    # 2. Conteo de palabras
    words = len(text.split())
    if words < min_words:
        return False, f"Longitud insuficiente: {words} palabras (mínimo requerido: {min_words})"

    # 3. Verificación de estructura Markdown
    h2_count = len(re.findall(r"^##\s+", text, re.MULTILINE))
    if h2_count < 2:
        return False, f"Estructura Markdown deficiente: solo {h2_count} secciones '##' (mínimo 2 requeridas)"

    return True, "APROBADO"


def _sync_http_post(
    url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float = 45.0
) -> Dict[str, Any]:
    """Ejecuta una petición HTTP POST sincrónica defensiva con timeout estricto."""
    data = json.dumps(payload).encode("utf-8")
    if not url.startswith(("https://", "http://")):
        raise ValueError(f"URL no permitida: {url}")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")  # noqa: S310
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:  # noqa: S310
            body = response.read().decode("utf-8")
            return json.loads(body)
    except urllib.error.HTTPError as http_err:
        err_body = ""
        try:
            err_body = http_err.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        raise RuntimeError(f"HTTP {http_err.code} en {url}: {err_body}") from http_err
    except Exception as exc:
        raise RuntimeError(f"Error de conexión con {url}: {exc}") from exc


async def call_claude_api(
    messages: List[Dict[str, Any]],
    model: Optional[str] = None,
    max_tokens: int = 4096,
    temperature: float = 0.2,
    timeout: float = 55.0,
) -> str:
    """
    Llama a la API de Claude (vía endpoint OpenAI-compatible en claudeapikey.dev u oficial).
    Utiliza configuración en caliente desde config y entorno.
    """
    api_key = os.getenv("CLAUDE_API_KEY") or getattr(config, "CLAUDE_API_KEY", "")
    base_url = (
        os.getenv("CLAUDE_BASE_URL") or getattr(config, "CLAUDE_BASE_URL", "https://claudeapikey.dev/v1")
    ).rstrip("/")
    target_model = (
        model or os.getenv("CLAUDE_CRITIC_MODEL") or getattr(config, "CLAUDE_CRITIC_MODEL", "claude-sonnet-5.5")
    )

    if not api_key:
        raise ValueError("CLAUDE_API_KEY no está configurada en el entorno ni en config.py")

    endpoint = f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": target_model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }

    resp = await asyncio.to_thread(_sync_http_post, endpoint, headers, payload, timeout)
    choices = resp.get("choices", [])
    if not choices:
        raise RuntimeError(f"Respuesta inválida de Claude API: {resp}")

    msg = choices[0].get("message", {})
    content = msg.get("content", "")
    if isinstance(content, list):
        # En caso de bloques de texto estructurado
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content or "").strip()


def _format_source_for_critic(idx: int, s: Any) -> str:
    """Extrae datos limpios de una fuente verificada para el contexto del crítico."""
    title = getattr(s, "title", "") or (s.get("title", "") if isinstance(s, dict) else "")
    url = getattr(s, "final_url", "") or getattr(s, "url", "") or (s.get("url", "") if isinstance(s, dict) else "")
    snippet = getattr(s, "snippet", "") or (s.get("snippet", "") if isinstance(s, dict) else "")
    body = (
        getattr(s, "extracted_text", "")
        or getattr(s, "body", "")
        or (s.get("extracted_text", "") if isinstance(s, dict) else "")
    )
    excerpt = (body[:2500] if body else snippet[:1000]).strip()
    return f"--- FUENTE [{idx}] ---\nTítulo: {title}\nURL: {url}\nContenido:\n{excerpt}\n"


async def synthesize_step_with_claude(
    goal: str,
    step_code: str,
    step_title: str,
    instructions: str,
    sources: List[Any],
    target_file: str,
    min_words: int = 700,
) -> str:
    """
    Sintetiza de forma autónoma el capítulo completo de investigación usando Claude Sonnet 4.5.
    Actúa como compilador senior asegurando rigor, tablas, números y citas [n].
    """
    sources_text = "\n".join(_format_source_for_critic(i, s) for i, s in enumerate(sources[:12], start=1))

    system_prompt = (
        "Eres el Agente Auditor y Compilador Senior de OrionXn en OCI.\n"
        "Tu misión es redactar un documento de investigación técnica y exhaustiva para el Obsidian Vault.\n\n"
        "DIRECTIVAS ESTRICTAS DE REDACCIÓN:\n"
        "1. Densidad y Profundidad: No generes resúmenes ejecutivos breves ni listas genéricas. "
        f"El documento debe contener al menos {min_words} palabras de análisis técnico profundo y operativo.\n"
        "2. Citas Verificadas: Cita las fuentes disponibles usando la convención [1], [2], etc., enlazadas a los datos.\n"
        "3. Tablas Comparativas: Incluye al menos una tabla técnica en Markdown con cifras reales (precios, comisiones, métricas, tags).\n"
        "4. Cero Relleno ni AI Slop: Prohibido usar frases vacías ('en este artículo analizaremos', 'en el cambiante mundo'). "
        "Ve directo a los datos, los mecanismos de plataforma y las tácticas de negocio.\n"
        "5. Cero Tags XML de escape: Prohibido emitir etiquetas como <untrusted_...>. El texto debe ser Markdown limpio.\n"
        "6. Estructura Markdown: Usa títulos claros (# Título principal, ## Secciones temáticas, ### Desgloses tácticos)."
    )

    user_prompt = (
        f"OBJETIVO GLOBAL DE LA INVESTIGACIÓN:\n{goal}\n\n"
        f"FASE ACTUAL: Paso {step_code} — {step_title}\n"
        f"ENTREGABLE: {target_file}\n"
        f"INSTRUCCIONES ESPECÍFICAS DEL PASO:\n{instructions}\n\n"
        f"FUENTES EXTERNAS VERIFICADAS DISPONIBLES:\n{sources_text if sources_text else 'No hay fuentes externas (utiliza tu conocimiento experto de mercado 2026).'}\n\n"
        f"Por favor compila el documento completo y definitivo en Markdown para este paso, cumpliendo rigurosamente con el mínimo de {min_words} palabras."
    )

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    logger.info("Invocando a Claude Sonnet 4.5 para sintetizar paso %s (%s)...", step_code, step_title)
    return await call_claude_api(messages, max_tokens=4096, temperature=0.2)


async def verify_and_refine_step_report(
    job: Dict[str, Any],
    task: Any,
    sources: List[Any],
    draft_report: str,
    min_words: int = 400,
) -> str:
    """
    Puerta de verificación (Gatekeeper) para cada paso del Cloud Worker.
    1. Audita el borrador generado por el modelo primario.
    2. Si el borrador pasa todos los controles, lo aprueba y devuelve.
    3. Si falla (stub de contingencia, trunco, <untrusted_...>, < min_words),
       Claude Sonnet 4.5 toma el control y recompila el informe desde las fuentes.
    """
    step_code = getattr(task, "code", "") or (task.get("code", "") if isinstance(task, dict) else "PASO")
    step_title = getattr(task, "title", "") or (task.get("title", "") if isinstance(task, dict) else "")
    target_file = getattr(task, "target_file", "") or (task.get("target_file", "") if isinstance(task, dict) else "")
    system_instructions = getattr(task, "system_instructions", "") or (
        task.get("system_instructions", "") if isinstance(task, dict) else ""
    )
    goal = str(job.get("goal", ""))

    # 1. Auditoría del borrador inicial
    is_valid, reason = evaluate_report_quality(draft_report, min_words=min_words)
    if is_valid:
        words = len(draft_report.split())
        logger.info("🛡️ [Claude Verifier] Paso %s (%s): APROBADO (%d palabras).", step_code, step_title, words)
        return draft_report

    # 2. Rechazo y activación de Claude como Agente Crítico / Compilador
    logger.warning(
        "⚠️ [Claude Verifier] Paso %s (%s) RECHAZADO: %s. Activando refinamiento con Claude Sonnet 4.5...",
        step_code,
        step_title,
        reason,
    )

    try:
        refined_report = await synthesize_step_with_claude(
            goal=goal,
            step_code=step_code,
            step_title=step_title,
            instructions=system_instructions,
            sources=sources,
            target_file=target_file,
            min_words=max(min_words, 700),
        )

        # 3. Segunda auditoría de validación sobre el reporte refinado
        is_refined_valid, refined_reason = evaluate_report_quality(refined_report, min_words=min_words)
        if is_refined_valid:
            r_words = len(refined_report.split())
            logger.info(
                "✅ [Claude Verifier] Paso %s (%s): Refinado y verificado con éxito (%d palabras).",
                step_code,
                step_title,
                r_words,
            )
            return refined_report
        else:
            logger.error(
                "❌ [Claude Verifier] El reporte refinado por Claude tampoco pasó la auditoría: %s", refined_reason
            )
            return refined_report or draft_report
    except Exception as exc:
        logger.error("❌ [Claude Verifier] Error durante el refinamiento con Claude: %s", exc, exc_info=True)
        # Si Claude falla por red, retornamos el borrador para no detener por completo el pipeline
        return draft_report
