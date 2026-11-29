"""Regresión de Judgment Day v2: secretos actuales, baseline, SQLi por variable, AsyncBlock y alcance.

Los secretos se generan en tiempo de ejecución (valores sintéticos con formato real) para que el
propio archivo de tests no contenga literales que el escáner deba detectar.
"""

import ast
import json
import random
import string
from pathlib import Path

import pytest

from scripts.judgment_day import (
    DecisionLens,
    HardwareLens,
    JudgmentDayAuditor,
    SecLens,
    parse_porcelain_paths,
)

_rnd = random.Random(1234)  # noqa: S311


def _fake(n, alphabet=string.ascii_letters + string.digits):
    return "".join(_rnd.choice(alphabet) for _ in range(n))


SECRETS = {
    "openai_proj": "sk-" + "proj-" + _fake(48),
    "anthropic": "sk-" + "ant-api03-" + _fake(80),
    "discord": "MT" + _fake(24) + "." + _fake(6) + "." + _fake(38),
    "aws": "AK" + "IA" + _fake(16, string.ascii_uppercase + string.digits),
    "google": "AI" + "za" + _fake(35),
    "generic": _fake(32),
}

FAKE_PATH = Path(__file__).resolve().parent.parent / "probe_case.py"  # ruta virtual, no se escribe


def _audit(code, path=FAKE_PATH):
    tree = ast.parse(code) if path.suffix == ".py" else None
    return SecLens.audit_file(path, code, tree) + HardwareLens.audit_file(path, code, tree)


def _rules(findings, severity=None):
    return {f.rule for f in findings if severity is None or f.severity == severity}


# ---------------------------------------------------------------------------
# 🛡️ Secretos
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "code",
    [
        f'KEY = "{SECRETS["openai_proj"]}"\n',
        f'KEY = "{SECRETS["anthropic"]}"\n',
        f'TOKEN = "{SECRETS["discord"]}"\n',
        f'AWS = "{SECRETS["aws"]}"\n',
        f'G = "{SECRETS["google"]}"\n',
        f'token = "{SECRETS["generic"]}"\n',
        f"# api key: {SECRETS['openai_proj']}\nx = 1\n",
        f'CRYSTAL_TIDES_MASTER_SECRET = "{SECRETS["generic"]}"\n',
    ],
    ids=["openai-proj", "anthropic", "discord", "aws", "google", "generic-assign", "en-comentario", "ex-lista-blanca"],
)
def test_secretos_actuales_bloquean(code):
    findings = _audit(code)
    assert "seclens/hardcoded-secret" in _rules(findings, "CRITICAL")
    secret = next(f for f in findings if f.rule == "seclens/hardcoded-secret")
    assert secret.fingerprint and len(secret.fingerprint) == 16
    assert all(v not in secret.message for v in SECRETS.values())  # nunca se imprime el valor


@pytest.mark.parametrize(
    "code",
    [
        'TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"\n',
        'api_key = "your_api_key_here_123456"\n',
        'token = os.getenv("ORION_TOKEN", "")\n',
        'password_hint = "<PASSWORD_PLACEHOLDER_VALUE>"\n',
    ],
    ids=["url", "placeholder", "env", "placeholder-angulos"],
)
def test_no_secretos_no_bloquean(code):
    assert "seclens/hardcoded-secret" not in _rules(_audit(code))


# ---------------------------------------------------------------------------
# 🛡️ SQLi
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "code",
    [
        "def f(cur, u):\n    q = f\"SELECT * FROM t WHERE u = '{u}'\"\n    cur.execute(q)\n",
        "def f(cur, u):\n    cur.execute(\"SELECT * FROM t WHERE u = '{}'\".format(u))\n",
        'def f(cur, u):\n    cur.executescript(f"DELETE FROM t WHERE u = {u}")\n',
        'def f(cur, u):\n    q = "SELECT * FROM t WHERE u = " + u\n    cur.executemany(q, [])\n',
    ],
    ids=["fstring-en-variable", "format", "executescript", "concat-en-variable-executemany"],
)
def test_sqli_detectada(code):
    assert _rules(_audit(code), "CRITICAL") & {"seclens/sqli-fstring", "seclens/sqli-format"}


