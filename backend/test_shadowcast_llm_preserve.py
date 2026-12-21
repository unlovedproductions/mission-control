"""Regression: do not wipe non-ollama ShadowCast LLM credentials mid-job."""

import unittest
from unittest.mock import AsyncMock, MagicMock


class ConfigureShadowCastLlmPreserveTests(unittest.IsolatedAsyncioTestCase):
    async def test_skips_config_post_when_provider_is_openai(self):
        import main as mc

        client = MagicMock()
        get_resp = MagicMock()
        get_resp.status_code = 200
        get_resp.json.return_value = {
            "current": {
                "provider": "openai",
                "base_url": "https://api.openai.com/v1",
                "model": "gpt-4.1-mini",
                "has_api_key": True,
            }
        }
        client.get = AsyncMock(return_value=get_resp)
        client.post = AsyncMock()

        await mc._configure_shadowcast_llm(
            client,
            {
                "shadowcast_url": "http://localhost:8000",
                "ollama_url": "http://localhost:11434",
                "internal_service_secret": "svc",
            },
            "llama3.1:8b",
        )

        client.get.assert_awaited_once()
        client.post.assert_not_called()

    async def test_posts_ollama_config_when_provider_is_ollama(self):
        import main as mc

        client = MagicMock()
        get_resp = MagicMock()
        get_resp.status_code = 200
        get_resp.json.return_value = {
            "current": {
                "provider": "ollama",
                "base_url": "http://localhost:11434/v1",
                "model": "qwen2.5:14b",
                "has_api_key": True,
            }
        }
        post_resp = MagicMock()
        post_resp.status_code = 200
        post_resp.text = "ok"
        client.get = AsyncMock(return_value=get_resp)
        client.post = AsyncMock(return_value=post_resp)

        await mc._configure_shadowcast_llm(
            client,
            {
                "shadowcast_url": "http://localhost:8000",
                "ollama_url": "http://localhost:11434",
                "internal_service_secret": "",
            },
            "llama3.1:8b",
        )

        client.post.assert_awaited_once()
        _args, kwargs = client.post.await_args
        self.assertEqual(kwargs["json"]["provider"], "ollama")
        self.assertEqual(kwargs["json"]["model"], "llama3.1:8b")

    async def test_falls_back_to_ollama_post_when_probe_fails(self):
        import main as mc

        client = MagicMock()
        client.get = AsyncMock(side_effect=Exception("providers down"))
        post_resp = MagicMock()
        post_resp.status_code = 200
        post_resp.text = "ok"
        client.post = AsyncMock(return_value=post_resp)

        await mc._configure_shadowcast_llm(
            client,
            {
                "shadowcast_url": "http://localhost:8000",
                "ollama_url": "http://localhost:11434",
            },
            "mistral:7b-instruct",
        )

        client.post.assert_awaited_once()
        self.assertEqual(
            client.post.await_args.kwargs["json"]["model"], "mistral:7b-instruct"
        )


if __name__ == "__main__":
    unittest.main()
