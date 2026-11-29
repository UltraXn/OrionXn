"""
Clasificador ultra-rápido de listings para Orion Marketplace Crawler (Patrón Jev).
Combina Pre-filtro Heurístico Sistema 1 (<1ms) y Clasificación Probabilística Sistema 2 (~200-400ms).
"""

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .extractor import Listing

logger = logging.getLogger("orionXn.sirius.crawler.classifier")


@dataclass
class HuntSpec:
    """Especificación de búsqueda y criterios de evaluación de un producto."""

    query: str  # Ej: "GPU RTX 3090"
    max_price: Optional[float] = None  # Límite superior de precio
    min_price: Optional[float] = None  # Límite inferior (para evitar estafas obvias/accesorios)
    currency: str = "USD"  # Moneda de referencia
    target_keywords: List[str] = field(default_factory=list)  # Ej: ["3090", "24gb"]
    negative_keywords: List[str] = field(default_factory=list)  # Ej: ["caja", "para repuesto", "falla", "ventilador"]
    criteria: List[str] = field(
        default_factory=lambda: [
            "¿El artículo es realmente el producto completo buscado y no un accesorio o caja?",
            "¿El producto parece estar en estado funcional o operativo?",
            "¿El precio es razonable o una excelente oportunidad para el producto?",
        ]
    )
    min_score: float = 0.70  # Umbral mínimo de score para aceptar (SAVE/OFFER)
    offer_threshold: float = 0.88  # Score para sugerir oferta inmediata
    offer_percentage: float = 0.85  # Porcentaje de oferta automática (ej. 85% del valor listado)


@dataclass
class ClassifyResult:
    """Resultado de la evaluación de un listing."""

    listing: Listing
    action: str  # "SAVE" | "DISCARD" | "OFFER" | "MESSAGE"
    overall_score: float  # 0.0 a 1.0
    criteria_scores: Dict[str, float]  # Respuestas a cada criterio (0.0 a 1.0)
    reason: str
    suggested_offer: Optional[float] = None
    suggested_message: Optional[str] = None
    latency_ms: float = 0.0
    stage: str = "system1"  # "system1_prefilter" o "system2_model"


