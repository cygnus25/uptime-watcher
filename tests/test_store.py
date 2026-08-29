"""SQLite store: WAL, retention prune, daily cert-warn dedupe, uptime %.

Also an end-to-end Orchestrator test with a fake poster and monkey-patched
check dispatch — proves the alert wiring without any network at all.
"""

import os
import tempfile
import time
import unittest

from watchdog import scheduler
from watchdog.checks import CheckResult
from watchdog.config import ServiceConfig
from watchdog.store import Store, day_key


class StoreTestCase(unittest.TestCase):
    def setUp(self):
        # A whole temp dir rather than mkstemp: SQLite's -wal/-shm side files
        # are locked while the connection is open on Windows, so cleanup has
        # to happen after close() — shutil.rmtree in tearDown handles that.
        import shutil
        import tempfile as _tf

        self.dir = _tf.mkdtemp(prefix="watchdog-test-")
        self.path = os.path.join(self.dir, "test.db")
        self.store = Store(self.path)
        self.addCleanup(shutil.rmtree, self.dir, True)


class TestStore(StoreTestCase):
    def test_wal_mode(self):
        mode = self.store.conn.execute("PRAGMA journal_mode").fetchone()[0]
        self.assertEqual(mode.lower(), "wal")

    def test_prune_removes_old_rows_only(self):
        self.store.ensure_service("a", "http", "https://a")
        now = time.time()
        with self.store.conn:
            # 100 days old (beyond 90d retention), 10 days old, and fresh
            for age in (100 * 86400, 10 * 86400, 0):
                self.store.conn.execute(
                    "INSERT INTO status_log (service, ts, state) VALUES (?, ?, 'up')",
                    ("a", now - age),
                )
        removed = self.store.prune()
        self.assertEqual(removed, 1)
        left = self.store.conn.execute("SELECT COUNT(*) FROM status_log").fetchone()[0]
        self.assertEqual(left, 2)

    def test_record_check_and_uptime(self):
        self.store.ensure_service("b", "tcp", "b:22")
        self.store.record_check("b", "up", 5.0, "ok", 0)
        self.store.record_check("b", "up", 6.0, "ok", 0)
        self.store.record_check("b", "down", None, "refused", 1)
        self.assertAlmostEqual(self.store.uptime_percent("b"), 100 * 2 / 3, places=1)
        row = self.store.get_service("b")
        self.assertEqual(row["last_state"], "down")
        self.assertEqual(row["fails_in_a_row"], 1)

    def test_uptime_none_without_data(self):
        self.store.ensure_service("c", "http", "https://c")
        self.assertIsNone(self.store.uptime_percent("c"))

    def test_cert_warn_dedupe_per_day(self):
        self.store.ensure_service("d", "cert", "d:443")
        today = day_key()
        self.assertFalse(self.store.alert_already_sent_today("d", "cert_warn", today))
        self.store.log_alert("d", "cert_warn", "10 days", True, dedupe_key=today)
        self.assertTrue(self.store.alert_already_sent_today("d", "cert_warn", today))
        # a different day is a fresh alert
        self.assertFalse(self.store.alert_already_sent_today("d", "cert_warn", "2000-01-01"))


class TestOrchestratorEndToEnd(StoreTestCase):
    """Drive poll_once with a stubbed check — full transition + alert wiring."""

    def setUp(self):
        super().setUp()
        self.sent = []

        def fake_poster(url, text):
            self.sent.append(text)
            return True

        svc = ServiceConfig(name="stub", kind="http", url="https://stub.test", fail_threshold=2)
        self.svc = svc
        from watchdog.config import Config

        cfg = Config(db_path=self.path, services=[svc], discord_webhook_url="https://hook.test")
        self.orch = scheduler.Orchestrator(cfg, self.store, poster=fake_poster)
        # monkey-patch dispatch for this service only
        self._real_run = scheduler.run_check
        scheduler.run_check = lambda s: self.result
        self.addCleanup(setattr, scheduler, "run_check", self._real_run)

    def test_flap_then_fail_then_recover(self):
        self.result = CheckResult("down", 1.0, "boom")
        self.orch.poll_once(self.svc)  # unknown->down: silent, count=1, below threshold 2
        self.assertEqual(self.sent, [])
        self.orch.poll_once(self.svc)  # 2nd consecutive: alert down
        self.assertEqual(len(self.sent), 1)
        self.assertIn("DOWN", self.sent[0])
        self.assertIn("failure #2", self.sent[0])
        self.orch.poll_once(self.svc)  # still down: no repeat
        self.assertEqual(len(self.sent), 1)
        self.result = CheckResult("up", 2.0, "200")
        self.orch.poll_once(self.svc)  # recovery
        self.assertEqual(len(self.sent), 2)
        self.assertIn("back UP", self.sent[1])
        row = self.store.get_service("stub")
        self.assertEqual(row["last_state"], "up")
        self.assertEqual(row["fails_in_a_row"], 0)

    def test_no_webhook_configured_records_unsent(self):
        self.orch.cfg.discord_webhook_url = ""
        self.result = CheckResult("down", 1.0, "boom")
        self.orch.poll_once(self.svc)
        self.orch.poll_once(self.svc)  # threshold reached, but no webhook
        n = self.store.conn.execute(
            "SELECT COUNT(*) FROM alerts_log WHERE sent=0"
        ).fetchone()[0]
        self.assertEqual(n, 1)


if __name__ == "__main__":
    unittest.main()
