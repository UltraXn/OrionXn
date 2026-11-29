"""
Fase 4 de la integración Sirius ↔ Orion: piloto automático reglas → S1 local → S2.
Los tests de decisión usan un S1 y un LLM falsos; los de navegador usan Chromium real
(se saltan si no hay) contra una página local.
"""

import http.server
import json
import threading
from types import SimpleNamespace

import pytest

import telemetry
from navigator import autopilot, sirius_stats
from navigator.cdp_client import CDPClient, find_browser_executable

STATE = {
    "url": "https://tienda.example/",
    "title": "Tienda",
    "text": "Buscador de productos",
    "actions": [
        {"id": "e1", "kind": "fill", "role": "searchbox", "label": "Buscar"},
        {"id": "e2", "kind": "click", "role": "link", "label": "Ofertas"},
        {"id": "wait", "kind": "wait", "label": "Wait"},
    ],
}


class FakeLLM:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0

    async def chat_completion(self, messages, **kwargs):
        self.calls += 1
        return (
            self.answers.pop(0)
            if self.answers
            else json.dumps({"thought": "listo", "operation": "DONE", "final_answer": "ok"})
        )


def fake_s1(operation, target_id=None, text_value=None, confidence=0.9):
    winner = SimpleNamespace(slot="slot0", action_type=operation, target_id=target_id, text_value=text_value)
    result = SimpleNamespace(winner=winner, confidence=confidence, inference_ms=12.0)
    return SimpleNamespace(predict_action=lambda goal, state, history: result)


@pytest.fixture
def no_s1(monkeypatch):
    monkeypatch.setattr(autopilot, "get_direct_nav_policy", lambda: None)


# --- Decidir ------------------------------------------------------------------------------


def test_rule_presses_enter_after_typing_in_a_searchbox():
    history = [{"operation": "TYPE_TEXT", "status": "success", "role": "searchbox", "action": "Buscar"}]
    decision = autopilot._rules("busca rtx", STATE, history)
    assert decision.operation == "PRESS_ENTER"
    assert (
        autopilot._rules(
            "x", STATE, [{"operation": "TYPE_TEXT", "status": "success", "role": "textbox", "action": "Comentario"}]
        )
        is None
    )


async def test_lexical_rule_matches_explicit_control_immediately():
    state_with_link = {
        "url": "https://wiki.example/ia",
        "title": "Inteligencia Artificial",
        "text": "Artículos sobre IA y Machine Learning",
        "actions": [
            {"id": "e1", "kind": "fill", "role": "searchbox", "label": "Buscar"},
            {"id": "e10", "kind": "click", "role": "link", "label": "Aprendizaje profundo"},
            {"id": "e2", "kind": "click", "role": "link", "label": "Ofertas"},
        ],
    }
    llm = FakeLLM()
    decision, path, confidence = await autopilot.decide(
        "haz clic en 'Aprendizaje profundo'", state_with_link, [], inference_engine=llm
    )
    assert path == "rules"
    assert decision.operation == "CLICK"
    assert decision.target_id == "e10"
    assert "Aprendizaje profundo" in decision.thought
    assert llm.calls == 0


@pytest.mark.parametrize(
    "goal,expected_id,expected_label",
    [
        ("click en Ofertas", "e2", "Ofertas"),
        ("presiona Ofertas", "e2", "Ofertas"),
        ("abre Ofertas", "e2", "Ofertas"),
        ('haz clic en "Ofertas"', "e2", "Ofertas"),
    ],
)
async def test_lexical_rule_variants(goal, expected_id, expected_label):
    decision, path, _ = await autopilot.decide(goal, STATE, [])
    assert path == "rules"
    assert decision.operation == "CLICK"
    assert decision.target_id == expected_id
    assert expected_label in decision.thought


async def test_lexical_rule_ignores_ambiguous_matches():
    ambiguous_state = {
        "url": "https://tienda.example/",
        "actions": [
            {"id": "e1", "kind": "click", "role": "button", "label": "Comprar"},
            {"id": "e2", "kind": "click", "role": "button", "label": "Comprar"},
        ],
    }
    decision = autopilot._rules("haz clic en Comprar", ambiguous_state, [])
    assert decision is None


async def test_s1_receives_cached_state_when_policy_supports_it(monkeypatch):
    received_kwargs = {}

    def predict_action(goal, state, history, cached_state=None):
        received_kwargs["cached_state"] = cached_state
        winner = SimpleNamespace(slot="slot0", action_type="CLICK", target_id="e2", text_value=None)
        return SimpleNamespace(winner=winner, confidence=0.9, inference_ms=5.0)

    policy = SimpleNamespace(predict_action=predict_action)
    monkeypatch.setattr(autopilot, "get_direct_nav_policy", lambda: policy)

    mock_cache = {"kv": "test_kv"}
    decision, path, conf = await autopilot.decide(
        "ver ofertas", STATE, [], cached_state=mock_cache, inference_engine=FakeLLM()
    )
    assert path == "s1"
    assert received_kwargs.get("cached_state") == mock_cache


