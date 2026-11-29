import unittest

from inference import build_cacheable_context, engine, extract_thought_and_content, normalize_model_name, router


class TestPhase1Inference(unittest.TestCase):
    def test_semantic_router_creator_primary(self):
        # El Creador (nivel 0) nunca es degradado y siempre usa el proveedor primario
        res = router.route("hola", perm_level=0)
        self.assertEqual(res["tier"], "primary")

    def test_semantic_router_fast(self):
        old_prov = getattr(engine, "primary_provider", None)
        try:
            engine.primary_provider = "auto"
            fast_queries = ["hola", "buenas noches!", "ping", "que tal", "ok"]
            for q in fast_queries:
                res = router.route(q, perm_level=1)
                self.assertEqual(res["tier"], "fast", f"Fallo en consulta rápida: {q}")
                self.assertIn(res["provider"], ["groq", "gemini", "openrouter", "omniroute", "deepseek"])
            # Pregunta de identidad va al primario
            res_id = router.route("quien eres?", perm_level=1)
            self.assertEqual(res_id["tier"], "primary")
        finally:
            if old_prov is not None:
                engine.primary_provider = old_prov

    def test_semantic_router_deep(self):
        old_prov = getattr(engine, "primary_provider", None)
        try:
            engine.primary_provider = "auto"
            deep_queries = [
                "Escribe un script en Python para parsear archivos markdown",
                "Explica la arquitectura del protocolo ralplan y deep_research",
                "Optimiza esta consulta SQL para evitar full table scans",
                "```python\ndef foo(): pass\n``` arregla este bug",
            ]
            for q in deep_queries:
                res = router.route(q, perm_level=1)
                self.assertEqual(res["tier"], "deep", f"Fallo en consulta compleja: {q}")
        finally:
            if old_prov is not None:
                engine.primary_provider = old_prov

    def test_semantic_router_forced(self):
        res = router.route("hola", forced_provider="deepseek")
        self.assertEqual(res["tier"], "custom")
        self.assertEqual(res["provider"], "deepseek")

    def test_build_cacheable_context(self):
        system_core = "Eres OrionXn, agente autónomo."
        dynamic_context = "Fecha actual: 2026-08-27 | Usuario: Nacho"
        history = [{"role": "user", "content": "hola"}, {"role": "assistant", "content": "buenas"}]
        current_msg = "como estas?"

        msgs = build_cacheable_context(system_core, dynamic_context, history, current_msg)
        self.assertEqual(len(msgs), 5)
        # Primer mensaje debe ser el prefijo estático determinista
        self.assertEqual(msgs[0]["role"], "system")
        self.assertEqual(msgs[0]["content"], system_core)
        # Segundo mensaje debe ser el contexto dinámico
        self.assertEqual(msgs[1]["role"], "system")
        self.assertIn("--- CONTEXTO DINÁMICO", msgs[1]["content"])
        # Último mensaje debe ser el usuario actual
        self.assertEqual(msgs[-1]["role"], "user")
        self.assertEqual(msgs[-1]["content"], current_msg)

    def test_extract_thought_and_content(self):
        raw_text = "<think>Analizando el código del usuario y deduciendo el error de sintaxis.</think>El problema está en la línea 42."
        thought, content = extract_thought_and_content(raw_text)
        self.assertEqual(thought, "Analizando el código del usuario y deduciendo el error de sintaxis.")
        self.assertEqual(content, "El problema está en la línea 42.")

        raw_no_thought = "Respuesta directa sin tags."
        thought2, content2 = extract_thought_and_content(raw_no_thought)
        self.assertIsNone(thought2)
        self.assertEqual(content2, "Respuesta directa sin tags.")

    def test_normalize_model_name_antigravity_defaults(self):
        prov, model = normalize_model_name("gemini-3.8-flash-tiered")
        self.assertEqual(prov, "omniroute")
        self.assertEqual(model, "antigravity/gemini-3.8-flash-tiered")

        prov, model = normalize_model_name("gemini")
        self.assertEqual(prov, "omniroute")
        self.assertEqual(model, "antigravity/gemini-3.8-flash-tiered")

        prov, model = normalize_model_name("claude-sonnet")
        self.assertEqual(prov, "omniroute")
        self.assertEqual(model, "antigravity/claude-sonnet-4-6")

        prov, model = normalize_model_name("claude-sonnet-4-6")
        self.assertEqual(prov, "omniroute")
        self.assertEqual(model, "antigravity/claude-sonnet-4-6")

    def test_normalize_model_name_local_aliases_route_to_cloud(self):
        # B2: local|llama|ultra must resolve to cloud default, never to "local" provider
        for alias in ("local", "llama", "ultra"):
            prov, model = normalize_model_name(alias)
            self.assertNotEqual(prov, "local", f"alias '{alias}' still returns provider='local'")
            self.assertEqual(prov, "omniroute", f"alias '{alias}' expected omniroute, got '{prov}'")
            self.assertEqual(
                model,
                "antigravity/gemini-3.8-flash-tiered",
                f"alias '{alias}' expected cloud default model",
            )

    def test_config_max_tokens_default(self):
        import config

        self.assertGreaterEqual(config.MAX_TOKENS, 8192)

    def test_validate_completion_response_finish_reason_length(self):
        mock_raw = {
            "id": "cmpl_123",
            "model": "antigravity/gemini-3.8-flash-tiered",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "1. Lunes\n2. Martes\n3. Miércoles"},
                    "finish_reason": "length",
                }
            ],
        }
        res = engine._validate_completion_response(mock_raw, "http://omniroute:20128/v1/chat/completions")
        self.assertEqual(res["choices"][0]["finish_reason"], "length")
        # El contenido ya no se contamina con stubs de advertencia estáticos; finish_reason se preserva
        content = res["choices"][0]["message"]["content"]
        self.assertEqual(content, "1. Lunes\n2. Martes\n3. Miércoles")

    def test_supports_vision_preserves_images_for_claude(self):
        from inference import _prepare_provider_call_args

        multimodal_msg = [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "¿Qué ves aquí?"},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64,abc1234"}},
                ],
            }
        ]
        prov_cfg = {"type": "openai", "default_model": "claude-sonnet-5.5"}
        target_msgs, tools, max_toks = _prepare_provider_call_args(
            multimodal_msg, "claude", prov_cfg, None, None, engine.strip_multimodal_for_text_provider
        )
        # Para claude, las imágenes NO deben ser eliminadas
        self.assertEqual(len(target_msgs[0]["content"]), 2)
        self.assertEqual(target_msgs[0]["content"][1]["type"], "image_url")
        self.assertGreaterEqual(max_toks, 8192)

    def test_auto_continue_truncated_completion_chains_chunks(self):
        import asyncio

        initial_result = {
            "id": "cmpl_trunc",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "Comenzando la explicación detallada parte 1..."},
                    "finish_reason": "length",
                }
            ],
        }
        prov_cfg = {
            "base_url": "https://claudeapikey.dev/v1",
            "api_key": "dummy",
            "default_model": "claude-sonnet-5.5",
            "type": "openai",
        }

        async def run_test():
            original_call = engine._call_openai_compatible
            try:

                async def mock_call(*args, **kwargs):
                    return {
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "parte 2 continuando sin preámbulos y fin.",
                                },
                                "finish_reason": "stop",
                            }
                        ]
                    }

                engine._call_openai_compatible = mock_call
                continued = await engine._auto_continue_truncated_completion(
                    result=initial_result,
                    prov_cfg=prov_cfg,
                    clean_messages=[{"role": "user", "content": "Explica en detalle"}],
                    temperature=0.7,
                    max_tokens=2048,
                )
                choice = continued["choices"][0]
                self.assertEqual(choice["finish_reason"], "stop")
                self.assertIn("---SPLIT---", choice["message"]["content"])
                self.assertIn("Comenzando la explicación detallada parte 1...", choice["message"]["content"])
                self.assertIn("parte 2 continuando sin preámbulos y fin.", choice["message"]["content"])
            finally:
                engine._call_openai_compatible = original_call

        asyncio.run(run_test())

    def test_auto_continue_does_nothing_when_stop(self):
        import asyncio

        initial_result = {
            "id": "cmpl_stop",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "Respuesta completa."},
                    "finish_reason": "stop",
                }
            ],
        }
        prov_cfg = {
            "base_url": "https://claudeapikey.dev/v1",
            "api_key": "dummy",
            "default_model": "claude-sonnet-5.5",
            "type": "openai",
        }

        async def run_test():
            continued = await engine._auto_continue_truncated_completion(
                result=initial_result,
                prov_cfg=prov_cfg,
                clean_messages=[{"role": "user", "content": "Hola"}],
                temperature=0.7,
                max_tokens=2048,
            )
            self.assertEqual(continued["choices"][0]["message"]["content"], "Respuesta completa.")
            self.assertEqual(continued["choices"][0]["finish_reason"], "stop")

        asyncio.run(run_test())

    def test_cloud_timeout_adapts_for_tiered_models(self):
        self.assertEqual(
            engine._get_cloud_timeout_seconds(has_vision=False, model="antigravity/gemini-2.5-flash"), 35.0
        )
        self.assertEqual(
            engine._get_cloud_timeout_seconds(has_vision=False, model="antigravity/gemini-3.8-flash-tiered"), 45.0
        )
        self.assertEqual(engine._get_cloud_timeout_seconds(has_vision=False, model="claude-3-opus"), 45.0)
        self.assertEqual(engine._get_cloud_timeout_seconds(has_vision=False, model="deepseek-reasoning"), 45.0)
        self.assertEqual(engine._get_cloud_timeout_seconds(has_vision=False, model="gemini-thinking"), 45.0)
        self.assertEqual(
            engine._get_cloud_timeout_seconds(has_vision=True, model="antigravity/gemini-3.8-flash-tiered"), 50.0
        )


if __name__ == "__main__":
    unittest.main()
