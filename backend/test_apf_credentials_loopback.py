"""Regression: refuse non-loopback APF credential saves (confused-deputy key wipe)."""

import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException
from starlette.requests import Request


def _make_request(client_host: str | None) -> Request:
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "PUT",
        "scheme": "http",
        "path": "/api/apf/credentials",
        "raw_path": b"/api/apf/credentials",
        "query_string": b"",
        "headers": [],
        "client": (client_host, 54321) if client_host is not None else None,
        "server": ("127.0.0.1", 8100),
    }
    return Request(scope)


class LoopbackClientHelperTests(unittest.TestCase):
    def test_loopback_detection(self):
        import main as mc

        self.assertTrue(mc._is_loopback_client(_make_request("127.0.0.1")))
        self.assertTrue(mc._is_loopback_client(_make_request("127.1.2.3")))
        self.assertTrue(mc._is_loopback_client(_make_request("::1")))
        self.assertTrue(mc._is_loopback_client(_make_request("localhost")))
        self.assertFalse(mc._is_loopback_client(_make_request("192.168.1.50")))
        self.assertFalse(mc._is_loopback_client(_make_request("10.0.0.8")))
        self.assertFalse(mc._is_loopback_client(_make_request(None)))


class ApfCredentialSaveGuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_non_loopback_without_calling_apf(self):
        import main as mc

        with patch.object(mc, "_apf_trpc_post", new_callable=AsyncMock) as post:
            with self.assertRaises(HTTPException) as ctx:
                await mc.save_apf_credential(
                    _make_request("192.168.1.50"),
                    mc.CredentialSave(platform="digistore24", api_key="attacker-key"),
                )
        self.assertEqual(ctx.exception.status_code, 403)
        self.assertIn("loopback", str(ctx.exception.detail).lower())
        post.assert_not_called()

    async def test_allows_loopback_and_forwards_to_apf(self):
        import main as mc

        with patch.object(mc, "get_config", return_value={"apf_url": "http://localhost:3001"}):
            with patch.object(
                mc, "_apf_trpc_post", new_callable=AsyncMock, return_value={"success": True}
            ) as post:
                with patch.object(mc, "log_activity"):
                    with patch.object(mc.httpx, "AsyncClient") as client_cls:
                        client = MagicMock()
                        client.__aenter__ = AsyncMock(return_value=client)
                        client.__aexit__ = AsyncMock(return_value=None)
                        client_cls.return_value = client

                        result = await mc.save_apf_credential(
                            _make_request("127.0.0.1"),
                            mc.CredentialSave(platform="digistore24", api_key="real-key"),
                        )

        self.assertEqual(result["status"], "saved")
        post.assert_awaited_once()
        args = post.await_args
        self.assertEqual(args.args[2], "credentials.save")
        self.assertEqual(
            args.args[3],
            {"platform": "digistore24", "apiKey": "real-key"},
        )


if __name__ == "__main__":
    unittest.main()