async def test_fast_click_and_press_enter_support(monkeypatch):
    monkeypatch.setenv("SIRIUS_FAST_CLICK", "1")
    cdp = CDPClient(port=9999)
    cdp.ws = SimpleNamespace(closed=False)
    dispatched = []

    async def mock_call(method, **params):
        dispatched.append((method, params))
        return {}

    monkeypatch.setattr(cdp, "call", mock_call)
    await cdp.click(100.0, 200.0)
    await cdp.press_enter()
    assert len(dispatched) == 4
    assert dispatched[0][0] == "Input.dispatchMouseEvent"
    assert dispatched[1][0] == "Input.dispatchMouseEvent"
    assert dispatched[2][0] == "Input.dispatchKeyEvent"
    assert dispatched[3][0] == "Input.dispatchKeyEvent"


async def test_confident_s1_skips_the_llm(monkeypatch):
    monkeypatch.setattr(autopilot, "get_direct_nav_policy", lambda: fake_s1("CLICK", "e2"))
    llm = FakeLLM()
    decision, path, confidence = await autopilot.decide("ver ofertas", STATE, [], inference_engine=llm)
    assert (decision.operation, decision.target_id, path, confidence) == ("CLICK", "e2", "s1", 0.9)
    assert llm.calls == 0


@pytest.mark.parametrize(
    "policy",
    [
        fake_s1("CLICK", "e2", confidence=0.05),  # poca confianza
        fake_s1("CLICK", "e99"),  # control que no existe
        fake_s1("FLY", "e2"),  # operación inválida
    ],
)
async def test_s1_escalates_to_s2_when_unsure_or_invalid(monkeypatch, policy):
    monkeypatch.setattr(autopilot, "get_direct_nav_policy", lambda: policy)
    llm = FakeLLM(json.dumps({"thought": "clic", "operation": "CLICK", "target_id": "e2"}))
    decision, path, _ = await autopilot.decide("ver ofertas", STATE, [], inference_engine=llm)
    assert path == "s2" and llm.calls == 1 and decision.target_id == "e2"


async def test_s1_can_be_disabled(monkeypatch):
    monkeypatch.setenv("SIRIUS_S1", "0")
    monkeypatch.setattr(autopilot, "get_direct_nav_policy", lambda: pytest.fail("no debe cargar S1"))
    _, path, _ = await autopilot.decide("x", STATE, [], inference_engine=FakeLLM())
    assert path == "s2"


# --- Con Chromium real -----------------------------------------------------------------------

browser = pytest.mark.skipif(find_browser_executable() is None, reason="sin Chrome/Chromium")

SEARCH_PAGE = b"""<!doctype html><html><head><title>Tienda</title></head><body>
<form action="/r"><input type="search" name="q" aria-label="Buscar"></form>
<a href="/ofertas">Ofertas</a></body></html>"""


@pytest.fixture(scope="module")
def site():
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = SEARCH_PAGE
            if self.path.startswith("/r?"):
                q = self.path.split("q=", 1)[-1]
                body = f"<html><head><title>Resultados</title></head><body><h1>Resultados para {q}</h1><p>RTX 3080 Ti: $499</p></body></html>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/"
    server.shutdown()


@browser
async def test_run_goal_uses_s1_then_rule_then_llm(monkeypatch, site, tmp_path):
    def predict(goal, state, history):
        if not history:  # paso 1: S1 escribe en el buscador con confianza
            box = next(a for a in state["actions"] if a.get("role") == "searchbox" and a.get("kind") == "fill")
            return fake_s1("TYPE_TEXT", box["id"], "rtx").predict_action(goal, state, history)
        return fake_s1("WAIT", confidence=0.0).predict_action(goal, state, history)  # luego duda

    # Paso 2 lo resuelve la regla (Enter tras escribir); paso 3, el LLM ve los resultados y termina.
    monkeypatch.setattr(autopilot, "get_direct_nav_policy", lambda: SimpleNamespace(predict_action=predict))
    llm = FakeLLM(json.dumps({"thought": "ya está", "operation": "DONE", "final_answer": "RTX 3080 Ti a $499"}))

    db = tmp_path / "telemetry.db"
    telemetry.configure(db, enabled=True)
    try:
        async with CDPClient(port=9334, allow_localhost=True) as cdp:
            res = await autopilot.run_goal(cdp, site, "busca rtx y dime el precio", 6, inference_engine=llm)
        assert telemetry.flush(5.0)
    finally:
        telemetry.configure(None)

    assert res["status"] == "completed", res
    assert res["final_answer"] == "RTX 3080 Ti a $499"
    assert "q=rtx" in res["url"]
    assert [h["decision_path"] for h in res["history"]] == ["s1", "rules", "s2"]
    assert llm.calls == 1
    stats = sirius_stats.collect(db)
    assert {name: row.calls for name, row in stats.decision_paths.items()} == {"s1": 1, "rules": 1, "s2": 1}


