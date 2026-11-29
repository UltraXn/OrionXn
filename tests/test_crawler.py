"""
Tests unitarios para Orion Marketplace Crawler (Patrón Jev).
Verifica extracción de listings, pre-filtro de Sistema 1, clasificador y generador de reportes.
"""

import asyncio
import json
import unittest

from navigator.crawler.classifier import ClassifyResult, FastClassifier, HuntSpec
from navigator.crawler.extractor import Listing, extract_listings_from_html
from navigator.crawler.hunt import MarketplaceHunter
from navigator.crawler.reporter import format_console_table, results_to_discord_embeds, results_to_json
from navigator.crawler.sites import parse_price


class TestMarketplaceCrawler(unittest.TestCase):
    def test_parse_price(self):
        """Verifica el parsing de múltiples formatos de precio internacionales."""
        cases = [
            ("$350.000", 350000.0, "CLP"),
            ("US$ 450", 450.0, "USD"),
            ("€ 1.250,50", 1250.50, "EUR"),
            ("1500 USD", 1500.0, "USD"),
            ("$ 85.000 CLP", 85000.0, "CLP"),
            ("Gratis", None, "USD"),
        ]
        for text, expected_val, expected_curr in cases:
            val, curr = parse_price(text)
            self.assertEqual(val, expected_val, f"Fallo en valor para '{text}'")
            self.assertEqual(curr, expected_curr, f"Fallo en moneda para '{text}'")

    def test_extract_mercadolibre_mock(self):
        """Verifica la extracción de listings desde HTML simulado de MercadoLibre."""
        mock_html = """
        <ol class="ui-search-layout">
            <li class="ui-search-layout__item">
                <div class="ui-search-result">
                    <a class="ui-search-link" href="https://articulo.mercadolibre.cl/MLC-123456-rtx-3090">
                        <h2 class="ui-search-item__title">Tarjeta De Video RTX 3090 24GB Rog Strix Impecable</h2>
                    </a>
                    <span class="andes-money-amount__fraction">450.000</span>
                    <span class="ui-search-item__group__element ui-search-item__location">Providencia, RM</span>
                    <span class="ui-search-item__group__element ui-search-item__seller-info">TechStore Chile</span>
                </div>
            </li>
            <li class="ui-search-layout__item">
                <div class="ui-search-result">
                    <a class="ui-search-link" href="https://articulo.mercadolibre.cl/MLC-999999-caja-vacia-rtx">
                        <h2 class="ui-search-item__title">Caja Vacia Rtx 3090 Para Exhibición</h2>
                    </a>
                    <span class="andes-money-amount__fraction">25.000</span>
                </div>
            </li>
        </ol>
        """
        listings = extract_listings_from_html(mock_html, "mercadolibre")
        self.assertEqual(len(listings), 2)

        gpu = listings[0]
        self.assertIn("RTX 3090", gpu.title)
        self.assertEqual(gpu.price, 450000.0)
        self.assertIn("Providencia", gpu.location or "")
        self.assertIn("TechStore", gpu.seller or "")
        self.assertTrue(len(gpu.id) > 5)

    def test_pre_filter_instant_discard(self):
        """Verifica que el Sistema 1 descarte en <1ms por términos negativos o exceso de precio."""
        spec = HuntSpec(
            query="RTX 3090", max_price=500000.0, currency="CLP", negative_keywords=["caja", "repuesto", "falla"]
        )
        classifier = FastClassifier(spec=spec)

        # 1. Caso caja vacía -> DISCARD por keyword
        box_listing = Listing(
            title="Caja vacia de RTX 3090", price=20000.0, currency="CLP", url="https://example.com/caja"
        )
        rejected = classifier.pre_filter(box_listing)
        self.assertIsNotNone(rejected)
        self.assertEqual(rejected.action, "DISCARD")
        self.assertIn("caja", rejected.reason.lower())
        self.assertLess(rejected.latency_ms, 5.0, "El pre-filtro debe tomar menos de 5ms")

        # 2. Caso precio excesivo -> DISCARD por precio
        expensive_listing = Listing(
            title="RTX 3090 Suprim X", price=750000.0, currency="CLP", url="https://example.com/expensive"
        )
        rejected_price = classifier.pre_filter(expensive_listing)
        self.assertIsNotNone(rejected_price)
        self.assertEqual(rejected_price.action, "DISCARD")
        self.assertIn("supera", rejected_price.reason.lower())

        # 3. Caso válido -> Pasa el pre-filtro (retorna None)
        valid_listing = Listing(
            title="ASUS RTX 3090 24GB poco uso", price=420000.0, currency="CLP", url="https://example.com/valid"
        )
        self.assertIsNone(classifier.pre_filter(valid_listing))

    def test_classify_with_mock_engine(self):
        """Verifica la clasificación probabilística del Sistema 2 usando un mock de inferencia."""

        class MockInferenceEngine:
            async def chat_completion(self, messages, **kwargs):
                return {
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "scores": [0.95, 0.90, 0.92],
                                        "overall_score": 0.92,
                                        "reason": "GPU completa en excelente estado y con precio atractivo",
                                        "suggest_message": "Hola, ¿podrías dejarla en $380.000? La retiro hoy.",
                                    }
                                )
                            }
                        }
                    ]
                }

        spec = HuntSpec(query="RTX 3090", max_price=500000.0, currency="CLP", offer_threshold=0.88, min_score=0.70)
        classifier = FastClassifier(spec=spec, inference_engine=MockInferenceEngine())

        valid_listing = Listing(
            title="EVGA FTW3 RTX 3090 24GB", price=430000.0, currency="CLP", url="https://example.com/evga"
        )

        async def _run():
            result = await classifier.classify_single(valid_listing)
            self.assertEqual(result.action, "OFFER")
            self.assertGreaterEqual(result.overall_score, 0.90)
            self.assertIsNotNone(result.suggested_offer)
            self.assertEqual(result.suggested_offer, 430000.0 * 0.85)
            self.assertIn("retiro hoy", result.suggested_message or "")

        asyncio.run(_run())

    def test_reporter_formatting(self):
        """Verifica que los formatos de reporte (consola, JSON, Discord) se generen sin errores."""
        l1 = Listing(title="RTX 3090 ROG", price=450000.0, currency="CLP", url="https://example.com/1")
        l2 = Listing(title="RTX 3090 Caja", price=25000.0, currency="CLP", url="https://example.com/2")

        res1 = ClassifyResult(
            listing=l1,
            action="OFFER",
            overall_score=0.92,
            criteria_scores={"item": 0.95},
            reason="Buena oferta",
            suggested_offer=382500.0,
            suggested_message="Hola, ¿sigue disponible?",
            latency_ms=350.0,
            stage="system2_model",
        )
        res2 = ClassifyResult(
            listing=l2,
            action="DISCARD",
            overall_score=0.1,
            criteria_scores={"keyword": 0.0},
            reason="Caja vacía",
            latency_ms=0.5,
            stage="system1_prefilter",
        )

        # 1. Tabla consola
        table = format_console_table([res1, res2])
        self.assertIn("ORION SIRIUS", table)
        self.assertIn("OFFER", table)
        self.assertIn("DROP", table)

        # 2. JSON
        json_str = results_to_json([res1, res2])
        data = json.loads(json_str)
        self.assertEqual(len(data), 2)
        self.assertEqual(data[0]["action"], "OFFER")

        # 3. Discord Embeds
        embeds = results_to_discord_embeds([res1, res2], query="RTX 3090")
        self.assertEqual(len(embeds), 1)  # Solo los ofertables o guardados

    def test_zero_token_classification(self):
        """Verifica la clasificación ultra-rápida por logits (Zero-Token Logit Engine)."""

        class MockZeroTokenEngine:
            def score_listing(self, query, max_price, currency, compact_listing):
                # Simula cálculo P(B) en ~10ms
                return 0.94, "Zero-Token Mock P(Accept)=0.94 (logit_diff=+2.80)"

        spec = HuntSpec(query="RTX 3090", max_price=500000.0, currency="CLP", offer_threshold=0.88)
        classifier = FastClassifier(spec=spec, inference_engine=MockZeroTokenEngine())

        listing = Listing(title="RTX 3090 24GB ASUS TUF", price=410000.0, currency="CLP", url="https://example.com/tuf")

        async def _run():
            res = await classifier.classify_single(listing)
            self.assertEqual(res.action, "OFFER")
            self.assertEqual(res.overall_score, 0.94)
            self.assertEqual(res.stage, "zero_token_orion_0.5b")
            self.assertIn("Zero-Token", res.reason)
            self.assertIsNotNone(res.suggested_offer)

        asyncio.run(_run())

    def test_marketplace_hunter_anti_ssrf(self):
        """Verifica que MarketplaceHunter bloquee URLs privadas y de loopback."""
        spec = HuntSpec(query="Test")
        hunter = MarketplaceHunter(spec=spec, start_url="http://127.0.0.1:8000/search")

        async def _run():
            res = await hunter.run()
            self.assertEqual(res["status"], "blocked")
            self.assertIn("Anti-SSRF", res.get("error", ""))

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
