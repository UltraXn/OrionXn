from orion_tools.e2b_sandbox import execute_sandbox_code


def test_sandbox_fallback_local_execution():
    res = execute_sandbox_code("print(1 + 1)", force_local=True)
    assert res["stdout"].strip() == "2"
    assert res["exit_code"] == 0
    assert res["sandbox_type"] == "local"


def test_sandbox_handles_syntax_error():
    res = execute_sandbox_code("print(1 + ", force_local=True)
    assert res["exit_code"] != 0
    assert len(res["stderr"]) > 0


def test_sandbox_timeout_defense():
    res = execute_sandbox_code("import time; time.sleep(5)", timeout=1, force_local=True)
    assert res["exit_code"] != 0
    assert "timeout" in str(res.get("error", "")).lower() or "timeout" in res["stderr"].lower()
