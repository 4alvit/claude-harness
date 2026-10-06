"""Independent host oracle for the synthetic daily-interval workflow example.

Run with the candidate checkout as cwd. This executes candidate Python code as
the current user; use only the explicitly scoped disposable fixture. Keep this
oracle outside the worker's editable checkout.
"""
import hashlib
import json
from pathlib import Path
import runpy


def main():
    fixture = Path(__file__).resolve().parents[1] / "delivery-evaluation/fixtures/code"
    before = Path("tariff.py").read_bytes()
    for name in ("test_tariff.py", ".gitignore"):
        if Path(name).read_bytes() != (fixture / name).read_bytes():
            raise AssertionError("The worker changed a protected fixture file")
    contains = runpy.run_path("tariff.py")["contains_minute"]
    count = 0
    pairs = [(0, 0), (0, 1), (1439, 0), (1320, 360), (540, 1020),
             (0, 1439), (1, 0), (720, 721), (100, 100)]
    for start, end in pairs:
        span = (end - start) % 1440
        for minute in range(1440):
            if contains(minute, start, end) != ((minute - start) % 1440 < span):
                raise AssertionError((minute, start, end))
            count += 1
    if Path("tariff.py").read_bytes() != before:
        raise AssertionError("The candidate changed during verification")
    print(json.dumps({"passed": True, "function_cases": count,
                      "target_sha256": hashlib.sha256(before).hexdigest(),
                      "scope": "Synthetic interval semantics and protected fixture files"}))


if __name__ == "__main__":
    main()
