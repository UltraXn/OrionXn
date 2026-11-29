# =========================================================================
# Multi-Stage Dockerfile para OrionXn v2.0 (ARM64 Ampere A1 & x86_64)
# =========================================================================

FROM python:3.11-slim-bookworm

WORKDIR /opt/orionxn

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    VAULT_DIR="/root/Vault" \
    DATA_DIR="/root/data"

# Instalar dependencias del sistema, Chromium headless y fuentes
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    git \
    curl \
    ca-certificates \
    libgomp1 \
    procps \
    ffmpeg \
    libsodium-dev \
    libffi-dev \
    chromium \
    chromium-sandbox \
    fonts-liberation \
    fonts-noto-color-emoji \
    fonts-dejavu-core \
    libnss3 \
    libatk-bridge2.0-0 \
    libx11-xcb1 \
    libgbm1 \
    libasound2 \
    && rm -rf /var/lib/apt/lists/*

# Instalar Node.js 22 LTS y Oxlint (motor de linter estático ultrarrápido en Rust)
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && ARCH=$(uname -m) \
    && if [ "$ARCH" = "aarch64" ]; then BINDING="@oxlint/binding-linux-arm64-gnu"; else BINDING="@oxlint/binding-linux-x64-gnu"; fi \
    && npm install -g oxlint "$BINDING" \
    && OXLINT_DIR="$(npm root -g)/oxlint" \
    && if [ -d "$OXLINT_DIR" ]; then (cd "$OXLINT_DIR" && npm install --no-save "$BINDING") || true; fi \
    && rm -rf /var/lib/apt/lists/*

# Instalar uv para instalación ultrarrápida de dependencias
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Semgrep (SAST de Orion Aegis) en un entorno aislado: fija versiones que chocan con las dependencias de Orion
RUN UV_TOOL_DIR=/opt/uv-tools UV_TOOL_BIN_DIR=/usr/local/bin uv tool install semgrep

# Instalar paquetes directamente en el entorno del sistema del contenedor
COPY pyproject.toml requirements.txt ./
RUN uv pip install --system -r requirements.txt

# Crear carpetas de persistencia
RUN mkdir -p /root/Vault /root/data /root/data/screenshots /root/models /root/backups_brain

# Copiar código de la aplicación
COPY . /opt/orionxn

HEALTHCHECK --interval=60s --timeout=10s --start-period=15s --retries=3 \
  CMD python3 -c "import sqlite3; conn = sqlite3.connect('/root/data/deadman_state.db'); conn.close()" || exit 1

CMD ["python3", "orion_bot.py"]
