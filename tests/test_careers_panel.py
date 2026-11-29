"""
Tests del Hiring Panel en careers (careers/panel.py, careers/apply.py, cogs/careers.py, tools.py):
- Evaluadores ATS, HM 10s Screen y lectores ciegos en modo agile y full.
- Guardián anti-alucinación bullet_problems y descarte de cifras/tecnologías inventadas.
- Marcadores [ADD: ...], extracción de preguntas y sanitización para PDF/HTML final.
- Artefactos PANEL.md y RESUME-IMPROVED.md con atribución.
- Botón job:panel:<id>, comando !panel_cv y tool_job_apply("panel", ...).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from careers import apply as apply_mod
from careers import cv as cv_mod
from careers import panel as panel_mod
from careers import tool as tool_mod
from careers.models import JobPosting
from careers.store import JobStore

FIX = Path(__file__).resolve().parent / "fixtures" / "careers"
MASTER = FIX / "cv_master_test.json"


def _master():
    return cv_mod.load_master(MASTER)


def _confirmed(master):
    for exp in master["experience"] + master["education"]:
        for k in ("start_confirm", "end_confirm", "role_confirm"):
            exp.pop(k, None)
    return master


async def _fake_pdf(html_text, path, executable_path=None):
    assert "[ADD:" not in html_text, "El literal [ADD: no debe aparecer en el HTML/PDF final"
    Path(path).write_bytes(b"%PDF-1.4 fake\n" + html_text.encode()[:300])
    return 1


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
        company="Acme Corp",
        url="https://boards.greenhouse.io/acme/jobs/1",
        tags=["python", "llm"],
        description="Python, LLM agents and RAG. Remote LATAM.",
    )
    store.upsert([job])
    return store, job


# ---------------------------------------------------------------------------
# 1. Marcadores [ADD: ...] y Anti-Alucinación (bullet_problems)
# ---------------------------------------------------------------------------
def test_extract_and_strip_add_markers():
    text = "Optimized LLM inference latency by [ADD: % latency reduction or ms] using RAG caching."
    assert panel_mod.extract_add_markers(text) == ["% latency reduction or ms"]
    clean = panel_mod.strip_add_markers(text)
    assert clean == "Optimized LLM inference latency by using RAG caching."
    assert "[ADD:" not in clean

    multi = "Reduced memory by [ADD: RAM saved] and improved throughput by [ADD: req/sec]."
    assert panel_mod.extract_add_markers(multi) == ["RAM saved", "req/sec"]
    clean_multi = panel_mod.strip_add_markers(multi)
    assert clean_multi == "Reduced memory by and improved throughput by."


def test_bullet_problems_blocks_hallucinations():
    master = _confirmed(_master())
    facts = apply_mod.applicant_facts(master, "en")

    # Bullet verificado del maestro
    good = "Built an LLM assistant in Python with 100+ tools."
    assert panel_mod.bullet_problems(good, master, facts) == []

    # Bullet con marcador [ADD: ...] pero hechos válidos
    good_add = "Built an LLM assistant in Python with [ADD: metric of success]."
    assert panel_mod.bullet_problems(good_add, master, facts) == []

    # Cifra inventada (ej. 8 years)
    fake_number = "Built an LLM assistant with 8 years of Python."
    probs_num = panel_mod.bullet_problems(fake_number, master, facts)
    assert any("cifra 8" in p for p in probs_num)

    # Tecnología no presente en el maestro (ej. Kubernetes)
    fake_tech = "Managed Kubernetes clusters and Helm charts."
    probs_tech = panel_mod.bullet_problems(fake_tech, master, facts)
    assert any("kubernetes" in p for p in probs_tech)
    assert any("helm" in p for p in probs_tech)

    # Vacío o solo marcador
    assert panel_mod.bullet_problems("", master, facts) == ["vacío"]
    assert panel_mod.bullet_problems("[ADD: metric]", master, facts) == ["vacío"]


# ---------------------------------------------------------------------------
# 2. Hiring Panel: Modo Agile y Modo Full
# ---------------------------------------------------------------------------
def _make_panel_fake_llm():
    async def complete(messages):
        sys_prompt = messages[0]["content"]
        if "Automated ATS Screen" in sys_prompt:
            return json.dumps(
                {
                    "verdict": "REJECT" if "Before" in messages[1]["content"] else "PASS",
                    "score": 65 if "Before" in messages[1]["content"] else 92,
                    "keywords_matched": ["python", "rag"],
                    "keywords_missing": ["docker"],
                    "reasons": [{"quote": "Built an LLM assistant", "issue": "Missing business metric"}],
                }
            )
        if "The Hiring Manager - 10s Screen" in sys_prompt:
            return json.dumps(
                {
                    "verdict": "INTERVIEW",
                    "first_impression": "Strong Python background, needs more quantified metrics.",
                    "interview_questions": ["How did you evaluate vector search accuracy?"],
                    "weakest_lines": ["Built an LLM assistant in Python with 100+ tools."],
                }
            )
        if "isolated blind reader" in sys_prompt:
            persona = "HIRE"
            if "Competitor" in sys_prompt:
                persona = "MAYBE"
            elif "CEO" in sys_prompt or "Recruiter" in sys_prompt or "Teammate" in sys_prompt:
                persona = "HIRE"
            return json.dumps(
                {
                    "verdict": persona,
                    "worst_line": "Built an LLM assistant in Python with 100+ tools.",
                    "problems": ["Vague impact", "No latency numbers"],
                }
            )
        if "expert technical resume rewriter" in sys_prompt or "reescritor experto" in sys_prompt:
            return json.dumps(
                {
                    "summary": "Software Engineer specialized in Python LLM assistants and vector search with Docker.",
                    "bullets": [
                        {
                            "original": "Built an LLM assistant in Python with 100+ tools.",
                            "improved": "Built an LLM assistant in Python with 100+ tools, reducing response time by [ADD: % reduction].",
                        }
                    ],
                    "add_questions": ["What was the percentage reduction in response time?"],
                }
            )
        # Fallback genérico
        return "{}"

    return complete


@pytest.mark.asyncio
async def test_run_panel_agile_mode():
    master = _confirmed(_master())
    facts = apply_mod.applicant_facts(master, "en")
    job = {
        "title": "Senior Backend Engineer",
        "company": "Acme",
        "description": "Python, RAG, vector search, LLM systems.",
    }
    cv_md = cv_mod.render_markdown(cv_mod.tailor(master, "Python RAG", max_bullets=2), "en")

    llm = _make_panel_fake_llm()
    res = await panel_mod.run_panel(cv_md, job, master, facts, "en", mode="agile", complete=llm)

    assert res.mode == "agile"
    # Agile corre ats, hm_screen y 3 lectores clave
    assert set(res.readers.keys()) == {"hiring_manager", "ceo", "recruiter"}
    assert "ATS:" in res.verdict
    assert "HM: INTERVIEW" in res.verdict
    assert "Panel:" in res.verdict

    # Reconstrucción híbrida y preguntas [ADD]
    assert len(res.add_questions) >= 1
    assert any("percentage reduction" in q or "% reduction" in q for q in res.add_questions)
    assert res.bullets_tailored_count == 1
    assert "[ADD:" in res.resume_improved_md
    assert "[ADD:" not in res.clean_cv_md

    # Artefactos y atribución
    assert panel_mod.PANEL_ATTRIBUTION in res.panel_md
    assert panel_mod.PANEL_ATTRIBUTION in res.resume_improved_md


@pytest.mark.asyncio
async def test_run_panel_full_mode(tmp_path):
    master = _confirmed(_master())
    facts = apply_mod.applicant_facts(master, "en")
    job = {
        "title": "Lead AI Engineer",
        "company": "Beta Corp",
        "description": "Python, LLM, multi-agent architecture.",
    }
    cv_md = cv_mod.render_markdown(cv_mod.tailor(master, "Python LLM", max_bullets=2), "en")

    llm = _make_panel_fake_llm()
    res = await panel_mod.run_panel(cv_md, job, master, facts, "en", mode="full", complete=llm)

    assert res.mode == "full"
    # Full corre los 5 lectores
    assert set(res.readers.keys()) == {"hiring_manager", "competitor", "ceo", "recruiter", "teammate"}
    assert len(res.flaws) >= 1

    panel_file, resume_file = panel_mod.write_panel_artifacts(tmp_path, res)
    assert panel_file.exists() and resume_file.exists()
    assert panel_mod.PANEL_ATTRIBUTION in panel_file.read_text(encoding="utf-8")
    assert panel_mod.PANEL_ATTRIBUTION in resume_file.read_text(encoding="utf-8")

    summary_str = panel_mod.format_panel_summary(res, "en")
    assert "Hiring Panel (FULL)" in summary_str
    assert "Preguntas [ADD]" in summary_str


# ---------------------------------------------------------------------------
# 3. Integración en apply.build_package con Hiring Panel y preguntas [ADD]
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_build_package_with_panel_and_add_questions(tmp_env):
    store, job = tmp_env
    app = store.app_for_job(job.key)
    master = _confirmed(_master())
    apply_mod.applicant_facts(master, "en")

    # LLM que maneja package_messages y luego las llamadas del Hiring Panel
    panel_llm = _make_panel_fake_llm()

    async def complete(messages):
        sys_prompt = messages[0]["content"]
        if "Preparas postulaciones" in sys_prompt:
            return json.dumps(
                {
                    "summary": "Python engineer building LLM agents with vector search and Docker.",
                    "cover_letter": "I built an LLM assistant in Python with 100+ tools.",
                    "answers": {"why_this_role": "Python and AI agents."},
                    "fit": ["Python: assistant with tools"],
                    "gaps": [],
                }
            )
        return await panel_llm(messages)

    pkg = await apply_mod.build_package(
        store,
        app["id"],
        dict(store.get(job.key)),
        master=master,
        complete=complete,
        pdf_renderer=_fake_pdf,
        run_panel=True,
    )

    assert pkg.panel_verdict != ""
    assert "ATS:" in pkg.panel_verdict
    assert len(pkg.add_questions) >= 1
    assert pkg.bullets_tailored >= 1

    # Formato de Discord DM
    fmt = apply_mod.format_package(pkg, dict(store.get(job.key)))
    assert "🎯 **Hiring Panel:**" in fmt
    assert "📌 **Preguntas [ADD] para mejorar tu cv_master.json:**" in fmt

    # Nota en el Vault
    vault_text = Path(pkg.vault_note).read_text(encoding="utf-8")
    assert "## Hiring Panel" in vault_text
    assert "Preguntas [ADD]" in vault_text

    # Artefactos en apps_dir
    app_dir = apply_mod.apps_dir(app["id"])
    assert (app_dir / "PANEL.md").exists()
    assert (app_dir / "RESUME-IMPROVED.md").exists()
    assert panel_mod.PANEL_ATTRIBUTION in (app_dir / "PANEL.md").read_text(encoding="utf-8")

    # Verificación estricta: el PDF NO contiene [ADD:
    pdf_bytes = Path(pkg.cv_pdf).read_bytes()
    assert b"[ADD:" not in pdf_bytes


@pytest.mark.asyncio
async def test_build_package_hybrid_bullets_anti_hallucination(tmp_env):
    """Verifica que si package_messages devuelve bullets con cifras falsas, se descarten."""
    store, job = tmp_env
    app = store.app_for_job(job.key)
    master = _confirmed(_master())

    async def fake_llm(messages):
        return json.dumps(
            {
                "summary": "Python engineer with Docker and vector search.",
                "cover_letter": "I built an LLM assistant.",
                "answers": {},
                "fit": ["Python"],
                "gaps": [],
                "bullets": [
                    {
                        "original": "Built an LLM assistant in Python with 100+ tools.",
                        "improved": "Managed Kubernetes cluster with 8 years of AWS experience.",  # Alucinación
                    },
                    {
                        "original": "Linked 4 nodes over WebSockets.",
                        "improved": "Linked 4 nodes over WebSockets with [ADD: throughput in msg/s].",  # Válido con ADD
                    },
                ],
            }
        )

    pkg = await apply_mod.build_package(
        store,
        app["id"],
        dict(store.get(job.key)),
        master=master,
        complete=fake_llm,
        pdf_renderer=_fake_pdf,
        run_panel=False,
    )

    # El bullet falso fue bloqueado, solo el bullet válido con [ADD] se aceptó
    assert pkg.bullets_tailored == 1
    assert "throughput in msg/s" in pkg.add_questions
    assert b"Kubernetes" not in Path(pkg.cv_pdf).read_bytes()
    assert b"[ADD:" not in Path(pkg.cv_pdf).read_bytes()


# ---------------------------------------------------------------------------
# 4. Integración en Discord Cog y herramientas
# ---------------------------------------------------------------------------
class _FakeUser:
    def __init__(self):
        self.sent = []

    async def send(self, text, **kwargs):
        self.sent.append((text, kwargs))


class _FakeBot:
    def __init__(self, user):
        self.user = user

    def get_user(self, uid):
        return self.user

    async def fetch_user(self, uid):
        return self.user

    def get_cog(self, name):
        return None


def test_package_view_has_panel_button():
    from cogs.careers import BUTTON_PREFIX, package_view

    view = package_view(42, "lever")
    custom_ids = [btn.custom_id for btn in view.children]
    assert f"{BUTTON_PREFIX}panel:42" in custom_ids


@pytest.mark.asyncio
async def test_cog_run_panel_on_app(tmp_env, monkeypatch):
    store, job = tmp_env
    import cogs.careers as cog_mod

    monkeypatch.setattr(tool_mod, "_store", store)
    monkeypatch.setattr(cv_mod, "default_master_path", lambda: MASTER)
    monkeypatch.setattr(
        cv_mod, "load_master", lambda path=None: _confirmed(json.loads(MASTER.read_text(encoding="utf-8")))
    )
    monkeypatch.setattr(cv_mod, "render_pdf", _fake_pdf)

    # Mock de run_panel para no requerir llamadas de red
    fake_panel_res = panel_mod.PanelResult(
        mode="full",
        verdict="ATS: REJECT -> PASS · HM: INTERVIEW · Panel: 4 HIRE, 1 MAYBE",
        before_ats={"verdict": "REJECT"},
        after_ats={"verdict": "PASS"},
        hm_screen={"verdict": "INTERVIEW", "first_impression": "Perfil sólido."},
        readers={"hiring_manager": {"verdict": "HIRE"}},
        flaws=["Falta métrica de latencia"],
        add_questions=["¿Cuál fue la reducción de latencia?"],
        summary_improved="Python engineer building LLM assistants.",
        bullets_improved=[],
        bullets_tailored_count=0,
        panel_md=f"# Report\n\n---\n*{panel_mod.PANEL_ATTRIBUTION}*\n",
        resume_improved_md=f"# CV\n\n---\n*{panel_mod.PANEL_ATTRIBUTION}*\n",
        clean_cv_md="# CV",
    )
    monkeypatch.setattr(panel_mod, "run_panel", AsyncMock(return_value=fake_panel_res))

    user = _FakeUser()
    cog = cog_mod.CareersCog.__new__(cog_mod.CareersCog)
    cog.bot = _FakeBot(user)
    cog._busy = set()

    app_id = int(store.app_for_job(job.key)["id"])

    # Ejecutar vía handle_button("panel", app_id)
    reply = await cog.handle_button("panel", app_id)
    assert "Hiring Panel completado" in reply

    # Verificar mensaje por DM al Creador
    assert len(user.sent) >= 1
    dm_text, dm_kw = user.sent[-1]
    assert "Reporte Hiring Panel" in dm_text
    assert "ATS: REJECT -> PASS" in dm_text
    assert len(dm_kw.get("files", [])) == 2
    filenames = [f.filename for f in dm_kw["files"]]
    assert "RESUME-IMPROVED.md" in filenames
    assert any(fn.endswith(".pdf") for fn in filenames)


@pytest.mark.asyncio
async def test_tool_job_apply_panel_action(tmp_env, monkeypatch):
    store, job = tmp_env

    mock_cog = MagicMock()
    mock_cog.run_panel_on_app = AsyncMock(return_value="🎯 Hiring Panel completado para #12.")
    monkeypatch.setattr(tool_mod, "_careers_cog", lambda: mock_cog)

    # Permiso nivel 0 (Creador)
    res = await tool_mod.tool_job_apply("panel", "#12", permission_level=0)
    assert "Hiring Panel completado para #12" in res
    mock_cog.run_panel_on_app.assert_awaited_once_with(12, mode="full")

    # Permiso nivel 1 (denegado)
    denied = await tool_mod.tool_job_apply("panel", "#12", permission_level=1)
    assert "ACCESO DENEGADO" in denied


def test_tools_schema_includes_panel():
    import tools

    tool_def = next((t for t in tools.TOOLS_DEFINITIONS if t["function"]["name"] == "job_apply"), None)
    assert tool_def is not None
    action_prop = tool_def["function"]["parameters"]["properties"]["action"]
    assert "panel" in action_prop["enum"]
    assert "panel:" in tool_def["function"]["description"]
