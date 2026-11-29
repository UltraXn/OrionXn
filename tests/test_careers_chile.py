"""
Tests para el Plan Chileno de Portales de Empleo en OrionXn:
- Parsers: Chiletrabajos, Computrabajo, Lever, Teamtailor
- Conversión de CLP a USD en JobPosting.salary_usd_month()
- score_job con ofertas híbridas y presenciales en Chile (gate="PASS")
- Comandos Discord: cmd_trabajos con tokens chilenos y cmd_chile (!chile)
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncio

import pytest

from careers import radar, sources
from careers.models import JobPosting
from careers.profile import JobProfile, _is_in_chile, score_job

CHILETRABAJOS_SAMPLE_HTML = """
<div class="job-item with-thumb destacado no-hover">
  <div class="col-sm-12 px-0" onclick="window.location.href='https://www.chiletrabajos.cl/trabajo/ingeniero-infraestructura-ti-3921397';">
    <h2 class="title overflow-hidden">
      <a class="font-weight-bold" href="https://www.chiletrabajos.cl/trabajo/ingeniero-infraestructura-ti-3921397">Ingeniero Infraestructura TI</a>
    </h2>
    <h3 class="meta">
      E-mining technology sa,
      <a href="https://www.chiletrabajos.cl/ciudad/valparaiso.html">Valparaíso</a>
    </h3>
  </div>
  <div class="col-sm-12 px-0 mt-2">
    <p class="description">Buscamos ingeniero con experiencia en Linux, Docker y Python presencial.</p>
  </div>
  <a class="btn guardar" data-id="3921397" href="#">Guardar</a>
</div>
<div class="job-item">
  <h2 class="title">
    <a href="/trabajo/desarrollador-python-remoto-3921398">Desarrollador Python Remoto</a>
  </h2>
  <h3 class="meta">TechCorp SpA, Santiago</h3>
  <p class="description">Trabajo 100% teletrabajo home office desde cualquier parte de Chile.</p>
</div>
"""

COMPUTRABAJO_SAMPLE_HTML = """
<article class="box_offer sel" data-id="670B64E504955A5661373E686DCF3405">
  <h2 class="fs18 fwB prB">
    <a class="js-o-link fc_base" href="/ofertas-de-trabajo/oferta-de-trabajo-de-analista-programador-net-python-670B64E504955A5661373E686DCF3405#lc=1">
      Analista Programador Python
    </a>
  </h2>
  <p class="dFlex vm_fx fs16 fc_base mt5">
    <a class="fc_base t_ellipsis" offer-grid-article-company-url="" href="https://cl.computrabajo.com/kibernum">
      Kibernum S.A.
    </a>
  </p>
  <p class="fs16 fc_base mt5">
    <span class="mr10">Santiago Centro, R.Metropolitana</span>
  </p>
  <div class="fs13 mt15">
    <span class="dIB mr10">Presencial y remoto</span>
    <span class="dIB">$ 1.500.000 (Mensual)</span>
  </div>
