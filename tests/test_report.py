"""Unit tests for JSON and static HTML status reporting."""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

from watchdog.__main__ import main
from watchdog.report import build_status_payload, render_html, render_json
from watchdog.store import Store


class TestReport(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="watchdog-report-test-")
        self.db_path = os.path.join(self.dir, "test.db")
        self.store = Store(self.db_path)
        self.addCleanup(self.store.close)
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_empty_payload_is_unknown(self):
        payload = build_status_payload(self.store)
        self.assertEqual(payload["overall_status"], "unknown")
        self.assertEqual(payload["service_count"], 0)
        self.assertEqual(payload["services"], [])

    def test_operational_and_outage_states(self):
        self.store.ensure_service("api", "http", "https://api.example.com")
        self.store.record_check("api", "up", 42.34, "HTTP 200", 0)

        ok_payload = build_status_payload(self.store)
        self.assertEqual(ok_payload["overall_status"], "operational")
        parsed = json.loads(render_json(ok_payload))
        self.assertEqual(parsed["services"][0]["latency_ms"], 42.3)
        self.assertEqual(parsed["services"][0]["uptime_24h_percent"], 100.0)

        self.store.ensure_service("db", "tcp", "db.example.com:5432")
        self.store.record_check("db", "down", None, "connection refused", 1)
        outage_payload = build_status_payload(self.store)
        self.assertEqual(outage_payload["overall_status"], "outage")

    def test_html_render_escapes_untrusted_text(self):
        self.store.ensure_service("svc<script>", "http", "https://example.com")
        self.store.record_check("svc<script>", "warn", 12.0, "<b>expiring</b>", 0)
        payload = build_status_payload(self.store)
        doc = render_html(payload)
        self.assertIn("<!doctype html>", doc.lower())
        self.assertIn("Certificate / Service Warning", doc)
        self.assertNotIn("<script>", doc)
        self.assertIn("&lt;script&gt;", doc)
        self.assertIn("&lt;b&gt;expiring&lt;/b&gt;", doc)

    def test_cli_status_json_and_html(self):
        self.store.ensure_service("web", "http", "https://example.com")
        self.store.record_check("web", "up", 15.0, "HTTP 200", 0)
        self.store.close()

        cfg_path = os.path.join(self.dir, "config.toml")
        html_path = os.path.join(self.dir, "out", "status.html")
        with open(cfg_path, "w", encoding="utf-8") as fh:
            fh.write(
                f'db_path = {json.dumps(self.db_path)}\n'
                '[[services]]\n'
                'name = "web"\n'
                'url = "https://example.com"\n'
            )

        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = main(["status", "--config", cfg_path, "--json", "--html", html_path])

        self.assertEqual(code, 0)
        data = json.loads(stdout.getvalue())
        self.assertEqual(data["overall_status"], "operational")
        self.assertTrue(os.path.isfile(html_path))
        with open(html_path, "r", encoding="utf-8") as fh:
            self.assertIn("All Systems Operational", fh.read())


if __name__ == "__main__":
    unittest.main()
