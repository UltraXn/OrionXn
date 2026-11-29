#!/usr/bin/env python3
"""
Unit tests for string_cipher_suite
"""

import sys
from pathlib import Path

# Agregar directorio del tool al path
sys.path.insert(0, str(Path(__file__).resolve().parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
import tool


def test_base64_flow():
    msg = "OrionXn AutoEvolution"
    enc = tool.execute("base64_encode", msg)
    assert "🔐 [Base64 Encoded]:" in enc
    raw_b64 = enc.split("`")[1]

    dec = tool.execute("base64_decode", raw_b64)
    assert msg in dec


def test_rot13():
    orig = "Hello World"
    rot = tool.execute("rot13", orig)
    assert "Uryyb Jbeyq" in rot
    back = tool.execute("rot13", "Uryyb Jbeyq")
    assert orig in back


def test_sha256_md5():
    res_sha = tool.execute("sha256", "test")
    assert "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08" in res_sha

    res_md5 = tool.execute("md5", "test")
    assert "098f6bcd4621d373cade4e832627b4f6" in res_md5


def test_hex_flow():
    msg = "Nero"
    h = tool.execute("hex_encode", msg)
    assert "4e65726f" in h
    dec = tool.execute("hex_decode", "4e65726f")
    assert "Nero" in dec


def test_empty_and_unknown():
    assert "❌ Error" in tool.execute("base64_encode", "")
    assert "❌ Acción" in tool.execute("quantum_teleport", "hello")


if __name__ == "__main__":
    test_base64_flow()
    test_rot13()
    test_sha256_md5()
    test_hex_flow()
    test_empty_and_unknown()
    print("✅ Todos los tests de string_cipher_suite pasaron con éxito.")
