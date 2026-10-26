"""Deterministic watchdog tests without model, network or worker execution."""
import unittest

from run_liveness import LivenessTimeout, Watchdog, duration


def snapshot(rows, *, sequence=0, updated_at=0):
    return {"requests": rows, "sequence": sequence, "updated_at": updated_at}


def request(**extra):
    return {"admitted_monotonic": 10, "first_output_monotonic": None, "last_output_monotonic": None,
            "last_meaningful_monotonic": None, "terminal": False, **extra}


class WatchdogTests(unittest.TestCase):
    def test_disabled_does_not_timeout(self):
        Watchdog(started=0).check(snapshot([]), now=9999)

    def test_first_deadline_includes_wait_before_request(self):
        watchdog = Watchdog(started=0, first_output_timeout=10)
        watchdog.check(snapshot([]), now=9)
        with self.assertRaisesRegex(LivenessTimeout, "first_output_timeout"):
            watchdog.check(snapshot([]), now=10)

    def test_headers_heartbeats_and_body_bytes_are_not_output(self):
        row = request(headers_monotonic=11, last_body_monotonic=19, body_bytes=9000, heartbeat_events=100)
        with self.assertRaisesRegex(LivenessTimeout, "first_output_timeout"):
            Watchdog(started=0, first_output_timeout=10).check(snapshot([row]), now=20)

    def test_new_request_has_its_own_first_output_deadline(self):
        old = request(first_output_monotonic=11, last_output_monotonic=12, terminal=True)
        new = request(admitted_monotonic=30)
        watchdog = Watchdog(started=0, first_output_timeout=10)
        watchdog.check(snapshot([old, new]), now=39)
        with self.assertRaises(LivenessTimeout):
            watchdog.check(snapshot([old, new]), now=40)

    def test_active_thinking_resets_idle_but_not_meaningful_progress(self):
        row = request(first_output_monotonic=11, last_output_monotonic=25, thinking_events=40)
        watchdog = Watchdog(started=0, idle_output_timeout=10)
        observation = watchdog.check(snapshot([row]), now=30)
        self.assertFalse(observation["meaningful_output_observed"])
        with self.assertRaisesRegex(LivenessTimeout, "output_idle_timeout"):
            watchdog.check(snapshot([row]), now=35)

    def test_idle_does_not_preempt_first_output_timer(self):
        Watchdog(started=0, first_output_timeout=30, idle_output_timeout=2).check(
            snapshot([request()]), now=25)

    def test_no_model_idle_timeout_while_tools_run_between_requests(self):
        row = request(first_output_monotonic=11, last_output_monotonic=12, terminal=True)
        Watchdog(started=0, idle_output_timeout=5).check(snapshot([row]), now=999)

    def test_malformed_or_future_timestamps_fail_closed(self):
        for row in [request(admitted_monotonic=999), request(first_output_monotonic=9),
                    request(first_output_monotonic=11, last_output_monotonic=10),
                    request(first_output_monotonic=11, last_meaningful_monotonic=10)]:
            with self.subTest(row=row), self.assertRaises(ValueError):
                Watchdog(started=0).check(snapshot([row]), now=20)

    def test_invalid_durations_rejected(self):
        for value in (True, 0, -1, float("nan"), float("inf"), 7201):
            with self.subTest(value=value), self.assertRaises(ValueError):
                duration(value)

    def test_telemetry_rollback_is_unknown_not_a_retryable_timeout(self):
        for sequence, updated in ((1, 12), (3, 10)):
            watchdog = Watchdog(started=0, first_output_timeout=10)
            watchdog.check(snapshot([request()], sequence=2, updated_at=11), now=12)
            with self.assertRaisesRegex(ValueError, "backwards"):
                watchdog.check(snapshot([request()], sequence=sequence, updated_at=updated), now=50)


if __name__ == "__main__":
    unittest.main()