@browser
async def test_bot_navigator_refuses_localhost(site):
    from navigator.agent import FastDOMNavigator

    res = await FastDOMNavigator(site, "lo que sea", record_trajectory=False).run()
    assert res["status"] == "blocked"


@browser
async def test_mcp_navigate_snapshot_act(monkeypatch, site):
    server = _mcp_server(monkeypatch, 9335)
    try:
        page = json.loads((await server.mcp.call_tool("sirius_navigate", {"url": site})).content[0].text)
        box = next(line.split("]")[0][1:] for line in page["actions"] if "FILL" in line)
        await server.mcp.call_tool("sirius_act", {"operation": "type_text", "target_id": box, "text_value": "rtx"})
        after = json.loads((await server.mcp.call_tool("sirius_act", {"operation": "PRESS_ENTER"})).content[0].text)
        assert after["title"] == "Resultados" and "rtx" in after["text"]
        again = json.loads((await server.mcp.call_tool("sirius_snapshot", {})).content[0].text)
        assert again["url"] == after["url"]
    finally:
        await _close_mcp(server)


# --- Fase 5: el LLM del cliente MCP (sampling) y devolución del control (handoff) -------------


async def test_sampler_answers_before_orion_llm(no_s1):
    llm = FakeLLM()

    async def sampler(goal, state, history):
        return autopilot.NavDecision(thought="cliente", operation="CLICK", target_id="e2")

    decision, path, _ = await autopilot.decide("ver ofertas", STATE, [], inference_engine=llm, sampler=sampler)
    assert (path, decision.target_id, llm.calls) == ("sampling", "e2", 0)


async def test_handoff_when_no_llm_is_available(no_s1, monkeypatch):
    monkeypatch.setattr(autopilot, "_INFERENCE_OK", False)
    with pytest.raises(autopilot.NeedsDecision):
        await autopilot.decide("ver ofertas", STATE, [], handoff=True)


def _mcp_server(monkeypatch, port):
    pytest.importorskip("mcp.server.mcpserver")
    monkeypatch.setenv("SIRIUS_MCP_CDP_PORT", str(port))
    import importlib

    import navigator.sirius_mcp as server

    return importlib.reload(server)


async def _close_mcp(server):
    if server._cdp_instance is not None:
        await server._cdp_instance.close()
    from navigator import sirius_registry

    sirius_registry.set_runtime(sirius_registry.PublicRuntime())


@browser
@pytest.mark.timeout(30)
async def test_mcp_run_goal_uses_the_clients_llm_via_sampling(monkeypatch, site, no_s1):
    from mcp import Client, types

    server = _mcp_server(monkeypatch, 9337)
    prompts = []

    async def sampling(context, params):
        prompt = params.messages[0].content.text
        prompts.append(prompt)
        if "Resultados" in prompt:
            answer = {"thought": "listo", "operation": "DONE", "final_answer": "RTX 3080 Ti a $499"}
        else:
            box = next((line.split("]")[0][1:] for line in prompt.splitlines() if "FILL" in line), "e1")
            answer = {"thought": "busco", "operation": "TYPE_TEXT", "target_id": box, "text_value": "rtx"}
        return types.CreateMessageResult(
            role="assistant", model="rigel", content=types.TextContent(type="text", text=json.dumps(answer))
        )

    try:
        # Sampling necesita canal de vuelta: protocolo de handshake (stdio de Antigravity), no el 2026-07-28
        async with Client(server.mcp, mode="legacy", sampling_callback=sampling) as client:
            out = await client.call_tool("sirius_run_goal", {"url": site, "goal": "busca rtx y dime el precio"})
        res = json.loads(out.content[0].text)
    finally:
        await _close_mcp(server)
    assert res["status"] == "completed", res
    assert res["final_answer"] == "RTX 3080 Ti a $499"
    assert res["decision_paths"] == {"sampling": 2, "rules": 1}
    assert len(prompts) == 2


@browser
@pytest.mark.timeout(30)
async def test_mcp_run_goal_hands_back_control_without_llm(monkeypatch, site, no_s1):
    from mcp import Client

    monkeypatch.setattr(autopilot, "_INFERENCE_OK", False)
    server = _mcp_server(monkeypatch, 9338)
    try:
        async with Client(server.mcp) as client:  # cliente sin sampling
            out = await client.call_tool("sirius_run_goal", {"url": site, "goal": "busca rtx"})
        res = json.loads(out.content[0].text)
    finally:
        await _close_mcp(server)
    assert res["status"] == "needs_decision"
    assert any("FILL" in line for line in res["snapshot"]["actions"])
