"""State machine transitions — the heart of the alerting logic, pure I/O-free."""

import unittest

from watchdog.checks import CheckResult
from watchdog.scheduler import ServiceState, decide

UP = CheckResult("up", 10.0, "200")
DOWN = CheckResult("down", 50.0, "conn refused")
WARN = CheckResult("warn", None, "10.0 days remaining")


class TestDecide(unittest.TestCase):
    def d(self, prev, res, threshold=1, recovery=True, warn_today=False, ts=1000.0):
        return decide(prev, res, threshold, recovery, warn_today, ts)

    def test_first_observation_up_or_warn_never_alerts(self):
        for res in (UP, WARN):
            dec = self.d(ServiceState(), res)
            self.assertIsNone(dec.alert, f"unknown->{res.state} must be silent")
            self.assertEqual(dec.new_state.last_state, res.state)

    def test_first_observation_down_alerts_at_default_threshold(self):
        dec = self.d(ServiceState(), DOWN)  # fail_threshold=1
        self.assertEqual(dec.alert, "down")
        self.assertEqual(dec.new_state.last_state, "down")

    def test_first_observation_down_silent_below_threshold(self):
        dec = self.d(ServiceState(), DOWN, threshold=2)
        self.assertIsNone(dec.alert)
        self.assertEqual(dec.new_state.last_state, "unknown")
        # second consecutive failure crosses the threshold
        dec2 = self.d(dec.new_state, DOWN, threshold=2)
        self.assertEqual(dec2.alert, "down")

    def test_up_to_down_alerts(self):
        dec = self.d(ServiceState("up", 0), DOWN)
        self.assertEqual(dec.alert, "down")
        self.assertEqual(dec.new_state.last_state, "down")
        self.assertEqual(dec.new_state.fails_in_a_row, 1)

    def test_down_to_down_no_repeat_alert(self):
        prev = ServiceState("down", 3, 900.0)
        dec = self.d(prev, DOWN)
        self.assertIsNone(dec.alert)
        self.assertEqual(dec.new_state.fails_in_a_row, 4)

    def test_down_to_up_recovery_alert(self):
        prev = ServiceState("down", 5, 900.0)
        dec = self.d(prev, UP)
        self.assertEqual(dec.alert, "recovery")
        self.assertEqual(dec.new_state.fails_in_a_row, 0)

    def test_recovery_alert_suppressed_by_config(self):
        prev = ServiceState("down", 2, 900.0)
        dec = self.d(prev, UP, recovery=False)
        self.assertIsNone(dec.alert)
        self.assertEqual(dec.new_state.last_state, "up")  # state still updates

    def test_fail_threshold_suppresses_flapping(self):
        # threshold 3: first two blips do not alert and do not flip state
        st = ServiceState("up", 0)
        dec = self.d(st, DOWN, threshold=3)
        self.assertIsNone(dec.alert)
        self.assertEqual(dec.new_state.last_state, "up")
        dec = self.d(dec.new_state, DOWN, threshold=3)
        self.assertIsNone(dec.alert)
        # third consecutive failure crosses the threshold: alert, flip
        dec = self.d(dec.new_state, DOWN, threshold=3)
        self.assertEqual(dec.alert, "down")
        self.assertEqual(dec.new_state.last_state, "down")

    def test_single_blip_below_threshold_resets_on_recovery(self):
        st = ServiceState("up", 0)
        dec = self.d(st, DOWN, threshold=3)
        self.assertEqual(dec.new_state.fails_in_a_row, 1)
        dec2 = self.d(dec.new_state, UP, threshold=3)
        self.assertIsNone(dec2.alert)  # never went down, so no "recovery"
        self.assertEqual(dec2.new_state.fails_in_a_row, 0)

    def test_cert_warn_alerts_once_per_day(self):
        dec = self.d(ServiceState("up", 0), WARN, warn_today=False)
        self.assertEqual(dec.alert, "cert_warn")
        self.assertEqual(dec.new_state.last_state, "warn")
        # same day again: silent, still warn
        dec2 = self.d(dec.new_state, WARN, warn_today=True)
        self.assertIsNone(dec2.alert)

    def test_warn_back_to_up_clears_state(self):
        dec = self.d(ServiceState("warn", 0), UP)
        self.assertIsNone(dec.alert)
        self.assertEqual(dec.new_state.last_state, "up")

    def test_down_service_recovering_into_warn_alerts_recovery(self):
        # cert expired -> renewed but still < warn_days: down->warn is a recovery
        dec = self.d(ServiceState("down", 9, 900.0), WARN)
        self.assertEqual(dec.alert, "recovery")


if __name__ == "__main__":
    unittest.main()
