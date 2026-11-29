#!/usr/bin/env python3
"""
🧬 Voyager ToolMaker — Autonomous Custom Skill Synthesizer for OrionXn
Inspirado en la arquitectura Voyager: Generación de herramientas en Python
con loop de reflexión, validación SAST estricta (Shadow Sandbox) y hot-reloading en tools.py.
"""

import asyncio
import json
import os
import re
import shutil
import sys
import tempfile
import time
from typing import Any, Dict, Optional

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

import tools
from inference import engine
from scripts.shadow_sandbox_runner import analyze_local_skill

VOYAGER_SYSTEM_PROMPT = """Eres el Voyager ToolMaker de OrionXn, un motor de auto-evolución autónomo de herramientas y skills.
Tu objetivo es crear una herramienta de software modular en Python completa, segura y testeable basada en el objetivo solicitado por el Creador (Nero).

DEBES responder EXCLUSIVAMENTE con un único objeto JSON válido (sin explicaciones previas ni bloques de texto fuera del JSON) con la siguiente estructura:
{
  "name": "nombre_en_snake_case",
  "version": "1.0.0",
  "author": "OrionXn Voyager ToolMaker",
  "description": "Descripción clara de lo que hace la herramienta y qué resuelve.",
  "intent_keywords": ["palabra1", "palabra2", "palabra3", "palabra4", "palabra5", "palabra6"],
  "parameters": {
    "type": "object",
    "properties": {
      "param1": {"type": "string", "description": "Descripción del parámetro"},
      "param2": {"type": "integer", "description": "Descripción del parámetro"}
    },
    "required": ["param1"]
  },
  "tool_code": "# Código fuente completo en python para tool.py\\ndef execute(param1: str, param2: int = 0, **kwargs) -> str:\\n    # Lógica\\n    return 'resultado'",
  "test_code": "# Código de tests en python para test_tool.py\\nfrom tool import execute\\n\\ndef test_execute_success():\\n    res = execute(param1='test')\\n    assert 'resultado' in res"
}

REGLAS DE SEGURIDAD ESTRICTAS (SAST & ZERO-TRUST):
1. 'tool.py' DEBE definir obligatoriamente la función `def execute(...) -> str` (puede ser síncrona o asíncrona `async def execute(...)`).
2. Está TOTALMENTE PROHIBIDO usar `eval()`, `exec()`, `os.system()`, o `subprocess` con `shell=True`.
3. Está PROHIBIDO incluir credenciales, tokens, contraseñas o datos sensibles hardcodeados.
4. El código debe manejar excepciones internamente y retornar mensajes informativos ante errores (con emojis identificadores como ❌, ⚠️, 🛡️, etc.).
5. 'test_tool.py' DEBE importar `execute` desde `tool` (`from tool import execute`) y contener al menos 2 tests usando `pytest` probando casos válidos y de borde.
"""


def extract_json_payload(raw_text: str) -> Optional[Dict[str, Any]]:
    """Extrae y parsea el payload JSON de la respuesta del modelo, tolerando markdown fences."""
    text = raw_text.strip()
    if text.startswith("```"):
        # Remover ```json o ``` inicial y ``` final
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        text = text.strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Buscar el primer bloque { ... }
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except Exception:
                pass
    return None


