#!/usr/bin/env python3
"""
Custom Skill: string_cipher_suite
Implementación de operaciones de codificación, decodificación y hashing.
"""

import base64
import codecs
import hashlib

def execute(action: str, text: str, **kwargs) -> str:
    """
    Ejecuta una operación de transformación o hashing sobre la cadena provista.
    """
    if not text:
        return "❌ Error: El parámetro 'text' no puede estar vacío."

    act = action.strip().lower()

    try:
        if act == "base64_encode":
            encoded = base64.b64encode(text.encode("utf-8")).decode("utf-8")
            return f"🔐 [Base64 Encoded]: `{encoded}`"

        elif act == "base64_decode":
            decoded = base64.b64decode(text.encode("utf-8")).decode("utf-8", errors="replace")
            return f"🔓 [Base64 Decoded]: {decoded}"

        elif act == "rot13":
            transformed = codecs.encode(text, "rot_13")
            return f"🔄 [ROT13]: {transformed}"

        elif act == "sha256":
            digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
            return f"🛡️ [SHA256]: `{digest}`"

        elif act == "md5":
            digest = hashlib.md5(text.encode("utf-8")).hexdigest()
            return f"🔑 [MD5]: `{digest}`"

        elif act == "hex_encode":
            encoded = text.encode("utf-8").hex()
            return f"🔢 [Hex Encoded]: `{encoded}`"

        elif act == "hex_decode":
            decoded = bytes.fromhex(text.strip()).decode("utf-8", errors="replace")
            return f"📝 [Hex Decoded]: {decoded}"

        else:
            return f"❌ Acción '{action}' desconocida. Opciones válidas: base64_encode, base64_decode, rot13, sha256, md5, hex_encode, hex_decode."

    except Exception as e:
        return f"❌ Error procesando string_cipher_suite: {str(e)}"
