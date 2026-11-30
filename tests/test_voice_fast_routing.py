import asyncio
import inspect
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class _FakeResponse:
    def __init__(self, status=200, json_data=None, text_data="", sse_lines=None):
        self.status = status
        self._json = json_data or {}
        self._text = text_data
        self.content = self._iter_lines(sse_lines or [])

    async def _iter_lines(self, lines):
        for line in lines:
            yield line

    async def json(self):
        return self._json

    async def text(self):
        return self._text

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


def _make_voice_channel(members=None, name="La Pecerita", cid=1016583014056218734):
    ch = MagicMock()
    ch.id = cid
    ch.name = name
    ch.members = list(members or [])
    return ch


def test_voice_engine_defaults_and_semantic_routing(monkeypatch):
    import config
    from cogs.voice import GuildVoiceManager
    from inference import SemanticRouter, engine

    monkeypatch.delenv("VOICE_ENGINE_DEFAULT", raising=False)
    monkeypatch.setattr(config, "load_dotenv", lambda *args, **kwargs: False)
    reloaded = config.reload_voice_config()

    assert config.VOICE_ENGINE_DEFAULT == "classic"
    assert reloaded["engine"] == "classic"
    assert getattr(config, "VOICE_FAST_MODEL", "") == "openai/gpt-oss-20b"

    bot = MagicMock()
    mgr = GuildVoiceManager(guild_id=12345, bot=bot)
    assert mgr.voice_engine == "classic"

    router = SemanticRouter()
    monkeypatch.setattr(config, "GROQ_API_KEY", "gsk-test-key")
    monkeypatch.setattr(config, "PRIMARY_PROVIDER", "omniroute")
    monkeypatch.setattr(config, "PRIMARY_MODEL", "antigravity/gemini-3.8-flash-tiered")
    monkeypatch.setattr(engine, "primary_provider", "omniroute", raising=False)
    monkeypatch.setattr(
        engine,
        "active_provider_info",
        {"provider": "claude", "model": "claude-sonnet-5.5"},
        raising=False,
    )
    monkeypatch.setattr(engine, "_cooldown_until", {}, raising=False)

    # Texto normal para creador sigue en primary
    text_route = router.route("hola", perm_level=0)
    assert text_route["tier"] == "primary"
    assert text_route["model"] == config.PRIMARY_MODEL

    # Voz casual va a Groq con VOICE_FAST_MODEL
    voice_casual = router.route("hola", perm_level=0, voice_mode=True, has_images=False)
    assert voice_casual["tier"] == "fast"
    assert voice_casual["provider"] == "groq"
    assert voice_casual["model"] == config.VOICE_FAST_MODEL

    # Palabra genérica "tiempo" en frase casual sigue en tier rápido
    voice_casual_tiempo = router.route("qué tal el tiempo libre hoy", perm_level=0, voice_mode=True, has_images=False)
    assert voice_casual_tiempo["tier"] == "fast"
    assert voice_casual_tiempo["provider"] == "groq"

    # Intenciones de acción explícita, deep o visión escalan a primary
    for action_query in (
        "búscame en internet qué pasó hoy",
        "anota en Obsidian una nota",
        "recuérdame en 10 minutos llamar",
        "explica la arquitectura del sistema",
    ):
        escalated = router.route(action_query, perm_level=0, voice_mode=True, has_images=False)
        assert escalated["tier"] == "primary", action_query
        assert escalated["provider"] == "omniroute"

    vision_route = router.route("hola", perm_level=0, voice_mode=True, has_images=True)
    assert vision_route["tier"] == "primary"

    # Manual !model override (no omniroute/groq/auto) se respeta siempre
    monkeypatch.setattr(engine, "primary_provider", "claude", raising=False)
    manual_route = router.route("hola", perm_level=0, voice_mode=True, has_images=False)
    assert manual_route["tier"] == "primary"
    assert manual_route["provider"] == "claude"


