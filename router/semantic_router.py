import logging
import re
import unicodedata
from typing import Dict, List, Optional

logger = logging.getLogger("orionXn.router")

DEFAULT_ROUTES: Dict[str, List[str]] = {
    "twitch_dm": [
        "mandame un md",
        "abreme dm en discord",
        "escribeme al privado",
        "mandame un mensaje privado al discord",
        "enviame un dm al discord",
        "abreme un chat privado",
    ],
    "hardware_deals": [
        "recomiendame unos audifonos gamer baratos",
        "buscar ofertas de hardware",
        "precios de tarjetas graficas",
        "descuentos en monitores",
        "busca audifonos en solotodo",
        "ofertas de procesadores y ram",
    ],
    "casual_chat": [
        "hola orion como va todo",
        "buenos dias orion",
        "que tal tu dia",
        "como estas amigo",
        "saludos orioncito",
    ],
}


def _normalize(text: str) -> str:
    if not text:
        return ""
    t = unicodedata.normalize("NFKD", text).encode("ASCII", "ignore").decode("utf-8").lower()
    return re.sub(r"[^\w\s]", " ", t).strip()


class SemanticIntentRouter:
    """
    Enrutador semántico de intenciones ultra-rápido (< 5ms).
    Usa FastEmbed cuando está disponible y fallback léxico vectorizado de alta velocidad.
    """

    def __init__(self, routes: Optional[Dict[str, List[str]]] = None):
        self.routes = routes or DEFAULT_ROUTES
        self._embedder = None
        self._route_embeddings: Dict[str, List[List[float]]] = {}
        self._init_embedder()

    def _init_embedder(self) -> None:
        try:
            from fastembed import TextEmbedding

            self._embedder = TextEmbedding(model_name="BAAI/bge-small-en-v1.5")
            for route_name, anchors in self.routes.items():
                norm_anchors = [_normalize(a) for a in anchors]
                emb_list = list(self._embedder.embed(norm_anchors))
                self._route_embeddings[route_name] = [e.tolist() for e in emb_list]
            logger.info("⚡ [SemanticRouter] FastEmbed inicializado con éxito.")
        except Exception:
            self._embedder = None
            logger.debug("ℹ️ [SemanticRouter] FastEmbed no disponible. Operando con fallback léxico.")

    def _lexical_similarity(self, s1: str, s2: str) -> float:
        w1 = set(_normalize(s1).split())
        w2 = set(_normalize(s2).split())
        if not w1 or not w2:
            return 0.0
        intersection = len(w1 & w2)
        union = len(w1 | w2)
        return intersection / union if union > 0 else 0.0

    def route(self, text: str, threshold: float = 0.65) -> Optional[str]:
        clean = _normalize(text)
        if not clean:
            return None

        best_route: Optional[str] = None
        best_score = 0.0

        if self._embedder and self._route_embeddings:
            try:
                import numpy as np

                input_emb = list(self._embedder.embed([clean]))[0]
                norm_input = np.linalg.norm(input_emb)
                if norm_input > 0:
                    input_emb = input_emb / norm_input

                for route_name, anchors_embs in self._route_embeddings.items():
                    for a_emb in anchors_embs:
                        arr_a = np.array(a_emb)
                        norm_a = np.linalg.norm(arr_a)
                        if norm_a > 0:
                            arr_a = arr_a / norm_a
                        sim = float(np.dot(input_emb, arr_a))
                        if sim > best_score:
                            best_score = sim
                            best_route = route_name
                if best_score >= threshold:
                    return best_route
                return None
            except Exception as e:
                logger.debug(f"Aviso en cálculo vectorial FastEmbed: {e}")

        # Fallback léxico determinista
        for route_name, anchors in self.routes.items():
            for a in anchors:
                score = self._lexical_similarity(clean, a)
                if score > best_score:
                    best_score = score
                    best_route = route_name

        if best_score >= threshold:
            return best_route
        return None