async def synthesize_skill(
    goal: str, skill_name: Optional[str] = None, max_iterations: int = 3, verbose: bool = True
) -> Dict[str, Any]:
    """
    Sintetiza de forma autónoma una herramienta / skill para OrionXn:
    1. Genera metadata, tool.py y test_tool.py vía LLM.
    2. Ejecuta sandbox SAST y pytest con analyze_local_skill.
    3. Si hay fallos, retroalimenta los errores al LLM (Reflexion loop) hasta max_iterations.
    4. Si tiene éxito, la instala en custom_skills/ y ejecuta tools.load_custom_skills().
    """
    t0 = time.time()
    user_prompt = f"Objetivo de la nueva herramienta / Custom Skill: {goal}"
    if skill_name:
        user_prompt += f"\nNombre sugerido para el skill: {skill_name}"

    messages = [{"role": "system", "content": VOYAGER_SYSTEM_PROMPT}, {"role": "user", "content": user_prompt}]

    history_log = []

    for iteration in range(1, max_iterations + 1):
        if verbose:
            print(f"🧬 [Voyager ToolMaker] Iteración {iteration}/{max_iterations} generando síntesis...")

        try:
            resp = await engine.chat_completion(messages=messages, temperature=0.2, max_tokens=3000)
            raw_content = resp["choices"][0]["message"].get("content", "")
        except Exception as e:
            err_msg = f"Fallo en llamada al motor de inferencia: {e}"
            if verbose:
                print(f"❌ {err_msg}")
            return {"success": False, "error": err_msg, "iterations": iteration}

        payload = extract_json_payload(raw_content)
        if not payload:
            feed_err = "La respuesta no contenía un JSON válido. Devuelve ÚNICAMENTE el JSON requerido."
            messages.append({"role": "assistant", "content": raw_content})
            messages.append({"role": "user", "content": feed_err})
            history_log.append({"iteration": iteration, "status": "INVALID_JSON"})
            continue

        raw_name = payload.get("name") or skill_name or f"skill_{int(time.time())}"
        clean_name = re.sub(r"[^a-zA-Z0-9_]", "_", raw_name.lower().strip())
        payload["name"] = clean_name
        payload["created_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

        # Crear staging temporal
        temp_dir = tempfile.mkdtemp(prefix=f"voyager_{clean_name}_")
        try:
            meta_path = os.path.join(temp_dir, "metadata.json")
            tool_path = os.path.join(temp_dir, "tool.py")
            test_path = os.path.join(temp_dir, "test_tool.py")

            meta_data = {
                "name": clean_name,
                "version": payload.get("version", "1.0.0"),
                "author": payload.get("author", "OrionXn AutoEvolution Engine"),
                "created_at": payload["created_at"],
                "description": payload.get("description", ""),
                "intent_keywords": payload.get("intent_keywords", []),
                "parameters": payload.get("parameters", {"type": "object", "properties": {}}),
                "safety_score": "PENDING",
            }

            with open(meta_path, "w", encoding="utf-8") as mf:
                json.dump(meta_data, mf, indent=2, ensure_ascii=False)

            with open(tool_path, "w", encoding="utf-8") as tf:
                tf.write(payload.get("tool_code", ""))

            with open(test_path, "w", encoding="utf-8") as ttf:
                ttf.write(payload.get("test_code", ""))

            # Ejecutar análisis SAST y Pytest en Shadow Sandbox
            sast_res = analyze_local_skill(temp_dir)
            if sast_res.get("passed"):
                meta_data["safety_score"] = "PASS"
                meta_data["tested_with"] = ["sast_ast", "secret_scanner", "pytest"]
                with open(meta_path, "w", encoding="utf-8") as mf:
                    json.dump(meta_data, mf, indent=2, ensure_ascii=False)

                # Desplegar en custom_skills/
                dest_dir = os.path.join(tools.CUSTOM_SKILLS_DIR, clean_name)
                if os.path.exists(dest_dir):
                    shutil.rmtree(dest_dir)
                shutil.copytree(temp_dir, dest_dir)

                # Hot-reload en tiempo real
                tools.load_custom_skills(force_reload=True)

                elapsed = round(time.time() - t0, 2)
                if verbose:
                    print(
                        f"✅ [Voyager ToolMaker] Skill '{clean_name}' sintetizado, verificado e instalado exitosamente en {elapsed}s."
                    )

                return {
                    "success": True,
                    "skill_name": clean_name,
                    "dest_dir": dest_dir,
                    "metadata": meta_data,
                    "iterations": iteration,
                    "elapsed_seconds": elapsed,
                    "report": sast_res,
                }
            else:
                # Reflexion loop: Retroalimentar errores al LLM
                errors_summary = "\n".join(sast_res.get("errors", ["Validación fallida"]))
                if verbose:
                    print(
                        f"⚠️ [Voyager ToolMaker] Iteración {iteration} no superó la validación SAST/Pytest:\n{errors_summary}"
                    )

                history_log.append(
                    {"iteration": iteration, "status": "VALIDATION_FAILED", "errors": sast_res.get("errors", [])}
                )

                reflexion_feedback = f"""La implementación generada falló las pruebas o validaciones de seguridad con los siguientes errores:
{errors_summary}

Por favor, corrige el código de 'tool.py' y/o 'test_tool.py' para resolver estos problemas.
Asegúrate de:
1. No usar funciones prohibidas (eval, exec, os.system, shell=True).
2. Asegurar que 'test_tool.py' importe correctamente `from tool import execute` y que todos los tests pasen.
Devuelve el JSON completo corregido."""

                messages.append({"role": "assistant", "content": raw_content})
                messages.append({"role": "user", "content": reflexion_feedback})

        finally:
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir, ignore_errors=True)

    elapsed = round(time.time() - t0, 2)
    fail_msg = f"No se pudo sintetizar una herramienta válida tras {max_iterations} iteraciones."
    if verbose:
        print(f"❌ [Voyager ToolMaker] {fail_msg}")
    return {
        "success": False,
        "error": fail_msg,
        "iterations": max_iterations,
        "elapsed_seconds": elapsed,
        "history": history_log,
    }


async def main():
    import argparse

    parser = argparse.ArgumentParser(description="🧬 OrionXn Voyager ToolMaker — Autonomous Skill Synthesizer")
    parser.add_argument("-g", "--goal", required=True, help="Objetivo o descripción de la herramienta a sintetizar")
    parser.add_argument("-n", "--name", default=None, help="Nombre del skill (snake_case)")
    parser.add_argument("-i", "--max-iters", type=int, default=3, help="Máximo de iteraciones de auto-corrección")
    args = parser.parse_args()

    print(f"🚀 Iniciando síntesis de herramienta: '{args.goal}'...")
    res = await synthesize_skill(goal=args.goal, skill_name=args.name, max_iterations=args.max_iters)
    if res.get("success"):
        print(f"🎉 Éxito: Skill '{res['skill_name']}' disponible en tools.py.")
    else:
        print(f"💥 Error: {res.get('error')}")


if __name__ == "__main__":
    asyncio.run(main())
