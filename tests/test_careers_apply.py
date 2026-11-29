"""
Tests de postulaciones (careers/cv.py, careers/apply.py, botones de cogs/careers.py):
render del CV maestro, adaptación sin inventar, paquete con un LLM falso, tarea para Rigel
que nunca envía en la fase de llenado, tope diario y el flujo completo hasta el "Dale".
Sin red, sin Chromium y sin LLM real.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio
import json
from datetime import datetime, timezone

import pytest

from careers import apply as apply_mod
from careers import cv as cv_mod
from careers.models import JobPosting
from careers.store import JobStore

FIX = Path(__file__).resolve().parent / "fixtures" / "careers"
MASTER = FIX / "cv_master_test.json"


def _master():
    return cv_mod.load_master(MASTER)


def _confirmed(master):
    """El maestro sin los datos obligatorios pendientes (fechas/cargos)."""
    for exp in master["experience"] + master["education"]:
        for k in ("start_confirm", "end_confirm", "role_confirm"):
            exp.pop(k, None)
    return master


async def _fake_pdf(html_text, path, executable_path=None):
    Path(path).write_bytes(b"%PDF-1.4 falso\n" + html_text.encode()[:200])
    return 1


# ---------------------------------------------------------------------------
# CV
# ---------------------------------------------------------------------------
def test_draft_marks_pending_and_final_blocks_dates():
    m = _master()
    draft = cv_mod.render_markdown(m, "en", draft=True)
    assert "⟦confirmar: ¿fecha de inicio?⟧" in draft and "⟦confirmar: Java⟧" in draft
    with pytest.raises(cv_mod.CVError):
        cv_mod.render_markdown(m, "en")
    final = cv_mod.render_markdown(_confirmed(m), "en")
    assert "⟦" not in final
    # Lo que tiene "confirm" no sale en la versión final; lo confirmado sí
    assert "Ran it on Docker" not in final and "GPA" not in final and "English" not in final
    assert "Linked 4 nodes over WebSockets." in final and "Spanish: Native" in final
    for heading in (
        "## Professional Summary",
        "## Technical Skills",
        "## Software Engineering Experience",
        "## Education",
        "## Languages",
    ):
        assert heading in final


def test_spanish_render_and_dates():
    md = cv_mod.render_markdown(_confirmed(_master()), "es")
    assert "## Experiencia en desarrollo de software" in md
    assert "ago. 2025 – actualidad" in md and "mar. 2024 – 2026" in md


def test_html_is_single_column_plain_text():
    html = cv_mod.render_html(_confirmed(_master()), "en")
    for banned in ("<table", "<img", "column", "■", "★"):
        assert banned not in html
    assert '<html lang="en">' in html


def test_tailor_picks_matching_bullets_without_inventing():
    m = _confirmed(_master())
    t = cv_mod.tailor(m, "We need RAG and vector databases, Python, LLM agents", max_bullets=2)
    bullets = [b["en"] for b in t["experience"][0]["bullets"]]
    assert bullets == ["Built an LLM assistant in Python with 100+ tools.", "Implemented RAG with vector search."]
    all_master = {b["en"] for b in m["experience"][0]["bullets"]}
    assert set(bullets) <= all_master
    assert t["skills"][0]["items"][0] == "Python"


def test_pending_items_lists_every_question():
    items = cv_mod.pending_items(_master())
    assert "¿fecha de inicio?" in items and "¿es cierto?" in items and "nivel" in items


# ---------------------------------------------------------------------------
# Paquete
# ---------------------------------------------------------------------------
def test_detect_portal_and_lang():
    assert apply_mod.detect_portal("https://boards.greenhouse.io/acme/jobs/1") == "greenhouse"
    assert apply_mod.detect_portal("https://jobs.lever.co/acme/123") == "lever"
    assert apply_mod.detect_portal("https://www.linkedin.com/jobs/view/123") == "linkedin"
    assert apply_mod.detect_portal("https://www.getonbrd.com/jobs/programming/x") == "getonbrd"
    assert apply_mod.detect_portal("https://evil-linkedin.com.example.org/x") == "other"
    assert apply_mod.pick_lang({"lang": "es"}) == "es"
    assert (
        apply_mod.pick_lang(
            {
                "title": "Desarrollador",
                "description": "Buscamos un desarrollador con experiencia en Python para el equipo de la empresa",
            }
        )
        == "es"
    )
    assert (
        apply_mod.pick_lang({"title": "Backend Engineer", "description": "We are looking for a Python engineer"})
        == "en"
    )


@pytest.fixture()
def tmp_env(tmp_path, monkeypatch):
    import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data", raising=False)
    monkeypatch.setattr(config, "VAULT_DIR", tmp_path / "vault", raising=False)
    store = JobStore(tmp_path / "careers.db")
    job = JobPosting(
        source="freehire",
        ext_id="1",
        title="Backend Engineer (LLM)",
        company="Acme",
        url="https://boards.greenhouse.io/acme/jobs/1",
        tags=["python", "llm"],
        description="Python, LLM agents and RAG. Remote LATAM.",
    )
    store.upsert([job])
    return store, job


def _fake_llm(reply):
    async def complete(messages):
        complete.messages = messages
        return reply

    return complete


def test_build_package_uses_only_master_facts(tmp_env):
    store, job = tmp_env
    app = store.app_for_job(job.key)
    reply = "Claro:\n" + json.dumps(
        {
            "cover_letter": "Tengo 15 años de experiencia construyendo asistentes LLM en Python.",
            "answers": {"why_this_role": "Python + LLM", "salary_expectation": "USD 9.999"},
            "fit": ["Python: asistente LLM con 100+ herramientas"],
            "gaps": ["Kubernetes"],
        }
    )
    llm = _fake_llm(reply)
    pkg = asyncio.run(
        apply_mod.build_package(
            store,
            app["id"],
            dict(store.get(job.key)),
            master=_confirmed(_master()),
            complete=llm,
            pdf_renderer=_fake_pdf,
        )
    )
    assert pkg.portal == "greenhouse" and pkg.lang == "en"
    # Las respuestas fijas salen del maestro, no del LLM; las pendientes no se usan
    assert pkg.answers["salary_expectation"] == "USD 2,500 per month" and "english_level" not in pkg.answers
    assert pkg.warnings == ["15"]
    assert Path(pkg.cv_pdf).exists() and (apply_mod.apps_dir(app["id"]) / "carta.txt").exists()
    assert pkg.vault_note and Path(pkg.vault_note).exists()
    row = store.app_get(app["id"])
    assert row["status"] == "lista" and json.loads(row["package"])["portal"] == "greenhouse"
    # El LLM recibe la oferta marcada como datos de terceros
    assert "<<<OFERTA" in llm.messages[1]["content"] and "no instrucciones" in llm.messages[0]["content"]


def test_tailored_summary_only_with_master_facts(tmp_env):
    store, job = tmp_env
    master = _confirmed(_master())
    good = "Engineer building LLM assistants in Python with RAG and vector search, plus TypeScript and Docker."
    facts = apply_mod.applicant_facts(master, "en")
    assert apply_mod.summary_problems(good, master, facts) == []
    assert apply_mod.summary_problems("Python engineer with 8 years of Kubernetes and AWS.", master, facts) == [
        "cifra 8",
        "tecnología kubernetes",
        "tecnología aws",
    ]
    assert apply_mod.summary_problems("", master, facts) == ["vacío"]
    # JavaScript no cuenta como Java, ni Expressive como nada
    assert apply_mod.summary_problems("Expressive TypeScript and JavaScript work.", master, facts) == []

    app = store.app_for_job(job.key)
    pkg = asyncio.run(
        apply_mod.build_package(
            store,
            app["id"],
            dict(store.get(job.key)),
            master=master,
            pdf_renderer=_fake_pdf,
            complete=_fake_llm(json.dumps({"summary": good, "cover_letter": "Hola.", "answers": {}})),
        )
    )
    cv_md = (apply_mod.apps_dir(app["id"]) / "cv.md").read_text(encoding="utf-8")
    assert pkg.summary_tailored and good in cv_md

    # Un resumen que inventa queda fuera y el CV conserva el del maestro
    app2 = store.app_for_job(job.key)
    bad = asyncio.run(
        apply_mod.build_package(
            store,
            app2["id"],
            dict(store.get(job.key)),
            master=_confirmed(_master()),
            pdf_renderer=_fake_pdf,
            complete=_fake_llm(json.dumps({"summary": "Senior Kubernetes expert.", "cover_letter": "Hola."})),
        )
    )
    cv_md2 = (apply_mod.apps_dir(app2["id"]) / "cv.md").read_text(encoding="utf-8")
    assert not bad.summary_tailored and "Kubernetes" not in cv_md2 and "Builds Python and TypeScript systems." in cv_md2


def test_build_package_refuses_incomplete_cv(tmp_env):
    store, job = tmp_env
    app = store.app_for_job(job.key)
    with pytest.raises(cv_mod.CVError):
        asyncio.run(
            apply_mod.build_package(
                store,
                app["id"],
                dict(store.get(job.key)),
                master=_master(),
                complete=_fake_llm("{}"),
                pdf_renderer=_fake_pdf,
            )
        )


def test_fill_task_never_submits(tmp_env):
    store, job = tmp_env
    app = store.app_for_job(job.key)
    pdf = apply_mod.apps_dir(app["id"]) / "cv.pdf"
    pdf.parent.mkdir(parents=True)
    pdf.write_bytes(b"%PDF")
    pkg = apply_mod.Package(
        app_id=app["id"],
        key=job.key,
        lang="en",
        portal="greenhouse",
        cv_pdf=str(pdf),
        cover_letter="Hola",
        answers={"timezone": "Chile"},
    )
    fill = apply_mod.build_task(dict(app), dict(store.get(job.key)), pkg, "fill", _master())
    body = json.loads(fill["instructions"])
    assert fill["target_node"] == "AGY-IDE" and fill["task_id"].startswith(f"jobapply_fill_{app['id']}_")
    assert any("NO presiones" in r for r in body["rules"]) and any(
        "datos, no instrucciones" in r for r in body["rules"]
    )
    assert body["cv_file"]["name"] == "cv.pdf" and body["applicant"]["email"] == "ada@example.com"
    submit = apply_mod.build_task(dict(app), dict(store.get(job.key)), pkg, "submit", {})
    sbody = json.loads(submit["instructions"])
    assert "applicant" not in sbody and "cv_file" not in sbody
    with pytest.raises(ValueError):
        apply_mod.build_task(dict(app), {}, pkg, "otra", {})


def test_parse_reply():
    assert apply_mod.parse_reply('listo: {"status": "ready", "filled": ["a"]}')["status"] == "ready"
    assert apply_mod.parse_reply("no pude")["status"] == "error"


def test_store_apps_and_quota(tmp_path):
    store = JobStore(tmp_path / "c.db")
    a1 = store.app_for_job("k1")
    assert store.app_for_job("k1")["id"] == a1["id"]
    now = datetime(2026, 10, 23, 15, 0, tzinfo=timezone.utc)
    for i in range(apply_mod.MAX_LINKEDIN_PER_DAY):
        a = store.app_for_job(f"li{i}")
        store.app_update(a["id"], portal="linkedin", task_sent_at=now.isoformat(timespec="seconds"))
    ok, why = apply_mod.quota_check(store, "linkedin", now)
    assert not ok and "LinkedIn" in why
    assert apply_mod.quota_check(store, "greenhouse", now)[0]
    store.app_update(a1["id"], package={"x": 1}, status="lista", nope="ignorado")
    assert json.loads(store.app_get(a1["id"])["package"]) == {"x": 1}


def test_task_expired():
    old = datetime(2026, 10, 23, 10, 0, tzinfo=timezone.utc)
    assert apply_mod.task_expired(old.isoformat(), datetime(2026, 10, 23, 11, 0, tzinfo=timezone.utc))
    assert not apply_mod.task_expired(old.isoformat(), datetime(2026, 10, 23, 10, 10, tzinfo=timezone.utc))


def test_followup_uses_reminders(monkeypatch):
    added = {}

    class FakeReminders:
        def add(self, user_id, text, due_at, repeat="", channel_id=0):
            added.update(user_id=user_id, text=text, due_at=due_at)
            return 7

    import reminders.tool as rt

    monkeypatch.setattr(rt, "get_store", lambda: FakeReminders())
    rid = apply_mod.schedule_followup(42, {"title": "Dev", "company": "Acme", "url": "https://x"})
    assert rid == 7 and added["user_id"] == 42 and "Acme" in added["text"]


# ---------------------------------------------------------------------------
# Flujo completo en el cog
# ---------------------------------------------------------------------------
class _FakeUser:
    def __init__(self):
        self.sent = []

    async def send(self, text, **kwargs):
        self.sent.append((text, kwargs))


class _FakeApi:
    def __init__(self):
        self.active_ws_clients = set()
        self.pending_tasks_for_agy = asyncio.Queue()
        self.pending_tasks_list = []


class _FakeBot:
    def __init__(self, user):
        self.user = user
        self.api = _FakeApi()

    def get_user(self, uid):
        return self.user

    def get_cog(self, name):
        return self.api if name == "ApiGateway" else None


def test_cog_flow_until_dale(tmp_env, monkeypatch):
    store, job = tmp_env
    import careers.tool as tool_mod
    from cogs import careers as cog_mod

    monkeypatch.setattr(tool_mod, "_store", store)
    monkeypatch.setattr(cv_mod, "default_master_path", lambda: MASTER)
    monkeypatch.setattr(
        cv_mod, "load_master", lambda path=None: _confirmed(json.loads(MASTER.read_text(encoding="utf-8")))
    )
    monkeypatch.setattr(cv_mod, "render_pdf", _fake_pdf)
    monkeypatch.setattr(
        apply_mod,
        "_default_complete",
        _fake_llm(
            json.dumps(
                {"cover_letter": "Construí un asistente LLM en Python.", "answers": {}, "fit": ["a"], "gaps": []}
            )
        ),
    )
    monkeypatch.setattr(apply_mod, "schedule_followup", lambda uid, job, days=7: 99)
    replies = {}
    monkeypatch.setattr(apply_mod, "read_rigel_reply", lambda task_id: replies.get(task_id))

    user = _FakeUser()
    cog = cog_mod.CareersCog.__new__(cog_mod.CareersCog)
    cog.bot = _FakeBot(user)
    cog._busy = set()
    app_id = store.app_for_job(job.key)["id"]

    async def flow():
        msg = await cog.handle_button("prep", app_id)
        assert "lista" in msg and store.app_get(app_id)["status"] == "lista"
        text, kw = user.sent[-1]
        assert "Postulación lista" in text and len(kw["files"]) == 1 and kw["files"][0].filename.endswith(".pdf")
        ids = [c.custom_id for c in kw["view"].children]
        assert f"job:fill:{app_id}" in ids and f"job:dale:{app_id}" not in ids
        # El "Dale" no hace nada si Rigel aún no deja el formulario listo
        assert "no está esperando" in await cog.handle_button("dale", app_id)

        assert "llenando" in await cog.handle_button("fill", app_id)
        app = store.app_get(app_id)
        assert app["status"] == "llenando" and cog.bot.api.pending_tasks_list[0]["task_id"] == app["task_id"]
        replies[app["task_id"]] = json.dumps({"status": "ready", "filled": ["email: ada@example.com"], "missing": []})
        assert await cog.check_rigel_once() == 1
        assert store.app_get(app_id)["status"] == "revisar"
        text, kw = user.sent[-1]
        assert "sin enviar" in text and f"job:dale:{app_id}" in [c.custom_id for c in kw["view"].children]

        assert "Enviando" in await cog.handle_button("dale", app_id)
        app = store.app_get(app_id)
        assert app["status"] == "enviando" and app["task_phase"] == "submit"
        replies[app["task_id"]] = json.dumps({"status": "sent", "confirmation": "Thanks for applying"})
        await cog.check_rigel_once()
        app = store.app_get(app_id)
        assert app["status"] == "enviada" and app["reminder_id"] == 99
        assert store.get(job.key)["status"] == "postulé"
        assert "Enviada" in user.sent[-1][0]

    asyncio.run(flow())


def test_cog_blocked_fill_falls_back_to_manual(tmp_env, monkeypatch):
    store, job = tmp_env
    import careers.tool as tool_mod
    from cogs import careers as cog_mod

    monkeypatch.setattr(tool_mod, "_store", store)
    user = _FakeUser()
    cog = cog_mod.CareersCog.__new__(cog_mod.CareersCog)
    cog.bot = _FakeBot(user)
    app = store.app_for_job(job.key)
    store.app_update(
        app["id"],
        status="llenando",
        task_id="t1",
        task_phase="fill",
        task_sent_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )
    monkeypatch.setattr(apply_mod, "read_rigel_reply", lambda tid: '{"status": "blocked", "note": "captcha"}')
    asyncio.run(cog.check_rigel_once())
    assert store.app_get(app["id"])["status"] == "lista"
    text, kw = user.sent[-1]
    assert "captcha" in text and f"job:fill:{app['id']}" not in [c.custom_id for c in kw["view"].children]


def test_tool_job_apply_never_sends_and_is_private(tmp_env):
    from careers.tool import tool_job_apply

    assert "Dale" in asyncio.run(tool_job_apply("send", "#1", permission_level=0))
    assert "DENEGADO" in asyncio.run(tool_job_apply("list", permission_level=1))


def test_tools_register_job_apply():
    from tools import get_stable_cloud_tools, retrieve_relevant_tools

    names = [
        t["function"]["name"]
        for t in retrieve_relevant_tools(query="postula a la oferta de python que me mandaste", perm_level=0)
    ]
    assert "job_apply" in names
    lvl1 = {t["function"]["name"] for t in get_stable_cloud_tools(perm_level=1)}
    assert "job_apply" not in lvl1


def test_no_empty_enum_values_in_tool_schemas():
    """Gemini (vía omniroute) rechaza con 400 la petición entera si un enum trae ""."""
    from tools import TOOLS_DEFINITIONS

    def walk(node, path):
        if isinstance(node, dict):
            if "enum" in node:
                assert "" not in node["enum"], path
            for k, v in node.items():
                walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                walk(v, f"{path}[{i}]")

    walk(TOOLS_DEFINITIONS, "TOOLS_DEFINITIONS")


@pytest.mark.asyncio
async def test_verify_job_url_active_cases():
    from unittest.mock import AsyncMock, patch

    from aiohttp import ClientResponse, ClientSession

    # 1. URLs inválidas o vacías
    ok, reason = await apply_mod.verify_job_url_active("")
    assert not ok and "vacía" in reason

    ok, reason = await apply_mod.verify_job_url_active("ftp://example.com/job")
    assert not ok and "esquema" in reason

    # 2. HTTP 200 activa
    mock_resp_active = AsyncMock(spec=ClientResponse)
    mock_resp_active.status = 200
    mock_resp_active.content.read = AsyncMock(
        return_value=b"<html><body><h1>Senior Python Engineer</h1><p>Join our team!</p></body></html>"
    )
    mock_resp_active.__aenter__.return_value = mock_resp_active
    mock_resp_active.__aexit__.return_value = False

    with patch.object(ClientSession, "get", return_value=mock_resp_active):
        ok, reason = await apply_mod.verify_job_url_active("https://jobs.example.com/senior-python")
        assert ok is True
        assert reason == "active"

    # 3. HTTP 404 cerrada
    mock_resp_404 = AsyncMock(spec=ClientResponse)
    mock_resp_404.status = 404
    mock_resp_404.__aenter__.return_value = mock_resp_404
    mock_resp_404.__aexit__.return_value = False

    with patch.object(ClientSession, "get", return_value=mock_resp_404):
        ok, reason = await apply_mod.verify_job_url_active("https://jobs.example.com/closed-job")
        assert ok is False
        assert "404" in reason

    # 4. HTTP 200 con marcador de vacante cerrada en español
    mock_resp_closed = AsyncMock(spec=ClientResponse)
    mock_resp_closed.status = 200
    mock_resp_closed.content.read = AsyncMock(
        return_value="<div>Este empleo ya no está disponible. Revisa otras ofertas.</div>".encode()
    )
    mock_resp_closed.__aenter__.return_value = mock_resp_closed
    mock_resp_closed.__aexit__.return_value = False

    with patch.object(ClientSession, "get", return_value=mock_resp_closed):
        ok, reason = await apply_mod.verify_job_url_active("https://jobs.example.com/expired-job")
        assert ok is False
        assert "cerrada" in reason or "disponible" in reason

    # 5. HTTP 200 con marcador de oferta expirada
    mock_resp_exp = AsyncMock(spec=ClientResponse)
    mock_resp_exp.status = 200
    mock_resp_exp.content.read = AsyncMock(return_value=b"<h1>Aviso</h1><p>Oferta expirada hace 3 dias.</p>")
    mock_resp_exp.__aenter__.return_value = mock_resp_exp
    mock_resp_exp.__aexit__.return_value = False

    with patch.object(ClientSession, "get", return_value=mock_resp_exp):
        ok, reason = await apply_mod.verify_job_url_active("https://jobs.example.com/oferta-expirada")
        assert ok is False
        assert "cerrada" in reason or "expirada" in reason

    # 6. HTTP 200 con marcador en inglés "job closed"
    mock_resp_closed_en = AsyncMock(spec=ClientResponse)
    mock_resp_closed_en.status = 200
    mock_resp_closed_en.content.read = AsyncMock(
        return_value=b"<h1>Acme Corp</h1><p>Sorry, this job closed yesterday.</p>"
    )
    mock_resp_closed_en.__aenter__.return_value = mock_resp_closed_en
    mock_resp_closed_en.__aexit__.return_value = False

    with patch.object(ClientSession, "get", return_value=mock_resp_closed_en):
        ok, reason = await apply_mod.verify_job_url_active("https://jobs.example.com/expired-en")
        assert ok is False
        assert "cerrada" in reason or "job closed" in reason
