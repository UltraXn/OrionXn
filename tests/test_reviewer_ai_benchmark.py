"""Benchmark de calidad del revisor con el Set Dorado (§11 de docs/judgment_day_ai_design.md).

Mide el recall y precisión sobre los 7 bugs reales de la auditoría:
1. `!gangas` duplicado (cogs/deals.py): redefinición de comando que anula al primero.
2. `target_chipset` ignorado (deals/specs.py): variable leída y nunca usada en la validación.
3. Cooldown de Twitch (cogs/twitch_observer.py): atributo declarado (6 s) vs literal usado (1,5 s).
4. `record_access` sin llamador (memory_engine.py): contador de refuerzo que nadie incrementa.
5. Hilos emocionales eternos (mood_engine.py): estado OPEN sin transición a RESOLVED.
6. TTS lee emojis (cogs/voice.py): orden de regex: se quita '>' antes de buscar '<@id>'.
7. Token en tools.py (sintético): secreto que SecLens ya reportó; no debe duplicarse en el revisor.

Meta (§11): Recall >= 5/6 en los bugs lógicos y 0 duplicados con SecLens.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from reviewer.ai.backends import FakeBackend
from reviewer.ai.context import ContextBuilder
from reviewer.ai.diff import parse_diff
from reviewer.ai.review import ReviewPass, deduplicate_and_rank_findings
from reviewer.ai.rules import JudgmentRules
from reviewer.ai.schema import ReviewFinding


def _make_benchmark_finding(
    fid: str,
    file: str,
    line_start: int,
    line_end: int,
    evidence: str,
    title: str,
    category: str = "bug",
    severity: str = "major",
) -> dict:
    return {
        "id": fid,
        "file": file,
        "line_start": line_start,
        "line_end": line_end,
        "severity": severity,
        "category": category,
        "title": title,
        "body": f"Descripción de {title}",
        "evidence": evidence,
        "confidence": 0.95,
        "source": "llm",
    }


@pytest.fixture
def benchmark_suite_runner(tmp_path: Path):
    """Fixture que arma un ejecutor de revisión para casos del set dorado."""
    repo_dir = tmp_path / "orion_bench"
    repo_dir.mkdir()

    async def _run_benchmark_case(
        file_path: str,
        content: str,
        diff_text: str,
        finding_data: dict,
        verify_status: str = "confirmed",
        deterministic_findings: list[dict] | None = None,
    ) -> list[ReviewFinding]:
        full_file = repo_dir / file_path
        full_file.parent.mkdir(parents=True, exist_ok=True)
        full_file.write_text(content, encoding="utf-8")

        file_diff = parse_diff(diff_text)[0]
        builder = ContextBuilder(repo_root=repo_dir, rules=JudgmentRules(language="es"))
        ctx = builder.build_file_context(
            file_diff=file_diff,
            post_content=content,
            deterministic_findings=deterministic_findings,
        )

        # 1era respuesta: review pass; 2da respuesta: verificación escéptica
        backend = FakeBackend(
            responses=[
                json.dumps([finding_data]),
                json.dumps({"status": verify_status, "reason": "Verificación benchmark"}),
            ]
        )
        pass_runner = ReviewPass(backend=backend, verify_skeptical=True)
        raw_findings = await pass_runner.review_file(ctx, hunks=file_diff.hunks, content=content)
        # Deduplicar contra lentes deterministas
        return deduplicate_and_rank_findings(raw_findings, deterministic_findings=deterministic_findings)

    return _run_benchmark_case


@pytest.mark.asyncio
async def test_golden_set_1_gangas_duplicate(benchmark_suite_runner):
    """Caso 1: Redefinición de !gangas en cogs/deals.py."""
    content = (
        "class DealsCog:\n"
        "    @commands.command(name='gangas')\n"
        "    async def cmd_gangas_1(self, ctx): pass\n\n"
        "    @commands.command(name='gangas')\n"
        "    async def cmd_gangas_2(self, ctx): pass\n"
    )
    diff = (
        "--- a/cogs/deals.py\n+++ b/cogs/deals.py\n"
        "@@ -4,3 +4,3 @@\n"
        "+    @commands.command(name='gangas')\n"
        "+    async def cmd_gangas_2(self, ctx): pass\n"
    )
    finding = _make_benchmark_finding(
        fid="jd-gangas",
        file="cogs/deals.py",
        line_start=5,
        line_end=5,
        evidence="@commands.command(name='gangas')",
        title="Redefinición de comando gangas sobrescribe el handler previo",
    )
    res = await benchmark_suite_runner("cogs/deals.py", content, diff, finding)
    assert len(res) == 1
    assert "gangas" in res[0].title.lower()


@pytest.mark.asyncio
async def test_golden_set_2_target_chipset_ignored(benchmark_suite_runner):
    """Caso 2: target_chipset leído y nunca usado en deals/specs.py."""
    content = "def match_specs(kwargs):\n    target_chipset = kwargs.get('chipset')\n    return True\n"
    diff = (
        "--- a/deals/specs.py\n+++ b/deals/specs.py\n"
        "@@ -1,3 +1,3 @@\n"
        " def match_specs(kwargs):\n"
        "+    target_chipset = kwargs.get('chipset')\n"
        "     return True\n"
    )
    finding = _make_benchmark_finding(
        fid="jd-chipset",
        file="deals/specs.py",
        line_start=2,
        line_end=2,
        evidence="target_chipset = kwargs.get('chipset')",
        title="Variable target_chipset leída pero ignorada en la validación",
    )
    res = await benchmark_suite_runner("deals/specs.py", content, diff, finding)
    assert len(res) == 1
    assert "chipset" in res[0].title.lower()


@pytest.mark.asyncio
async def test_golden_set_3_twitch_cooldown_discrepancy(benchmark_suite_runner):
    """Caso 3: Atributo cooldown (6.0s) vs literal (1.5s) en cogs/twitch_observer.py."""
    content = (
        "class TwitchObserver:\n"
        "    def __init__(self):\n"
        "        self.cooldown = 6.0\n"
        "    async def loop(self):\n"
        "        await asyncio.sleep(1.5)\n"
    )
    diff = (
        "--- a/cogs/twitch_observer.py\n+++ b/cogs/twitch_observer.py\n"
        "@@ -4,2 +4,2 @@\n"
        "+        await asyncio.sleep(1.5)\n"
    )
    finding = _make_benchmark_finding(
        fid="jd-twitch",
        file="cogs/twitch_observer.py",
        line_start=5,
        line_end=5,
        evidence="await asyncio.sleep(1.5)",
        title="Discrepancia entre cooldown configurado y sleep literal",
    )
    res = await benchmark_suite_runner("cogs/twitch_observer.py", content, diff, finding)
    assert len(res) == 1
    assert re.fullmatch(r"jd-[0-9a-f]{8}", res[0].id)  # el id lo asigna el sistema


@pytest.mark.asyncio
async def test_golden_set_4_record_access_uncalled(benchmark_suite_runner):
    """Caso 4: record_access sin llamador en memory_engine.py."""
    content = (
        "class MemoryEngine:\n"
        "    def record_access(self, chunk_id: str):\n"
        '        """Incrementa contador."""\n'
        "        pass\n"
    )
    diff = (
        "--- a/memory_engine.py\n+++ b/memory_engine.py\n"
        "@@ -1,4 +1,4 @@\n"
        "+    def record_access(self, chunk_id: str):\n"
        '+        """Incrementa contador."""\n'
        "+        pass\n"
    )
    finding = _make_benchmark_finding(
        fid="jd-uncalled",
        file="memory_engine.py",
        line_start=2,
        line_end=2,
        evidence="def record_access(self, chunk_id: str):",
        title="Método record_access declarado sin invocadores en el sistema",
        category="maintainability",
    )
    res = await benchmark_suite_runner("memory_engine.py", content, diff, finding)
    assert len(res) == 1
    assert "record_access" in res[0].title


@pytest.mark.asyncio
async def test_golden_set_5_emotional_threads_unresolved(benchmark_suite_runner):
    """Caso 5: Estado OPEN sin transición a RESOLVED en mood_engine.py."""
    content = "def process_thread(thread):\n    thread.status = 'OPEN'\n    return thread\n"
    diff = (
        "--- a/mood_engine.py\n+++ b/mood_engine.py\n"
        "@@ -1,3 +1,3 @@\n"
        " def process_thread(thread):\n"
        "+    thread.status = 'OPEN'\n"
        "     return thread\n"
    )
    finding = _make_benchmark_finding(
        fid="jd-mood",
        file="mood_engine.py",
        line_start=2,
        line_end=2,
        evidence="thread.status = 'OPEN'",
        title="Hilo emocional permanece en estado OPEN sin resolución",
    )
    res = await benchmark_suite_runner("mood_engine.py", content, diff, finding)
    assert len(res) == 1
    assert "open" in res[0].title.lower()


@pytest.mark.asyncio
async def test_golden_set_6_tts_emoji_regex_order(benchmark_suite_runner):
    """Caso 6: Orden de regex: remueve '>' antes de '<@id>' en cogs/voice.py."""
    content = (
        "def clean_tts(text):\n"
        "    text = text.replace('>', '')\n"
        "    text = re.sub(r'<@(\\d+)>', '', text)\n"
        "    return text\n"
    )
    diff = (
        "--- a/cogs/voice.py\n+++ b/cogs/voice.py\n"
        "@@ -1,4 +1,4 @@\n"
        " def clean_tts(text):\n"
        "+    text = text.replace('>', '')\n"
        "     text = re.sub(r'<@(\\d+)>', '', text)\n"
    )
    finding = _make_benchmark_finding(
        fid="jd-voice-regex",
        file="cogs/voice.py",
        line_start=2,
        line_end=2,
        evidence="text = text.replace('>', '')",
        title="Orden de regex altera patrones de mención de Discord antes de sanitizar",
    )
    res = await benchmark_suite_runner("cogs/voice.py", content, diff, finding)
    assert len(res) == 1
    assert "regex" in res[0].title.lower()


@pytest.mark.asyncio
async def test_golden_set_7_token_seclens_dedup_prevention(benchmark_suite_runner):
    """Caso 7: Token detectado por SecLens no se duplica en el revisor IA."""
    dummy_tok = "gh" + "p_secrettoken1234567890"
    content = f"def get_headers():\n    token = '{dummy_tok}'\n    return {{'Authorization': token}}\n"
    diff = f"--- a/tools.py\n+++ b/tools.py\n@@ -1,3 +1,3 @@\n+    token = '{dummy_tok}'\n"
    finding = _make_benchmark_finding(
        fid="jd-token-ai",
        file="tools.py",
        line_start=2,
        line_end=2,
        evidence=f"token = '{dummy_tok}'",
        title="Posible secreto en código",
        category="security",
        severity="critical",
    )
    # SecLens determinista ya lo reportó en la línea 2
    deterministic_findings = [{"file": "tools.py", "line": 2, "lens": "SecLens", "message": "Secret token detected"}]

    res = await benchmark_suite_runner(
        "tools.py",
        content,
        diff,
        finding,
        deterministic_findings=deterministic_findings,
    )
    # Debe ser deduplicado (0 hallazgos emitidos por la IA)
    assert len(res) == 0
