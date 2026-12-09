"""Regression: /api/results failure must not mark jobs completed empty."""

import os
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch


class ResultsFetchFalseSuccessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self._tmpdir.name, "test.db")

        import main as mc

        self.mc = mc
        mc.DB_PATH = db_path
        mc.init_db()
        self.conn = mc.get_db()
        self.conn.execute(
            """INSERT INTO products (id, name, marketplace)
            VALUES ('prod-1', 'CircO2', 'digistore')"""
        )
        self.conn.execute(
            """INSERT INTO video_jobs
            (id, product_id, product_name, job_type, status, script_model, job_options)
            VALUES ('job-1', 'prod-1', 'CircO2', 'both', 'queued', 'llama3.1:8b', '{}')"""
        )
        self.conn.commit()

    async def asyncTearDown(self):
        self.conn.close()
        self._tmpdir.cleanup()

    def _product_info_mock(self):
        return AsyncMock(
            return_value=(
                {
                    "product_name": "CircO2",
                    "niche": "Health",
                    "key_features": ["oxygen"],
                    "price": "$49",
                    "affiliate_link": "https://example.com",
                    "keywords": ["oxygen"],
                    "target_audience": "Adults",
                    "product_category": "Health",
                },
                "honest_review",
            )
        )

    async def _run_with_gets(self, fake_get):
        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        generate_resp = MagicMock(status_code=200)
        generate_resp.json.return_value = {"job_id": "sc-1"}
        generate_resp.text = ""

        async def fake_post(url, **kwargs):
            return generate_resp

        mock_client.post = AsyncMock(side_effect=fake_post)
        mock_client.get = AsyncMock(side_effect=fake_get)

        with patch.object(self.mc.httpx, "AsyncClient", return_value=mock_client), patch.object(
            self.mc, "_configure_shadowcast_llm", new=AsyncMock()
        ), patch.object(
            self.mc,
            "_resolve_shadowcast_product_info",
            new=self._product_info_mock(),
        ), patch.object(self.mc.asyncio, "sleep", new=AsyncMock()):
            await self.mc.run_video_job("job-1")

    async def test_results_non_200_then_ok_completes_with_paths(self):
        status_payload = {
            "status": "complete",
            "progress": 100,
            "current_step": "Done!",
            "warnings": [],
            "errors": [],
        }
        results_payload = {
            "results": {
                "curiosity": {
                    "videos": {
                        "short_form": "curiosity_short_form.mp4",
                        "long_form": "curiosity_long_form.mp4",
                    }
                }
            }
        }

        status_resp = MagicMock(status_code=200)
        status_resp.json.return_value = status_payload
        fail_resp = MagicMock(status_code=503)
        fail_resp.text = "unavailable"
        ok_resp = MagicMock(status_code=200)
        ok_resp.json.return_value = results_payload

        results_calls = {"n": 0}

        async def fake_get(url, **kwargs):
            if "/api/status/" in url:
                return status_resp
            if "/api/results/" in url:
                results_calls["n"] += 1
                if results_calls["n"] == 1:
                    return fail_resp
                return ok_resp
            return MagicMock(status_code=404)

        await self._run_with_gets(fake_get)

        conn = self.mc.get_db()
        try:
            row = conn.execute(
                "SELECT status, short_form_path, long_form_path, error_message "
                "FROM video_jobs WHERE id = 'job-1'"
            ).fetchone()
            self.assertEqual(row["status"], "completed")
            self.assertIn("curiosity_short_form.mp4", row["short_form_path"] or "")
            self.assertIn("curiosity_long_form.mp4", row["long_form_path"] or "")
            self.assertTrue(not row["error_message"])
            self.assertGreaterEqual(results_calls["n"], 2)
        finally:
            conn.close()

    async def test_complete_with_empty_results_fails(self):
        status_payload = {
            "status": "complete",
            "progress": 100,
            "current_step": "Done!",
            "warnings": [],
            "errors": [],
        }

        status_resp = MagicMock(status_code=200)
        status_resp.json.return_value = status_payload
        empty_resp = MagicMock(status_code=200)
        empty_resp.json.return_value = {"results": {}}

        async def fake_get(url, **kwargs):
            if "/api/status/" in url:
                return status_resp
            if "/api/results/" in url:
                return empty_resp
            return MagicMock(status_code=404)

        await self._run_with_gets(fake_get)

        conn = self.mc.get_db()
        try:
            row = conn.execute(
                "SELECT status, short_form_path, long_form_path, error_message "
                "FROM video_jobs WHERE id = 'job-1'"
            ).fetchone()
            self.assertEqual(row["status"], "failed")
            self.assertTrue(not (row["short_form_path"] or ""))
            self.assertTrue(not (row["long_form_path"] or ""))
            self.assertIn("no video paths", row["error_message"] or "")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
