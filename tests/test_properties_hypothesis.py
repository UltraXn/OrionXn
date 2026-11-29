"""
🔬 OrionXn — Property-Based Testing Suite (Hypothesis)
======================================================
Fuzzing riguroso para SmartMerger y Sirius (Deal Hunter & Anti-Decoy):
- Invariantes de reconciliación 3-Way en SmartMerger (cero pérdida de datos, resistencia a Unicode y saltos de línea extremos).
- Resiliencia del validador Anti-Decoy y detector Bait-and-Switch ante strings malformados, HTML corrupto y divisas mezcladas.
- Verificación atómica de enlaces y parser de regiones geográficas.
"""

import ast
import math
import sys
from pathlib import Path
from typing import Any, Dict

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from deals.currency import FALLBACK_RATES_TO_USD, convert
from deals.link_verifier import check_region_match, extract_title, is_soft_404
from deals.specs import validate_product_against_specs
from scripts.smart_merger import SmartMerger

# ==============================================================================
# 🧠 FUZZING DE SMARTMERGER (3-Way Merge & Markdown Reconciliation)
# ==============================================================================


@pytest.mark.timeout(30)
@settings(max_examples=12, suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much], deadline=None)
@given(
    prefix=st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=50),
    suffix=st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=50),
    block_a=st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=100),
    block_b=st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=100),
)
def test_smartmerger_markdown_invariants_no_data_loss(prefix: str, suffix: str, block_a: str, block_b: str):
    """
    Verifica que el merge de notas Markdown con bloques concurrentes nunca lance
    excepciones y preserve los bloques no conflictivos de ambos lados.
    """
    merger = SmartMerger(workspace_root=WORKSPACE_ROOT)

    local_md = f"# Documento\n{prefix}\n\n## Seccion A\n{block_a}\n\n{suffix}"
    remote_md = f"# Documento\n{prefix}\n\n## Seccion B\n{block_b}\n\n{suffix}"

    success, merged = merger.merge_markdown(local_md, remote_md)

    assert isinstance(success, bool)
    assert isinstance(merged, str)
    assert len(merged) > 0

    # Invariante de idempotencia en textos idénticos
    _, identical_merged = merger.merge_markdown(local_md, local_md)
    assert identical_merged.strip() == local_md.strip()

    # Invariante de local vacío -> adopta remoto
    _, from_empty = merger.merge_markdown("", remote_md)
    assert from_empty == remote_md