</article>
"""

LEVER_SAMPLE_JSON = [
    {
        "id": "lever-101",
        "text": "Full Stack Software Engineer",
        "hostedUrl": "https://jobs.lever.co/fintual/lever-101",
        "categories": {
            "location": "Santiago, Chile",
            "team": "Engineering",
            "department": "Tech",
            "commitment": "Full time",
        },
        "workplaceType": "hybrid",
        "descriptionPlain": "Buscamos Full Stack Software Engineer en Santiago con Python, React y TypeScript.",
        "createdAt": 1729680000000,
    }
]

TEAMTAILOR_SAMPLE_JSON = {
    "version": "https://jsonfeed.org/version/1",
    "items": [
        {
            "id": "tt-202",
            "title": "Backend Developer Python / FastAPI",
            "url": "https://global66.teamtailor.com/jobs/tt-202",
            "date_published": "2026-11-01T12:00:00Z",
            "content_html": "<p>Únete a Global66 como Backend Developer remoto trabajando con Python, FastAPI y PostgreSQL.</p>",
            "_jobposting": {
                "title": "Backend Developer Python / FastAPI",
                "jobLocation": [
                    {
                        "address": {
                            "addressLocality": "Las Condes",
                            "addressRegion": "Región Metropolitana",
                            "addressCountry": "Chile",
                        }
                    }
                ],
            },
        }
    ],
}


# ---------------------------------------------------------------------------
# 1. Parsers
# ---------------------------------------------------------------------------
def test_parse_chiletrabajos():
    jobs = sources.parse_chiletrabajos(CHILETRABAJOS_SAMPLE_HTML)
    assert len(jobs) == 2

    j1 = jobs[0]
    assert j1.source == "chiletrabajos"
    assert j1.title == "Ingeniero Infraestructura TI"
    assert j1.ext_id == "3921397"
    assert j1.company == "E-mining technology sa"
    assert "Valparaíso" in j1.location
    assert j1.remote is False
    assert j1.remote_scope == "presencial Chile"
    assert j1.url == "https://www.chiletrabajos.cl/trabajo/ingeniero-infraestructura-ti-3921397"
    assert "Linux, Docker" in j1.description

    j2 = jobs[1]
    assert j2.source == "chiletrabajos"
    assert j2.title == "Desarrollador Python Remoto"
    assert j2.ext_id == "3921398"
    assert j2.company == "TechCorp SpA"
    assert j2.remote is True
    assert j2.remote_scope == "remoto Chile"
    assert j2.url == "https://www.chiletrabajos.cl/trabajo/desarrollador-python-remoto-3921398"


def test_parse_computrabajo():
    jobs = sources.parse_computrabajo(COMPUTRABAJO_SAMPLE_HTML)
    assert len(jobs) == 1

    j = jobs[0]
    assert j.source == "computrabajo"
    assert j.ext_id == "670B64E504955A5661373E686DCF3405"
    assert j.title == "Analista Programador Python"
    assert j.company == "Kibernum S.A."
    assert "Santiago Centro" in j.location
    assert j.remote is True
    assert j.remote_scope == "híbrido Chile"
    assert j.salary_min == 1500000.0
    assert j.salary_max == 1500000.0
    assert j.salary_currency == "CLP"
    assert j.salary_period == "month"
    assert not j.url.endswith("#lc=1")
    assert j.url.startswith("https://cl.computrabajo.com/")


def test_parse_lever_jobs():
    jobs = sources.parse_lever_jobs(LEVER_SAMPLE_JSON, "fintual")
    assert len(jobs) == 1

    j = jobs[0]
    assert j.source == "chile_startups"
    assert j.company == "Fintual"
    assert j.title == "Full Stack Software Engineer"
    assert j.ext_id == "lever-101"
    assert j.remote is True
    assert j.remote_scope == "híbrido Chile"
    assert "Santiago" in j.location
    assert "Python, React" in j.description
    assert j.url == "https://jobs.lever.co/fintual/lever-101"


def test_parse_teamtailor_jobs():
    jobs = sources.parse_teamtailor_jobs(TEAMTAILOR_SAMPLE_JSON, "Global66")
    assert len(jobs) == 1

    j = jobs[0]
    assert j.source == "chile_startups"
    assert j.company == "Global66"
    assert j.title == "Backend Developer Python / FastAPI"
    assert j.ext_id == "tt-202"
    assert j.remote is True
    assert j.remote_scope == "remoto Chile"
    assert "Las Condes" in j.location
    assert j.url == "https://global66.teamtailor.com/jobs/tt-202"


# ---------------------------------------------------------------------------
# 2. Conversión CLP a USD
# ---------------------------------------------------------------------------
def test_salary_clp_to_usd_conversion():
    # 950.000 CLP / mes -> ~1000 USD / mes
    j_month = JobPosting(
        source="computrabajo",
        ext_id="1",
        title="Python Dev",
        company="SpA",
        url="https://example.com",
        salary_min=950000.0,
        salary_max=950000.0,
        salary_currency="CLP",
        salary_period="month",
    )
    assert j_month.salary_usd_month() == pytest.approx(1000.0)

    # 1.900.000 CLP / mes -> 2000 USD / mes
    j_month2 = JobPosting(
        source="computrabajo",
        ext_id="2",
        title="Senior Python Dev",
        company="SpA",
        url="https://example.com",
        salary_min=1900000.0,
        salary_currency="CLP",
        salary_period="month",
    )
    assert j_month2.salary_usd_month() == pytest.approx(2000.0)

    # Anual: 22.800.000 CLP / año -> 2000 USD / mes
    j_year = JobPosting(
        source="computrabajo",
        ext_id="3",
        title="Lead Dev",
        company="SpA",
        url="https://example.com",
        salary_min=22800000.0,
        salary_currency="CLP",
        salary_period="year",
    )
    assert j_year.salary_usd_month() == pytest.approx(2000.0)

    # USD estándar sigue funcionando
    j_usd = JobPosting(
        source="getonbrd",
        ext_id="4",
        title="Dev",
        company="SpA",
        url="https://example.com",
        salary_min=3000.0,
        salary_currency="USD",
        salary_period="month",
    )
    assert j_usd.salary_usd_month() == pytest.approx(3000.0)


# ---------------------------------------------------------------------------
# 3. score_job y _is_in_chile
# ---------------------------------------------------------------------------
def test_is_in_chile_helper():
    assert _is_in_chile(JobPosting(source="chiletrabajos", ext_id="1", title="a", company="b", url="")) is True
    assert _is_in_chile(JobPosting(source="computrabajo", ext_id="2", title="a", company="b", url="")) is True
    assert _is_in_chile(JobPosting(source="chile_startups", ext_id="3", title="a", company="b", url="")) is True
    assert (
        _is_in_chile(
            JobPosting(source="getonbrd", ext_id="4", title="a", company="b", url="", location="Santiago, Chile")
        )
        is True
    )
    assert (
        _is_in_chile(JobPosting(source="remotive", ext_id="5", title="a", company="b", url="https://example.cl/jobs/1"))
        is True
    )
    assert (
        _is_in_chile(
            JobPosting(source="remotive", ext_id="6", title="a", company="b", url="", location="Berlin, Germany")
        )
        is False
    )


def test_score_job_chile_onsite_and_hybrid_pass():
    prof = JobProfile(remote_only=True)

    # 1. Oferta presencial en Santiago de Chile -> debe ser PASS con razón en Chile
    j_onsite_cl = JobPosting(
        source="chiletrabajos",
        ext_id="cl-1",
        title="Desarrollador Python Backend",
        company="Empresa Chilena SpA",
        url="https://www.chiletrabajos.cl/trabajo/dev-1",
        location="Santiago, Chile",
        remote=False,
        description="Pide python, fastapi, postgresql y docker de forma presencial en Providencia.",
    )
    scored = score_job(j_onsite_cl, prof)
    assert scored.gate == "PASS"
    assert scored.score >= 50
    assert any("en Chile (híbrido/presencial)" in r for r in scored.reasons)

    # 2. Oferta remota en Chile -> PASS con razón remoto Chile
    j_remote_cl = JobPosting(
        source="computrabajo",
        ext_id="cl-2",
        title="Full Stack Engineer Python React",
        company="Startup CL",
        url="https://cl.computrabajo.com/ofertas/dev-2",
        location="Las Condes, Chile",
        remote=True,
        description="Trabajo 100% remoto en Chile con Python y React.",
    )
    scored_rem = score_job(j_remote_cl, prof)
    assert scored_rem.gate == "PASS"
    assert scored_rem.score >= 50
    assert any("remoto Chile" in r for r in scored_rem.reasons)

    # 3. Oferta presencial en el extranjero -> debe seguir siendo FAIL por no remoto
    j_onsite_foreign = JobPosting(
        source="linkedin",
        ext_id="us-1",
        title="Python Developer",
        company="Foreign Corp",
        url="https://linkedin.com/jobs/view/us-1",
        location="New York, USA",
        remote=False,
        description="Pide python presencial en NYC.",
    )
    scored_fail = score_job(j_onsite_foreign, prof)
    assert scored_fail.gate == "FAIL"
    assert scored_fail.score == 0
    assert "no es remoto" in scored_fail.reasons


# ---------------------------------------------------------------------------
# 4. Comandos Discord: cmd_trabajos y cmd_chile
# ---------------------------------------------------------------------------
def test_cmd_trabajos_chile_tokens(monkeypatch):
    import config
    from cogs import careers as cog_mod

    called = []

    async def fake_job_search(query="", sources_="", permission_level=0):
        called.append((query, sources_))
        return "fake search results"

    monkeypatch.setattr(cog_mod, "tool_job_search", fake_job_search)
    cog = cog_mod.CareersCog.__new__(cog_mod.CareersCog)

    class FakeUser:
        def __init__(self, uid):
            self.id = uid

        async def send(self, text, **kwargs):
            pass

    class FakeCtx:
        def __init__(self):
            self.author = FakeUser(config.CREATOR_ID)
            self.guild = None

        async def send(self, text, **kwargs):
            pass

        def typing(self):
            class FakeTyping:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *a):
                    pass

            return FakeTyping()

    ctx = FakeCtx()

    # Búsqueda con "chile"
    asyncio.run(cog.cmd_trabajos.callback(cog, ctx, consulta="chile python"))
    assert len(called) == 1
    query, srcs = called[0]
    assert srcs == "chiletrabajos,computrabajo,chile_startups,getonbrd"
    assert query == "python"

    # Búsqueda con "santiago"
    called.clear()
    asyncio.run(cog.cmd_trabajos.callback(cog, ctx, consulta="backend santiago"))
    assert len(called) == 1
    query, srcs = called[0]
    assert srcs == "chiletrabajos,computrabajo,chile_startups,getonbrd"
    assert query == "backend"


def test_cmd_chile_command(monkeypatch):
    import config
    from cogs import careers as cog_mod

    sent_messages = []

    cog = cog_mod.CareersCog.__new__(cog_mod.CareersCog)

    test_jobs = [
        JobPosting(
            source="chiletrabajos",
            ext_id="101",
            title="Python Developer",
            company="Startup SpA",
            url="https://example.cl/101",
            location="Santiago, Chile",
            remote=False,
            score=85,
            gate="PASS",
        )
    ]

    async def fake_search_jobs(queries, profile, *, source_names=(), store=None, **kwargs):
        assert set(source_names) == {"chiletrabajos", "computrabajo", "chile_startups", "getonbrd"}
        res = radar.SearchResult()
        res.jobs = test_jobs
        res.counts = {"chiletrabajos": 1}
        return res

    monkeypatch.setattr(radar, "search_jobs", fake_search_jobs)

    class FakeStore:
        def app_for_job(self, key):
            return {"id": 42, "key": key}

    monkeypatch.setattr(cog_mod, "get_store", lambda: FakeStore())

    class FakeUser:
        def __init__(self, uid):
            self.id = uid

        async def send(self, text, **kwargs):
            sent_messages.append((text, kwargs.get("view")))

    class FakeCtx:
        def __init__(self):
            self.author = FakeUser(config.CREATOR_ID)
            self.guild = None

        async def send(self, text, **kwargs):
            sent_messages.append((text, kwargs.get("view")))

        def typing(self):
            class FakeTyping:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *a):
                    pass

            return FakeTyping()

    ctx = FakeCtx()
    asyncio.run(cog.cmd_chile.callback(cog, ctx, consulta="python chile"))
    assert len(sent_messages) >= 1
    text, view = sent_messages[0]
    assert "Ofertas de Empleo en Chile" in text
    assert "Python Developer" in text
    assert view is not None
    # Verifica que los botones del radar_view estén presentes
    assert any("prep:42" in getattr(btn, "custom_id", "") for btn in view.children)
    assert any("skip:42" in getattr(btn, "custom_id", "") for btn in view.children)
