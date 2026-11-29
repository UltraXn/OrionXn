import logging
import os
from typing import Any, Dict, Optional

logger = logging.getLogger("orionXn.telemetry.langfuse")

try:
    from langfuse import Langfuse
except ImportError:
    Langfuse = None


class LangfuseTracer:
    """
    Wrapper seguro y no-bloqueante para trazado de LLM, herramientas y agentes con Langfuse.
    Si faltan credenciales o el SDK no está instalado, opera en modo No-Op transparente.
    """

    def __init__(
        self,
        public_key: Optional[str] = None,
        secret_key: Optional[str] = None,
        host: Optional[str] = None,
    ):
        self.public_key = public_key or os.environ.get("LANGFUSE_PUBLIC_KEY")
        self.secret_key = secret_key or os.environ.get("LANGFUSE_SECRET_KEY")
        self.host = host or os.environ.get("LANGFUSE_HOST", "https://cloud.langfuse.com")
        self.enabled = False
        self.client = None

        if self.public_key and self.secret_key and Langfuse is not None:
            try:
                self.client = Langfuse(
                    public_key=self.public_key,
                    secret_key=self.secret_key,
                    host=self.host,
                )
                self.enabled = True
                logger.info(f"📊 [Langfuse] Conectado exitosamente a host {self.host}")
            except Exception as e:
                logger.warning(f"⚠️ [Langfuse] No se pudo inicializar cliente: {e}")
                self.enabled = False
        else:
            if not self.public_key or not self.secret_key:
                logger.debug("ℹ️ [Langfuse] Credenciales ausentes. Operando en modo No-Op silencioso.")
            elif Langfuse is None:
                logger.debug("ℹ️ [Langfuse] SDK langfuse no instalado. Operando en modo No-Op silencioso.")

    def trace_generation(
        self,
        name: str,
        model: str,
        input_messages: Any,
        output_text: str,
        latency: float,
        cost: float = 0.0,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Registra una generación de LLM de forma no-bloqueante."""
        if not self.enabled or not self.client:
            return

        try:
            trace = self.client.trace(
                name=name,
                metadata=metadata or {},
            )
            trace.generation(
                name=name,
                model=model,
                input=input_messages,
                output=output_text,
                metadata={"latency_seconds": latency, "cost": cost, **(metadata or {})},
            )
        except Exception as e:
            logger.debug(f"Aviso registrando generación en Langfuse: {e}")

    def flush(self) -> None:
        """Fuerza el envío de buffers pendientes al backend de Langfuse."""
        if self.enabled and self.client:
            try:
                self.client.flush()
            except Exception as e:
                logger.debug(f"Aviso en flush de Langfuse: {e}")
