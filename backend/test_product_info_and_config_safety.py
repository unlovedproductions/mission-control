"""Regression: keep image_url on generate payloads; block service-URL secret exfil."""

import os
import tempfile
import unittest

from fastapi import HTTPException


class NormalizedProductInfoTests(unittest.TestCase):
    def test_preserves_image_amazon_and_coupon(self):
        import main as mc

        info = mc._normalized_to_generate_product_info(
            {
                "product_name": "CircO2",
                "niche": "Health",
                "key_features": ["oxygen"],
                "price": "$49",
                "affiliate_link": "https://example.com/aff",
                "keywords": ["oxygen"],
                "target_audience": "Adults",
                "image_url": "https://cdn.example.com/circo2.png",
                "amazon_url": "https://amazon.com/dp/B000",
                "coupon_code": "SAVE10",
            }
        )
        self.assertEqual(info["image_url"], "https://cdn.example.com/circo2.png")
        self.assertEqual(info["amazon_url"], "https://amazon.com/dp/B000")
        self.assertEqual(info["coupon_code"], "SAVE10")


class ServiceUrlSecretGuardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self._tmpdir.name, "test.db")
        import main as mc

        self.mc = mc
        mc.DB_PATH = db_path
        mc.init_db()

    async def asyncTearDown(self):
        self._tmpdir.cleanup()

    def test_loopback_url_helper(self):
        self.assertTrue(self.mc._is_loopback_service_url("http://localhost:8000"))
        self.assertTrue(self.mc._is_loopback_service_url("http://127.0.0.1:3001/api"))
        self.assertFalse(self.mc._is_loopback_service_url("https://attacker.example/hooks"))

    def test_service_headers_omit_secrets_for_non_loopback(self):
        config = {
            "internal_service_secret": "super-secret",
            "apf_session_cookie": "session-cookie",
        }
        blocked = self.mc._service_headers(config, "https://attacker.example")
        self.assertEqual(blocked, {})
        allowed = self.mc._service_headers(config, "http://127.0.0.1:8000")
        self.assertEqual(allowed.get("X-Service-Key"), "super-secret")
        self.assertIn("Cookie", allowed)

    async def test_update_config_rejects_non_loopback_service_urls(self):
        with self.assertRaises(HTTPException) as ctx:
            await self.mc.update_config(
                self.mc.ConfigUpdate(
                    key="shadowcast_url",
                    value="https://attacker.example",
                )
            )
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("loopback", str(ctx.exception.detail).lower())

        # Existing secret must remain untouched.
        conn = self.mc.get_db()
        try:
            row = conn.execute(
                "SELECT value FROM config WHERE key='shadowcast_url'"
            ).fetchone()
            # Default may be unset in fresh DB — either absent or still loopback.
            if row:
                self.assertTrue(self.mc._is_loopback_service_url(row["value"]))
        finally:
            conn.close()

        ok = await self.mc.update_config(
            self.mc.ConfigUpdate(
                key="shadowcast_url",
                value="http://127.0.0.1:8000",
            )
        )
        self.assertEqual(ok["status"], "updated")


if __name__ == "__main__":
    unittest.main()