class FastClassifier:
    """
    Evaluador de dos fases:
    Fase 1: Filtros de exclusión instantáneos (<1ms).
    Fase 2: Evaluación semántica / probabilística con el SLM local o Gemini Flash (~200-400ms).
    """

    def __init__(self, spec: HuntSpec, inference_engine: Optional[Any] = None):
        self.spec = spec
        self.inference_engine = inference_engine

    def pre_filter(self, listing: Listing) -> Optional[ClassifyResult]:
        """
        Filtro de Sistema 1: descarta inmediatamente artículos que violen reglas duras.
        Retorna ClassifyResult si es descartado, o None si pasa al modelo.
        """
        t0 = time.perf_counter()
        title_low = listing.title.lower()
        desc_low = listing.description_snippet.lower()
        full_text = f"{title_low} {desc_low}"

        # 1. Chequeo de palabras clave negativas (accesorios, cajas, repuestos)
        for neg in self.spec.negative_keywords:
            if re.search(rf"\b{re.escape(neg.lower())}\b", full_text):
                latency = (time.perf_counter() - t0) * 1000.0
                return ClassifyResult(
                    listing=listing,
                    action="DISCARD",
                    overall_score=0.0,
                    criteria_scores={"keyword_check": 0.0},
                    reason=f"Coincide con término negativo excluyente: '{neg}'",
                    latency_ms=latency,
                    stage="system1_prefilter",
                )

        # 2. Chequeo de precio máximo
        if self.spec.max_price is not None and listing.price is not None and listing.price > self.spec.max_price:
            latency = (time.perf_counter() - t0) * 1000.0
            return ClassifyResult(
                listing=listing,
                action="DISCARD",
                overall_score=0.1,
                criteria_scores={"price_check": 0.0},
                reason=f"Precio ${listing.price:,.0f} supera el tope de ${self.spec.max_price:,.0f} {self.spec.currency}",
                latency_ms=latency,
                stage="system1_prefilter",
            )

        # 3. Chequeo de precio mínimo (previene señuelos de $1 o cajas vacías)
        if self.spec.min_price is not None and listing.price is not None and listing.price < self.spec.min_price:
            latency = (time.perf_counter() - t0) * 1000.0
            return ClassifyResult(
                listing=listing,
                action="DISCARD",
                overall_score=0.15,
                criteria_scores={"price_check": 0.0},
                reason=f"Precio ${listing.price:,.0f} sospechosamente bajo (mínimo ${self.spec.min_price:,.0f})",
                latency_ms=latency,
                stage="system1_prefilter",
            )

        # 4. Chequeo de keywords obligatorias (si se especificaron)
        if self.spec.target_keywords:
            matches = [kw for kw in self.spec.target_keywords if kw.lower() in full_text]
            if not matches:
                latency = (time.perf_counter() - t0) * 1000.0
                return ClassifyResult(
                    listing=listing,
                    action="DISCARD",
                    overall_score=0.2,
                    criteria_scores={"target_keywords": 0.0},
                    reason=f"No contiene ninguna palabra clave objetivo: {self.spec.target_keywords}",
                    latency_ms=latency,
                    stage="system1_prefilter",
                )

        # Pasó el pre-filtro
        return None

    async def classify_single(self, listing: Listing) -> ClassifyResult:
        """Clasifica un único listing combinando pre-filtro y modelo."""
        t0 = time.perf_counter()

        # Fase 1: Pre-filtro instantáneo
        rejected = self.pre_filter(listing)
        if rejected is not None:
            return rejected

        # Fase 2: Clasificación de Sistema 2
        compact_text = listing.to_compact_text()

        # Si no hay motor de inferencia, aplicamos scoring heurístico
        if not self.inference_engine:
            latency = (time.perf_counter() - t0) * 1000.0
            return self._heuristic_score(listing, latency)

        prompt = f"""Evalúa si el siguiente artículo de marketplace encaja con la búsqueda del usuario.
BÚSQUEDA: {self.spec.query} (Presupuesto máx: {self.spec.max_price or "Sin límite"} {self.spec.currency})
ARTÍCULO: {compact_text}

Responde para cada pregunta una probabilidad entre 0.0 y 1.0:
{json.dumps(self.spec.criteria, indent=2, ensure_ascii=False)}

Responde ÚNICAMENTE en JSON con este formato exacto:
{{
  "scores": [0.95, 0.80, 0.90],
  "overall_score": 0.88,
  "reason": "Explicación concisa de 1 frase",
  "suggest_message": "Hola, ¿sigue disponible? Me interesa comprarlo hoy mismo si podemos acordar un buen precio."
}}"""

        try:
            if hasattr(self.inference_engine, "score_listing"):
                score, reason = self.inference_engine.score_listing(
                    query=self.spec.query,
                    max_price=self.spec.max_price,
                    currency=self.spec.currency,
                    compact_listing=compact_text,
                )
                action = (
                    "OFFER"
                    if score >= self.spec.offer_threshold
                    else ("SAVE" if score >= self.spec.min_score else "DISCARD")
                )
                suggested_offer = (
                    (listing.price * self.spec.offer_percentage) if (action == "OFFER" and listing.price) else None
                )
                suggested_message = (
                    "Hola, ¿sigue disponible? Me interesa comprarlo hoy mismo si podemos acordar un buen precio."
                    if action in ("OFFER", "SAVE")
                    else None
                )
                latency = (time.perf_counter() - t0) * 1000.0
                return ClassifyResult(
                    listing=listing,
                    action=action,
                    overall_score=round(score, 3),
                    criteria_scores={"zero_token_confidence": round(score, 3)},
                    reason=reason,
                    suggested_offer=suggested_offer,
                    suggested_message=suggested_message,
                    latency_ms=latency,
                    stage="zero_token_orion_0.5b",
                )

            model_resp = await self._call_model(prompt)
            scores_list = model_resp.get("scores", [0.5] * len(self.spec.criteria))
            overall_score = float(model_resp.get("overall_score", sum(scores_list) / max(len(scores_list), 1)))
            reason = model_resp.get("reason", "Evaluado por modelo")
            suggest_message = model_resp.get("suggest_message")

            criteria_map = {}
            for idx, crit in enumerate(self.spec.criteria):
                sc = scores_list[idx] if idx < len(scores_list) else 0.5
                criteria_map[crit] = float(sc)

            # Decidir acción según el overall_score
            if overall_score >= self.spec.offer_threshold:
                action = "OFFER"
                suggested_offer = (listing.price * self.spec.offer_percentage) if listing.price else None
            elif overall_score >= self.spec.min_score:
                action = "SAVE"
                suggested_offer = None
            else:
                action = "DISCARD"
                suggested_offer = None

            latency = (time.perf_counter() - t0) * 1000.0
            return ClassifyResult(
                listing=listing,
                action=action,
                overall_score=overall_score,
                criteria_scores=criteria_map,
                reason=reason,
                suggested_offer=suggested_offer,
                suggested_message=suggest_message,
                latency_ms=latency,
                stage="system2_model",
            )

        except Exception as e:
            logger.warning("Fallo en inferencia de clasificador: %s. Aplicando fallback heurístico.", e)
            latency = (time.perf_counter() - t0) * 1000.0
            return self._heuristic_score(listing, latency)

    def _heuristic_score(self, listing: Listing, latency_ms: float) -> ClassifyResult:
        """Scoring heurístico rápido de respaldo."""
        score = 0.75
        reasons = []

        if self.spec.query.lower() in listing.title.lower():
            score += 0.15
            reasons.append("Coincidencia exacta de término en título")

        if self.spec.max_price and listing.price:
            ratio = listing.price / self.spec.max_price
            if ratio < 0.8:
                score += 0.1
                reasons.append("Excelente precio bajo el presupuesto")

        score = min(max(score, 0.0), 1.0)
        action = (
            "OFFER" if score >= self.spec.offer_threshold else ("SAVE" if score >= self.spec.min_score else "DISCARD")
        )
        suggested_offer = (
            (listing.price * self.spec.offer_percentage) if (action == "OFFER" and listing.price) else None
        )

        return ClassifyResult(
            listing=listing,
            action=action,
            overall_score=round(score, 2),
            criteria_scores={"heuristic_match": round(score, 2)},
            reason="; ".join(reasons) or "Aceptado por heurística preliminar",
            suggested_offer=suggested_offer,
            suggested_message="Hola, ¿aún lo tienes disponible?",
            latency_ms=latency_ms,
            stage="heuristic_fallback",
        )

    async def _call_model(self, prompt: str) -> Dict[str, Any]:
        """Envía prompt al motor de inferencia configurado."""
        if hasattr(self.inference_engine, "chat_completion"):
            messages = [{"role": "user", "content": prompt}]
            resp = await self.inference_engine.chat_completion(messages, temperature=0.1)
            content = resp["choices"][0]["message"]["content"]
        elif hasattr(self.inference_engine, "infer"):
            content = await self.inference_engine.infer(prompt)
        elif callable(self.inference_engine):
            content = await self.inference_engine(prompt)
        else:
            raise ValueError("Motor de inferencia no compatible")

        # Parsear JSON desde el string
        clean_json = re.sub(r"^```(?:json)?\s*", "", content.strip(), flags=re.MULTILINE)
        clean_json = re.sub(r"\s*```$", "", clean_json.strip(), flags=re.MULTILINE)
        return json.loads(clean_json)

    async def classify_batch(self, listings: List[Listing]) -> List[ClassifyResult]:
        """Clasifica una lista de listings en pipeline secuencial rápido o concurrente."""
        results = []
        for item in listings:
            res = await self.classify_single(item)
            results.append(res)
        return results


