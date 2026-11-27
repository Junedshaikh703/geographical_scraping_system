"""Unit tests for the autonomous self-scraping background worker and daemon."""
import unittest

from app.services.autonomous_worker import AutonomousScraperEngine


class TestAutonomousWorker(unittest.TestCase):
    def setUp(self):
        self.engine = AutonomousScraperEngine()

    def tearDown(self):
        if self.engine.is_active():
            self.engine.stop()

    def test_initial_state(self):
        status = self.engine.get_status()
        self.assertFalse(status["is_running"])
        self.assertEqual(status["total_runs_completed"], 0)
        self.assertGreater(status["targets_count"], 0)

    def test_start_and_stop(self):
        started = self.engine.start(interval_seconds=60, default_limit=5)
        self.assertTrue(started)
        self.assertTrue(self.engine.is_active())

        # Calling start again while active should return False
        self.assertFalse(self.engine.start())

        stopped = self.engine.stop()
        self.assertTrue(stopped)
        self.assertFalse(self.engine.is_active())

    def test_run_sweep(self):
        from unittest.mock import patch

        fake_run_result = {
            "discovered": 5,
            "qualified": 3,
            "leads_with_phone": 3,
            "csv_file": "data/test_sweep.csv",
            "leads": [],
        }
        with (
            patch("app.services.autonomous_worker.execute_autonomous_run", return_value=fake_run_result),
            patch("export_db_to_excel.main", return_value=None),
        ):
            sweep = self.engine.run_sweep(
                targets=[{"city": "Bhubaneswar", "category": "Digital Marketing"}],
                limit_per_target=5,
                phone_required=True,
            )
        self.assertEqual(sweep["status"], "completed")
        self.assertEqual(sweep["targets_scraped"], 1)
        self.assertGreater(sweep["total_qualified"], 0)
        self.assertGreater(sweep["total_with_phone"], 0)

    def test_campaign_lifecycle(self):
        started = self.engine.start_campaign(
            city="Bhubaneswar",
            category="Digital Marketing",
            target_limit=5,
            phone_required=True,
        )
        self.assertTrue(started)
        status = self.engine.get_campaign_status()
        self.assertTrue(status["is_active"])
        self.assertEqual(status["city"], "Bhubaneswar")

        # Stop campaign
        stopped = self.engine.stop_campaign()
        self.assertTrue(stopped)

    def test_execute_multi_locality_campaign(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.services import exporter as exp_mod, persistence as pers_mod
        from app.services.orchestrator import execute_multi_locality_campaign

        def _fake_shard_run(**kwargs):
            loc = kwargs.get("locality", "Saheed Nagar")
            return {
                "discovered": 2,
                "qualified": 2,
                "leads_with_phone": 2,
                "leads": [
                    {
                        "company_name": f"{loc} Digital Co",
                        "website": f"https://example.{loc.lower().replace(' ', '')}.in",
                        "phone": "+919437100001",
                        "city": "Bhubaneswar",
                        "lead_quality_score": 85,
                    }
                ],
                "discovery_data": [
                    {"url": f"https://example.{loc.lower().replace(' ', '')}.in", "domain": f"example.{loc.lower().replace(' ', '')}.in"}
                ],
            }

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = str(Path(tmpdir) / "camp.db")
            pers_mod.init_db(tmp_db)
            with (
                patch("app.services.orchestrator.create_research_run", lambda **kw: pers_mod.create_research_run(db_path=tmp_db, **kw)),
                patch("app.services.orchestrator.update_research_run", lambda run_id, **kw: pers_mod.update_research_run(run_id, db_path=tmp_db, **kw)),
                patch("app.services.orchestrator.save_companies_batch", lambda items: pers_mod.save_companies_batch(items, db_path=tmp_db)),
                patch("app.services.orchestrator.export_csv", lambda leads, fn: exp_mod.export_csv(leads, str(Path(tmpdir) / fn))),
                patch("app.services.orchestrator.export_discovery_csv", lambda recs, fn: exp_mod.export_discovery_csv(recs, str(Path(tmpdir) / fn))),
                patch("app.services.orchestrator.execute_autonomous_run", side_effect=_fake_shard_run),
            ):
                res = execute_multi_locality_campaign(
                    city="Bhubaneswar",
                    category="Digital Marketing",
                    target_limit=4,
                    phone_required=True,
                )
        self.assertIn("campaign_shards", res)
        self.assertGreater(len(res["campaign_shards"]), 0)
        self.assertGreater(res["qualified"], 0)

    def test_mid_campaign_stop_and_live_discovered_counts(self):
        import tempfile
        import threading
        import time
        from pathlib import Path
        from unittest.mock import patch
        from app.services import exporter as exp_mod, persistence as pers_mod
        from app.services.orchestrator import execute_multi_locality_campaign

        stop_evt = threading.Event()
        seen_progress = []

        def _slow_shard_run(**kwargs):
            cb = kwargs.get("step_callback")
            if cb:
                cb({"stage": "discovery_seeds", "discovered_count": 23})
                cb({"stage": "discovery", "discovered_count": 35})
            # Simulate operator clicking Stop Campaign during shard 1
            stop_evt.set()
            return {
                "discovered": 35,
                "qualified": 1,
                "leads_with_phone": 1,
                "leads": [
                    {
                        "company_name": "MidStop Digital",
                        "website": "https://example.midstop.in",
                        "phone": "+919437100099",
                        "city": "Bhubaneswar",
                        "lead_quality_score": 88,
                    }
                ],
                "discovery_data": [
                    {"url": "https://example.midstop.in", "domain": "example.midstop.in"}
                ],
            }

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_db = str(Path(tmpdir) / "camp_stop.db")
            pers_mod.init_db(tmp_db)
            with (
                patch("app.services.orchestrator.create_research_run", lambda **kw: pers_mod.create_research_run(db_path=tmp_db, **kw)),
                patch("app.services.orchestrator.update_research_run", lambda run_id, **kw: pers_mod.update_research_run(run_id, db_path=tmp_db, **kw)),
                patch("app.services.orchestrator.save_companies_batch", lambda items: pers_mod.save_companies_batch(items, db_path=tmp_db)),
                patch("app.services.orchestrator.export_csv", lambda leads, fn: exp_mod.export_csv(leads, str(Path(tmpdir) / fn))),
                patch("app.services.orchestrator.export_discovery_csv", lambda recs, fn: exp_mod.export_discovery_csv(recs, str(Path(tmpdir) / fn))),
                patch("app.services.orchestrator.execute_autonomous_run", side_effect=_slow_shard_run),
            ):
                t0 = time.monotonic()
                res = execute_multi_locality_campaign(
                    city="Bhubaneswar",
                    category="Digital Marketing",
                    target_limit=20,
                    phone_required=True,
                    progress_callback=seen_progress.append,
                    stop_event=stop_evt,
                )
                elapsed = time.monotonic() - t0
                run_row = pers_mod.get_research_run(res["run_id"], db_path=tmp_db)

        self.assertLess(elapsed, 2.0, "Mid-campaign stop should return quickly without hanging")
        self.assertEqual(run_row["execution_status"], "stopped")
        self.assertEqual(seen_progress[-1]["status"], "stopped")
        self.assertGreaterEqual(max(p.get("discovered_urls_count", 0) for p in seen_progress), 35)
        self.assertEqual(len(res["campaign_shards"]), 1, "Should stop immediately after shard 1 without running shard 2..8")
        self.assertEqual(res["qualified"], 1, "Leads collected before stopping should be preserved")


if __name__ == "__main__":
    unittest.main()

