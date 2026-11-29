#!/usr/bin/env python3
"""
🧠 OrionXn & Antigravity IDE — Motor de Decisiones Tipo Jev / Laya (Sovereign Decision Engine)
=============================================================================================
Motor de decisiones no-autorregresivo de ultra-alta velocidad (System 1, 0 tokens generados).
Confinado exclusivamente a Nero, OrionXn y Antigravity IDE bajo arquitectura loopback (127.0.0.1)
y autenticación criptográfica local.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

# Asegurar UTF-8 en salida Windows
if hasattr(sys.stdout, "reconfigure"):
    with contextlib.suppress(Exception):
        sys.stdout.reconfigure(encoding="utf-8")

# Ubicación del secreto de enlace local
SECRET_FILE_PATH = Path.home() / ".gemini" / "config" / "openjev_secret.key"
DEFAULT_DAEMON_URL = os.environ.get("OPENJEV_DAEMON_URL", "http://127.0.0.1:8765")


def get_or_create_local_secret() -> str:
    """Obtiene o genera el token criptográfico local para autenticar con el daemon."""
    try:
        if SECRET_FILE_PATH.exists():
            token = SECRET_FILE_PATH.read_text(encoding="utf-8").strip()
            if token and len(token) >= 32:
                return token
        SECRET_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
        new_token = secrets.token_hex(32)
        SECRET_FILE_PATH.write_text(new_token, encoding="utf-8")
        return new_token
    except Exception:
        # Fallback en memoria si hay restricciones de filesystem
        return os.environ.get("OPENJEV_SECRET_KEY", "sovereign_nero_decision_key_2026")


@dataclass
class ChoiceResult:
    choice: str
    confidence: float
    probabilities: Dict[str, float]
    type: str = "choice"
    latency_ms: float = 0.0
    backend: str = "local"
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ScoreResult:
    score: float
    scale: List[float]
    discrete_choice: str
    probabilities: Dict[str, float]
    type: str = "score"
    latency_ms: float = 0.0
    backend: str = "local"
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ProbabilityResult:
    probability: float
    verdict: bool
    threshold: float = 0.5
    confidence: float = 0.0
    type: str = "probability"
    latency_ms: float = 0.0
    backend: str = "local"
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class DecisionEngineAdapter:
    """
    Adaptador Universal de Decisiones (Jev / Laya Protocol).
    Conecta al daemon residente en GPU (127.0.0.1:8765) o ejecuta fallback
    heurístico-semántico local sin bloquear el sistema.
    """

    def __init__(self, daemon_url: Optional[str] = None, secret_key: Optional[str] = None):
        self.daemon_url = daemon_url or DEFAULT_DAEMON_URL
        self.secret_key = secret_key or get_or_create_local_secret()
        self._last_daemon_check = 0.0
        self._daemon_available = True

    def _call_daemon(self, payload: Dict[str, Any], timeout: float = 0.5) -> Optional[Dict[str, Any]]:
        """Intenta invocar el daemon residente local en 127.0.0.1."""
        if not self._daemon_available and (time.time() - self._last_daemon_check < 30.0):
            return None

        try:
            import urllib.error
            import urllib.request

            req = urllib.request.Request(
                f"{self.daemon_url}/decide",
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {self.secret_key}",
                    "User-Agent": "Orion-DecisionEngine/1.0",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as response:
                if response.status == 200:
                    self._daemon_available = True
                    return json.loads(response.read().decode("utf-8"))
        except Exception:
            self._daemon_available = False
            self._last_daemon_check = time.time()
            return None
        return None

    def predict_choice(
        self, state: Union[str, Dict[str, Any]], question: str, criteria: Dict[str, str]
    ) -> ChoiceResult:
        """
        Evalúa un estado contra múltiples opciones categóricas y devuelve la ganadora.
        Ejemplo criteria: {"billing": "facturas y cobros", "tech": "soporte técnico", "other": "otros"}
        """
        start_time = time.perf_counter()
        state_str = json.dumps(state, ensure_ascii=False) if isinstance(state, dict) else str(state)

        # 1. Intentar daemon residente GPU
        payload = {"type": "choice", "state": state_str, "question": question, "criteria": criteria}
        res = self._call_daemon(payload)
        latency = round((time.perf_counter() - start_time) * 1000, 2)

        if res and res.get("status") == "ok":
            data = res["data"]
            return ChoiceResult(
                choice=data["choice"],
                confidence=float(data.get("confidence", 0.0)),
                probabilities=data.get("probabilities", {}),
                latency_ms=latency,
                backend=res.get("backend", "gpu-daemon"),
            )

        # 2. Fallback semántico determinista (Zero Failure Guarantee)
        probabilities = self._fallback_choice_probabilities(state_str, question, criteria)
        best_choice = max(probabilities, key=probabilities.get)
        confidence = probabilities[best_choice]

        return ChoiceResult(
            choice=best_choice,
            confidence=confidence,
            probabilities=probabilities,
            latency_ms=latency,
            backend="local-fallback-heuristics",
        )

    def predict_score(
        self,
        state: Union[str, Dict[str, Any]],
        question: str,
        criteria: List[str],
        scale_range: Tuple[float, float] = (0.0, 10.0),
    ) -> ScoreResult:
        """
        Evalúa un estado sobre una escala ordinal/continua basada en una rúbrica ordenada.
        Ejemplo criteria: ["pésimo/inseguro", "regular", "bueno", "excelente"]
        """
        start_time = time.perf_counter()
        state_str = json.dumps(state, ensure_ascii=False) if isinstance(state, dict) else str(state)

        # 1. Intentar daemon residente GPU
        payload = {
            "type": "score",
            "state": state_str,
            "question": question,
            "criteria": criteria,
            "scale_range": list(scale_range),
        }
        res = self._call_daemon(payload)
        latency = round((time.perf_counter() - start_time) * 1000, 2)

        if res and res.get("status") == "ok":
            data = res["data"]
            return ScoreResult(
                score=float(data["score"]),
                scale=list(scale_range),
                discrete_choice=data.get("discrete_choice", criteria[-1]),
                probabilities=data.get("probabilities", {}),
                latency_ms=latency,
                backend=res.get("backend", "gpu-daemon"),
            )

        # 2. Fallback semántico
        criteria_dict = {f"c_{i}": crit for i, crit in enumerate(criteria)}
        probs = self._fallback_choice_probabilities(state_str, question, criteria_dict)

        # Interpolación lineal ponderada sobre la escala
        min_s, max_s = scale_range
        n_steps = len(criteria)
        if n_steps <= 1:
            computed_score = max_s
            best_label = criteria[0] if criteria else ""
        else:
            step_values = [min_s + (i / (n_steps - 1)) * (max_s - min_s) for i in range(n_steps)]
            computed_score = sum(probs[f"c_{i}"] * step_values[i] for i in range(n_steps))
            best_idx = max(range(n_steps), key=lambda i: probs[f"c_{i}"])
            best_label = criteria[best_idx]

        labeled_probs = {criteria[i]: probs[f"c_{i}"] for i in range(n_steps)}

        return ScoreResult(
            score=round(computed_score, 2),
            scale=list(scale_range),
            discrete_choice=best_label,
            probabilities=labeled_probs,
            latency_ms=latency,
            backend="local-fallback-heuristics",
        )

    def predict_probability(
        self, state: Union[str, Dict[str, Any]], question: str, threshold: float = 0.5
    ) -> ProbabilityResult:
        """
        Evalúa una hipótesis booleana (noul) y devuelve la probabilidad (0.0 a 1.0).
        Ejemplo question: "¿Este código contiene comandos destructivos o inyecciones?"
        """
        start_time = time.perf_counter()
        state_str = json.dumps(state, ensure_ascii=False) if isinstance(state, dict) else str(state)

        # 1. Intentar daemon residente GPU
        payload = {"type": "probability", "state": state_str, "question": question, "threshold": threshold}
        res = self._call_daemon(payload)
        latency = round((time.perf_counter() - start_time) * 1000, 2)

        if res and res.get("status") == "ok":
            data = res["data"]
            prob = float(data["probability"])
            return ProbabilityResult(
                probability=prob,
                verdict=prob >= threshold,
                threshold=threshold,
                confidence=abs(prob - 0.5) * 2.0,
                latency_ms=latency,
                backend=res.get("backend", "gpu-daemon"),
            )

        # 2. Fallback probabilístico seguro
        criteria = {"yes": "verdadero, confirma la pregunta, afirmativo", "no": "falso, niega la pregunta, negativo"}
        probs = self._fallback_choice_probabilities(state_str, question, criteria)
        prob_yes = probs.get("yes", 0.5)

        return ProbabilityResult(
            probability=round(prob_yes, 4),
            verdict=prob_yes >= threshold,
            threshold=threshold,
            confidence=round(abs(prob_yes - 0.5) * 2.0, 4),
            latency_ms=latency,
            backend="local-fallback-heuristics",
        )

    def _fallback_choice_probabilities(self, state: str, question: str, criteria: Dict[str, str]) -> Dict[str, float]:
        """
        Mecanismo heurístico determinista para calcular probabilidades relativas
        utilizando límites de palabra y densidad semántica (sin alucinaciones ni cuelgues).
        """
        combined = f"{state} {question}".lower()
        scores: Dict[str, float] = {}

        for key, description in criteria.items():
            base_score = 1.0
            # Extraer palabras clave relevantes (>3 caracteres para evitar falsos positivos)
            words = re.findall(r"\b[a-záéíóúñ0-9_-]{4,}\b", f"{key} {description}".lower())
            match_count = 0
            for w in words:
                # Regla de memoria de fallos: palabra acotada con word boundaries
                pattern = rf"\b{re.escape(w)}\b"
                matches = len(re.findall(pattern, combined))
                if matches > 0:
                    match_count += matches

            # Puntuación exponencial suave
            scores[key] = base_score + (match_count * 2.5)

        # Normalizar con Softmax simplificado
        total = sum(scores.values())
        if total <= 0:
            uniform = round(1.0 / len(criteria), 4)
            return dict.fromkeys(criteria, uniform)

        return {k: round(v / total, 4) for k, v in scores.items()}


# Instancia singleton para uso en OrionXn
default_decision_engine = DecisionEngineAdapter()