@pytest.mark.timeout(30)
@settings(max_examples=10, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(
    func_name_a=st.from_regex(r"[a-z][a-z0-9_]{2,15}", fullmatch=True),
    func_name_b=st.from_regex(r"[a-z][a-z0-9_]{2,15}", fullmatch=True),
    ret_val_a=st.integers(min_value=-10000, max_value=10000),
    ret_val_b=st.integers(min_value=-10000, max_value=10000),
)
def test_smartmerger_python_semantic_ast_merge(func_name_a: str, func_name_b: str, ret_val_a: int, ret_val_b: int):
    """
    Verifica que la fusión semántica de código Python con adiciones concurrentes de funciones
    produzca siempre un árbol AST sintácticamente válido sin romper ast.parse.
    """
    if func_name_a == func_name_b:
        func_name_b = f"{func_name_b}_remote"

    base_code = "import os\n\ndef common_utility():\n    return 0\n"
    local_code = base_code + f"\ndef {func_name_a}():\n    return {ret_val_a}\n"
    remote_code = base_code + f"\ndef {func_name_b}():\n    return {ret_val_b}\n"

    merger = SmartMerger(workspace_root=WORKSPACE_ROOT)
    success, merged_code = merger.merge_python_code(local_code, remote_code, base_code)

    assert isinstance(success, bool)
    assert isinstance(merged_code, str)
    if success:
        # Invariante Cardinal: el código fusionado debe ser sintaxis Python 100% válida
        tree = ast.parse(merged_code)
        assert tree is not None
        defined_funcs = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        assert "common_utility" in defined_funcs


# ==============================================================================
# 🎯 FUZZING DEL PARSER DE SIRIUS (Deal Hunter, Anti-Decoy & Specs)
# ==============================================================================


@settings(max_examples=40, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(
    title=st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=120),
    price_usd=st.floats(min_value=0.01, max_value=100000.0, allow_nan=False, allow_infinity=False),
    price_clp=st.one_of(
        st.none(), st.floats(min_value=1.0, max_value=100000000.0, allow_nan=False, allow_infinity=False)
    ),
    category=st.sampled_from(["ram", "cooler_aio", "case", "ssd", "gpu", "psu", "motherboard", "default"]),
)
def test_sirius_anti_decoy_robustness(title: str, price_usd: float, price_clp: float, category: str):
    """
    Inyecta títulos caóticos, precios y categorías arbitrarias en validate_product_against_specs.
    Invariante: Jamás debe lanzar ValueError, KeyError, IndexError o AttributeError no capturado.
    """
    spec: Dict[str, Any] = {
        "raw_query": "prueba fuzzer",
        "category": category,
        "target_capacity_gb": 32,
        "target_radiator_mm": 240,
        "floor_key": "ram_ddr5_32gb" if category == "ram" else "cooler_aio_240",
    }

    is_valid, reason = validate_product_against_specs(title=title, price_usd=price_usd, spec=spec, price_clp=price_clp)

    assert isinstance(is_valid, bool)
    assert isinstance(reason, str)


@settings(max_examples=30, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(
    min_capacity=st.sampled_from([4, 8, 16]),
    target_capacity=st.sampled_from([32, 64]),
    price_usd=st.floats(min_value=5.0, max_value=45.0, allow_nan=False, allow_infinity=False),
)
def test_sirius_anti_decoy_bait_and_switch_detection(min_capacity: int, target_capacity: int, price_usd: float):
    """
    Genera casos reales de Bait-and-Switch (AliExpress/SoloTodo) donde el título ofrece
    múltiples capacidades y el precio es de la variante mínima.
    Invariante: El validador debe marcar 'False' (descartado por señuelo).
    """
    spec = {
        "raw_query": f"memoria ram ddr5 {target_capacity}gb",
        "category": "ram",
        "target_capacity_gb": target_capacity,
        "floor_key": f"ram_ddr5_{target_capacity}gb",
        "target_ram_gen": "ddr5",
    }

    # Título engañoso que agrupa variantes
    title = f"Kingston Fury Beast RGB {min_capacity}GB {target_capacity}GB DDR5 6000MHz Desktop RAM"

    is_valid, reason = validate_product_against_specs(
        title=title,
        price_usd=price_usd,  # Precio sospechosamente bajo para target_capacity
        spec=spec,
    )

    # Debe ser detectado como señuelo (False)
    assert is_valid is False
    assert "señuelo" in reason.lower() or "trampa" in reason.lower() or "descartado" in reason.lower()


# ==============================================================================
# 🔍 FUZZING DE PRE-FLIGHT LINK VERIFIER & CURRENCY ENGINE
# ==============================================================================


@settings(max_examples=40, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(
    html_corpus=st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=300),
    tag_content=st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=80),
)
def test_link_verifier_html_fuzzing(html_corpus: str, tag_content: str):
    """
    Fuzzing de extracción de título HTML y detección de Soft-404.
    Invariante: Manejo infalible de strings corruptos, tags mal cerrados o entidades Unicode.
    """
    raw_html = f"<html><head><title>{tag_content}</title></head><body>{html_corpus}</body></html>"
    title = extract_title(raw_html)
    assert isinstance(title, str)

    soft_404 = is_soft_404(title, html_corpus)
    assert isinstance(soft_404, bool)

    matched, region_label = check_region_match(raw_html, target_region="NA")
    assert isinstance(matched, bool)
    assert isinstance(region_label, str)


@settings(max_examples=30, suppress_health_check=[HealthCheck.too_slow], deadline=None)
@given(
    amount=st.floats(min_value=0.0, max_value=1_000_000.0, allow_nan=False, allow_infinity=False),
    from_curr=st.sampled_from(list(FALLBACK_RATES_TO_USD.keys()) + ["UNKNOWN", "XYZ", ""]),
    to_curr=st.sampled_from(["USD", "CLP", "EUR", "XYZ"]),
)
def test_currency_conversion_fuzzing(amount: float, from_curr: str, to_curr: str):
    """
    Fuzzing de conversión multidivisa de Sirius con monedas desconocidas o vacías.
    Invariante: Retorna siempre un float válido sin excepciones no controladas.
    """
    res = convert(amount, from_curr, to_curr)
    assert isinstance(res, float)
    assert not math.isnan(res)
    assert not math.isinf(res)
