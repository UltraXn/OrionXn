import asyncio
import json
import logging
import os
import re
import time
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

import aiohttp

import config
import telemetry

logger = logging.getLogger("orionXn.inference")


def _usage_attrs(data: Any) -> Dict[str, Any]:
    """Tokens de una respuesta formato OpenAI, para el span `llm` (telemetry)."""
    usage = data.get("usage") if isinstance(data, dict) else None
    if not isinstance(usage, dict):
        return {}
    cached = (
        (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        or usage.get("cache_read_input_tokens", 0)
        or 0
    )
    return {
        "tokens_in": usage.get("prompt_tokens"),
        "tokens_out": usage.get("completion_tokens"),
        "tokens_cached": cached or None,
    }


# =========================================================================
# =========================================================================
# 🔄 NORMALIZADOR DE MODELOS Y PROVEEDORES (OMNIROUTE / CLOUD)
# =========================================================================
def _normalize_prefix_or_alias(raw: str, m_clean: str) -> Optional[Tuple[str, str]]:
    if ":" in raw and not raw.startswith("http"):
        p, mod = raw.split(":", 1)
        p = p.strip().lower()
        mod = mod.strip()
        if p == "omniroute":
            _, norm_mod = normalize_model_name(mod)
            return ("omniroute", norm_mod)
        return (p, mod)

    # Modelos de razonamiento / Thinking
    if any(k in m_clean for k in ["thinking", "think", "razonamiento", "reasoning"]):
        if any(c in m_clean for c in ["claude", "opus"]):
            return ("omniroute", "antigravity/claude-opus-4-6-thinking")
        return ("omniroute", "antigravity/gemini-2.5-flash-thinking")

    # Familia Gemini Flash / Pro
    gemini_variants = [
        "gemini-3.8",
        "gemini-3.7",
        "gemini-3.6",
        "gemini-3.5",
        "gemini-flash",
        "gemini 3.8",
        "gemini 3.7",
        "gemini 3.6",
        "gemini 3.5",
        "gemini",
    ]
    if any(k in m_clean for k in gemini_variants):
        if "pro" in m_clean:
            return ("omniroute", "antigravity/gemini-3.1-pro-low")
        return ("omniroute", "antigravity/gemini-3.8-flash-tiered")

    # Familia Claude
    if any(c in m_clean for c in ("claude-5.5", "claude-sonnet-5.5", "claude-sonnet-5-5")):
        return ("claude", "claude-sonnet-5.5")
    if m_clean == "claude" and getattr(config, "CLAUDE_API_KEY", ""):
        return ("claude", "claude-sonnet-5.5")
    if any(c in m_clean for c in ("claude-sonnet", "sonnet", "claude", "opus")):
        return ("omniroute", "antigravity/claude-sonnet-4-6")

    return None


def normalize_model_name(model_str: str) -> Tuple[str, str]:
    """
    Normaliza el nombre de modelo y proveedor para OmniRoute y proveedores cloud.
    Mapea sinónimos como 'gemini 3.7 flash thinking' -> ('omniroute', 'antigravity/gemini-2.5-flash-thinking')
    Retorna: (provider, normalized_model_id)
    """
    raw = model_str.strip()
    m_clean = raw.lower()

    prefix_res = _normalize_prefix_or_alias(raw, m_clean)
    if prefix_res is not None:
        return prefix_res

    # Proveedores estándar
    direct_map = {
        "groq": ("groq", "qwen/qwen3.8-27b"),
        "qwen": ("groq", "qwen/qwen3.8-27b"),
        "groq:qwen": ("groq", "qwen/qwen3.8-27b"),
        "deepseek": ("deepseek", "deepseek-chat"),
        "deepseek-chat": ("deepseek", "deepseek-chat"),
        "deepseek-reasoner": ("deepseek", "deepseek-reasoner"),
        "deepseek-r1": ("deepseek", "deepseek-reasoner"),
        "r1": ("deepseek", "deepseek-reasoner"),
        "openrouter": ("openrouter", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"),
    }
    if m_clean in direct_map:
        return direct_map[m_clean]
    if m_clean in {"local", "llama", "ultra"}:
        return ("omniroute", "antigravity/gemini-3.8-flash-tiered")

    if raw.startswith(("antigravity/", "auto/")) or "/" in raw:
        if any(
            dep in m_clean
            for dep in [
                "gemini-3.6-flash",
                "gemini-3.8-flash-high",
                "gemini-3.8-flash-low",
            ]
        ) or m_clean in {"antigravity/gemini-3.8-flash", "gemini-3.8-flash"}:
            return ("omniroute", "antigravity/gemini-3.8-flash-tiered")
        return ("omniroute", raw)

    return ("omniroute", f"antigravity/{raw}")


# =========================================================================
# 🧠 ENRUTADOR SEMÁNTICO (SEMANTIC ROUTER) PARA OPTIMIZACIÓN DE TIERS
# =========================================================================
class SemanticRouter:
    """
    Enrutador Semántico Ultrarrápido (<10ms):
    Clasifica la consulta del usuario por intención y selecciona el Tier y Proveedor óptimo:
    - FAST (Chat rápido, saludos, preguntas cortas, Lurk & Engage) -> Groq / Gemini 2.0 Flash
    - DEEP (Razonamiento, código, matemáticas, arquitectura, ralplan, deep_research) -> DeepSeek-R1 / Claude 3.5 Sonnet
    - SYSTEM (DMS, auditoría de permisos, comandos administrativos) -> Proveedor Primario
    - LOCAL (Inferencia offline / Failover) -> llama.cpp local
    """

    DEEP_PATTERNS = [
        r"\b(código|codigo|script|función|funcion|clase|debug|refactor|error|bug|traceback|exception)\b",
        r"\b(arquitectura|diseño|diseno|protocolo|consenso|ralplan|deep_research|investiga|investigar)\b",
        r"\b(algoritmo|matemática|matematica|cálculo|calculo|optimizar|complejidad|dockerfile|yaml|json|sql)\b",
        r"\b(explica en detalle|analiza profundamente|paso a paso|step by step|razona|deduce)\b",
        r"```",  # Bloques de código
    ]

    FAST_PATTERNS = [
        r"^(hola|buenas|hey|que tal|qué tal|buenos días|buenas noches|saludos|chao|adios|adiós|gracias|thx)[\s!.?]*$",
        r"^(ping|test|prueba|ok|vale|dale)[\s!.?]*$",
    ]

    VOICE_ACTION_PATTERNS = [
        r"\b(?:b[uú]sca(?:me)?|rev[ií]sa(?:me)?|invest[ií]ga|cons[uú]lta)\s+(?:en\s+)?(?:internet|web|google|obsidian|vault|mem[oó]ria)\b",
        r"\b(?:b[uú]sca(?:me)?|rev[ií]sa(?:me)?)\s+(?:mi\s+|el\s+)?(?:vault|obsidian|nota|notas)\b",
        r"\b(?:an[oó]ta(?:me)?|gu[aá]rda(?:me)?|ap[uú]nta(?:me)?)\s+(?:esto\s+)?(?:en\s+)?(?:obsidian|vault|mem[oó]ria|recordatorios?)\b",
        r"\b(?:recu[eé]rdame|pon(?:me)?\s+un\s+recordatorio|crea\s+un\s+recordatorio|av[ií]same\s+en)\b",
        r"\b(?:qu[eé]|que)\s+(?:hora\s+es|d[ií]a\s+es|clima\s+hace|temperatura\s+hace)\b",
        r"\b(?:te\s+acuerdas|recuerdas)\s+(?:de\s+)?(?:lo\s+que|cuando)\b",
        r"\b(?:con[eé]ctate|descon[eé]ctate|[uú]nete|m[eé]tete|mu[eé]vete|movernos)\b",
    ]

    def __init__(self):
        self.deep_regex = re.compile("|".join(self.DEEP_PATTERNS), re.IGNORECASE)
        self.fast_regex = re.compile("|".join(self.FAST_PATTERNS), re.IGNORECASE)
        self.voice_action_regex = re.compile("|".join(self.VOICE_ACTION_PATTERNS), re.IGNORECASE)

    def route(
        self,
        query: str,
        perm_level: int = 0,
        forced_provider: Optional[str] = None,
        voice_mode: bool = False,
        has_images: bool = False,
    ) -> Dict[str, Any]:
        # 1. Si viene forzado explícitamente por el invocador
        if forced_provider:
            return {
                "tier": "custom",
                "provider": forced_provider,
                "model": None,
                "reason": f"Proveedor forzado por invocador: '{forced_provider}'",
            }

        # 2. Prioridad de Selección de Usuario: Si el motor tiene un proveedor fijado manualmente
        active_prov = getattr(engine, "primary_provider", config.PRIMARY_PROVIDER)
        active_info = getattr(engine, "active_provider_info", {}) or {}
        if active_info.get("provider") == active_prov:
            active_model = active_info.get("model") or config.PRIMARY_MODEL
        else:
            active_model = config.PRIMARY_MODEL

        # Si el modelo activo pertenece explícitamente a OpenRouter, alinear proveedor
        if active_model and (
            "nvidia/" in active_model or ":free" in active_model or str(active_model).startswith("openrouter:")
        ):
            if active_prov == "omniroute":
                active_prov = "openrouter"
            if str(active_model).startswith("openrouter:"):
                active_model = active_model.split(":", 1)[1]

        q_clean = query.strip().lower()

        cooldown_until = getattr(engine, "_cooldown_until", {}).get("groq", 0.0)
        if (
            voice_mode
            and active_prov in {"auto", "omniroute", "groq"}
            and not has_images
            and not self.deep_regex.search(q_clean)
            and not self.voice_action_regex.search(q_clean)
            and getattr(config, "GROQ_API_KEY", "")
            and time.monotonic() >= cooldown_until
        ):
            return {
                "tier": "fast",
                "provider": "groq",
                "model": getattr(config, "VOICE_FAST_MODEL", "openai/gpt-oss-20b"),
                "reason": "Turno conversacional de voz -> Groq Tier Rápido.",
            }

        # Detección de preguntas específicas sobre el modelo o proveedor activo
        bool(re.search(r"\b(qué|que|cuál|cual)\s+(modelo|motor|proveedor)\b|\b!status\b", q_clean))

        # Si el proveedor principal configurado (ej: omniroute con Gemini 3.6 Flash) está activo y no es 'auto',
        # respetarlo como el cerebro principal para todas las tareas. NUNCA degradar a Nero (Nivel 0) a Groq ni modelos secundarios.
        if active_prov != "auto" or perm_level == 0:
            return {
                "tier": "primary",
                "provider": active_prov if active_prov != "auto" else "omniroute",
                "model": active_model,
                "reason": f"Proveedor Primario Activo: '{active_prov}' ({active_model})",
            }

        # Detección de intenciones de memoria, historial y auditoría de conversaciones
        is_history_query = any(
            k in q_clean
            for k in [
                "conversacion",
                "conversaciones",
                "historial",
                "charla",
                "charlas",
                "dm",
                "dms",
                "hablaste",
                "hablamos",
                "transcripc",
                "mensajes",
                "segundo cerebro",
                "vault",
                "resumen de chat",
            ]
        )

        # 3. Razonamiento profundo / código / investigación (solo en modo auto)
        if self.deep_regex.search(q_clean) or len(q_clean) > 400:
            deep_provider = (
                "deepseek" if config.DEEPSEEK_API_KEY else ("openrouter" if config.OPENROUTER_API_KEY else active_prov)
            )
            deep_model = (
                "deepseek-reasoner"
                if deep_provider == "deepseek"
                else ("deepseek/deepseek-r1:free" if deep_provider == "openrouter" else active_model)
            )
            return {
                "tier": "deep",
                "provider": deep_provider,
                "model": deep_model,
                "reason": "Complejidad técnica o razonamiento detectado -> Tier Deep Reasoning.",
            }

        # 4. Chat rápido / trivial (únicamente saludos/pings explícitos, jamás instrucciones de usuario)
        if not is_history_query and self.fast_regex.search(q_clean):
            fast_provider = "groq" if config.GROQ_API_KEY else ("deepseek" if config.DEEPSEEK_API_KEY else "omniroute")
            fast_model = (
                "qwen/qwen3.8-27b"
                if fast_provider == "groq"
                else ("deepseek-chat" if fast_provider == "deepseek" else active_model)
            )
            return {
                "tier": "fast",
                "provider": fast_provider,
                "model": fast_model,
                "reason": "Saludo o ping casual -> Tier Rápido.",
            }

        # 5. Default
        return {
            "tier": "primary",
            "provider": active_prov,
            "model": active_model,
            "reason": "Consulta estándar / Historial / Vault -> Proveedor Activo.",
        }


router = SemanticRouter()


# =========================================================================
# ⚡ UTILIDADES DE PROMPT CACHING & PARSEO DE RAZONAMIENTO (<think>)
# =========================================================================
def build_cacheable_context(
    system_core: str,
    dynamic_context: str = "",
    history: Optional[List[Dict[str, Any]]] = None,
    current_user_message: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """
    Construye una estructura de mensajes optimizada para Prompt Caching (DeepSeek / Gemini / Claude / OpenRouter):
    - Mensaje 1 (system): Contenido 100% determinista y estático (Personalidad base, guardrails, directivas invariables).
    - Mensaje 2 (system): Metadatos volátiles (fecha actual, memoria semántica dinámica, estado del canal).
    - Mensajes posteriores: Historial de conversación y mensaje de usuario actual.
    """
    messages = [{"role": "system", "content": system_core.strip()}]

    if dynamic_context:
        messages.append(
            {"role": "system", "content": f"--- CONTEXTO DINÁMICO Y MEMORIA ---\n{dynamic_context.strip()}"}
        )

    if history:
        messages.extend(history)

    if current_user_message:
        messages.append({"role": "user", "content": current_user_message})

    return messages


def extract_thought_and_content(text: str) -> Tuple[Optional[str], str]:
    """
    Extrae bloques de razonamiento <think>...</think> del texto de respuesta:
    Retorna: (thought_content_or_none, clean_response_content)
    """
    if not text:
        return None, ""

    pattern = r"<think>(.*?)</think>"
    if match := re.search(pattern, text, flags=re.DOTALL):
        thought = match[1].strip()
        clean_text = re.sub(pattern, "", text, flags=re.DOTALL).strip()
        return (thought or None), clean_text

    if "<think>" in text:
        parts = text.split("<think>", 1)
        return (parts[1].strip() or None), parts[0].strip()

    return None, text.strip()


# =========================================================================
# 🚀 MOTOR DE INFERENCIA HÍBRIDO MULTI-TIER
# 🚀 MOTOR HÍBRIDO DE INFERENCIA CON MULTI-PROVEEDOR Y FALLBACK
# =========================================================================


def _clean_msg_dict(msg: Dict[str, Any]) -> Dict[str, Any]:
    role = msg.get("role")
    out = {"role": role}
    if "content" in msg and msg["content"] is not None:
        out["content"] = msg["content"]
    elif role == "assistant" and not msg.get("tool_calls"):
        out["content"] = ""
    if msg.get("name"):
        out["name"] = msg["name"]
    if role == "assistant" and msg.get("tool_calls"):
        out["tool_calls"] = msg["tool_calls"]
    if role == "tool" and msg.get("tool_call_id"):
        out["tool_call_id"] = msg["tool_call_id"]
    return out


def _compact_tool_msg_content(c: Any, is_past_turn: bool) -> Any:
    if not isinstance(c, str):
        return c
    if is_past_turn and len(c) > 200:
        return f"{c[:180]}... [salida de turno anterior compactada]"
    if len(c) > 1000:
        return f"{c[:800]}...\n[+{len(c) - 800} caracteres compactados]"
    return c


def _process_assistant_turn_with_tools(
    msg: Dict[str, Any],
    raw_msgs: List[Dict[str, Any]],
    idx: int,
    total_len: int,
) -> Tuple[List[Dict[str, Any]], int]:
    tool_calls = msg.get("tool_calls")
    expected_ids = [tc.get("id") for tc in tool_calls if isinstance(tc, dict) and tc.get("id")]
    tool_msgs = []
    j = idx + 1
    while j < total_len and raw_msgs[j].get("role") == "tool":
        tool_msgs.append(raw_msgs[j])
        j += 1

    found_ids = [tm.get("tool_call_id") for tm in tool_msgs if tm.get("tool_call_id")]

    if expected_ids and set(expected_ids).issubset(set(found_ids)):
        emitted = [_clean_msg_dict(msg)]
        for tm in tool_msgs:
            tm_clean = dict(tm)
            c = tm_clean.get("content", "")
            tm_clean["content"] = _compact_tool_msg_content(c, is_past_turn=(j < total_len))
            emitted.append(_clean_msg_dict(tm_clean))
        return emitted, j

    clean_content = msg.get("content") or "*(Acciones de herramientas procesadas)*"
    return [{"role": "assistant", "content": clean_content}], j


def _merge_system_messages(system_msgs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not system_msgs:
        return []
    if len(system_msgs) == 1:
        return [_clean_msg_dict(system_msgs[0])]
    combined_content = "\n\n".join(str(sm.get("content", "")) for sm in system_msgs if sm.get("content"))
    return [_clean_msg_dict({"role": "system", "content": combined_content})]


def _try_compact_messages(compactor: Any, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    if not compactor or len(messages) <= 4:
        return messages
    try:
        compaction_res = compactor.compact(messages)
        if compaction_res.stats.stage1_deterministic_pruned > 0:
            logger.info(
                f"🗜️ [Compactor] Contexto compactado sin pérdida: "
                f"{compaction_res.stats.original_estimated_tokens} -> {compaction_res.stats.compacted_estimated_tokens} tokens "
                f"(-{compaction_res.stats.reduction_percentage:.1f}%) en {compaction_res.stats.elapsed_ms:.2f}ms"
            )
        return compaction_res.messages
    except Exception as comp_err:
        logger.warning(f"Error en auto-compactación: {comp_err}")
        return messages


def _prepare_provider_call_args(
    clean_messages: List[Dict[str, Any]],
    provider: str,
    prov_cfg: Dict[str, Any],
    max_tokens: Optional[int],
    tools: Optional[List[Dict[str, Any]]],
    strip_fn: Any,
) -> Tuple[List[Dict[str, Any]], Optional[List[Dict[str, Any]]], int]:
    target_msgs = clean_messages
    supports_vision = provider in {"omniroute", "gemini", "openai", "claude", "anthropic"} or (
        provider == "openrouter"
        and any(v in prov_cfg["default_model"].lower() for v in ["gemini", "claude", "gpt-4", "vl", "omni"])
    )

    if not supports_vision:
        target_msgs = strip_fn(target_msgs)

    provider_max_tokens = max_tokens or config.MAX_TOKENS
    if provider in {"omniroute", "claude", "anthropic"} or "gemini" in prov_cfg["default_model"].lower():
        provider_max_tokens = max(provider_max_tokens, 8192)

    provider_tools = tools
    if provider == "groq":
        provider_max_tokens = min(provider_max_tokens, 4096)
        sys_part = [m for m in target_msgs if m.get("role") == "system"]
        non_sys_part = [m for m in target_msgs if m.get("role") != "system"]
        if len(non_sys_part) > 6:
            target_msgs = sys_part + non_sys_part[-6:]

    return target_msgs, provider_tools, provider_max_tokens


def _should_purge_multimodal(err_str: str) -> bool:
    return any(
        kw in err_str.lower()
        for kw in [
            "failed to load image",
            "image input is not supported",
            "structurally heavy",
            "too large",
        ]
    )


def _is_rate_limit_error(err_str: str) -> bool:
    low = err_str.lower()
    return "429" in low or "rate_limit" in low or "rate limit" in low or "too many requests" in low


def _is_context_limit_error(err_str: str) -> bool:
    return any(
        kw in err_str.lower()
        for kw in [
            "400",
            "413",
            "exceed_context",
            "context_length",
            "too large",
            "tpm",
            "tokens per minute",
        ]
    )


def _extract_recent_user_and_tools(
    clean_messages: List[Dict[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]], List[str]]:
    last_user_msg = None
    original_user_msg = None
    tool_outputs = []
    forbidden_user_keywords = (
        "información recopilada",
        "estado de la búsqueda",
        "Sintetiza y entrega",
        "Por favor redacta",
    )
    for m in reversed(clean_messages):
        if m.get("role") == "user":
            if not last_user_msg:
                last_user_msg = m
            c_str = str(m.get("content", ""))
            if all(kw not in c_str for kw in forbidden_user_keywords):
                original_user_msg = m
                break
        elif m.get("role") == "tool":
            t_name = m.get("name", "herramienta")
            t_content = str(m.get("content", ""))[:500]
            tool_outputs.append(f"[{t_name}]: {t_content}")
    return last_user_msg, original_user_msg, tool_outputs


def _format_emergency_sys_msg(sys_msg: Optional[Dict[str, Any]], tool_outputs: List[str]) -> Optional[Dict[str, Any]]:
    if not sys_msg:
        return None
    emergency_sys = dict(sys_msg)
    if len(str(emergency_sys.get("content", ""))) > 2500:
        emergency_sys["content"] = str(emergency_sys["content"])[:2500] + "\n[...directivas condensadas]"
    if tool_outputs:
        emergency_sys["content"] += "\n\n[DATOS RECOPILADOS DE HERRAMIENTAS]:\n" + "\n".join(tool_outputs[:3])
    return emergency_sys


def _build_emergency_messages(clean_messages: List[Dict[str, Any]]) -> Optional[List[Dict[str, Any]]]:
    sys_msg = clean_messages[0] if clean_messages and clean_messages[0].get("role") == "system" else None
    last_user, original_user, tool_outputs = _extract_recent_user_and_tools(clean_messages)
    effective_user_msg = original_user or last_user
    if not effective_user_msg:
        return None

    emergency_sys = _format_emergency_sys_msg(sys_msg, tool_outputs)
    user_payload = dict(effective_user_msg)
    if original_user and last_user and original_user != last_user:
        user_payload["content"] = (
            f"{user_payload.get('content', '')}\n\n(Instrucción: Entrega un reporte claro y estructurado respondiendo a lo solicitado con la información recopilada)."
        )

    return [emergency_sys, user_payload] if emergency_sys else [user_payload]


def _convert_gemini_candidates(candidates: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    gemini_choices: List[Dict[str, Any]] = []
    for idx, cand in enumerate(candidates):
        content_parts = cand.get("content", {}).get("parts", [])
        text_content = ""
        tool_calls = []
        for p_idx, part in enumerate(content_parts):
            if "text" in part:
                text_content += part["text"]
            elif "functionCall" in part:
                fc = part["functionCall"]
                tool_calls.append(
                    {
                        "id": f"call_{int(time.time() * 1000)}_{p_idx}",
                        "type": "function",
                        "function": {"name": fc.get("name", ""), "arguments": json.dumps(fc.get("args", {}))},
                    }
                )
        msg_obj: Dict[str, Any] = {"role": "assistant", "content": text_content or None}
        if tool_calls:
            msg_obj["tool_calls"] = tool_calls
        gemini_choices.append(
            {"index": idx, "message": msg_obj, "finish_reason": str(cand.get("finishReason", "stop")).lower()}
        )
    return gemini_choices


def _normalize_first_choice(first_choice: Dict[str, Any], model_identifier: str, url: str) -> None:
    finish_reason = first_choice.get("finish_reason")
    if finish_reason == "length":
        logger.warning(
            f"⚠️ [Inferencia Truncada] Modelo '{model_identifier}' alcanzó el límite de tokens (finish_reason='length')."
        )
    if "message" not in first_choice:
        if "text" in first_choice:
            first_choice["message"] = {"role": "assistant", "content": first_choice["text"]}
        elif "delta" in first_choice:
            first_choice["message"] = first_choice["delta"]
        else:
            raise RuntimeError(f"El choice[0] no contiene 'message' válido desde {url}: {str(first_choice)[:200]}")


def _log_prompt_caching_usage(usage: Optional[Dict[str, Any]]) -> None:
    if not isinstance(usage, dict):
        return
    prompt_tokens = usage.get("prompt_tokens", 0)
    cached_tokens = (
        usage.get("prompt_tokens_details", {}).get("cached_tokens", 0) or usage.get("cache_read_input_tokens", 0) or 0
    )
    if cached_tokens > 0:
        saving_pct = round((cached_tokens / max(1, prompt_tokens)) * 100, 1)
        logger.info(
            f"⚡ [Prompt Cache HIT] {cached_tokens}/{prompt_tokens} tokens leídos de caché (~{saving_pct}% de ahorro)"
        )


def _infer_provider_from_endpoint(base_url: str, model: str) -> str:
    low_url = (base_url or "").lower()
    low_model = (model or "").lower()
    if "groq.com" in low_url:
        return "groq"
    if (
        "omniroute" in low_url
        or ":20128" in low_url
        or low_model.startswith(("antigravity/", "mcode/", "no-think/", "auto/"))
    ):
        return "omniroute"
    if "claude" in low_model or "anthropic" in low_model or "claudeapikey.dev" in low_url:
        return "claude"
    if "gemini" in low_model:
        return "gemini"
    if "openrouter" in low_url:
        return "openrouter"
    return "openai"


def _build_openai_payload(
    provider: str,
    base_url: str,
    api_key: str,
    model: str,
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]],
    temperature: Optional[float],
    max_tokens: Optional[int],
    *,
    stream: bool,
    strip_fn: Any = None,
) -> Tuple[str, Dict[str, str], Dict[str, Any]]:
    url = f"{base_url}/chat/completions"
    headers = {"Content-Type": "application/json"}
    if api_key and api_key != "not-needed":
        headers["Authorization"] = f"Bearer {api_key}"

    if "openrouter.ai" in base_url:
        headers["HTTP-Referer"] = "https://github.com/orionxn/orion-agent"
        headers["X-Title"] = "OrionXn Sentinel Bot"

    target_msgs = messages
    if strip_fn is not None:
        supports_vision = provider in {"omniroute", "gemini", "openai", "claude", "anthropic"} or (
            provider == "openrouter" and any(v in model.lower() for v in ["gemini", "claude", "gpt-4", "vl", "omni"])
        )
        if not supports_vision:
            target_msgs = strip_fn(target_msgs)

    actual_max_tokens = config.MAX_TOKENS if max_tokens is None else max_tokens
    if provider == "groq":
        actual_max_tokens = min(actual_max_tokens, 4096)
    elif provider in {"omniroute", "claude", "anthropic"} or "gemini" in model.lower() or "omniroute" in base_url:
        actual_max_tokens = max(actual_max_tokens, 8192)

    actual_temperature = config.TEMPERATURE if temperature is None else temperature
    payload: Dict[str, Any] = {
        "model": model,
        "messages": target_msgs,
        "max_tokens": actual_max_tokens,
        "stream": stream,
    }
    # claudeapikey.dev y Claude Sonnet 5.5 rechazan peticiones con temperatura personalizada (HTTP 400)
    if "claude" not in model.lower() and "claudeapikey.dev" not in base_url and "anthropic" not in model.lower():
        payload["temperature"] = actual_temperature
    if tools:
        payload["tools"] = sorted(tools, key=lambda t: t.get("function", {}).get("name", ""))
        payload["tool_choice"] = "auto"

    if "openrouter.ai" in base_url or "claude" in model.lower() or "anthropic" in model.lower():
        payload["cache_control"] = {"type": "ephemeral"}

    if provider == "groq" and model.lower().startswith("openai/gpt-oss-"):
        payload["reasoning_effort"] = "low"

    return url, headers, payload


def _build_openai_request_payload(
    base_url: str,
    api_key: str,
    model: str,
    messages: List[Dict[str, Any]],
    tools: Optional[List[Dict[str, Any]]],
    temperature: Optional[float],
    max_tokens: Optional[int],
    provider: str = "",
) -> Tuple[str, Dict[str, str], Dict[str, Any]]:
    resolved_provider = provider or _infer_provider_from_endpoint(base_url, model)
    return _build_openai_payload(
        provider=resolved_provider,
        base_url=base_url,
        api_key=api_key,
        model=model,
        messages=messages,
        tools=tools,
        temperature=temperature,
        max_tokens=max_tokens,
        stream=False,
    )


def _update_tool_calls_dict(tool_calls: list, tool_calls_dict: Dict[int, Dict[str, Any]]) -> None:
    for tc in tool_calls:
        idx = tc.get("index", 0)
        if idx not in tool_calls_dict:
            tool_calls_dict[idx] = {
                "id": tc.get("id", f"call_{idx}"),
                "type": "function",
                "function": {"name": "", "arguments": ""},
            }
        fn = tc.get("function", {})
        if fn.get("name"):
            tool_calls_dict[idx]["function"]["name"] = fn["name"]
        if fn.get("arguments"):
            tool_calls_dict[idx]["function"]["arguments"] += fn["arguments"]


def _parse_sse_chunk_delta(
    line: str,
    response_id: str,
    response_model: str,
    accumulated_content: str,
    finish_reason: str,
    tool_calls_dict: Dict[int, Dict[str, Any]],
) -> Tuple[str, str, str, str]:
    payload_str = line[5:].strip()
    try:
        chunk = json.loads(payload_str)
        response_id = chunk.get("id", response_id)
        response_model = chunk.get("model", response_model)
        for choice in chunk.get("choices", []):
            delta = choice.get("delta", {})
            if delta.get("content"):
                accumulated_content += delta["content"]
            if choice.get("finish_reason"):
                finish_reason = choice["finish_reason"]
            if delta.get("tool_calls"):
                _update_tool_calls_dict(delta["tool_calls"], tool_calls_dict)
    except Exception:
        pass
    return response_id, response_model, accumulated_content, finish_reason


def _reconstruct_sse_stream_response(raw_text: str, model: str) -> Dict[str, Any]:
    accumulated_content = ""
    tool_calls_dict: Dict[int, Dict[str, Any]] = {}
    finish_reason = "stop"
    response_id = f"chatcmpl_{int(time.time())}"
    response_model = model

    for line in raw_text.splitlines():
        line = line.strip()
        if not line.startswith("data:") or line == "data: [DONE]":
            continue
        response_id, response_model, accumulated_content, finish_reason = _parse_sse_chunk_delta(
            line, response_id, response_model, accumulated_content, finish_reason, tool_calls_dict
        )

    if finish_reason == "length":
        logger.warning(
            f"⚠️ [Inferencia Truncada (SSE)] Modelo '{response_model}' alcanzó el límite de tokens (finish_reason='length')."
        )

    message_obj: Dict[str, Any] = {
        "role": "assistant",
        "content": accumulated_content or None,
    }
    if tool_calls_dict:
        message_obj["tool_calls"] = list(tool_calls_dict.values())

    return {
        "id": response_id,
        "object": "chat.completion",
        "created": int(time.time()),
        "model": response_model,
        "choices": [{"index": 0, "message": message_obj, "finish_reason": finish_reason}],
    }


async def _parse_resp_to_validated_json(
    resp: aiohttp.ClientResponse,
    url: str,
    model: str,
    validate_fn: Any,
) -> Dict[str, Any]:
    content_type = resp.headers.get("Content-Type", "")
    if "application/json" in content_type:
        try:
            raw_json = await resp.json(content_type=None)
            return validate_fn(raw_json, url)
        except RuntimeError:
            raise
        except Exception:
            pass

    raw_text = await resp.text()
    try:
        raw_json = json.loads(raw_text)
        return validate_fn(raw_json, url)
    except RuntimeError:
        raise
    except Exception:
        pass

    return _reconstruct_sse_stream_response(raw_text, model)


async def _execute_cloud_openai_call(
    session: aiohttp.ClientSession,
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
    client_timeout: aiohttp.ClientTimeout,
    model: str,
    validate_fn: Any,
) -> Dict[str, Any]:
    async with session.post(url, headers=headers, json=payload, timeout=client_timeout) as resp:
        if resp.status != 200:
            text = await resp.text()
            raise RuntimeError(f"HTTP {resp.status} en {url}: {text[:200]}")

        return await _parse_resp_to_validated_json(resp, url, model, validate_fn)


def _build_streaming_payload(
    provider: str,
    prov_cfg: Dict[str, Any],
    clean_messages: List[Dict[str, Any]],
    max_tokens: Optional[int],
    temperature: Optional[float],
    tools: Optional[List[Dict[str, Any]]],
    strip_fn: Any,
) -> Tuple[str, Dict[str, str], Dict[str, Any]]:
    return _build_openai_payload(
        provider=provider,
        base_url=prov_cfg["base_url"],
        api_key=prov_cfg["api_key"],
        model=prov_cfg["default_model"],
        messages=clean_messages,
        tools=tools,
        temperature=temperature,
        max_tokens=max_tokens,
        stream=True,
        strip_fn=strip_fn,
    )


def _handle_think_tag_split(raw_c: str) -> Tuple[List[Dict[str, str]], bool]:
    parts = raw_c.split("<think>", 1)
    emitted: List[Dict[str, str]] = []
    if parts[0]:
        emitted.append({"type": "content", "delta": parts[0]})
    if not parts[1]:
        return emitted, True
    if "</think>" in parts[1]:
        t_sub, c_sub = parts[1].split("</think>", 1)
        if t_sub:
            emitted.append({"type": "thought", "delta": t_sub})
        if c_sub:
            emitted.append({"type": "content", "delta": c_sub})
        return emitted, False
    emitted.append({"type": "thought", "delta": parts[1]})
    return emitted, True


def _parse_stream_text_deltas(raw_c: str, in_think_tag: bool) -> Tuple[List[Dict[str, str]], bool]:
    if "<think>" in raw_c:
        return _handle_think_tag_split(raw_c)
    if "</think>" in raw_c:
        parts = raw_c.split("</think>", 1)
        emitted: List[Dict[str, str]] = []
        if parts[0]:
            emitted.append({"type": "thought", "delta": parts[0]})
        if parts[1]:
            emitted.append({"type": "content", "delta": parts[1]})
        return emitted, False
    delta_type = "thought" if in_think_tag else "content"
    return [{"type": delta_type, "delta": raw_c}], in_think_tag


def _accumulate_stream_tool_calls(tool_calls: list, accumulated: dict) -> None:
    for tc in tool_calls:
        idx = tc.get("index", 0)
        if idx not in accumulated:
            accumulated[idx] = {
                "id": tc.get("id", f"call_{idx}"),
                "type": "function",
                "function": {"name": "", "arguments": ""},
            }
        if tc.get("id"):
            accumulated[idx]["id"] = tc["id"]
        fn = tc.get("function", {})
        if "name" in fn:
            accumulated[idx]["function"]["name"] += fn["name"]
        if "arguments" in fn:
            accumulated[idx]["function"]["arguments"] += fn["arguments"]


def _process_stream_chunk_deltas(
    chunk: dict,
    in_think_tag: bool,
    accumulated_tool_calls: dict,
) -> Tuple[List[Dict[str, Any]], bool, int]:
    emitted: List[Dict[str, Any]] = []
    chars_emitted = 0
    choices = chunk.get("choices", [])
    if not choices:
        return emitted, in_think_tag, chars_emitted

    delta = choices[0].get("delta", {})
    if delta.get("reasoning_content"):
        emitted.append({"type": "thought", "delta": delta["reasoning_content"]})

    if delta.get("content"):
        raw_c = delta["content"]
        chars_emitted += len(raw_c)
        text_deltas, in_think_tag = _parse_stream_text_deltas(raw_c, in_think_tag)
        emitted.extend(text_deltas)

    if "tool_calls" in delta:
        _accumulate_stream_tool_calls(delta["tool_calls"], accumulated_tool_calls)

    return emitted, in_think_tag, chars_emitted


async def _consume_streaming_response(
    resp: aiohttp.ClientResponse,
    default_model: str,
    provider: str,
) -> AsyncGenerator[Dict[str, Any], None]:
    accumulated_tool_calls: Dict[int, Dict[str, Any]] = {}
    in_think_tag = False
    received_done = False
    emitted_content_chars = 0

    async for line in resp.content:
        line_str = line.decode("utf-8", errors="replace").strip()
        if not line_str or line_str.startswith(":"):
            continue
        if line_str.startswith("data: "):
            data_str = line_str[6:].strip()
            if data_str == "[DONE]":
                received_done = True
                break
            try:
                chunk = json.loads(data_str)
                choices = chunk.get("choices", [])
                if choices and choices[0].get("finish_reason") == "length":
                    logger.warning(
                        f"⚠️ [Streaming Truncado] Modelo '{default_model}' en proveedor '{provider}' alcanzó el límite de tokens (finish_reason='length')."
                    )

                deltas, in_think_tag, chars = _process_stream_chunk_deltas(chunk, in_think_tag, accumulated_tool_calls)
                emitted_content_chars += chars
                for d in deltas:
                    yield d
            except Exception:
                continue

    if not received_done and emitted_content_chars == 0 and not accumulated_tool_calls:
        raise RuntimeError(f"Stream SSE de {provider} finalizó abruptamente sin [DONE] ni contenido emitido")
    if accumulated_tool_calls:
        yield {"type": "tool_calls", "tool_calls": list(accumulated_tool_calls.values())}


async def _yield_non_streaming_fallback(fallback_res: Dict[str, Any]) -> AsyncGenerator[Dict[str, Any], None]:
    msg = fallback_res["choices"][0]["message"]
    if tool_calls := msg.get("tool_calls"):
        yield {"type": "tool_calls", "tool_calls": tool_calls}
        return

    thought, clean_c = extract_thought_and_content(msg.get("content", ""))
    if thought:
        yield {"type": "thought", "delta": thought}
    if clean_c:
        yield {"type": "content", "delta": clean_c}


class HybridInferenceEngine:
    def __init__(self):
        self.primary_provider = config.PRIMARY_PROVIDER.lower()
        self.fallback_providers = [p.strip().lower() for p in config.FALLBACK_PROVIDERS if p.strip()]
        self.active_provider_info: Dict[str, Any] = {}
        self._cooldown_until: Dict[str, float] = {}
        self._http_session: Optional[aiohttp.ClientSession] = None
        self._http_loop: Optional[asyncio.AbstractEventLoop] = None
        try:
            from compactor import OrionVerbatimCompactor

            self._compactor = OrionVerbatimCompactor()
        except Exception as e:
            logger.warning(f"No se pudo inicializar OrionVerbatimCompactor: {e}")
            self._compactor = None

    async def _get_http_session(self) -> aiohttp.ClientSession:
        """Retorna el pool persistente de conexiones HTTP vinculado al event loop activo."""
        loop = asyncio.get_running_loop()
        if self._http_session is None or self._http_session.closed or self._http_loop is not loop:
            connector = aiohttp.TCPConnector(limit=64, ttl_dns_cache=300, keepalive_timeout=60.0)
            self._http_session = aiohttp.ClientSession(connector=connector)
            self._http_loop = loop
        return self._http_session

    async def close(self) -> None:
        """Cierra limpiamente la sesión HTTP compartida del motor de inferencia."""
        if self._http_session is not None and not self._http_session.closed:
            await self._http_session.close()
        self._http_session = None
        self._http_loop = None

    def _get_provider_config(self, provider_name: str, requested_model: Optional[str] = None) -> Dict[str, Any]:
        p = provider_name.lower()
        active_info = getattr(self, "active_provider_info", None) or {}
        active_m = active_info.get("model") if active_info.get("provider") == p else None
        model_to_use = requested_model or (active_m if getattr(self, "primary_provider", "").lower() == p else None)

        if p == "deepseek":
            return {
                "base_url": config.DEEPSEEK_BASE_URL.rstrip("/"),
                "api_key": os.getenv("DEEPSEEK_API_KEY", config.DEEPSEEK_API_KEY),
                "default_model": model_to_use or "deepseek-chat",
                "type": "openai",
            }
        elif p == "gemini":
            return {
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                "api_key": os.getenv("GEMINI_API_KEY", config.GEMINI_API_KEY),
                "default_model": model_to_use or "gemini-2.0-flash",
                "type": "openai",
            }
        elif p == "groq":
            return {
                "base_url": config.GROQ_BASE_URL.rstrip("/"),
                "api_key": os.getenv("GROQ_API_KEY", config.GROQ_API_KEY),
                "default_model": model_to_use or "qwen/qwen3.8-27b",
                "type": "openai",
            }
        elif p == "omniroute":
            target_model = model_to_use or config.PRIMARY_MODEL or "antigravity/gemini-3.8-flash-tiered"
            _, target_model = normalize_model_name(target_model)
            if not any(
                target_model.startswith(pref) for pref in ("antigravity/", "mcode/", "no-think/", "veo", "auto/")
            ):
                logger.warning(
                    f"⚠️ Modelo '{target_model}' no es compatible con OmniRoute. Sanitizando a 'antigravity/gemini-3.8-flash-tiered'."
                )
                target_model = "antigravity/gemini-3.8-flash-tiered"
            return {
                "base_url": config.OMNIROUTE_BASE_URL.rstrip("/"),
                "api_key": os.getenv("OMNIROUTE_API_KEY", config.OMNIROUTE_API_KEY) or "omniroute-internal",
                "default_model": target_model,
                "type": "omniroute",
            }
        elif p == "openai":
            return {
                "base_url": config.OPENAI_BASE_URL.rstrip("/"),
                "api_key": os.getenv("OPENAI_API_KEY", config.OPENAI_API_KEY),
                "default_model": model_to_use or "gpt-4o-mini",
                "type": "openai",
            }
        elif p == "openrouter":
            is_valid_openrouter_model = (
                config.PRIMARY_MODEL
                and "/" in config.PRIMARY_MODEL
                and not config.PRIMARY_MODEL.startswith("auto/")
                and not config.PRIMARY_MODEL.startswith("antigravity/")
            )
            return {
                "base_url": config.OPENROUTER_BASE_URL.rstrip("/"),
                "api_key": os.getenv("OPENROUTER_API_KEY", config.OPENROUTER_API_KEY),
                "default_model": model_to_use
                or (
                    config.PRIMARY_MODEL
                    if is_valid_openrouter_model
                    else "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free"
                ),
                "type": "openai",
            }
        elif p in ("claude", "anthropic"):
            return {
                "base_url": getattr(config, "CLAUDE_BASE_URL", "https://claudeapikey.dev/v1").rstrip("/"),
                "api_key": os.getenv("CLAUDE_API_KEY", getattr(config, "CLAUDE_API_KEY", "")),
                "default_model": model_to_use or getattr(config, "CLAUDE_CRITIC_MODEL", "claude-sonnet-5.5"),
                "type": "openai",
            }
        else:
            return {
                "base_url": config.OMNIROUTE_BASE_URL.rstrip("/"),
                "api_key": config.OMNIROUTE_API_KEY,
                "default_model": model_to_use or config.PRIMARY_MODEL,
                "type": "openai",
            }

    def _get_cloud_timeout_seconds(self, has_vision: bool = False, model: str = "") -> float:
        """Retorna el timeout para proveedores cloud: 50s si incluye visión, 45s para tiered/thinking, o base."""
        if has_vision:
            vision_base = float(getattr(config, "INFERENCE_VISION_TIMEOUT_SECONDS", 50.0))
            if any(k in (model or "").lower() for k in ("tiered", "thinking", "reasoning", "pro-low", "opus")):
                return max(vision_base, 50.0)
            return vision_base
        base_timeout = float(getattr(config, "INFERENCE_CLOUD_TIMEOUT_SECONDS", 35.0))
        if any(k in (model or "").lower() for k in ("tiered", "thinking", "reasoning", "pro-low", "opus")):
            return max(base_timeout, 45.0)
        return base_timeout

    def _get_call_chain(self) -> List[str]:
        chain = [self.primary_provider]
        fallbacks = getattr(config, "FALLBACK_PROVIDERS", None) or ["claude", "groq", "openrouter", "deepseek"]
        cloud_fallbacks = [p for p in fallbacks if p.lower() != "local"]
        if getattr(config, "CLAUDE_API_KEY", "") and "claude" not in cloud_fallbacks and "claude" not in chain:
            cloud_fallbacks.insert(0, "claude")
        if config.GROQ_API_KEY and "groq" not in cloud_fallbacks and "groq" not in chain:
            cloud_fallbacks.append("groq")
        if config.OPENROUTER_API_KEY and "openrouter" not in cloud_fallbacks and "openrouter" not in chain:
            cloud_fallbacks.append("openrouter")

        for fb in cloud_fallbacks:
            if fb not in chain:
                chain.append(fb)

        return chain

    def _record_cooldown(self, provider: str, seconds: float = 30.0) -> None:
        if not hasattr(self, "_cooldown_until") or self._cooldown_until is None:
            self._cooldown_until = {}
        self._cooldown_until[provider.lower()] = time.monotonic() + seconds

    def _resolve_chain(self, forced_provider: Optional[str], strict_provider: bool = False) -> List[str]:
        if forced_provider:
            fp = forced_provider.lower()
            if strict_provider:
                return [fp]
            chain = [fp] + [p for p in self._get_call_chain() if p != fp]
        else:
            chain = self._get_call_chain()

        cooldowns = getattr(self, "_cooldown_until", None) or {}
        now = time.monotonic()
        active = [p for p in chain if now >= cooldowns.get(p, 0.0)]
        return active if active else chain

    def strip_multimodal_for_text_provider(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Convierte mensajes multimodales con bloques image_url a texto puro para proveedores
        que no soportan visión (ej: local llama-server, deepseek, groq).
        Evita errores 500 'image input is not supported' y 413 por desborde de carga.
        """
        text_only_messages = []
        for msg in messages:
            content = msg.get("content")
            if isinstance(content, list):
                text_parts = []
                img_count = 0
                for part in content:
                    if isinstance(part, dict):
                        if part.get("type") == "text":
                            if t := part.get("text", ""):
                                text_parts.append(t)
                        elif part.get("type") == "image_url":
                            img_count += 1
                    elif isinstance(part, str):
                        text_parts.append(part)
                combined_text = " ".join(text_parts).strip()
                if img_count > 0:
                    combined_text += f"\n[Nota del sistema: En este turno el usuario adjuntó {img_count} imagen(es), pero este motor procesa exclusivamente texto.]"
                new_msg = dict(msg)
                new_msg["content"] = combined_text
                text_only_messages.append(new_msg)
            else:
                text_only_messages.append(msg)
        return text_only_messages

    def sanitize_messages_for_api(self, messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Sanea el historial de mensajes para cumplir estrictamente con los esquemas de OpenAI / Gemini:
        1. Asegura que el mensaje 'system' esté al principio.
        2. Valida bloques assistant(tool_calls) -> tool:
           - Si un assistant tiene tool_calls, verifica que todos los tool_call_id tengan un mensaje tool correspondiente.
           - Si falta algún tool response, remueve tool_calls del assistant y convierte en mensaje plano.
        3. Elimina mensajes tool huérfanos sin llamada previa.
        4. Compacta respuestas de herramientas muy largas del pasado (>1200 chars).
        """
        if not messages:
            return []

        system_msgs = [m for m in messages if m.get("role") == "system"]
        raw_msgs = [m for m in messages if m.get("role") != "system"]

        sanitized = []
        i = 0
        n = len(raw_msgs)

        while i < n:
            m = raw_msgs[i]
            role = m.get("role")

            if role == "assistant":
                tool_calls = m.get("tool_calls")
                if tool_calls and isinstance(tool_calls, list):
                    emitted, next_i = _process_assistant_turn_with_tools(m, raw_msgs, i, n)
                    sanitized.extend(emitted)
                    i = next_i
                    continue
                sanitized.append(_clean_msg_dict(m))
            elif role != "tool":
                sanitized.append(_clean_msg_dict(m))
            i += 1
        result = _merge_system_messages(system_msgs)
        result.extend(sanitized)
        return result

    def _record_langfuse_trace(
        self,
        provider: str,
        default_model: str,
        target_msgs: List[Dict[str, Any]],
        result: Any,
        latency: float,
    ) -> None:
        try:
            from telemetry.langfuse_tracer import LangfuseTracer

            if not hasattr(self, "_langfuse_tracer"):
                self._langfuse_tracer = LangfuseTracer()
            output_text = ""
            if isinstance(result, dict) and "choices" in result and result["choices"]:
                output_text = result["choices"][0].get("message", {}).get("content", "") or ""
            self._langfuse_tracer.trace_generation(
                name=f"{provider}:{default_model}",
                model=default_model,
                input_messages=target_msgs,
                output_text=output_text,
                latency=latency,
            )
        except Exception as _lf_err:
            logger.debug(f"Aviso Langfuse en inference: {_lf_err}")

    async def _attempt_emergency_recovery(
        self,
        clean_messages: List[Dict[str, Any]],
        provider: str,
        prov_cfg: Dict[str, Any],
        tools: Optional[List[Dict[str, Any]]],
        temperature: Optional[float],
        max_tokens: Optional[int],
        attempt: int,
    ) -> Optional[Dict[str, Any]]:
        emergency_msgs = _build_emergency_messages(clean_messages)
        if not emergency_msgs:
            return None

        logger.info(f"🔄 [Auto-Recuperación] Reintentando '{provider}' con contexto condensado de emergencia...")
        rec_span = telemetry.start_span(
            "llm",
            f"{provider}/{prov_cfg['default_model']}",
            provider=provider,
            model=prov_cfg["default_model"],
            attempt=attempt,
            recovery=True,
        )
        try:
            rec_max_toks = (
                min(max_tokens or config.MAX_TOKENS, 4096) if provider == "groq" else (max_tokens or config.MAX_TOKENS)
            )
            eff_temp = config.TEMPERATURE if temperature is None else temperature
            res = await self._call_openai_compatible(
                base_url=prov_cfg["base_url"],
                api_key=prov_cfg["api_key"],
                model=prov_cfg["default_model"],
                messages=emergency_msgs,
                tools=tools,
                temperature=eff_temp,
                max_tokens=rec_max_toks,
            )
            res = await self._auto_continue_truncated_completion(
                result=res,
                prov_cfg=prov_cfg,
                clean_messages=emergency_msgs,
                temperature=eff_temp,
                max_tokens=rec_max_toks,
            )
            logger.info(f"✅ [Inferencia Auto-Recuperación Éxito] Proveedor: {provider}")
            rec_span.set(**_usage_attrs(res))
            rec_span.end()
            return res
        except Exception as rec_err:
            rec_span.end(error=rec_err)
            raise rec_err

    async def _auto_continue_truncated_completion(
        self,
        result: Dict[str, Any],
        prov_cfg: Dict[str, Any],
        clean_messages: List[Dict[str, Any]],
        temperature: float,
        max_tokens: int,
        max_hops: int = 3,
    ) -> Dict[str, Any]:
        """
        Detecta si la respuesta fue truncada por límite de tokens (finish_reason == 'length').
        Si es así, encadena llamadas de continuación automáticamente uniendo los fragmentos
        con '---SPLIT---' para que Discord los envíe en seguidilla sin respuestas mutiladas.
        """
        choices = result.get("choices")
        if not choices or not isinstance(choices, list):
            return result

        first_choice = choices[0]
        if not isinstance(first_choice, dict):
            return result

        if first_choice.get("message", {}).get("tool_calls"):
            return result

        finish_reason = first_choice.get("finish_reason")
        if finish_reason != "length":
            return result

        initial_content = first_choice.get("message", {}).get("content") or ""
        if not initial_content or not isinstance(initial_content, str):
            return result

        initial_content = initial_content.replace(
            "\n\n*(Respuesta truncada por límite de tokens del modelo)*", ""
        ).rstrip()

        logger.info(
            f"🔄 [Auto-Continuation] Detectado finish_reason='length' en '{prov_cfg.get('default_model')}'. "
            f"Iniciando encadenamiento de continuación (hasta {max_hops} saltos)..."
        )

        accumulated_chunks = [initial_content]
        current_text = initial_content
        continuation_history = list(clean_messages)

        continuation_prompt = (
            "Continúa exactamente donde te quedaste, sin repetir nada de lo anterior ni añadir "
            "introducciones, saludos o confirmaciones. Prosigue de inmediato con el resto del contenido:"
        )

        for hop in range(1, max_hops + 1):
            hop_messages = [
                *continuation_history,
                {"role": "assistant", "content": current_text},
                {"role": "user", "content": continuation_prompt},
            ]

            try:
                logger.info(f"⏩ [Auto-Continuation] Ejecutando salto de continuación {hop}/{max_hops}...")
                hop_res = await self._call_openai_compatible(
                    base_url=prov_cfg["base_url"],
                    api_key=prov_cfg["api_key"],
                    model=prov_cfg["default_model"],
                    messages=hop_messages,
                    tools=None,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )

                hop_choices = hop_res.get("choices", [])
                if not hop_choices or not isinstance(hop_choices, list):
                    break
                hop_choice = hop_choices[0]
                hop_content = hop_choice.get("message", {}).get("content") or ""
                hop_finish = hop_choice.get("finish_reason")

                if not hop_content or not hop_content.strip():
                    logger.info("ℹ️ [Auto-Continuation] Salto devolvió contenido vacío. Deteniendo encadenamiento.")
                    break

                clean_hop = hop_content.replace(
                    "\n\n*(Respuesta truncada por límite de tokens del modelo)*", ""
                ).strip()
                clean_hop = re.sub(
                    r"^(?:Claro, continuando|Continuando con lo anterior|Continuación|Continuando):\s*",
                    "",
                    clean_hop,
                    flags=re.IGNORECASE,
                )

                accumulated_chunks.append(clean_hop)
                current_text = clean_hop
                finish_reason = hop_finish

                if hop_finish != "length":
                    logger.info(
                        f"✅ [Auto-Continuation] Finalización natural alcanzada en salto {hop} (finish_reason='{hop_finish}')."
                    )
                    break
            except Exception as hop_err:
                logger.warning(
                    f"⚠️ [Auto-Continuation] Falló salto {hop}: {hop_err}. Conservando fragmentos acumulados."
                )
                break

        full_content = "\n\n---SPLIT---\n\n".join(accumulated_chunks)
        first_choice["message"]["content"] = full_content
        first_choice["finish_reason"] = finish_reason if finish_reason != "length" else "stop"

        logger.info(
            f"🎉 [Auto-Continuation Completada] Total fragmentos encadenados: {len(accumulated_chunks)} | "
            f"Longitud total: {len(full_content)} caracteres."
        )
        return result

    async def chat_completion(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        forced_provider: Optional[str] = None,
        *,
        strict_provider: bool = False,
        allow_emergency_recovery: bool = True,
        timeout_override: Optional[float] = None,
        requested_model: Optional[str] = None,
        model_provider: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Ejecuta una llamada de completación con fallback automático en cascada y auto-recuperación ante límites de contexto / 400."""
        chain = self._resolve_chain(forced_provider, strict_provider=strict_provider)

        messages = _try_compact_messages(getattr(self, "_compactor", None), messages)
        clean_messages = self.sanitize_messages_for_api(messages)
        last_error = None
        failed_providers = []
        attempt = 0
        prev_failed: Optional[str] = None
        eff_temp = config.TEMPERATURE if temperature is None else temperature

        for provider in chain:
            scoped_model = requested_model if (model_provider and provider == model_provider.lower()) else None
            prov_cfg = self._get_provider_config(provider, requested_model=scoped_model)
            if prov_cfg["type"] != "omniroute" and not prov_cfg["api_key"]:
                continue

            attempt += 1
            llm_span = telemetry.start_span(
                "llm",
                f"{provider}/{prov_cfg['default_model']}",
                provider=provider,
                model=prov_cfg["default_model"],
                attempt=attempt,
                fallback_from=prev_failed,
                tools=len(tools) if tools else None,
            )
            try:
                start_t = time.perf_counter()
                logger.info(
                    f"🚀 [Inferencia] Intentando proveedor '{provider}' con modelo '{prov_cfg['default_model']}'..."
                )
                target_msgs, p_tools, p_max_toks = _prepare_provider_call_args(
                    clean_messages, provider, prov_cfg, max_tokens, tools, self.strip_multimodal_for_text_provider
                )
                result = await self._call_openai_compatible(
                    base_url=prov_cfg["base_url"],
                    api_key=prov_cfg["api_key"],
                    model=prov_cfg["default_model"],
                    messages=target_msgs,
                    tools=p_tools,
                    temperature=eff_temp,
                    max_tokens=p_max_toks,
                    timeout_override=timeout_override,
                )

                result = await self._auto_continue_truncated_completion(
                    result=result,
                    prov_cfg=prov_cfg,
                    clean_messages=target_msgs,
                    temperature=eff_temp,
                    max_tokens=p_max_toks,
                )

                latency = time.perf_counter() - start_t
                logger.info(f"✅ [Inferencia Éxito] Proveedor: {provider} | Latencia: {latency:.2f}s")
                llm_span.set(**_usage_attrs(result))
                llm_span.end()
                self._record_langfuse_trace(provider, prov_cfg["default_model"], target_msgs, result, latency)

                provider_info = {
                    "provider": provider,
                    "model": prov_cfg["default_model"],
                    "latency": latency,
                }
                if not forced_provider and not model_provider:
                    self.active_provider_info = provider_info
                if isinstance(result, dict):
                    result["_provider_info"] = provider_info
                return result
            except Exception as e:
                err_str = str(e)
                logger.warning(f"⚠️ [Fallo Proveedor: {provider}]: {err_str}.")
                failed_providers.append(f"{provider}: {err_str[:120]}")
                llm_span.end(error=e)
                prev_failed = provider

                if _is_rate_limit_error(err_str):
                    self._record_cooldown(provider, 30.0)

                if strict_provider:
                    raise e

                if _should_purge_multimodal(err_str):
                    logger.info("🧹 [Fallback Multimodal] Eliminando adjuntos de imagen...")
                    clean_messages = self.strip_multimodal_for_text_provider(clean_messages)

                if allow_emergency_recovery and not _is_rate_limit_error(err_str) and _is_context_limit_error(err_str):
                    try:
                        rec_res = await self._attempt_emergency_recovery(
                            clean_messages, provider, prov_cfg, tools, temperature, max_tokens, attempt
                        )
                        if rec_res is not None:
                            return rec_res
                    except Exception as rec_err:
                        logger.warning(f"⚠️ Auto-recuperación falló en '{provider}': {rec_err}")
                        failed_providers.append(f"{provider}(recup): {str(rec_err)[:100]}")

                last_error = e

        detail_str = " | ".join(failed_providers) if failed_providers else str(last_error)
        raise RuntimeError(f"Todos los proveedores de inferencia fallaron. Detalle: [{detail_str}]")

    def _validate_completion_response(self, data: Any, url: str) -> Dict[str, Any]:
        """Valida que la respuesta contenga choices válidos o mapea formatos alternativos (Gemini candidates)."""
        if not isinstance(data, dict):
            raise RuntimeError(f"Respuesta no es un diccionario JSON desde {url}: {str(data)[:200]}")

        if "error" in data:
            err = data["error"]
            err_msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise RuntimeError(f"API Error desde {url}: {err_msg}")

        # Si la API devolvió formato Gemini REST nativo (candidates)
        if "candidates" in data and "choices" not in data:
            data["choices"] = _convert_gemini_candidates(data.get("candidates", []))

        raw_choices = data.get("choices")
        if not isinstance(raw_choices, list) or len(raw_choices) == 0:
            raise RuntimeError(f"Respuesta inválida sin 'choices' desde {url}: {str(data)[:200]}")

        first_choice = raw_choices[0]
        if isinstance(first_choice, dict):
            _normalize_first_choice(first_choice, data.get("model", url), url)

        _log_prompt_caching_usage(data.get("usage"))
        return data

    async def _call_openai_compatible(
        self,
        base_url: str,
        api_key: str,
        model: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        timeout_override: Optional[float] = None,
    ) -> Dict[str, Any]:
        url, headers, payload = _build_openai_request_payload(
            base_url, api_key, model, messages, tools, temperature, max_tokens
        )

        has_vision = any(
            isinstance(m.get("content"), list)
            and any(isinstance(p, dict) and p.get("type") == "image_url" for p in (m.get("content") or []))
            for m in messages
        )
        if timeout_override is not None:
            timeout_sec = timeout_override
        else:
            timeout_sec = self._get_cloud_timeout_seconds(has_vision=has_vision, model=model)
        client_timeout = aiohttp.ClientTimeout(total=timeout_sec, connect=5.0, sock_read=timeout_sec)
        max_retries = 1

        for _attempt in range(max_retries):
            session = await self._get_http_session()
            try:
                res = await _execute_cloud_openai_call(
                    session=session,
                    url=url,
                    headers=headers,
                    payload=payload,
                    client_timeout=client_timeout,
                    model=model,
                    validate_fn=self._validate_completion_response,
                )
                if res is not None:
                    return res
            except (aiohttp.ClientError, asyncio.TimeoutError) as net_err:
                raise net_err

        raise RuntimeError(f"Fallo al obtener respuesta de {url} tras {max_retries} intentos")

    async def stream_chat_completion(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        forced_provider: Optional[str] = None,
        *,
        requested_model: Optional[str] = None,
        model_provider: Optional[str] = None,
        stream_timeout: float = 90.0,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Streaming asíncrono de tokens, razonamiento y tool_calls."""
        chain = self._resolve_chain(forced_provider, strict_provider=False)
        clean_messages = self.sanitize_messages_for_api(messages)

        for provider in chain:
            scoped_model = requested_model if (model_provider and provider == model_provider.lower()) else None
            prov_cfg = self._get_provider_config(provider, requested_model=scoped_model)
            if prov_cfg["type"] != "omniroute" and not prov_cfg["api_key"]:
                continue

            try:
                url, headers, payload = _build_streaming_payload(
                    provider,
                    prov_cfg,
                    clean_messages,
                    max_tokens,
                    temperature,
                    tools,
                    self.strip_multimodal_for_text_provider,
                )
                req_timeout = aiohttp.ClientTimeout(total=None, connect=5.0, sock_read=stream_timeout)
                session = await self._get_http_session()
                async with session.post(url, headers=headers, json=payload, timeout=req_timeout) as resp:
                    if resp.status != 200:
                        text = await resp.text()
                        if resp.status == 429:
                            self._record_cooldown(provider, 30.0)
                        raise RuntimeError(f"HTTP {resp.status} streaming en {provider}: {text[:150]}")

                    if not forced_provider and not model_provider:
                        self.active_provider_info = {"provider": provider, "model": prov_cfg["default_model"]}
                    async for item in _consume_streaming_response(resp, prov_cfg["default_model"], provider):
                        yield item
                    return
            except Exception as e:
                if _is_rate_limit_error(str(e)):
                    self._record_cooldown(provider, 30.0)
                logger.warning(f"⚠️ [Fallo Streaming Proveedor: {provider}]: {e}. Intentando fallback...")

        fallback_res = await self.chat_completion(
            messages,
            tools,
            temperature,
            max_tokens,
            forced_provider=forced_provider,
            requested_model=requested_model,
            model_provider=model_provider,
            timeout_override=stream_timeout,
        )
        async for item in _yield_non_streaming_fallback(fallback_res):
            yield item


# Instancia global del motor de inferencia


engine = HybridInferenceEngine()
