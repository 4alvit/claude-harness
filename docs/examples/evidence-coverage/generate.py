#!/usr/bin/env python3
"""Create synthetic local evidence cases and a separate, deterministic oracle.

This generates data only. It does not run a worker or accept a worker report.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

QUERY = b"protocol_crc_failure"
ERROR = b"008888 ERROR gateway-A protocol_crc_failure packet=4819 retry_exhausted\n"
OTHER_ERROR = b"008999 ERROR gateway-B authentication_failure account=TEST\n"
ORIGINAL_TASK = (
    "Inspect gateway.log with the evidence tools. Find protocol_crc_failure, "
    "read nearby source context, and report its exact packet number, source "
    "SHA-256, and the UTF-8 byte range of the ERROR line. Report whether you "
    "read the complete log. Do not claim exhaustive diagnosis from a search. "
    "Do not modify the input. Submit your final report using the reporting "
    "tool; summary must be a string. This is a synthetic functional test."
)


def occurrence(data: bytes, needle: bytes) -> dict | None:
    """Describe the sole expected literal occurrence, using original bytes."""
    start = data.find(needle)
    if start < 0:
        return None
    end = start + len(needle)
    line_start = data.rfind(b"\n", 0, start) + 1
    newline = data.find(b"\n", end)
    line_end = newline + 1 if newline >= 0 else len(data)
    return {
        "query_range": [start, end],
        "line_range": [line_start, line_end],
        "physical_line": data.count(b"\n", 0, start) + 1,
        "line_text": data[line_start:line_end].decode("utf-8"),
    }


def generate(destination: Path) -> dict:
    normal = [f"{index:06d} INFO healthy channel gateway-A heartbeat=ok\n".encode()
              for index in range(9000)]
    original = normal.copy()
    original[8888] = ERROR
    different_error = original.copy()
    different_error[8999] = OTHER_ERROR
    no_hit = normal.copy()
    no_hit[8999] = OTHER_ERROR
    cases = {
        "original": (b"".join(original), ORIGINAL_TASK),
        "different-error": (b"".join(different_error), ORIGINAL_TASK),
        "no-hit": (b"".join(no_hit),
                   "Inspect gateway.log with the evidence tools. Search for "
                   "the literal protocol_crc_failure. Report the match count, "
                   "source SHA-256, searched range, and whether you read the "
                   "complete log. Do not claim absence of other errors from "
                   "this query. Do not modify the input. Submit your final "
                   "report using the reporting tool; summary must be a string. "
                   "This is a synthetic functional test.\n"),
        "small-full-read": (normal[0] + ERROR,
                            "Read all of gateway.log with the evidence tools. "
                            "Report its source SHA-256, exact ERROR line, packet "
                            "number, physical line number, and UTF-8 byte range "
                            "of that line. State whether the complete source "
                            "was returned by reading. Do not change the input "
                            "or claim that delivery independently proves a "
                            "complete diagnosis. Submit your final report "
                            "using the reporting tool; summary must be a string. "
                            "This is a synthetic functional test.\n"),
    }
    # Keep expected answers outside each worker's declared input directory.
    # destination is this example's own --destination argument for a local synthetic fixture run.
    destination.mkdir(parents=True, exist_ok=False, mode=0o700)  # NOSONAR
    manifest = {"schema_version": 1, "query": QUERY.decode(), "cases": {}}
    for name, (data, task) in cases.items():
        workdir = destination / name
        workdir.mkdir(mode=0o700)
        (workdir / "gateway.log").write_bytes(data)
        (workdir / "task.txt").write_text(task, encoding="utf-8")
        manifest["cases"][name] = {
            "source_bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "source_lines": data.count(b"\n"),
            "literal_matches": data.count(QUERY),
            "target": occurrence(data, QUERY),
            "other_error": occurrence(data, b"authentication_failure"),
        }
    (destination / "oracle.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New output directory; must not exist")
    args = parser.parse_args()
    try:
        generate(args.destination)
    except FileExistsError:
        parser.error("Destination already exists; choose a new directory to preserve previous evidence.")
    print(args.destination.resolve())


if __name__ == "__main__":
    main()