@pytest.mark.parametrize(
    "code",
    [
        'def f(cur, u):\n    cur.execute("SELECT * FROM t WHERE u = ?", (u,))\n',
        'def f(cur, t, c):\n    q = f"ALTER TABLE {t} ADD COLUMN {c} TEXT"\n    cur.execute(q)\n',
        'def f(cur, u):\n    q = f"SELECT * FROM {u}"\n    cur.execute(q)  # safe-sql: tabla de lista blanca\n',
        'def f(cur, u):\n    q = f"SELECT {u}"\n\ndef g(cur, q):\n    cur.execute(q, ())\n',
    ],
    ids=["parametrizada", "ddl-en-variable", "safe-sql", "otra-funcion"],
)
def test_sql_segura_no_bloquea(code):
    assert not _rules(_audit(code), "CRITICAL")


def test_llamada_a_subscript_no_rompe_el_auditor():
    code = 'handlers = {}\nhandlers["a"]()\nfactory()()\n'
    assert _audit(code) == []


# ---------------------------------------------------------------------------
# ⚡ AsyncBlock, SQLite timeout y GPU
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "code",
    [
        'import subprocess\nasync def f():\n    subprocess.run(["ls"])\n',
        'import subprocess\nasync def f():\n    subprocess.check_output(["ls"])\n',
        'import urllib.request\nasync def f():\n    urllib.request.urlopen("http://x")\n',
        'async def f(self):\n    self.embedding_model.embed(["x"])\n',
    ],
    ids=["subprocess.run", "check_output", "urlopen", "embedding-model"],
)
def test_bloqueantes_en_async(code):
    assert "hardware/async-blocking-call" in _rules(_audit(code), "CRITICAL")


@pytest.mark.parametrize(
    "code",
    [
        "async def f(m):\n    await m.reply(embed=m.embed())\n",
        'import asyncio, subprocess\nasync def f():\n    await asyncio.to_thread(subprocess.run, ["ls"])\n',
    ],
    ids=["embed-de-discord", "subprocess-en-to_thread"],
)
def test_no_bloqueantes_en_async(code):
    assert "hardware/async-blocking-call" not in _rules(_audit(code))


def test_sqlite_timeout_bajo_avisa():
    findings = _audit('import sqlite3\nc = sqlite3.connect("x.db", timeout=5)\n')
    assert "hardware/sqlite-timeout-low" in _rules(findings, "WARNING")


@pytest.mark.parametrize(
    "code",
    [
        'import sqlite3\nc = sqlite3.connect("x.db", 30.0)\n',
        'import sqlite3\nc = sqlite3.connect("x.db", timeout=30.0)\n',
        'import sqlite3\nc = sqlite3.connect("x.db", timeout=T)\n',  # valor no literal: no se puede juzgar
    ],
    ids=["posicional-30", "kw-30", "variable"],
)
def test_sqlite_timeout_suficiente_no_avisa(code):
    assert not _rules(_audit(code)) & {"hardware/sqlite-timeout-low", "hardware/sqlite-timeout-missing"}


@pytest.mark.parametrize(
    "line,blocks",
    [
        ("nvidia-smi --power-limit=320", True),
        ("nvidia-smi --power-limit 300", True),
        ("nvidia-smi -pl=280", True),
        ("nvidia-smi -pl 320", True),
        ("nvidia-smi -pl 250", False),
        ("nvidia-smi --power-limit=270", False),
    ],
)
def test_gpu_power_limit(line, blocks):
    findings = _audit(line + "\n", path=FAKE_PATH.with_suffix(".sh"))
    assert ("hardware/gpu-power-cap-exceeded" in _rules(findings, "CRITICAL")) is blocks


