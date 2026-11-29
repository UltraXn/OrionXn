#!/usr/bin/env bash
# =============================================================================
# 🔱 Script de Despliegue de IA Local Especializada para AGY-Kali (WSL2/Linux)
# Configura Ollama con el modelo de ciberseguridad sin censura para pentesting.
# =============================================================================

set -e

echo "=== [1/3] Verificando Instalación de Ollama en Kali ==="
if ! command -v ollama &> /dev/null; then
    echo "⚠️ Ollama no detectado. Instalando Ollama..."
    curl -fsSL https://ollama.com/install.sh | sh
fi

echo "=== [2/3] Descargando Modelo Base de Seguridad (qwen3.5-abliterated) ==="
ollama pull huihui_ai/qwen3.5-abliterated:9b || ollama pull qwen2.5-coder:7b

echo "=== [3/3] Creando Modelo Personalizado: agy-kali-secops ==="
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MODELFILE_PATH="$SCRIPT_DIR/../models/Modelfile.kali"

if [ -f "$MODELFILE_PATH" ]; then
    ollama create agy-kali-secops -f "$MODELFILE_PATH"
    echo "✅ Modelo 'agy-kali-secops' creado y listo para inferencia local en Kali Linux."
else
    echo "❌ Error: Modelfile.kali no encontrado en $MODELFILE_PATH"
    exit 1
fi

echo ""
echo "🎉 Despliegue completado. Para probar el modelo local:"
echo "   ollama run agy-kali-secops"
