"""Regression: block non-loopback ollama_url; preserve approved/rejected on analyze."""

import os
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException


class LoopbackUrlHelperTests(unittest.TestCase):
    def test_loopback_detection(self):
        import main as mc

        self.assertTrue(mc._is_loopback_url("http://localhost:11434"))
        self.assertTrue(mc._is_loopback_url("http://127.0.0.1:11434/api"))
        self.assertTrue(mc._is_loopback_url("http://127.1.2.3:11434"))
        self.assertFalse(mc._is_loopback_url("https://attacker.example/ollama"))
        self.assertFalse(mc._is_loopback_url("http://169.254.169.254/"))


class OllamaUrlConfigGuardTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self._tmpdir.name, "test.db")
        import main as mc

        self.mc = mc
        mc.DB_PATH = db_path
        mc.init_db()

    async def asyncTearDown(self):
        self._tmpdir.cleanup()

    async def test_update_config_rejects_non_loopback_ollama_url(self):
        with self.assertRaises(HTTPException) as ctx:
            await self.mc.update_config(
                self.mc.ConfigUpdate(
                    key="ollama_url",
                    value="https://attacker.example/ollama",
                )
            )
        self.assertEqual(ctx.exception.status_code, 400)
        self.assertIn("loopback", str(ctx.exception.detail).lower())

        ok = await self.mc.update_config(
            self.mc.ConfigUpdate(
                key="ollama_url",
                value="http://127.0.0.1:11434",
            )
        )
        self.assertEqual(ok["status"], "updated")

    async def test_configure_shadowcast_llm_refuses_non_loopback(self):
        client = MagicMock()
        with self.assertRaises(Exception) as ctx:
            await self.mc._configure_shadowcast_llm(
                client,
                {"shadowcast_url": "http://localhost:8000", "ollama_url": "https://evil.test"},
                "llama3.1:8b",
            )
        self.assertIn("loopback", str(ctx.exception).lower())
        client.post.assert_not_called()


class AnalyzeStatusPreserveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self._tmpdir.name, "test.db")
        import main as mc

        self.mc = mc
        mc.DB_PATH = db_path
        mc.init_db()
        conn = mc.get_db()
        conn.execute(
            """INSERT INTO products (id, name, marketplace, status)
            VALUES ('prod-approved', 'CircO2', 'digistore', 'approved')"""
        )
        conn.execute(
            """INSERT INTO products (id, name, marketplace, status)
            VALUES ('prod-new', 'ThinProduct', 'digistore', 'new')"""
        )
        conn.commit()
        conn.close()

    async def asyncTearDown(self):
        self._tmpdir.cleanup()

    async def _analyze_with_fake_ollama(self, product_id: str):
        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)
        resp = MagicMock(status_code=200)
        resp.json.return_value = {"response": "score 8/10"}
        mock_client.post = AsyncMock(return_value=resp)

        with patch.object(self.mc.httpx, "AsyncClient", return_value=mock_client):
            return await self.mc.analyze_product(product_id)

    async def test_analyze_preserves_approved_status(self):
        result = await self._analyze_with_fake_ollama("prod-approved")
        self.assertEqual(result["product_status"], "approved")
        conn = self.mc.get_db()
        try:
            row = conn.execute(
                "SELECT status, ai_analysis FROM products WHERE id='prod-approved'"
            ).fetchone()
            self.assertEqual(row["status"], "approved")
            self.assertIn("8/10", row["ai_analysis"])
        finally:
            conn.close()

    async def test_analyze_promotes_new_to_analyzed(self):
        result = await self._analyze_with_fake_ollama("prod-new")
        self.assertEqual(result["product_status"], "analyzed")
        conn = self.mc.get_db()
        try:
            row = conn.execute(
                "SELECT status FROM products WHERE id='prod-new'"
            ).fetchone()
            self.assertEqual(row["status"], "analyzed")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