# ---------------------------------------------------------------------------
# 📒 Baseline de secretos conocidos
# ---------------------------------------------------------------------------
def _workspace_with_secret(tmp_path, name="legacy.py", value=None):
    value = value or SECRETS["generic"]
    f = tmp_path / name
    f.write_text(f'token = "{value}"\n', encoding="utf-8")
    return f


def test_secreto_en_baseline_no_bloquea_pero_se_reporta(tmp_path):
    f = _workspace_with_secret(tmp_path)
    auditor = JudgmentDayAuditor(workspace_root=tmp_path)
    assert not auditor.run_audit([f])["passed"]

    written = auditor.update_baseline([f])
    assert written == 1
    data = (tmp_path / "scripts" / "judgment_day_baseline.json").read_text(encoding="utf-8")
    assert SECRETS["generic"] not in data  # solo huellas, jamás el valor
    entry = json.loads(data)["secrets"][0]
    assert entry["file"] == "legacy.py" and entry["rule"] == "seclens/hardcoded-secret"

    res = JudgmentDayAuditor(workspace_root=tmp_path).run_audit([f])
    assert res["passed"]
    assert res["baseline_count"] == 1
    assert [x.severity for x in res["findings"] if x.rule == "seclens/hardcoded-secret"] == ["BASELINE"]


def test_secreto_nuevo_bloquea_aunque_haya_baseline(tmp_path):
    f = _workspace_with_secret(tmp_path)
    JudgmentDayAuditor(workspace_root=tmp_path).update_baseline([f])
    g = _workspace_with_secret(tmp_path, name="nuevo.py", value=SECRETS["openai_proj"])

    res = JudgmentDayAuditor(workspace_root=tmp_path).run_audit([f, g])
    assert not res["passed"]
    assert res["critical_count"] == 1


def test_mismo_secreto_copiado_a_otro_archivo_bloquea(tmp_path):
    f = _workspace_with_secret(tmp_path)
    JudgmentDayAuditor(workspace_root=tmp_path).update_baseline([f])
    copia = _workspace_with_secret(tmp_path, name="copia.py")  # mismo valor, archivo nuevo
    assert not JudgmentDayAuditor(workspace_root=tmp_path).run_audit([copia])["passed"]


# ---------------------------------------------------------------------------
# 🧩 Alcance y DecisionLens
# ---------------------------------------------------------------------------
def test_all_recorre_todo_el_repo_excepto_exclusiones(tmp_path):
    for rel in [
        "root.py",
        "careers/a.py",
        "navigator/deep/b.py",
        "tests/test_x.py",
        "mutants/m.py",
        "scratch/s.py",
        ".venv/v.py",
        ".claude_tmp/t.py",
        "backups_brain/b.py",
        "Vault/n.py",
    ]:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x = 1\n", encoding="utf-8")

    found = {
        p.relative_to(tmp_path).as_posix()
        for p in JudgmentDayAuditor(workspace_root=tmp_path).get_candidate_files(all_files=True)
    }
    assert found == {"root.py", "careers/a.py", "navigator/deep/b.py", "tests/test_x.py"}


def test_porcelain_resuelve_renombres_y_comillas():
    out = 'R  viejo.py -> nuevo.py\n M cogs/a.py\n?? "con espacio.py"\n'
    assert parse_porcelain_paths(out) == ["nuevo.py", "cogs/a.py", "con espacio.py"]


def test_decisionlens_es_informativa_y_no_bloquea(tmp_path, monkeypatch):
    import decision_engine

    class _Alto:
        score = 9.9
        discrete_choice = "alto riesgo o crítico"

    monkeypatch.setattr(decision_engine.default_decision_engine, "predict_score", lambda **kw: _Alto())
    f = tmp_path / "mod.py"
    f.write_text("def f():\n    return 1\n", encoding="utf-8")

    assert [x.severity for x in DecisionLens.audit_file(f, f.read_text())] == ["INFO"]
    res = JudgmentDayAuditor(workspace_root=tmp_path, strict_mode=True, decision_lens=True).run_audit([f])
    assert res["passed"]
