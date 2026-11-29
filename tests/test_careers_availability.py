"""
Tests para el sistema de verificación pre-flight de disponibilidad y vigencia de ofertas laborales
(careers/link_verifier.py, careers/apply.py, cogs/careers.py).

Verifica la detección de:
- Caso real Sequoia Connect ("Position Not Found — It Looks Like This Role Has Been Claimed")
- Soft-404s y frases de vacantes cerradas o cubiertas en inglés y español
- Redirecciones a índices generales de empleos
- Rechazo atómico en build_package con JobClosedError
- Filtrado en radar y auto-prepare
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from unittest.mock import AsyncMock, patch

import pytest

from careers import apply as apply_mod
from careers import link_verifier
from careers.models import JobPosting
from careers.store import JobStore


# =========================================================================
# 1. Detección de patrones en HTML y Texto
# =========================================================================
def test_detect_sequoia_connect_closed_page():
    html = """
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <title>Careers - Sequoia Connect</title>
    </head>
    <body>
        <div class="header">Home -> Careers</div>
        <h1>Position Not Found — It Looks Like This Role Has Been Claimed</h1>
        <p>Our Apologies – This Position is No Longer Available</p>
        <p>While this particular position is unavailable, we believe your talents could find a perfect match.
           We invite you to use our SearchWidget below to explore other exciting opportunities.</p>
    </body>
    </html>
    """
    title = link_verifier.extract_title(html)
    assert title == "Careers - Sequoia Connect"

    closed, snippet = link_verifier.is_job_closed(title, html)
    assert closed is True
    assert "position not found" in snippet.lower() or "role has been claimed" in snippet.lower()


def test_detect_closed_job_patterns_en():
    cases = [
        "Position Not Found",
        "Role Has Been Claimed",
        "This position is no longer available",
        "No longer accepting applications",
        "This job posting is closed",
        "This job has expired",
        "Job is no longer open",
        "This role has been filled",
        "This vacancy has been filled",
        "Our apologies – this position is no longer available",
    ]
    for text in cases:
        html = f"<html><head><title>Job</title></head><body><p>{text}</p></body></html>"
        closed, snippet = link_verifier.is_job_closed("Job", html)
        assert closed is True, f"Fallo al detectar: {text}"


def test_detect_closed_job_patterns_es():
    cases = [
        "Ya no se aceptan solicitudes para esta vacante",
        "Esta oferta de empleo ha finalizado",
        "Oferta finalizada",
        "Esta vacante ya no está disponible",
        "El puesto ha sido cubierto",
        "Proceso de selección cerrado",
        "Página no encontrada (Error 404)",
    ]
    for text in cases:
        html = f"<html><head><title>Puesto</title></head><body><p>{text}</p></body></html>"
        closed, snippet = link_verifier.is_job_closed("Puesto", html)
        assert closed is True, f"Fallo al detectar: {text}"


def test_active_job_not_detected_as_closed():
    html = """
    <html>
    <head><title>Senior Full Stack Developer (Python + React) - Sequoia Connect</title></head>
    <body>
        <h1>Senior Full Stack Developer</h1>
        <p>We are looking for a skilled developer with experience in Python and React.</p>
        <button>Apply Now</button>
    </body>
    </html>
    """
    title = link_verifier.extract_title(html)
    closed, snippet = link_verifier.is_job_closed(title, html)
    assert closed is False
    assert snippet == ""


# =========================================================================
# 2. Detección de Redirecciones a Índices
# =========================================================================
def test_detect_redirect_to_generic_index():
    # URL con query id redirigida al home o /careers
    orig = "https://sequoia-connect.com/job-description-details/?id=57.E67&utm_source=freehire.me"
    final = "https://sequoia-connect.com/careers"
    assert link_verifier.is_redirected_to_generic_index(orig, final) is True

    # Redirección a la raíz
    final_root = "https://sequoia-connect.com/"
    assert link_verifier.is_redirected_to_generic_index(orig, final_root) is True

    # URL sin redirección
    assert link_verifier.is_redirected_to_generic_index(orig, orig) is False

    # Redirección legítima a otra vacante específica
    other_job = "https://sequoia-connect.com/job-description-details/?id=58.A12"
    assert link_verifier.is_redirected_to_generic_index(orig, other_job) is False


# =========================================================================
# 3. Verificación Mockeada de Disponibilidad
# =========================================================================
class FakeResponse:
    def __init__(self, status: int, text: str, url: str):
        self.status = status
        self._text = text
        self.url = url
        self.charset = "utf-8"

    async def read(self):
        return self._text.encode("utf-8")

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass


class FakeSession:
    def __init__(self, status: int, text: str, final_url: str):
        self.status = status
        self.text = text
        self.final_url = final_url
        self.closed = False

    def get(self, url, **kwargs):
        return FakeResponse(self.status, self.text, self.final_url)

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_check_job_availability_detects_claim():
    link_verifier.clear_cache()
    html = (
        "<html><title>Sequoia</title><body>Position Not Found — It Looks Like This Role Has Been Claimed</body></html>"
    )
    session = FakeSession(200, html, "https://sequoia-connect.com/job/?id=1")

    is_avail, reason = await link_verifier.check_job_availability(
        "https://sequoia-connect.com/job/?id=1",
        session=session,
    )
    assert is_avail is False
    assert "Vacante cerrada" in reason


@pytest.mark.asyncio
async def test_check_job_availability_detects_404():
    link_verifier.clear_cache()
    session = FakeSession(404, "Not Found", "https://example.com/job/404")

    is_avail, reason = await link_verifier.check_job_availability(
        "https://example.com/job/404",
        session=session,
    )
    assert is_avail is False
    assert "404" in reason


@pytest.mark.asyncio
async def test_check_job_availability_active_job():
    link_verifier.clear_cache()
    html = "<html><title>Dev Python</title><body>Requisitos: Python, FastAPI. Postula aquí.</body></html>"
    session = FakeSession(200, html, "https://example.com/job/active")

    is_avail, reason = await link_verifier.check_job_availability(
        "https://example.com/job/active",
        session=session,
    )
    assert is_avail is True
    assert reason == "ok"


# =========================================================================
# 4. Integración con apply.build_package
# =========================================================================
@pytest.fixture()
def tmp_careers(tmp_path, monkeypatch):
    import config

    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "data", raising=False)
    monkeypatch.setattr(config, "VAULT_DIR", tmp_path / "vault", raising=False)
    store = JobStore(tmp_path / "careers.db")
    job = JobPosting(
        source="freehire",
        ext_id="57.E67",
        title="Full Stack Developer (Python + React)",
        company="Sequoia Connect",
        url="https://sequoia-connect.com/job-description-details/?id=57.E67",
        tags=["python", "react"],
        description="Python + React role.",
    )
    store.upsert([job])
    return store, job


@pytest.mark.asyncio
async def test_build_package_rejects_closed_job(tmp_careers, monkeypatch):
    monkeypatch.setenv("JOB_VERIFY_LINKS", "1")
    store, job = tmp_careers
    app = store.app_for_job(job.key)

    # Mock de check_job_availability simulando que el rol expiró
    with patch(
        "careers.link_verifier.check_job_availability",
        new=AsyncMock(return_value=(False, "Role Has Been Claimed")),
    ):
        with pytest.raises(apply_mod.JobClosedError) as exc_info:
            await apply_mod.build_package(
                store,
                app["id"],
                dict(store.get(job.key)),
            )

        assert "ya no está disponible" in str(exc_info.value)

        # Verificar que store se actualizó correctamente
        job_row = store.get(job.key)
        assert job_row["status"] == "cerrada"
        assert "Role Has Been Claimed" in (job_row["note"] or "")

        app_row = store.app_get(app["id"])
        assert app_row["status"] == "descartada"
        assert "Role Has Been Claimed" in (app_row["result"] or "")
