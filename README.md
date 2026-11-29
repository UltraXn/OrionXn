<div align="center">
  <img src="docs/brand/orionxn-symbol-animated-dark.svg" alt="OrionXn" width="128" height="128" />
  <h1>OrionXn</h1>
  <p><strong>Autonomous Multi-Agent AI Core</strong> · Discord + HTTP/WS Gateway · Hybrid Inference (OmniRoute) · Graph Memory &amp; Mintaka Compactor · Sirius CDP · Gemini Live Voice</p>
</div>

---

**OrionXn** es un asistente autónomo y plataforma de orquestación multiagente pensada para operar de forma continua entre servidor cloud (`OCI ARM64`), estación desktop y edge (`Cloudflare Workers / Pages`).

## Arquitectura del ecosistema

El proyecto se organiza en tres repositorios desacoplados:

| Repositorio | Rol | Enlace |
|---|---|---|
| **`OrionXn`** *(este repo)* | Bot Discord (`21 cogs`), HTTP/WS Gateway (`:5050`), inferencia OmniRoute + Mintaka `llama_cpp`, memoria híbrida (`FastEmbed + FTS5 + FlashRank`), Gemini Live Voice Gateway (`:8765`), Sirius CDP y Cloudflare Edge (`apps/`) | — |
| **`orion-harness`** | Coding &amp; ASDD Harness autónomo en Python (worktrees aislados, tests bloqueados, mutación AST por diff, juez adversario y guardrails fail-closed) | [`UltraXn/orion-harness`](https://github.com/UltraXn/orion-harness) |
| **`orion-gpui`** | Cliente de escritorio nativo en Rust sobre GPUI 0.2.2 / DirectX 12 (`20 crates`, waveform dual, telemetría GPU y MCP Computer-Use) | [`UltraXn/orion-gpui`](https://github.com/UltraXn/orion-gpui) |

## Módulos principales

- **Discord Bot &amp; Gateway (`orion_bot.py`, `cogs/`, `api/`)**: 21 cogs modulares, streaming con *debounce*, RBAC de 4 niveles y sanitización DLP.
- **Inferencia &amp; Compactor Mintaka (`inference.py`, `compactor/`)**: Enrutamiento primario vía **OmniRoute** (`:20128/v1`) con fallbacks cloud (`Claude`, Groq `qwen/qwen3.8-27b`, `Gemini`, `OpenRouter`, `DeepSeek`) y poda de contexto por logits en `llama_cpp` (`ARM64`).
- **Memoria híbrida &amp; Dream (`memory_engine.py`, `dream_engine.py`)**: Búsqueda híbrida combinando **FastEmbed** (`BAAI/bge-small-en-v1.5`), **SQLite FTS5 BM25**, Reciprocal Rank Fusion y **FlashRank**, más consolidación periódica de memoria.
- **Sirius CDP (`navigator/`)**: Automatización de navegador directa sobre WebSocket Chrome DevTools Protocol (`CDPClient`), expuesta también como servidor **MCP stdio**.
- **Voz Full-Duplex (`voice_gateway.py`, `voice_engine/`)**: Streaming PCM 16/24 kHz con puente a **Gemini Live** y barge-in instantáneo.
- **Cloudflare Edge (`apps/`)**: Gateway Zero-Trust (`apps/orion-gateway`) + interfaces Web/Voice (`apps/orion-activity`, `apps/orion-voice`).

## Setup rápido

```bash
python -m venv .venv
source .venv/bin/activate   # o .venv\Scripts\activate en Windows
pip install -e .
cp .env.example .env
python orion_bot.py
```
