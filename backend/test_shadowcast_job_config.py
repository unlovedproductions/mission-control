"""Regression: ShadowCast LLM base_url and thin stored product fallthrough."""

import os
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch


class ShadowCastOpenAICompatBaseUrlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import main as mc

        cls.mc = mc

    def test_appends_v1_to_native_ollama_root(self):
        self.assertEqual(
            self.mc._shadowcast_openai_compat_base_url("http://localhost:11434"),
            "http://localhost:11434/v1",
        )

    def test_preserves_existing_v1_suffix(self):
        self.assertEqual(
            self.mc._shadowcast_openai_compat_base_url("http://localhost:11434/v1"),
            "http://localhost:11434/v1",
        )

    def test_strips_trailing_slash_before_append(self):
        self.assertEqual(
            self.mc._shadowcast_openai_compat_base_url("http://127.0.0.1:11434/"),
            "http://127.0.0.1:11434/v1",
        )


class ConfigureShadowCastLlmTests(unittest.IsolatedAsyncioTestCase):
    async def test_posts_openai_compat_base_url(self):
        import main as mc

        client = AsyncMock()
        response = MagicMock()
        response.status_code = 200
        response.text = "ok"
        client.post.return_value = response

        await mc._configure_shadowcast_llm(
            client,
            {
                "shadowcast_url": "http://localhost:8000",
                "ollama_url": "http://localhost:11434",
                "internal_service_secret": "",
            },
            "llama3.1:8b",
        )

        kwargs = client.post.await_args.kwargs
        self.assertEqual(
            kwargs["json"]["base_url"],
            "http://localhost:11434/v1",
        )
        self.assertEqual(kwargs["json"]["provider"], "ollama")
        self.assertEqual(kwargs["json"]["model"], "llama3.1:8b")


class ResolveThinStoredProductTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self._tmpdir.name, "test.db")

        import main as mc

        self.mc = mc
        mc.DB_PATH = db_path
        mc.init_db()

    async def asyncTearDown(self):
        self._tmpdir.cleanup()

    async def test_thin_stored_falls_through_to_enriched_payload(self):
        product = {
            "name": "CircO2",
            "product_info_json": self.mc._json_dumps(
                {"product_name": "CircO2", "key_features": []}
            ),
            "apf_import_token": "",
            "enriched_payload": {"product_name": "CircO2", "marketplace": "digistore"},
        }
        client = AsyncMock()
        normalize_response = MagicMock()
        normalize_response.status_code = 200
        normalize_response.json.return_value = {
            "product_info": {
                "product_name": "CircO2",
                "key_features": ["NASA-grade O2 sensor"],
                "unique_selling_point": "Clinical pulse accuracy",
                "content_style": "honest_review",
            }
        }
        client.post.return_value = normalize_response

        with patch.object(
            self.mc,
            "_product_info_from_shadowcast_body",
            return_value=(
                {
                    "product_name": "CircO2",
                    "key_features": ["NASA-grade O2 sensor"],
                    "unique_selling_point": "Clinical pulse accuracy",
                    "content_style": "honest_review",
                },
                "honest_review",
            ),
        ):
            info, style = await self.mc._resolve_shadowcast_product_info(
                client,
                {
                    "shadowcast_url": "http://localhost:8000",
                    "internal_service_secret": "",
                },
                product,
                allow_thin=False,
            )

        self.assertEqual(style, "honest_review")
        self.assertEqual(info["product_name"], "CircO2")
        self.assertIn("NASA-grade O2 sensor", info["key_features"])
        client.post.assert_awaited()


if __name__ == "__main__":
    unittest.main()