@pytest.mark.asyncio
async def test_prepare_agent_history_tools_locking_and_compact_voice_context(monkeypatch):
    import config
    import orion_bot
    from voice_engine.text_filters import build_compact_voice_system_prompt

    prompt_guest = build_compact_voice_system_prompt(
        "sensual_salome", user_name="Carlos", compact=True, is_creator=False
    )
    assert "tu creador" not in prompt_guest.lower()
    prompt_creator_full = build_compact_voice_system_prompt(
        "sensual_salome", user_name="Nero", compact=False, is_creator=True
    )
    assert "meloso" in prompt_creator_full.lower()
    assert "creador" in prompt_creator_full.lower()

    human = MagicMock()
    human.bot = False
    human.display_name = "Nero"
    vc = MagicMock()
    vc.is_connected.return_value = True
    vc.is_listening.return_value = True
    vc.channel = _make_voice_channel(members=[human])
    guild = MagicMock()
    guild.id = 999
    guild.name = "Pecerita Server"
    guild.voice_client = vc
    ch = MagicMock()
    ch.id = 777001
    ch.name = "general"
    ch.guild = guild

    orion_bot.channel_histories.clear()
    load_limits = []

    def fake_load_turns(channel_id, limit=16, render_user=None):
        load_limits.append(limit)
        return [
            {"role": "user", "content": "u1"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "a2"},
            {"role": "user", "content": "u3"},
            {"role": "assistant", "content": "a3"},
        ]

    monkeypatch.setattr(orion_bot, "load_recent_channel_turns", fake_load_turns)
    monkeypatch.setattr(orion_bot, "save_channel_turn", lambda *a, **kw: None)
    monkeypatch.setattr(orion_bot, "get_user_permission_level", lambda uid: 0)
    monkeypatch.setattr(orion_bot, "is_user_blocked", lambda uid: False)
    monkeypatch.setattr(orion_bot, "load_known_user_identities", dict)
    monkeypatch.setattr(orion_bot, "get_user_learned_memories", lambda *a: "Mem personal extensa" * 20)
    monkeypatch.setattr(orion_bot, "get_user_relationship_directive", lambda *a: "Trato directo con Nero.")

    tool_calls_spy = []

    def spy_retrieve(query, perm_level=0, top_k=6, voice_mode=False):
        tool_calls_spy.append((query, perm_level, top_k, voice_mode))
        return [{"type": "function", "function": {"name": "web_search", "description": "web", "parameters": {}}}]

    monkeypatch.setattr(orion_bot, "retrieve_relevant_tools", spy_retrieve)

    # Cold start voice casual -> carga profunda limit=16, conserva active_history[1], sin tools, bloque dinámico < 2000
    active_hist, perm_entry, saved_hist, tools, _ = await orion_bot._prepare_agent_history_and_tools(
        channel=ch,
        user_message="hola cómo estás?",
        user_name="Nero",
        user_id=orion_bot.CREATOR_SNOWFLAKE_ID,
        perm_level=0,
        effective_provider="groq",
        route_info={"tier": "fast", "provider": "groq", "model": config.VOICE_FAST_MODEL},
        image_urls=None,
        recent_channel_context="",
        oci_rag_context="",
        voice_mode=True,
        is_casual_voice=True,
        voice_preset="sensual_alvaro",
    )

    assert load_limits == [16]
    assert "--- METADATOS Y CONTEXTO ---" in active_hist[1]["content"]
    assert len(active_hist[1]["content"]) < 2000
    assert "[FECHA Y HORA]" in active_hist[1]["content"]
    assert "MOTOR" in active_hist[1]["content"]
    assert "Estado de Voz en Vivo" in active_hist[1]["content"]
    assert "hola cómo estás?" in perm_entry["content"]
    assert "[🎙️ Intervenciones" not in perm_entry["content"]
    assert tools is None
    assert tool_calls_spy == []

    # Acción explícita por voz -> llama retrieve_relevant_tools con voice_mode=True
    _, _, _, action_tools, _ = await orion_bot._prepare_agent_history_and_tools(
        channel=ch,
        user_message="búscame en internet qué pasó hoy",
        user_name="Nero",
        user_id=orion_bot.CREATOR_SNOWFLAKE_ID,
        perm_level=0,
        effective_provider="omniroute",
        route_info={"tier": "primary", "provider": "omniroute", "model": config.PRIMARY_MODEL},
        image_urls=None,
        recent_channel_context="",
        oci_rag_context="",
        voice_mode=True,
        is_casual_voice=False,
        voice_preset="normal",
    )
    assert action_tools is not None
    assert tool_calls_spy and tool_calls_spy[0][3] is True

    # Concurrencia con _get_user_turn_lock sin deadlock + conservación de channel_histories bajo _get_channel_history_lock
    orion_bot.channel_histories[ch.id] = [
        {"role": "system", "content": "s0"},
        {"role": "system", "content": "s1"},
        *[{"role": "user", "content": f"msg{i}"} for i in range(14)],
    ]
    with (
        patch.object(orion_bot, "_fetch_oci_auto_rag", new=AsyncMock(return_value="")) as mock_rag,
        patch.object(
            orion_bot.engine,
            "chat_completion",
            new=AsyncMock(return_value={"choices": [{"message": {"content": "Todo bien por acá."}}]}),
        ),
        patch.object(
            orion_bot.router,
            "route",
            return_value={"tier": "primary", "provider": "omniroute", "model": config.PRIMARY_MODEL},
        ),
    ):
        async with orion_bot._get_user_turn_lock(ch.id, orion_bot.CREATOR_SNOWFLAKE_ID):
            res = await asyncio.wait_for(
                orion_bot._run_agent_loop_body(
                    channel=ch,
                    user_message="hola",
                    user_name="Nero",
                    user_id=orion_bot.CREATOR_SNOWFLAKE_ID,
                    voice_mode=True,
                    voice_preset="sensual_alvaro",
                ),
                timeout=2.0,
            )
        assert "Todo bien" in res
        # Casual voice (incluso en failover a omniroute cuando Groq en cooldown) NO llama _fetch_oci_auto_rag y conserva historia >=16
        mock_rag.assert_not_awaited()
        assert len(orion_bot.channel_histories[ch.id]) >= 16

    # Voice action en Nivel 0 sí consulta _fetch_oci_auto_rag y reenvía voice_preset
    captured_presets = []
    orig_builder = orion_bot.get_static_base_prompt

    def spy_static(**kwargs):
        captured_presets.append(kwargs.get("preset_key"))
        return orig_builder(**kwargs)

    with (
        patch.object(orion_bot, "_fetch_oci_auto_rag", new=AsyncMock(return_value="• Nota previa")) as mock_rag_action,
        patch.object(orion_bot, "get_static_base_prompt", side_effect=spy_static),
        patch.object(
            orion_bot.engine,
            "chat_completion",
            new=AsyncMock(return_value={"choices": [{"message": {"content": "Revisé tu vault."}}]}),
        ),
    ):
        await orion_bot._run_agent_loop_body(
            channel=ch,
            user_message="revisa mi vault de obsidian sobre voces",
            user_name="Nero",
            user_id=orion_bot.CREATOR_SNOWFLAKE_ID,
            voice_mode=True,
            voice_preset="sensual_alvaro",
        )
        mock_rag_action.assert_awaited_once()
        assert "sensual_alvaro" in captured_presets


