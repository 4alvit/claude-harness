#!/usr/bin/env python3
"""Run unittest with the standard runner and report bounded per-test timings.

The script is a drop-in replacement for ``python -m unittest``: every argument,
including ``discover -s tests -p 'test_*.py'``, is passed through unchanged. It
uses only the standard library and never changes pass/fail exit status.

Set HARNESS_TEST_TIMING_JSON to also write a machine-readable timing report.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
import unittest


def _outcome(result, test):
    if any(item is test for item, _ in result.failures):
        return "failure"
    if any(item is test for item, _ in result.errors):
        return "error"
    if any(item is test for item, _ in result.skipped):
        return "skipped"
    if any(item is test for item, _ in result.expectedFailures):
        return "expected_failure"
    if any(item is test for item in result.unexpectedSuccesses):
        return "unexpected_success"
    return "success"


class TimedTextTestResult(unittest.TextTestResult):
    """Collect elapsed wall time per started test without changing assertions."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.timings = []
        self._started_at = None

    def startTest(self, test):
        self._started_at = time.perf_counter()
        super().startTest(test)

    def stopTest(self, test):
        elapsed = max(0.0, time.perf_counter() - self._started_at) if self._started_at is not None else 0.0
        outcome = _outcome(self, test)
        self.timings.append({
            "test": test.id(),
            "seconds": round(elapsed, 6),
            "outcome": outcome,
        })
        self._started_at = None
        super().stopTest(test)


def write_timing_report(result, stream=None):
    """Print and optionally persist timing data; timing failures never fail tests."""
    stream = sys.stderr if stream is None else stream
    timings = list(getattr(result, "timings", ()))
    total = sum(row["seconds"] for row in timings)
    print(f"Timing: {len(timings)} tests in {total:.3f}s", file=stream)
    for row in sorted(timings, key=lambda item: (-item["seconds"], item["test"]))[:10]:
        print(f"  {row['seconds']:.3f}s {row['outcome']} {row['test']}", file=stream)
    destination = os.environ.get("HARNESS_TEST_TIMING_JSON")
    if not destination:
        return
    try:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": 1,
            "total_seconds": round(total, 6),
            "tests": timings,
        }
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    except OSError as error:
        print(f"Timing report could not be written: {error}", file=stream)


class TimedTextTestRunner(unittest.TextTestRunner):
    """TextTestRunner that keeps normal output and adds timing after run()."""

    resultclass = TimedTextTestResult

    def run(self, test):
        result = super().run(test)
        write_timing_report(result)
        return result


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    # Match ``python -m unittest``: put the current directory on sys.path so
    # top-level repository packages remain importable from the wrapper script.
    sys.path.insert(0, os.getcwd())
    unittest.main(module=None, argv=[sys.argv[0], *arguments], testRunner=TimedTextTestRunner)


if __name__ == "__main__":
    main()
