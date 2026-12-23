"""Regression: multi-hook ShadowCast results must not last-wins overwrite paths."""

import os
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import HTTPException


class ResolveVideoDownloadPathsTests(unittest.TestCase):
    def setUp(self):
        import main as mc

        self.mc = mc

    def test_prefers_first_requested_hook_not_last_dict_value(self):
        hooks = {
            "listicle": {
                "videos": {
                    "short_form": "p_listicle_short.mp4",
                    "long_form": "p_listicle_long.mp4",
                }
            },
            "curiosity": {
                "videos": {
                    "short_form": "p_curiosity_short.mp4",
                    "long_form": "p_curiosity_long.mp4",
                }
            },
        }
        short_path, long_path, summary = self.mc._resolve_video_download_paths(
            hooks,
            "sc-1",
            "http://localhost:8000",
            preferred_hook_order=["curiosity", "listicle"],
        )
        self.assertIn("p_curiosity_short.mp4", short_path)
        self.assertIn("p_curiosity_long.mp4", long_path)
        self.assertIn("short_form_url", summary["curiosity"])
        self.assertIn("short_form_url", summary["listicle"])
        self.assertIn("p_listicle_short.mp4", summary["listicle"]["short_form_url"])

    def test_single_hook_unchanged(self):
        hooks = {
            "curiosity": {"videos": {"short_form": "only_short.mp4"}},
        }
        short_path, long_path, summary = self.mc._resolve_video_download_paths(
            hooks, "sc-9", "http://127.0.0.1:8000/", preferred_hook_order=["curiosity"]
        )
        self.assertEqual(
            short_path, "http://127.0.0.1:8000/api/download/sc-9/only_short.mp4"
        )
        self.assertEqual(long_path, "")
        self.assertEqual(summary["curiosity"]["videos"]["short_form"], "only_short.mp4")

    def test_empty_or_malformed_hooks(self):
        short_path, long_path, summary = self.mc._resolve_video_download_paths(
            None, "sc-1", "http://localhost:8000"
        )
        self.assertEqual(short_path, "")
        self.assertEqual(long_path, "")
        self.assertEqual(summary, {})


class DeleteInFlightJobTests(unittest.IsolatedAsyncioTestCase):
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
            VALUES ('job-active', 'prod-1', 'CircO2', 'both', 'rendering', 'llama3.1:8b', '{}')"""
        )
        self.conn.execute(
            """INSERT INTO video_jobs
            (id, product_id, product_name, job_type, status, script_model, job_options)
            VALUES ('job-done', 'prod-1', 'CircO2', 'both', 'completed', 'llama3.1:8b', '{}')"""
        )
        self.conn.commit()

    async def asyncTearDown(self):
        self.conn.close()
        self._tmpdir.cleanup()

    async def test_refuse_delete_while_rendering(self):
        with self.assertRaises(HTTPException) as ctx:
            await self.mc.delete_job("job-active")
        self.assertEqual(ctx.exception.status_code, 409)
        row = self.conn.execute(
            "SELECT status FROM video_jobs WHERE id = 'job-active'"
        ).fetchone()
        self.assertEqual(row["status"], "rendering")

    async def test_allow_delete_completed(self):
        result = await self.mc.delete_job("job-done")
        self.assertEqual(result["status"], "deleted")
        row = self.conn.execute(
            "SELECT id FROM video_jobs WHERE id = 'job-done'"
        ).fetchone()
        self.assertIsNone(row)


class MultiHookJobCompletionTests(unittest.IsolatedAsyncioTestCase):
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
            VALUES (
              'job-1', 'prod-1', 'CircO2', 'both', 'queued', 'llama3.1:8b',
              '{"hook_types":["curiosity","listicle"]}'
            )"""
        )
        self.conn.commit()

    async def asyncTearDown(self):
        self.conn.close()
        self._tmpdir.cleanup()

    async def test_run_video_job_keeps_first_hook_primary_and_all_urls(self):
        mock_client = MagicMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        generate_resp = MagicMock(status_code=200)
        generate_resp.json.return_value = {"job_id": "sc-1"}
        generate_resp.text = ""

        status_resp = MagicMock(status_code=200)
        status_resp.json.return_value = {
            "status": "complete",
            "progress": 100,
            "current_step": "Done!",
        }

        # Insert listicle first so dict iteration would previously last-wins
        # onto curiosity if order differed; preferred_hook_order must win.
        results_resp = MagicMock(status_code=200)
        results_resp.json.return_value = {
            "results": {
                "listicle": {
                    "videos": {
                        "short_form": "listicle_short.mp4",
                        "long_form": "listicle_long.mp4",
                    }
                },
                "curiosity": {
                    "videos": {
                        "short_form": "curiosity_short.mp4",
                        "long_form": "curiosity_long.mp4",
                    }
                },
            }
        }

        async def fake_get(url, **kwargs):
            if "/api/status/" in url:
                return status_resp
            if "/api/results/" in url:
                return results_resp
            return MagicMock(status_code=404)

        mock_client.post = AsyncMock(return_value=generate_resp)
        mock_client.get = AsyncMock(side_effect=fake_get)

        with patch.object(self.mc.httpx, "AsyncClient", return_value=mock_client), patch.object(
            self.mc, "_configure_shadowcast_llm", new=AsyncMock()
        ), patch.object(
            self.mc,
            "_resolve_shadowcast_product_info",
            new=AsyncMock(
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
            ),
        ), patch.object(self.mc.asyncio, "sleep", new=AsyncMock()):
            await self.mc.run_video_job("job-1")

        row = self.conn.execute("SELECT * FROM video_jobs WHERE id = 'job-1'").fetchone()
        self.assertEqual(row["status"], "completed")
        self.assertIn("curiosity_short.mp4", row["short_form_path"] or "")
        self.assertIn("curiosity_long.mp4", row["long_form_path"] or "")
        meta = self.mc._json_loads(row["script_json"], {})
        summary = meta.get("results_summary") or {}
        self.assertIn("listicle_short.mp4", summary["listicle"]["short_form_url"])
        self.assertIn("curiosity_short.mp4", summary["curiosity"]["short_form_url"])


if __name__ == "__main__":
    unittest.main()
