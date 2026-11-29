"""Tests para reviewer.ai.context (§4 y §6.1 de docs/judgment_day_ai_design.md).

Prueba:
1. Detección de símbolos modificados vía AST (§6.1).
2. Búsqueda de llamadores (grep en repo, máx 8 sitios con 2 líneas).
3. Consulta FTS5 a agent_reflections en hermes_memory.db con sanitización de caracteres raros.
4. Ensamble de ContextBuilder con orden de prioridad (1 a 7) y recorte desde abajo por presupuesto.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from reviewer.ai.context import (
    ContextBuilder,
    FileContext,
    find_modified_symbols,
    find_symbol_callers,
    query_relevant_reflections,
)
from reviewer.ai.diff import DiffLine, Hunk, parse_diff
from reviewer.ai.rules import JudgmentRules


def _init_test_reflections_db(db_path: Path):
    """Crea la estructura real de agent_reflections y agent_reflections_fts para tests."""
    conn = sqlite3.connect(db_path, timeout=30.0)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE agent_reflections (
            reflection_id TEXT PRIMARY KEY,
            category TEXT DEFAULT 'general',
            context_intent TEXT,
            failed_action TEXT,
            error_signature TEXT,
            root_cause TEXT,
            corrective_fix TEXT,
            times_prevented INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_triggered_at TEXT DEFAULT ''
        )
    """)
    cur.execute("""
        CREATE VIRTUAL TABLE agent_reflections_fts USING fts5(
            reflection_id UNINDEXED,
            category,
            context_intent,
            failed_action,
            error_signature,
            root_cause,
            corrective_fix,
            tokenize='porter unicode61'
        )
    """)
    conn.commit()
    conn.close()


