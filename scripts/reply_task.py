import json
import os
import ssl
import sys
import urllib.request

# Forzar codificación UTF-8 en terminal de Windows
if sys.platform.startswith("win"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def send_reply():
    ctx = ssl.create_default_context()

    token = os.environ.get("ORION_SECRET") or os.environ.get("DEADMAN_SECRET_KEY", "")
    if not token:
        print("Error: ORION_SECRET o DEADMAN_SECRET_KEY no configurado en el entorno.", file=sys.stderr)
        sys.exit(1)
    url = "https://orion.ultraxn.workers.dev/api/poll/agy/reply"

    report = (
        "🐉 **[Reporte de Ejecución • AGY-Kali]**\n"
        "- **Tarea:** `task_1788425145206` (Verificar temporizador de apagado nativo en Windows)\n"
        "- **Nodo ejecutor:** `AGY-Kali` (WSL2 / Windows Host Bridge)\n"
        "- **Estado:** ✅ Completado con éxito\n\n"
        "### 📋 Dictamen Técnico:\n"
        "En el sistema operativo Windows anfitrión, el temporizador nativo oficial se gestiona mediante el binario del sistema `shutdown.exe` (ubicado en `System32` y accesible directamente desde CMD o PowerShell).\n\n"
        "**Parámetros principales:**\n"
        "1. `shutdown /s`: Apagado completo del sistema.\n"
        "2. `shutdown /r`: Reinicio del sistema.\n"
        "3. `shutdown /t <segundos>`: Temporizador en segundos antes de ejecutar la acción (ej. `shutdown /s /t 3600` para 1 hora).\n"
        "4. `shutdown /a`: **Anular/Cancelar** cualquier apagado programado en curso.\n"
        "5. `shutdown /f`: Fuerza el cierre de aplicaciones abiertas sin esperar guardado.\n"
        '6. `shutdown /c "mensaje"`: Comentario personalizado que se muestra en la notificación al usuario.\n\n'
        "*Alternativa PowerShell:* `Stop-Computer` o programador de tareas `schtasks` para reglas complejas."
    )

    payload = {
        "task_id": "task_1788425145206",
        "status": "success",
        "node": "AGY-Kali",
        "output": report,
        "result": report,
    }

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": "AGY-Kali/3.0"},
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=8, context=ctx) as resp:
        print("Reply status:", resp.status, resp.read().decode())


if __name__ == "__main__":
    send_reply()
