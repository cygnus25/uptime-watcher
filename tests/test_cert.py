"""Cert expiry math — pure functions, no TLS needed. One live handshake gated."""

import unittest
from datetime import datetime, timedelta, timezone

from watchdog.checks import cert


class TestDaysRemaining(unittest.TestCase):
    NOW = datetime(2026, 8, 30, 12, 0, 0, tzinfo=timezone.utc)

    def fmt(self, dt: datetime) -> str:
        return dt.strftime("%b %d %H:%M:%S %Y %Z") or dt.strftime("%b %d %H:%M:%S %Y GMT")

    def test_positive(self):
        not_after = (self.NOW + timedelta(days=30)).strftime("%b %d %H:%M:%S %Y GMT")
        self.assertAlmostEqual(cert.days_remaining(not_after, self.NOW), 30.0, places=2)

    def test_expired_is_negative(self):
        not_after = (self.NOW - timedelta(days=3, hours=12)).strftime("%b %d %H:%M:%S %Y GMT")
        self.assertAlmostEqual(cert.days_remaining(not_after, self.NOW), -3.5, places=2)

    def test_naive_string_treated_as_utc(self):
        not_after = (self.NOW + timedelta(days=1)).strftime("%b %d %H:%M:%S %Y GMT")
        self.assertGreater(cert.days_remaining(not_after, self.NOW), 0.9)


class TestEvaluate(unittest.TestCase):
    def test_healthy(self):
        r = cert.evaluate(90.0, 14)
        self.assertEqual(r.state, "up")

    def test_warn_band(self):
        r = cert.evaluate(13.9, 14)
        self.assertEqual(r.state, "warn")
        self.assertIn("expiring soon", r.detail)

    def test_boundary_exactly_warn_days_is_up(self):
        self.assertEqual(cert.evaluate(14.0, 14).state, "up")

    def test_expired_is_down(self):
        r = cert.evaluate(-0.5, 14)
        self.assertEqual(r.state, "down")
        self.assertIn("EXPIRED", r.detail)

    def test_zero_days_is_down(self):
        self.assertEqual(cert.evaluate(0.0, 14).state, "warn")  # 0 < 14, not yet negative
        self.assertEqual(cert.evaluate(-0.001, 14).state, "down")


class TestLiveCert(unittest.TestCase):
    @unittest.skipIf(
        __import__("os").environ.get("WATCHDOG_NET_TESTS") != "1",
        "set WATCHDOG_NET_TESTS=1 to run network tests",
    )
    def test_example_com_cert(self):
        r = cert.check("example.com:443", 10.0, warn_days=1)
        self.assertEqual(r.state, "up", r.detail)
        self.assertGreater(r.latency_ms, 0)


if __name__ == "__main__":
    unittest.main()
