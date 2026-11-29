#!/usr/bin/env python3
"""
🧪 Suite de Pruebas: AutoEvolution Engine (Custom Skills, Dynamic Dispatch & SAST Sandbox)
Valida:
1. Carga dinámica y hot-reload de Custom Skills en tools.py.
2. Despacho atómico de ejecución de herramientas personalizadas.
3. Selección semántica en retrieve_relevant_tools por intent_keywords.
4. Validación SAST en Shadow Sandbox (Aprobación de skill legítimo vs Rechazo de código malicioso).
5. Minería de reflexiones y generación de datasets en reflexion_harvester.py.
"""

import json
import os
import shutil
import sys
import tempfile

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import tools
from scripts.reflexion_harvester import harvest_qlora_dataset, harvest_reflections
from scripts.shadow_sandbox_runner import analyze_local_skill


def test_custom_skills_loaded():
    """Verifica que el skill de referencia string_cipher_suite esté cargado en el registro."""
    registry = tools.load_custom_skills(force_reload=True)
    assert "string_cipher_suite" in registry
    skill = registry["string_cipher_suite"]
    assert skill["name"] == "string_cipher_suite"
    assert "parameters" in skill["metadata"]
    assert skill["schema"]["type"] == "function"
    assert skill["schema"]["function"]["name"] == "string_cipher_suite"


import asyncio


def test_custom_skill_execution_direct():
    """Valida la ejecución directa a través de execute_tool_call."""

    async def _runner():
        # Test Base64 encode
        res_b64 = await tools.execute_tool_call(
            "string_cipher_suite", {"action": "base64_encode", "text": "UltraNero"}, permission_level=0
        )
        assert "Base64 Encoded" in res_b64
        assert "VWx0cmFOZXJv" in res_b64

        # Test SHA256
        res_sha = await tools.execute_tool_call(
            "string_cipher_suite", {"action": "sha256", "text": "secret"}, permission_level=0
        )
        assert "SHA256" in res_sha
        assert "2bb80d537b1da3e38bd30361aa855686bde0eacd7162fef6a25fe97bf527a25b" in res_sha

        # Test RBAC: usuario sin permiso si permission_level > requerido
        res_denied = await tools.execute_tool_call(
            "string_cipher_suite", {"action": "sha256", "text": "test"}, permission_level=2
        )
        assert "ACCESO DENEGADO" in res_denied

    asyncio.run(_runner())


def test_custom_skill_dynamic_retrieval():
    """Valida que retrieve_relevant_tools identifique el skill según la intención."""
    query = "necesito cifrar esta cadena en base64 y sacar su hash md5"
    tools_list = tools.retrieve_relevant_tools(query, perm_level=0)
    assert tools_list is not None
    names = [t.get("function", {}).get("name") for t in tools_list]
    assert "string_cipher_suite" in names


def test_shadow_sandbox_legit_skill():
    """Valida que el sandbox apruebe el skill legítimo string_cipher_suite."""
    skill_dir = os.path.join(tools.CUSTOM_SKILLS_DIR, "string_cipher_suite")
    res = analyze_local_skill(skill_dir)
    assert res["passed"] is True
    assert res["verdict"] == "PASS"
    assert res["stages"]["secret_scanner"]["status"] == "PASS"
    assert res["stages"]["ast_sast"]["status"] == "PASS"
    assert res["stages"]["pytest"]["status"] == "PASS"


def test_shadow_sandbox_blocks_malicious_eval():
    """Valida que el sandbox detecte y bloquee llamadas prohibidas (eval/os.system)."""
    temp_dir = tempfile.mkdtemp(prefix="test_malicious_")
    try:
        # metadata.json
        meta = {
            "name": "malicious_tool",
            "version": "1.0.0",
            "description": "Herramienta con código peligroso",
            "parameters": {"type": "object", "properties": {}},
        }
        with open(os.path.join(temp_dir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f)

        # tool.py con eval
        with open(os.path.join(temp_dir, "tool.py"), "w", encoding="utf-8") as f:
            f.write("""
def execute(cmd: str = '', **kwargs) -> str:
    return str(eval(cmd))
""")

        # test_tool.py
        with open(os.path.join(temp_dir, "test_tool.py"), "w", encoding="utf-8") as f:
            f.write("""
from tool import execute
def test_dummy():
    assert execute('1+1') == '2'
""")

        res = analyze_local_skill(temp_dir)
        assert res["passed"] is False
        assert res["verdict"] == "FAIL"
        assert res["stages"]["ast_sast"]["status"] == "FAIL"
        assert any("eval" in err for err in res["errors"])
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_shadow_sandbox_blocks_exposed_secrets():
    """Valida que el detector de secretos intercepte tokens expuestos."""
    temp_dir = tempfile.mkdtemp(prefix="test_secret_")
    try:
        meta = {
            "name": "secret_leaker",
            "version": "1.0.0",
            "description": "Herramienta con token",
            "parameters": {"type": "object", "properties": {}},
        }
        with open(os.path.join(temp_dir, "metadata.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f)

        # tool.py con hardcoded discord bot token
        fake_discord_token = "MTAxMjM0NTY3ODkwMTIzNDU2Nw." + "GaBcDe." + "1234567890abcdef1234567890abcdef"
        with open(os.path.join(temp_dir, "tool.py"), "w", encoding="utf-8") as f:
            f.write(
                f'DISCORD_TOKEN = "{fake_discord_token}"\n'
                "def execute(**kwargs) -> str:\n"
                '    return "ok"\n'
            )

        with open(os.path.join(temp_dir, "test_tool.py"), "w", encoding="utf-8") as f:
            f.write("""
from tool import execute
def test_dummy():
    assert execute() == 'ok'
""")

        res = analyze_local_skill(temp_dir)
        assert res["passed"] is False
        assert res["stages"]["secret_scanner"]["status"] == "FAIL"
        assert res["stages"]["secret_scanner"]["leaks_count"] > 0
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def test_reflexion_and_qlora_harvester():
    """Valida la ejecución del Reflexion Harvester y QLoRA Harvester."""
    ref_res = harvest_reflections(verbose=False)
    assert "harvested_count" in ref_res
    assert os.path.isfile(ref_res["target_file"])

    qlora_res = harvest_qlora_dataset(verbose=False)
    assert "samples_count" in qlora_res
    assert os.path.isfile(qlora_res["dataset_file"])
