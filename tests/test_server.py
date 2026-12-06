"""Tests for the stdlib live HTTP status dashboard server."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import tempfile
import threading
import unittest

from watchdog import scheduler
from watchdog.checks import CheckResult
from watchdog.config import Config, ServiceConfig
from watchdog.server import create_server
from watchdog.store import Store


class TestServer(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="watchdog-srv-test-")
        self.db_path = os.path.join(self.dir, "test.db")
        store = Store(self.db_path)
        store.ensure_service("api", "http", "https://api.example.com")
        store.record_check("api", "up", 18.4, "HTTP 200", 0)
        store.close()

        self.cfg = Config(
            db_path=self.db_path,
            services=[ServiceConfig(name="api", kind="http", url="https://api.example.com")],
        )
        self.server = create_server(self.cfg, host="127.0.0.1", port=0, refresh_seconds=3)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(self.thread.join, 2.0)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def _request(self, method: str, path: str) -> tuple[int, str]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(method, path)
            resp = conn.getresponse()
            return resp.status, resp.read().decode("utf-8")
        finally:
            conn.close()

    def test_root_serves_live_html(self):
        status, body = self._request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("LIVE · every 3s", body)
        self.assertIn("/api/status", body)
        self.assertIn("Run Check Now", body)

    def test_api_status_and_healthz(self):
        status, health_body = self._request("GET", "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(health_body), {"ok": True})

        status, api_body = self._request("GET", "/api/status")
        self.assertEqual(status, 200)
        data = json.loads(api_body)
        self.assertEqual(data["overall_status"], "operational")
        self.assertEqual(data["services"][0]["name"], "api")

    def test_post_api_check_triggers_refresh(self):
        real_run = scheduler.run_check
        scheduler.run_check = lambda _svc: CheckResult("down", 25.0, "HTTP 503")
        self.addCleanup(setattr, scheduler, "run_check", real_run)

        status, body = self._request("POST", "/api/check")
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data["overall_status"], "outage")
        self.assertEqual(data["services"][0]["detail"], "HTTP 503")


if __name__ == "__main__":
    unittest.main()