@pytest.mark.asyncio
async def test_build_openai_payload_temperature_and_groq_caps():
    import inference

    assert hasattr(inference, "_build_openai_payload")
    _, _, payload_groq = inference._build_openai_payload(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="gsk-test",
        model="openai/gpt-oss-20b",
        messages=[{"role": "user", "content": "hola"}],
        tools=None,
        temperature=0.0,
        max_tokens=8192,
        stream=True,
    )
    assert payload_groq["temperature"] == 0.0
    assert payload_groq["max_tokens"] <= 4096
    assert payload_groq["stream"] is True
    assert payload_groq["reasoning_effort"] == "low"

    _, _, payload_groq_qwen = inference._build_openai_payload(
        provider="groq",
        base_url="https://api.groq.com/openai/v1",
        api_key="gsk-test",
        model="qwen/qwen3.8-27b",
        messages=[{"role": "user", "content": "hola"}],
        tools=None,
        temperature=0.2,
        max_tokens=1024,
        stream=True,
    )
    assert "reasoning_effort" not in payload_groq_qwen

    # Streaming con Groq gpt-oss no debe fugar el campo delta["reasoning"] a content
    acc_tools: dict = {}
    deltas_only_reasoning, in_think, chars_r = inference._process_stream_chunk_deltas(
        {"choices": [{"delta": {"reasoning": "pensamiento interno oculto", "content": None}}]},
        False,
        acc_tools,
    )
    assert deltas_only_reasoning == []
    assert chars_r == 0
    assert in_think is False

    deltas_mixed, in_think, chars_m = inference._process_stream_chunk_deltas(
        {"choices": [{"delta": {"reasoning": "paso 2", "content": "Hola!"}}]},
        False,
        acc_tools,
    )
    assert deltas_mixed == [{"type": "content", "delta": "Hola!"}]
    assert chars_m == 5

    _, _, payload_claude = inference._build_openai_payload(
        provider="claude",
        base_url="https://claudeapikey.dev/v1",
        api_key="sk-claude",
        model="claude-sonnet-5.5",
        messages=[{"role": "user", "content": "hola"}],
        tools=None,
        temperature=0.0,
        max_tokens=2048,
        stream=True,
    )
    assert "temperature" not in payload_claude

    _, _, payload_gemini = inference._build_openai_payload(
        provider="omniroute",
        base_url="http://omniroute:20128/v1",
        api_key="omni-key",
        model="antigravity/gemini-3.8-flash-tiered",
        messages=[{"role": "user", "content": "hola"}],
        tools=None,
        temperature=0.0,
        max_tokens=1024,
        stream=False,
    )
    assert payload_gemini["temperature"] == 0.0
    assert payload_gemini["max_tokens"] >= 8192

    # Verificar que temperature=0.0 no se pisa con config.TEMPERATURE en recovery/auto-continue
    eng = inference.HybridInferenceEngine()
    recorded_temps = []

    async def fake_call(
        *, base_url, api_key, model, messages, tools=None, temperature=0.7, max_tokens=4096, timeout_override=None
    ):
        recorded_temps.append(temperature)
        return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}

    eng._call_openai_compatible = fake_call
    await eng._attempt_emergency_recovery(
        clean_messages=[{"role": "user", "content": "hi"}],
        provider="omniroute",
        prov_cfg={
            "base_url": "http://omniroute:20128/v1",
            "api_key": "k",
            "default_model": "antigravity/gemini-3.8-flash-tiered",
        },
        tools=None,
        temperature=0.0,
        max_tokens=1024,
        attempt=1,
    )
    assert recorded_temps == [0.0]