class OrionZeroTokenClassifierEngine:
    """
    Motor de Inferencia Zero-Token para Clasificación de Listings en ~10-15ms.
    Usa Qwen2.5-Coder-0.5B con logits_to_keep=1 sobre tokens binarios 'A' (Descartar) y 'B' (Aceptar).
    Inspirado en la técnica OpenJev aplicada a Orion-Nav System 1.
    """

    def __init__(
        self,
        base_model_name: str = "Qwen/Qwen2.5-Coder-0.5B-Instruct",
        adapter_path: Optional[str] = r"f:\ai-lab\models\orion-nav-slot-v2",
        device: str = "cuda:0",
    ):
        self.device = device
        self.base_model_name = base_model_name
        self.adapter_path = adapter_path
        self._model = None
        self._tokenizer = None
        self._token_a = None
        self._token_b = None

    def _ensure_loaded(self):
        if self._model is not None:
            return
        from pathlib import Path

        import torch
        import transformers
        from peft import PeftModel

        dev = torch.device(self.device if torch.cuda.is_available() else "cpu")
        self._tokenizer = transformers.AutoTokenizer.from_pretrained(self.base_model_name, trust_remote_code=True)
        self._token_a = self._tokenizer.encode("A", add_special_tokens=False)[0]
        self._token_b = self._tokenizer.encode("B", add_special_tokens=False)[0]

        torch_dtype = (
            torch.bfloat16 if (torch.cuda.is_available() and torch.cuda.is_bf16_supported()) else torch.float16
        )
        self._model = transformers.AutoModelForCausalLM.from_pretrained(
            self.base_model_name,
            torch_dtype=torch_dtype,
            device_map={"": dev},
            trust_remote_code=True,
            low_cpu_mem_usage=True,
        )
        if self.adapter_path and Path(self.adapter_path).exists():
            try:
                self._model = PeftModel.from_pretrained(self._model, self.adapter_path, torch_dtype=torch_dtype)
                logger.info("Adaptador LoRA cargado desde %s", self.adapter_path)
            except Exception as e:
                logger.warning("No se pudo cargar LoRA desde %s (%s). Usando base.", self.adapter_path, e)
        self._model.eval()

    def score_listing(
        self, query: str, max_price: Optional[float], currency: str, compact_listing: str
    ) -> tuple[float, str]:
        """
        Calcula en un solo forward pass la probabilidad P(B) de que el listing sea deseable.
        Retorna (score, reason). Latencia: ~8-15ms en RTX 3080 Ti.
        """
        import math

        import torch

        self._ensure_loaded()
        dev = self._model.device

        prompt = (
            f"<|im_start|>system\n"
            f"You are the ultra-fast marketplace evaluator for Orion. Evaluate if this product is a genuine, high-value match. "
            f"Respond with only a single uppercase letter: A for Discard, B for Accept.\n"
            f"<|im_end|>\n"
            f"<|im_start|>user\n"
            f"TARGET: {query} (Max price: {max_price or 'Any'} {currency})\n"
            f"LISTING: {compact_listing}\n"
            f"Options:\n"
            f"A. Discard\n"
            f"B. Accept\n"
            f"Choice:<|im_end|>\n"
            f"<|im_start|>assistant\n"
        )

        inputs = self._tokenizer(prompt, return_tensors="pt").to(dev)
        with torch.inference_mode():
            outputs = self._model(**inputs, logits_to_keep=1)
            last_logits = outputs.logits[0, -1, :]
            logit_a = float(last_logits[self._token_a].item())
            logit_b = float(last_logits[self._token_b].item())

        max_l = max(logit_a, logit_b)
        exp_a = math.exp(logit_a - max_l)
        exp_b = math.exp(logit_b - max_l)
        prob_b = exp_b / (exp_a + exp_b)

        reason = f"Zero-Token Orion 0.5B P(Accept)={prob_b:.2f} (logit_diff={logit_b - logit_a:+.2f})"
        return prob_b, reason
