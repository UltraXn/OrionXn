"""
Orion Verbatim Compactor — OCI GGUF Scorer (Stage 2 para ARM Ampere)
Inferencia CPU de ultra-baja memoria (<400MB) para los 4 núcleos Neoverse N1 de OCI.
Utiliza llama.cpp con vectorización NEON para leer logits directos (A=Descartar, B=Conservar) sin decodificación autorregresiva.
"""

from __future__ import annotations

import importlib.util
import math
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

SYSTEM_SCORER_PROMPT = (
    "You are the Orion Verbatim Compactor decision engine. "
    "Given the conversation state and a specific tool call/result, determine whether "
    "the full content of this tool result is strictly required to fulfill the user request, "
    "or if it is stale/redundant and should be pruned to save context. "
    "Choose 'A' to Discard/Truncate or 'B' to Keep Verbatim. "
    "Respond with only its single uppercase letter."
)


@dataclass
class ScorerDecision:
    tool_use_id: str
    keep_result_score: float  # 0.0 a 1.0 (Probabilidad de 'B')
    keep_call_score: float    # 0.0 a 1.0
    latency_ms: float
    is_cached: bool = False


class OCIGGUFScorer:
    """Motor GGUF / llama.cpp optimizado para CPU ARM64 en OCI."""

    def __init__(
        self,
        model_path: Optional[str] = None,
        n_threads: int = 4,
        n_ctx: int = 4096
    ):
        self.model_path: str = model_path or os.getenv(
            "GGUF_COMPACTOR_MODEL_PATH",
            "/root/models/qwen2.5-coder-0.5b-instruct-q8_0.gguf"
        )
        self.n_threads = n_threads
        self.n_ctx = n_ctx
        self.llm: Optional[Any] = None
        self.token_a: Optional[int] = None
        self.token_b: Optional[int] = None
        self._is_loaded = False
        self._available = False

    def _model_file_exists(self) -> bool:
        if not self.model_path:
            return False
        try:
            return Path(self.model_path).exists()
        except OSError:
            return False

    def is_available(self) -> bool:
        """Verifica si llama_cpp y el archivo de modelo están disponibles."""
        if self._available:
            return True
        if not self._model_file_exists():
            return False
        return importlib.util.find_spec("llama_cpp") is not None

    def ensure_loaded(self) -> bool:
        if self._is_loaded:
            return True

        if not self._model_file_exists():
            return False

        try:
            from llama_cpp import Llama

            # Cargar con optimizaciones para ARM CPU (4 hilos, sin GPU offload)
            llm_instance = Llama(
                model_path=self.model_path,
                n_threads=self.n_threads,
                n_ctx=self.n_ctx,
                logits_all=False,
                verbose=False
            )
            self.llm = llm_instance

            # Extraer IDs de tokens para 'A' y 'B'
            enc_a = llm_instance.tokenize(b"A", add_bos=False)
            enc_b = llm_instance.tokenize(b"B", add_bos=False)
            self.token_a = enc_a[-1]
            self.token_b = enc_b[-1]

            self._is_loaded = True
            self._available = True
            return True
        except Exception:
            self._available = False
            return False

    def score_tool_result(
        self,
        tool_use_id: str,
        tool_name: str,
        tool_input_summary: str,
        tool_result_preview: str,
        cached_state: Optional[Any] = None
    ) -> ScorerDecision:
        """
        Evalúa si el resultado de una herramienta debe ser conservado ('B') o descartado ('A') en OCI CPU.
        """
        t0 = time.perf_counter()

        if not self.ensure_loaded() or self.llm is None:
            # Fallback seguro si GGUF no está listo: umbral conservador (0.50)
            return ScorerDecision(
                tool_use_id=tool_use_id,
                keep_result_score=0.50,
                keep_call_score=1.0,
                latency_ms=0.01,
                is_cached=False
            )

        prompt = (
            f"<|im_start|>system\n{SYSTEM_SCORER_PROMPT}<|im_end|>\n"
            f"<|im_start|>user\n--- EVALUATE TOOL RESULT ---\n"
            f"Tool: {tool_name} (ID: {tool_use_id})\n"
            f"Input: {tool_input_summary}\n"
            f"Result Preview: {tool_result_preview[:350]}\n\n"
            f"Should this result stay verbatim in memory?\n"
            f"A. Discard or truncate\n"
            f"B. Keep verbatim\n"
            f"Choose exactly one option letter.<|im_end|>\n"
            f"<|im_start|>assistant\n"
        )

        tokens = self.llm.tokenize(prompt.encode("utf-8"))
        self.llm.reset()
        self.llm.eval(tokens)

        # Extraer logits del último token
        logits = self.llm.eval_logits[-1]
        logit_a = logits[self.token_a]
        logit_b = logits[self.token_b]

        max_l = max(logit_a, logit_b)
        exp_a = math.exp(logit_a - max_l)
        exp_b = math.exp(logit_b - max_l)
        prob_b = exp_b / (exp_a + exp_b)
        prob_a = exp_a / (exp_a + exp_b)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        return ScorerDecision(
            tool_use_id=tool_use_id,
            keep_result_score=prob_b,
            keep_call_score=1.0 - (prob_a * 0.5),
            latency_ms=elapsed_ms,
            is_cached=False
        )