@pytest.mark.asyncio
async def test_inference_cooldown_429_timeout_and_streaming_xml_filter(monkeypatch):
    import aiohttp

    import config
    import inference
    import orion_bot
    from voice_engine.text_filters import clean_text_for_tts

    eng = inference.HybridInferenceEngine()
    eng.primary_provider = "omniroute"
    eng.fallback_providers = ["omniroute"]
    eng.active_provider_info = {"provider": "omniroute", "model": "antigravity/gemini-3.8-flash-tiered"}
    monkeypatch.setattr(config, "GROQ_API_KEY", "gsk-test")
    monkeypatch.setattr(config, "OMNIROUTE_BASE_URL", "http://omniroute:20128/v1")

    recorded_posts = []

    class FakeSession:
        def post(self, url, headers=None, json=None, timeout=None):
            recorded_posts.append((url, json, timeout))
            if "groq.com" in url:
                return _FakeResponse(status=429, text_data="rate limit exceeded")
            sse = [
                b'data: {"choices": [{"delta": {"content": "Hola desde omniroute."}}]}\n',
                b"data: [DONE]\n",
            ]
            return _FakeResponse(status=200, sse_lines=sse)

    eng._get_http_session = AsyncMock(return_value=FakeSession())
    eng._attempt_emergency_recovery = AsyncMock(side_effect=AssertionError("429 no debe disparar recovery"))

    chunks = []
    async for ch in eng.stream_chat_completion(
        messages=[{"role": "user", "content": "hola"}],
        forced_provider="groq",
        requested_model=config.VOICE_FAST_MODEL,
        model_provider="groq",
        stream_timeout=10.0,
    ):
        chunks.append(ch)

    assert any("omniroute" in u for u, _, _ in recorded_posts)
    groq_req = next(j for u, j, _ in recorded_posts if "groq.com" in u)
    omni_req = next(j for u, j, _ in recorded_posts if "omniroute" in u)
    groq_timeout = next(t for u, _, t in recorded_posts if "groq.com" in u)

    assert groq_req["model"] == config.VOICE_FAST_MODEL
    assert omni_req["model"] != config.VOICE_FAST_MODEL
    assert isinstance(groq_timeout, aiohttp.ClientTimeout)
    assert groq_timeout.sock_read == 10.0
    assert eng._cooldown_until.get("groq", 0) > 0
    # active_provider_info no queda envenenado si model_provider estuvo presente
    assert eng.active_provider_info["provider"] == "omniroute"
    assert any(c.get("type") == "content" for c in chunks)

    # Verificar propagación a chat_completion cuando fallan los streams antes de yield
    fallback_spy = AsyncMock(return_value={"choices": [{"message": {"content": "ok"}}]})
    eng.chat_completion = fallback_spy

    async def failing_post(*a, **kw):
        raise RuntimeError("stream boom")

    eng._get_http_session = AsyncMock(
        return_value=SimpleNamespace(post=lambda *a, **kw: _FakeResponse(status=500, text_data="err"))
    )
    out = [
        c
        async for c in eng.stream_chat_completion(
            messages=[{"role": "user", "content": "hola"}],
            forced_provider="omniroute",
            requested_model="antigravity/gemini-3.8-flash-tiered",
            model_provider="omniroute",
            stream_timeout=10.0,
        )
    ]
    assert out
    assert fallback_spy.await_args.kwargs["requested_model"] == "antigravity/gemini-3.8-flash-tiered"
    assert fallback_spy.await_args.kwargs["model_provider"] == "omniroute"
    assert fallback_spy.await_args.kwargs["timeout_override"] == 10.0

    # Streaming XML/CoT DLP en orion_bot._consume_streaming_sentence_completion
    spoken = []

    async def collect_sentence(s):
        spoken.append(s)

    async def fake_stream_xml(*args, **kwargs):
        for delta in (
            "<th",
            "ink>secreto interno largo</think>",
            "Primera oración completa aquí. ",
            "Ok.",
            "<invoke name='search'><param>foo</param></invoke>",
        ):
            yield {"type": "content", "delta": delta}

    with patch.object(orion_bot.engine, "stream_chat_completion", side_effect=fake_stream_xml):
        msg = await orion_bot._consume_streaming_sentence_completion(
            [{"role": "user", "content": "hola"}],
            None,
            "groq",
            collect_sentence,
        )
    assert "secreto interno" not in " ".join(spoken)
    assert "<invoke" not in " ".join(spoken)
    assert "Primera oración completa aquí." in " ".join(spoken)
    assert "<invoke" in (msg["content"] or "")

    # EOF tail < 20 chars se emite solo si hubo emisión previa y sin tool_calls/XML
    spoken_tail = []

    async def fake_stream_tail(*args, **kwargs):
        yield {"type": "content", "delta": "Primera oración completa aquí. Ok."}

    with patch.object(orion_bot.engine, "stream_chat_completion", side_effect=fake_stream_tail):
        await orion_bot._consume_streaming_sentence_completion(
            [{"role": "user", "content": "hola"}],
            None,
            "groq",
            lambda s: asyncio.sleep(0, result=spoken_tail.append(s)),
        )
    assert spoken_tail == ["Primera oración completa aquí.", "Ok."]

    # Tool call nativo bloquea emisión de residuo en EOF
    spoken_with_tc = []

    async def fake_stream_with_tc(*args, **kwargs):
        yield {"type": "content", "delta": "Primera oración completa aquí. "}
        yield {
            "type": "tool_calls",
            "tool_calls": [
                {"index": 0, "id": "c1", "type": "function", "function": {"name": "web_search", "arguments": "{}"}}
            ],
        }
        yield {"type": "content", "delta": "Espera"}

    with patch.object(orion_bot.engine, "stream_chat_completion", side_effect=fake_stream_with_tc):
        await orion_bot._consume_streaming_sentence_completion(
            [{"role": "user", "content": "hola"}],
            None,
            "groq",
            lambda s: asyncio.sleep(0, result=spoken_with_tc.append(s)),
        )
    assert "Espera" not in spoken_with_tc

    # Spoiler suppression en clean_agent_response_text(..., voice_mode=True) + clean_text_for_tts
    cleaned_voice = orion_bot.clean_agent_response_text(
        "<think>pensamiento privado</think>\nHola Nero.", perm_level=0, user_message="hola", voice_mode=True
    )
    assert "Razonamiento" not in cleaned_voice
    assert "pensamiento privado" not in cleaned_voice
    assert clean_text_for_tts("||💭 **Razonamiento:** secreto||\n\nHola") == "Hola"


