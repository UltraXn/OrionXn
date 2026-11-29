"""
tests/test_run_jarvis_stack.py — Tests unitarios para el runner del stack unificado
===================================================================================
Valida la detección de puertos, resolución de binarios y reporte de estado.
"""

from unittest.mock import patch

from scripts.run_jarvis_stack import (
    DEFAULT_API_PORT,
    DEFAULT_VOICE_PORT,
    is_port_in_use,
    print_status,
    resolve_gpui_executable,
    resolve_python_executable,
)


def test_default_ports():
    assert DEFAULT_API_PORT == 5050
    assert DEFAULT_VOICE_PORT == 8765


def test_is_port_in_use_unbound():
    # Un puerto aleatorio no boundeado debe retornar False
    assert is_port_in_use(59999) is False


def test_print_status_mocked():
    with patch("scripts.run_jarvis_stack.is_port_in_use", side_effect=[True, False]):
        with patch("scripts.run_jarvis_stack.get_pid_listening_on_port", return_value=12345):
            with patch("scripts.run_jarvis_stack.get_process_name", return_value="python.exe"):
                status = print_status()
                assert status["api"] is True
                assert status["voice"] is False
                assert isinstance(status["gpui"], bool)


def test_resolve_gpui_executable(tmp_path, monkeypatch):
    dummy_exe = tmp_path / "debug" / "orion-app.exe"
    dummy_exe.parent.mkdir(parents=True, exist_ok=True)
    dummy_exe.touch()

    monkeypatch.setenv("CARGO_TARGET_DIR", str(tmp_path))

    resolved = resolve_gpui_executable()
    assert resolved == dummy_exe


def test_resolve_python_executable():
    py_bin = resolve_python_executable()
    assert py_bin is not None
    assert "python" in py_bin.lower()
