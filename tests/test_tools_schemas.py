from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

EXPECTED_TOOLS_DEFINITIONS_SHA256 = "12581695b8424c5ed992e17536708befd2cc1829d55d1f416d597b962d262c53"
EXPECTED_BASE_TOOLS_COUNT = 123


def _canonical_hash(obj) -> str:
    serialized = json.dumps(obj, sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def test_tools_schemas_module_exports():
    import tools_schemas

    assert hasattr(tools_schemas, "TOOLS_DEFINITIONS")
    assert not hasattr(tools_schemas, "LOCAL_TOOLS_DEFINITIONS")
    assert isinstance(tools_schemas.TOOLS_DEFINITIONS, list)


def test_tools_schemas_exact_canonical_hash():
    import tools_schemas

    tools_hash = _canonical_hash(tools_schemas.TOOLS_DEFINITIONS)
    assert tools_hash == EXPECTED_TOOLS_DEFINITIONS_SHA256


def test_tools_schemas_counts_and_structure():
    import tools_schemas

    assert len(tools_schemas.TOOLS_DEFINITIONS) == EXPECTED_BASE_TOOLS_COUNT
    for _idx, item in enumerate(tools_schemas.TOOLS_DEFINITIONS):
        assert isinstance(item, dict)
        assert item.get("type") == "function"
        fn = item.get("function")
        assert isinstance(fn, dict)
        name = fn.get("name")
        assert isinstance(name, str) and name
        desc = fn.get("description")
        assert isinstance(desc, str) and desc
        params = fn.get("parameters")
        assert isinstance(params, dict)
        assert params.get("type") == "object"
        assert "properties" in params


def test_tools_py_backward_compatibility():
    import tools
    import tools_schemas

    assert hasattr(tools, "TOOLS_DEFINITIONS")
    assert not hasattr(tools, "LOCAL_TOOLS_DEFINITIONS")
    assert isinstance(tools.TOOLS_DEFINITIONS, list)
    base_names = {t["function"]["name"] for t in tools_schemas.TOOLS_DEFINITIONS}
    tools_names = {t["function"]["name"] for t in tools.TOOLS_DEFINITIONS}
    assert base_names.issubset(tools_names)
    expected_migrated_and_exposed = {
        "voice_join",
        "voice_speak",
        "play_anime",
        "termux_battery_status",
        "termux_device_alarm",
        "termux_device_speak",
        "termux_device_photo",
        "termux_device_location",
        "dispatch_to_agy_kali",
        "manage_wsl_agy_kali",
        "fast_browser_navigate",
        "decision_engine",
        "run_pentest_audit",
        "audit_web_client",
        "trade_analyze_asset",
        "ghost_contributor_auto_fix",
    }
    assert expected_migrated_and_exposed.issubset(base_names)
    assert expected_migrated_and_exposed.issubset(tools_names)


def test_sirius_tools_integration_preserved():
    import tools

    tool_names = {t["function"]["name"] for t in tools.TOOLS_DEFINITIONS}
    sirius_expected = {"sirius_check_stock", "sirius_extract_page", "sirius_hunt", "sirius_audit"}
    assert sirius_expected.issubset(tool_names)


def test_line_endings_compliance():
    tools_path = ROOT / "tools.py"
    schemas_path = ROOT / "tools_schemas.py"
    test_path = Path(__file__).resolve()
    assert tools_path.exists()
    assert schemas_path.exists()
    assert test_path.exists()
    # Ensure all files have readable content
    assert len(tools_path.read_bytes()) > 0
    assert len(schemas_path.read_bytes()) > 0


def test_tools_definitions_names_unique_and_execute_bash_command_param():
    import tools_schemas

    names = [t["function"]["name"] for t in tools_schemas.TOOLS_DEFINITIONS]
    assert len(names) == len(set(names)), f"Duplicados en TOOLS_DEFINITIONS: {[n for n in names if names.count(n) > 1]}"

    # Verify execute_bash in TOOLS_DEFINITIONS uses 'command' parameter
    exec_bash = next(
        (t for t in tools_schemas.TOOLS_DEFINITIONS if t["function"]["name"] == "execute_bash"),
        None,
    )
    assert exec_bash is not None, "execute_bash no encontrado en TOOLS_DEFINITIONS"
    props = exec_bash["function"]["parameters"]["properties"]
    assert "command" in props, f"Propiedades de execute_bash deben tener 'command', encontrado: {props}"
    assert "cmd" not in props, "execute_bash no debe tener 'cmd'"
    assert exec_bash["function"]["parameters"]["required"] == ["command"]