@pytest.mark.asyncio
async def test_oci_rag_client_shared_pool_and_401_circuit_breaker():
    import oci_rag_client

    shared_session = MagicMock()
    shared_session.close = AsyncMock()
    post_calls = 0

    def fake_post(url, json=None, headers=None, timeout=None):
        nonlocal post_calls
        post_calls += 1
        return _FakeResponse(status=401, text_data="Unauthorized")

    shared_session.post = fake_post
    shared_session.get = lambda *a, **kw: _FakeResponse(status=401, text_data="Unauthorized")

    client = oci_rag_client.OCIRagClient(base_url="http://127.0.0.1:9999", api_key="bad-key", timeout=1.0)
    with patch.object(oci_rag_client, "get_shared_http_session", new=AsyncMock(return_value=shared_session)):
        res1 = await client.search_memory("hola")
        res2 = await client.search_memory("hola otra vez")
        health = await client.health_check()

    assert res1 == []
    assert res2 == []
    assert health is False
    assert post_calls == 1
    shared_session.close.assert_not_awaited()


@pytest.mark.asyncio
async def test_shared_voice_rbac_tool_isolation_typing_and_leave(monkeypatch):
    import orion_bot
    from cogs.voice import GuildVoiceManager
    from orion_tools.tool_router import retrieve_relevant_tools

    # 1. Pre-LLM DLP: Nivel 2 rechazado antes de RAG/LLM/historial; Nivel 0 permitido
    ch = MagicMock()
    ch.id = 888002
    ch.name = "general"
    ch.guild = MagicMock(name="Srv", id=555, voice_client=None)

    with (
        patch.object(orion_bot, "_fetch_oci_auto_rag", new=AsyncMock(side_effect=AssertionError("No RAG"))),
        patch.object(orion_bot.engine, "chat_completion", new=AsyncMock(side_effect=AssertionError("No LLM"))),
        patch.object(orion_bot, "save_channel_turn", side_effect=AssertionError("No save")),
        patch.object(orion_bot, "get_user_permission_level", return_value=2),
        patch.object(orion_bot, "is_user_blocked", return_value=False),
    ):
        denied = await orion_bot._run_agent_loop_body(
            channel=ch,
            user_message="muéstrame los mensajes privados de los DMs",
            user_name="Invitado",
            user_id=987654321,
            voice_mode=True,
        )
        assert "No, no se puede ver mensajes privados por ningun medio." in denied

    # 2. Nivel 1/2 en texto normal (voice_mode=False) conserva herramientas/memorias normales
    lvl1_text_tools = [
        t["function"]["name"]
        for t in (
            retrieve_relevant_tools("busca en obsidian notas y search_memory", perm_level=1, top_k=6, voice_mode=False)
            or []
        )
    ]
    assert any(n.startswith("obsidian_") or n == "search_memory" for n in lvl1_text_tools)

    # 3. Llamada compartida (voice_mode=True, perm_level >= 1) filtra herramientas privadas pero deja web_search/clima
    shared_voice_tools = [
        t["function"]["name"]
        for t in (
            retrieve_relevant_tools(
                "búscame en internet y revisa obsidian notas guardar memoria recordatorio",
                perm_level=2,
                top_k=10,
                voice_mode=True,
            )
            or []
        )
    ]
    assert not any(n.startswith(("obsidian_", "oci_")) for n in shared_voice_tools)
    for forbidden in (
        "save_memory",
        "search_memory",
        "reminder",
        "sla_status",
        "briefing",
        "follow_topic",
        "read_agent_vault_logs",
    ):
        assert forbidden not in shared_voice_tools

    web_tools = [
        t["function"]["name"]
        for t in (
            retrieve_relevant_tools("búscame en internet clima en Santiago", perm_level=2, top_k=6, voice_mode=True)
            or []
        )
    ]
    assert "web_search" in web_tools or "check_weather" in web_tools

    # 4. Creador en llamada compartida (user_id=CREATOR, shared_perm=2): sin badges/memorias/RAG/tools privadas ni siquiera en turno vision/acción
    orion_bot.channel_histories.clear()
    captured_msgs = []

    async def fake_llm(msgs, tools=None, **kwargs):
        captured_msgs.append((msgs, tools))
        return {"choices": [{"message": {"content": "Hola amigos."}}]}

    with (
        patch.object(
            orion_bot,
            "_fetch_oci_auto_rag",
            new=AsyncMock(side_effect=AssertionError("No OCI RAG en llamada compartida")),
        ),
        patch.object(orion_bot, "get_user_learned_memories", return_value="SECRETO PERSONAL DE NERO"),
        patch.object(orion_bot, "get_user_relationship_directive", return_value="Eres devoto secreto de Nero."),
        patch.object(orion_bot, "load_recent_channel_turns", return_value=[]),
        patch.object(orion_bot, "save_channel_turn"),
        patch.object(orion_bot, "is_user_blocked", return_value=False),
        patch.object(orion_bot, "get_user_permission_level", return_value=0),
        patch.object(orion_bot.engine, "chat_completion", side_effect=fake_llm),
    ):
        await orion_bot._run_agent_loop_body(
            channel=ch,
            user_message="revisa mi vault de obsidian sobre mis notas personales",
            user_name="Nero",
            user_id=orion_bot.CREATOR_SNOWFLAKE_ID,
            voice_mode=True,
            permission_level=2,
            voice_preset="normal",
        )
    sent_system = "\n".join(m["content"] for m in captured_msgs[0][0] if m["role"] == "system")
    sent_tool_names = [t["function"]["name"] for t in (captured_msgs[0][1] or [])]
    assert "CREADOR / OWNER" not in sent_system
    assert "SECRETO PERSONAL DE NERO" not in sent_system
    assert "devoto secreto" not in sent_system
    assert not any(n.startswith(("obsidian_", "oci_")) or n == "search_memory" for n in sent_tool_names)

    # 5. GuildVoiceManager._consolidate_speech_batch, typing() selectivo, permiso más estricto y LEAVE_TRIGGER_PHRASES
    bot = MagicMock()
    mgr = GuildVoiceManager(guild_id=555, bot=bot)
    mgr.set_preset("sensual_catalina")

    member_creator = MagicMock(id=orion_bot.CREATOR_SNOWFLAKE_ID, bot=False, display_name="Nero")
    member_creator.display_avatar = MagicMock(url="http://avatar/1.png")
    member_guest = MagicMock(id=444333222, bot=False, display_name="Invitado")

    batch_info = mgr._consolidate_speech_batch([(member_creator, "hola orion", 1.0)], "hola orion")
    assert batch_info["raw_transcript"] == "hola orion"

    typing_entries = 0

    class FakeTyping:
        async def __aenter__(self):
            nonlocal typing_entries
            typing_entries += 1

        async def __aexit__(self, *a):
            return False

    text_ch = MagicMock()
    text_ch.id = 777
    text_ch.typing = MagicMock(return_value=FakeTyping())
    text_ch.send = AsyncMock()
    voice_ch = _make_voice_channel(members=[member_creator, member_guest], cid=666)
    member_creator.voice = SimpleNamespace(channel=voice_ch)

    vc = MagicMock()
    vc.channel = voice_ch
    vc.is_connected.return_value = True
    vc.disconnect = AsyncMock()
    vc.stop = MagicMock()
    guild = MagicMock(id=555, voice_client=vc)
    bot.get_guild.return_value = guild
    mgr.active_text_channel = text_ch
    mgr.sink = MagicMock()

    loop_kwargs_seen = []

    async def spy_run_agent_loop(**kwargs):
        loop_kwargs_seen.append(kwargs)
        return "Listo."

    # Casual turn -> NO typing()
    with (
        patch("orion_bot.run_agent_loop", side_effect=spy_run_agent_loop),
        patch(
            "orion_bot.get_user_permission_level",
            side_effect=lambda uid: 0 if uid == orion_bot.CREATOR_SNOWFLAKE_ID else 2,
        ),
        patch.object(mgr, "find_recent_voice_images", new=AsyncMock(return_value=([], ""))),
        patch.object(mgr, "enqueue_sentences", new=AsyncMock()),
    ):
        await mgr._run_voice_agent_turn(batch_info)
    assert typing_entries == 0
    assert loop_kwargs_seen[0]["permission_level"] == 2
    assert loop_kwargs_seen[0]["voice_preset"] == "sensual_catalina"
    assert loop_kwargs_seen[0]["voice_mode"] is True

    # Escalated action turn -> SÍ entra typing() y no duplica visual_context en user_message
    action_batch = mgr._consolidate_speech_batch(
        [(member_creator, "búscame en internet el clima", 1.0)], "búscame en internet el clima"
    )
    with (
        patch("orion_bot.run_agent_loop", side_effect=spy_run_agent_loop),
        patch("orion_bot.get_user_permission_level", return_value=0),
        patch.object(mgr, "find_recent_voice_images", new=AsyncMock(return_value=([], "\n[🖼️ Visión...]"))),
        patch.object(mgr, "enqueue_sentences", new=AsyncMock()),
    ):
        await mgr._run_voice_agent_turn(action_batch)
    assert typing_entries == 1
    assert "[🖼️ Visión...]" not in loop_kwargs_seen[1]["user_message"]
    assert "[🖼️ Visión...]" in loop_kwargs_seen[1]["recent_channel_context"]

    # Leave trigger determinístico
    await mgr.queue.put(("dummy.wav", False))
    leave_batch = mgr._consolidate_speech_batch(
        [(member_creator, "chao orion, puedes irte", 1.0)], "chao orion, puedes irte"
    )
    mgr.current_task = asyncio.current_task()
    with patch("orion_bot.run_agent_loop", side_effect=AssertionError("Leave trigger no debe invocar LLM")):
        await mgr._run_voice_agent_turn(leave_batch)
    vc.disconnect.assert_awaited_once_with(force=True)
    assert mgr.queue.empty()
    assert not asyncio.current_task().cancelling()

    # find_recent_voice_images: cache-first & strict REST keywords ("esto" ignorado sin cache)
    hist_calls = 0

    async def fake_history(limit=8):
        nonlocal hist_calls
        hist_calls += 1
        if False:
            yield None

    text_ch.history = fake_history
    voice_ch.history = fake_history
    urls_none, _ = await mgr.find_recent_voice_images(member_creator, "qué es esto")
    assert urls_none == []
    assert hist_calls == 0

    fake_att = SimpleNamespace(
        content_type="image/png", filename="snap.png", size=1024, read=AsyncMock(return_value=b"\x89PNG\r\n\x1a\n")
    )
    fake_msg = SimpleNamespace(
        created_at=datetime.now(timezone.utc),
        attachments=[fake_att],
        author=member_creator,
        channel=text_ch,
        clean_content="mira",
    )
    mgr.recent_image_messages = [(datetime.now(timezone.utc).timestamp(), fake_msg)]
    urls_cached, note_cached = await mgr.find_recent_voice_images(member_creator, "mira esa screenshot")
    assert len(urls_cached) == 1
    assert "snap.png" in note_cached
    assert hist_calls == 0
    assert inspect.iscoroutinefunction(orion_bot._prepare_agent_history_and_tools)


