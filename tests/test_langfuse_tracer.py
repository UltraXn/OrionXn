from unittest.mock import MagicMock, patch


def test_langfuse_tracer_graceful_fallback_without_keys():
    from telemetry.langfuse_tracer import LangfuseTracer

    tracer = LangfuseTracer(public_key=None, secret_key=None)
    assert tracer.enabled is False
    # No debe levantar excepcion
    tracer.trace_generation("test_call", "gemini-flash", [{"role": "user", "content": "hola"}], "respuesta", 0.3)


def test_langfuse_tracer_enabled_when_keys_present():
    from telemetry.langfuse_tracer import LangfuseTracer

    with patch("telemetry.langfuse_tracer.Langfuse") as mock_lf_cls:
        mock_client = MagicMock()
        mock_lf_cls.return_value = mock_client

        tracer = LangfuseTracer(public_key="pk-123", secret_key="sk-123", host="https://cloud.langfuse.com")
        assert tracer.enabled is True

        tracer.trace_generation("test_call", "gemini-flash", [{"role": "user", "content": "hola"}], "respuesta", 0.3)
        mock_client.trace.assert_called_once()
