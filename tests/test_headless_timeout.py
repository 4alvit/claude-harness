"""The headless wrapper must retain failures and useful, bounded diagnostics."""
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_headless as target


class HeadlessTimeoutTests(unittest.TestCase):
    def call(self):
        target.HeadlessAdapterTests().test_adapter_scope_and_optional_live_fixture()

    def test_timeout_reports_partial_child_output_without_retry_or_extension(self):
        failure = subprocess.TimeoutExpired(["node"], 120, output=b"last completed case\n")
        with patch.object(target.subprocess, "run", side_effect=failure) as run:
            with self.assertRaisesRegex(AssertionError, "last completed case") as raised:
                self.call()
        self.assertIn("exceeded 120 seconds", str(raised.exception))
        self.assertEqual(run.call_count, 1)
        self.assertEqual(run.call_args.kwargs["timeout"], 120)

    def test_missing_partial_output_still_fails_with_explicit_diagnostic(self):
        with patch.object(target.subprocess, "run", side_effect=subprocess.TimeoutExpired(["node"], 120)):
            with self.assertRaisesRegex(AssertionError, "no child output captured"):
                self.call()

    def test_partial_binary_output_is_decoded_and_rendered_tail_is_bounded(self):
        output = b"old discarded prefix" + b"\xff" * 20000 + " final case \u2603".encode()
        tail = target.output_tail(output)
        self.assertLessEqual(len(tail.encode("utf-8")), 16 * 1024)
        self.assertNotIn("old discarded prefix", tail)
        self.assertIn("\ufffd", tail)
        self.assertTrue(tail.endswith(" final case \u2603"))

    def test_text_output_uses_the_same_byte_bound(self):
        output = "\U0001f30d" * 20000 + "final case"
        tail = target.output_tail(output)
        self.assertLessEqual(len(tail.encode()), 16 * 1024)
        self.assertTrue(tail.endswith("final case"))

    def test_success_is_not_changed(self):
        with patch.object(target.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout="pass")) as run:
            self.call()
        self.assertEqual(run.call_count, 1)
        self.assertTrue(any(str(item).endswith("test_fixture_lifecycle.mjs") for item in run.call_args.args[0]))

    def test_nonzero_exit_keeps_failure_and_tail(self):
        with patch.object(target.subprocess, "run", return_value=SimpleNamespace(returncode=1, stdout="fixture failed")):
            with self.assertRaisesRegex(AssertionError, "fixture failed"):
                self.call()


if __name__ == "__main__":
    unittest.main()