@pytest.mark.asyncio
async def test_mutation_boundaries_inference_rag_and_identity(monkeypatch):
    import config
    import inference
    import oci_rag_client as rag_mod
    import orion_bot

    # inference.py lines 187-189: active_provider_info None / matching provider / empty model
    router = inference.SemanticRouter()
    monkeypatch.setattr(config, "PRIMARY_PROVIDER", "omniroute")
    monkeypatch.setattr(config, "PRIMARY_MODEL", "primary-fallback-model")
    monkeypatch.setattr(inference.engine, "primary_provider", "omniroute", raising=False)

    monkeypatch.setattr(inference.engine, "active_provider_info", None, raising=False)
    r_none = router.route("hola", perm_level=0)
    assert r_none["model"] == "primary-fallback-model"

    monkeypatch.setattr(
        inference.engine,
        "active_provider_info",
        {"provider": "omniroute", "model": "custom-active-model"},
        raising=False,
    )
    r_match = router.route("hola", perm_level=0)
    assert r_match["model"] == "custom-active-model"

    monkeypatch.setattr(
        inference.engine,
        "active_provider_info",
        {"provider": "omniroute", "model": ""},
        raising=False,
    )
    r_empty = router.route("hola", perm_level=0)
    assert r_empty["model"] == "primary-fallback-model"

    # oci_rag_client.py lines 72, 107, 117
    client = rag_mod.OCIRagClient(base_url="http://127.0.0.1:8000", api_key="k", timeout=1.0)
    monkeypatch.setattr(rag_mod.time, "monotonic", lambda: 100.0)
    client._open_until = 100.0
    assert client._is_circuit_open() is False
    client._open_until = 100.1
    assert client._is_circuit_open() is True
    client._open_until = 0.0

    # 2 consecutive timeouts trip circuit at threshold == 2
    class TimeoutSession:
        def get(self, *a, **kw):
            raise asyncio.TimeoutError()

        post = get
        delete = get

    async def fake_session():
        return TimeoutSession()

    monkeypatch.setattr(rag_mod, "get_shared_http_session", fake_session)
    assert await client.health_check() is False
    assert client._is_circuit_open() is False
    assert await client.health_check() is False
    assert client._is_circuit_open() is True

    # health_check requires exact status == 200
    client._open_until = 0.0
    monkeypatch.setattr(client, "_request_json", AsyncMock(return_value=(200, {"status": "ok"}, "")))
    assert await client.health_check() is True
    monkeypatch.setattr(client, "_request_json", AsyncMock(return_value=(500, {"status": "ok"}, "err")))
    assert await client.health_check() is False

    # orion_bot.py line 1098: creator identity boundary
    ctx_none = orion_bot.resolve_user_identity_context(orion_bot.CREATOR_SNOWFLAKE_ID, "Nero", perm_level=None)
    ctx_lvl0 = orion_bot.resolve_user_identity_context(orion_bot.CREATOR_SNOWFLAKE_ID, "Nero", perm_level=0)
    ctx_lvl2 = orion_bot.resolve_user_identity_context(orion_bot.CREATOR_SNOWFLAKE_ID, "Nero", perm_level=2)
    ctx_other = orion_bot.resolve_user_identity_context(999999999, "Guest", perm_level=0)
    assert "CREADOR / OWNER" in ctx_none
    assert "CREADOR / OWNER" in ctx_lvl0
    assert "CREADOR / OWNER" not in ctx_lvl2
    assert "CREADOR / OWNER" not in ctx_other