def _insert_reflection(db_path: Path, ref_id: str, category: str, intent: str, failed: str, cause: str, fix: str):
    conn = sqlite3.connect(db_path, timeout=30.0)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO agent_reflections (reflection_id, category, context_intent, failed_action, error_signature, root_cause, corrective_fix)
        VALUES (?, ?, ?, ?, '', ?, ?)
    """,
        (ref_id, category, intent, failed, cause, fix),
    )
    cur.execute(
        """
        INSERT INTO agent_reflections_fts (reflection_id, category, context_intent, failed_action, error_signature, root_cause, corrective_fix)
        VALUES (?, ?, ?, ?, '', ?, ?)
    """,
        (ref_id, category, intent, failed, cause, fix),
    )
    conn.commit()
    conn.close()


def test_find_modified_symbols_basic():
    """Detecta qué funciones o clases tocan algún hunk del diff."""
    content = (
        "def unmolested():\n"
        "    return 42\n\n"
        "def modified_func(x: int) -> int:\n"
        '    """Docstring de prueba."""\n'
        "    y = x + 1\n"
        "    return y\n\n"
        "class OrderManager:\n"
        "    def execute(self):\n"
        "        pass\n"
    )

    # Hunk que toca líneas 5-6 (dentro de modified_func, que va de 4 a 8)
    hunk = Hunk(
        old_start=4,
        old_count=3,
        new_start=4,
        new_count=4,
        lines=[
            DiffLine(kind=" ", text="def modified_func(x: int) -> int:", old_no=4, new_no=4),
            DiffLine(kind="-", text="    return x + 1", old_no=5, new_no=None),
            DiffLine(kind="+", text="    y = x + 1", old_no=None, new_no=5),
            DiffLine(kind="+", text="    return y", old_no=None, new_no=6),
        ],
    )

    symbols = find_modified_symbols(content, [hunk])
    assert len(symbols) == 1
    sym = symbols[0]
    assert sym.name == "modified_func"
    assert sym.kind == "function"
    assert sym.line_start == 4
    assert sym.line_end == 7
    assert "def modified_func" in sym.signature
    assert sym.docstring == "Docstring de prueba."


def test_find_modified_symbols_syntax_error():
    """Caso de borde: archivo no sintáctico o no Python no explota, devuelve lista vacía."""
    content = "def broken( { invalid python code"
    hunk = Hunk(old_start=1, old_count=1, new_start=1, new_count=1)
    assert find_modified_symbols(content, [hunk]) == []


def test_find_symbol_callers(tmp_path: Path):
    """Encuentra llamadores de un símbolo en el repositorio con máx 8 sitios y 2 líneas."""
    (tmp_path / "target.py").write_text("def process_payment(amount):\n    pass\n", encoding="utf-8")
    (tmp_path / "caller_a.py").write_text(
        "import target\n\ndef run():\n    target.process_payment(100)\n    print('done')\n",
        encoding="utf-8",
    )
    (tmp_path / "caller_b.py").write_text(
        "from target import process_payment\n\nprocess_payment(50)\n",
        encoding="utf-8",
    )

    callers = find_symbol_callers("process_payment", tmp_path, target_file="target.py", max_callers=8)
    assert len(callers) == 2
    paths = {c.file_path for c in callers}
    assert "caller_a.py" in paths
    assert "caller_b.py" in paths

    # Snippet debe contener hasta 2 líneas
    for c in callers:
        assert 1 <= len(c.snippet.split("\n")) <= 2


def test_find_symbol_callers_no_callers_edge_case(tmp_path: Path):
    """Caso de borde: símbolo sin llamadores devuelve lista vacía."""
    (tmp_path / "isolated.py").write_text("def lonely_function():\n    pass\n", encoding="utf-8")
    callers = find_symbol_callers("lonely_function", tmp_path, max_callers=8)
    assert callers == []


def test_query_relevant_reflections_and_relevance(tmp_path: Path):
    """FTS5 consulta lecciones de fallo relevantes y descarta las irrelevantes."""
    db_file = tmp_path / "test_hermes.db"
    _init_test_reflections_db(db_file)

    # Insertar lección relevante (cogs/voice.py y Discord)
    _insert_reflection(
        db_file,
        ref_id="ref_voice_01",
        category="voice",
        intent="Conexión de voz en cogs/voice.py",
        failed="Desconexión abrupta por OOM Killer",
        cause="Indexación de logs sin poda en memory_engine",
        fix="Excluir carpetas Logs y deferir arranque 45s",
    )

    # Insertar lección irrelevante (careers y linkedin)
    _insert_reflection(
        db_file,
        ref_id="ref_careers_02",
        category="careers",
        intent="Scraper de vacantes en careers/linkedin.py",
        failed="Rate limit 429 de LinkedIn API",
        cause="Peticiones concurrentes sin jitter",
        fix="Añadir backoff exponencial",
    )

    # Búsqueda para cogs/voice.py
    results = query_relevant_reflections(db_file, query_terms=["cogs/voice.py", "voice", "discord"], limit=5)
    assert len(results) == 1
    assert results[0]["reflection_id"] == "ref_voice_01"
    assert "OOM Killer" in results[0]["failed_action"]

    # Caso de borde: lección irrelevante NO debe aparecer
    assert not any(r["reflection_id"] == "ref_careers_02" for r in results)


def test_query_relevant_reflections_weird_characters_edge_case(tmp_path: Path):
    """Caso de borde: términos con caracteres raros, llaves, comillas y barras no lanzan OperationalError."""
    db_file = tmp_path / "test_hermes.db"
    _init_test_reflections_db(db_file)

    _insert_reflection(
        db_file,
        ref_id="ref_special",
        category="edge",
        intent='Manejo de !gangas en cogs/deals.py con [chips] y "quotes"',
        failed="crash",
        cause="bad parser",
        fix="escape input",
    )

    weird_terms = [
        "cogs/deals.py",
        "!gangas",
        "crash [broken]",
        'say "hello"',
        "foo-bar*baz",
        "{tools.py,orion_bot.py}",
    ]
    # No debe lanzar sqlite3.OperationalError
    results = query_relevant_reflections(db_file, query_terms=weird_terms, limit=5)
    assert isinstance(results, list)
    assert len(results) >= 1
    assert results[0]["reflection_id"] == "ref_special"


def test_context_builder_full_fit(tmp_path: Path):
    """ContextBuilder arma contexto completo cuando cabe dentro del presupuesto."""
    db_file = tmp_path / "hermes.db"
    _init_test_reflections_db(db_file)
    _insert_reflection(
        db_file,
        ref_id="r1",
        category="test",
        intent="Prueba unitaria en worker.py",
        failed="error",
        cause="fail",
        fix="solve",
    )

    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    file_path = "worker.py"
    post_content = 'def compute(a, b):\n    """Suma dos valores."""\n    return a + b\n'
    (repo_dir / file_path).write_text(post_content, encoding="utf-8")

    diff_text = (
        "diff --git a/worker.py b/worker.py\n"
        "--- a/worker.py\n"
        "+++ b/worker.py\n"
        "@@ -1,2 +1,3 @@\n"
        " def compute(a, b):\n"
        '+    """Suma dos valores."""\n'
        "     return a + b\n"
    )
    file_diff = parse_diff(diff_text)[0]

    rules = JudgmentRules(
        language="es",
        path_instructions=[{"path": "*.py", "instructions": "Usa type annotations."}],
    )

    builder = ContextBuilder(
        repo_root=repo_dir,
        rules=rules,
        db_path=db_file,
        max_tokens=12000,
    )

    ctx = builder.build_file_context(
        file_diff=file_diff,
        post_content=post_content,
        deterministic_findings=[{"lens": "SecLens", "message": "Dummy finding", "line": 2}],
    )

    rendered = ctx.render()

    # Debe contener Hunks con numeración nueva
    assert 'L2 +     """Suma dos valores."""' in rendered
    # Archivo post-cambio completo
    assert "def compute(a, b):" in rendered
    # Reglas por ruta
    assert "Usa type annotations." in rendered
    # Lecciones de fallos
    assert "Prueba unitaria en worker.py" in rendered
    # Hallazgos deterministas con marca de no repetir
    assert "Dummy finding" in rendered
    assert "no repetir" in rendered.lower()


def test_context_builder_budget_trim_edge_case(tmp_path: Path):
    """Caso de borde: archivo grande que supera el presupuesto se recorta desde abajo (7 -> 6 -> 5 -> 4 -> 3 -> 2)."""
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()

    # Generar archivo de 500 líneas
    lines = [f"line_{i} = {i} * 2" for i in range(1, 501)]
    lines[100] = "def touched_worker():\n    return 'changed'"
    post_content = "\n".join(lines)
    (repo_dir / "huge.py").write_text(post_content, encoding="utf-8")

    diff_text = (
        "diff --git a/huge.py b/huge.py\n"
        "--- a/huge.py\n"
        "+++ b/huge.py\n"
        "@@ -100,2 +100,2 @@\n"
        "-line_100 = 200\n"
        "+def touched_worker():\n"
        "+    return 'changed'\n"
    )
    file_diff = parse_diff(diff_text)[0]

    rules = JudgmentRules(
        language="es",
        path_instructions=[{"path": "**/*.py", "instructions": "Regla muy importante."}],
    )

    # Presupuesto muy estricto: 500 tokens (~2000 caracteres)
    builder = ContextBuilder(
        repo_root=repo_dir,
        rules=rules,
        db_path=None,
        max_tokens=500,
    )

    ctx = builder.build_file_context(
        file_diff=file_diff,
        post_content=post_content,
        deterministic_findings=[{"lens": "SecLens", "message": "Deterministic alert", "line": 100}],
    )

    rendered = ctx.render()

    # El presupuesto debe respetarse: ~len // 4 <= 500 tokens (con margen de seguridad)
    est_tokens = len(rendered) // 4
    assert est_tokens <= 550

    # Los hunks (prioridad 1) NUNCA se borran
    assert "touched_worker" in rendered

    # El archivo no cabe completo, debe haberse recortado a ventanas alrededor del hunk
    assert len(rendered.split("\n")) < len(lines)


def test_find_symbol_callers_excludes_subwords_and_definitions(tmp_path: Path):
    """Punto 1: 'rerun(' no debe contar como caller de 'run', y definiciones ('async def', 'def', 'class') en otros archivos no deben contar como caller."""
    (tmp_path / "target.py").write_text("def run():\n    pass\n", encoding="utf-8")
    (tmp_path / "other_def.py").write_text("async def run():\n    return 1\n", encoding="utf-8")
    (tmp_path / "class_def.py").write_text("class run:\n    pass\n", encoding="utf-8")
    (tmp_path / "subword.py").write_text(
        "def rerun(x):\n    return x\n\ndef caller_of_rerun():\n    rerun(42)\n",
        encoding="utf-8",
    )
    (tmp_path / "real_caller.py").write_text(
        "import target\n\ndef execute():\n    target.run()\n",
        encoding="utf-8",
    )

    callers = find_symbol_callers("run", tmp_path, target_file="target.py", max_callers=8)
    paths = [c.file_path for c in callers]
    assert "subword.py" not in paths
    assert "other_def.py" not in paths
    assert "class_def.py" not in paths
    assert "real_caller.py" in paths
    assert len(callers) == 1


def test_render_preserves_symbols_with_windowed_file():
    """Punto 2: Archivo mediano que no cabe completo con símbolos, pero sí con ventanas ±60 líneas + símbolos.
    Verifica que la salida renderizada incluya el bloque de símbolos y las líneas con ventana en vez de omitir símbolos."""
    hunks = "=== HUNKS DEL DIFF (service.py) ===\nL100 + def handle():\nL101 +     return True"
    full_lines = ["=== ARCHIVO POST-CAMBIO COMPLETO (service.py) ==="] + [f"L{i}: val_{i} = {i}" for i in range(1, 181)]
    full_text = "\n".join(full_lines)
    windowed_lines = ["=== ARCHIVO POST-CAMBIO VENTANAS ±60 LÍNEAS (service.py) ==="] + [
        f"L{i}: val_{i} = {i}" for i in range(80, 121)
    ]
    windowed_text = "\n".join(windowed_lines)
    symbols = (
        "=== SÍMBOLOS MODIFICADOS Y LLAMADORES (service.py) ===\n"
        "• function handle (L100-L101)\n"
        "  Firma: def handle():\n"
        "  Llamadores en el repositorio:\n"
        "    - main.py:10\n"
        "      handle()"
    )

    ctx = FileContext(
        file_path="service.py",
        hunks_text=hunks,
        file_content_full=full_text,
        file_content_windowed=windowed_text,
        symbols_text=symbols,
        rules_text="",
        reflections_text="",
        learnings_text="",
        findings_text="",
    )

    # full_with_sym es ~894 tokens, full_without_sym es ~851 tokens, windowed_with_sym es ~268 tokens.
    # Con budget 865:
    # Full + symbols supera el budget (894 > 865).
    # Sin símbolos, full cabría (851 <= 865).
    # Windowed + symbols cabe sobradamente (268 <= 865).
    # Debe recortar a ventanas ±60 líneas y PRESERVAR los símbolos (no descartar símbolos para mantener full).
    rendered = ctx.render(budget_tokens=865)

    assert "=== SÍMBOLOS MODIFICADOS Y LLAMADORES (service.py) ===" in rendered
    assert "=== ARCHIVO POST-CAMBIO VENTANAS ±60 LÍNEAS (service.py) ===" in rendered
    assert "=== ARCHIVO POST-CAMBIO COMPLETO (service.py) ===" not in rendered
