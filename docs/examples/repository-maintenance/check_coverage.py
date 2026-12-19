#!/usr/bin/env python3
"""Example gate for one declared component's coverage.py JSON report.

Require separate line and branch ratios strictly above 80%, using raw counts.
Zero denominators fail closed; this example has no threshold/exception flags.
The host must bind the report to the candidate and pin the measured source and
exclusions. This checks counts, not freshness, inventory completeness, honest
instrumentation or test quality. See https://coverage.readthedocs.io/en/latest/commands/cmd_json.html
"""
import json
import os
from pathlib import Path
import stat
import sys

MAX_BYTES = 16 * 1024 * 1024
COUNTS = (
    "covered_lines", "num_statements", "missing_lines", "excluded_lines",
    "num_branches", "num_partial_branches", "covered_branches", "missing_branches",
)
LIMITS = "Host must verify candidate freshness, complete source inventory and instrumentation."


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key")
        result[key] = value
    return result


def reject_constant(_value):
    raise ValueError("Non-finite JSON constant")


def read_report(path):
    """Read a bounded regular file once; do not follow a final symlink."""
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Report must not be a symlink")
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
    # path is the operator's own --report argument; the reader refuses a symlink and requires a bounded
    # regular file below.
    descriptor = os.open(path, flags)  # NOSONAR
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise ValueError("Report must be a regular file within the size limit")
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Report exceeds the size limit")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object,
                      parse_constant=reject_constant)


def counts(summary):
    if not isinstance(summary, dict):
        raise ValueError("Missing coverage summary")
    values = {}
    for key in COUNTS:
        value = summary.get(key)
        if type(value) is not int or value < 0:
            raise ValueError("Coverage counts must be nonnegative integers")
        values[key] = value
    if (values["covered_lines"] + values["missing_lines"] != values["num_statements"]
            or values["covered_branches"] + values["missing_branches"] != values["num_branches"]
            or values["num_partial_branches"] > values["missing_branches"]):
        raise ValueError("Inconsistent coverage counts")
    return values


def metric(covered, total):
    # Integer comparison avoids rounding 80.001% down to a displayed 80%.
    passed = total > 0 and covered * 5 > total * 4
    return {"covered": covered, "total": total,
            "status": "pass" if passed else "unmeasured" if total == 0 else "fail"}


def evaluate(report):
    if not isinstance(report, dict):
        raise ValueError("Report must be a JSON object")
    meta = report.get("meta")
    if not isinstance(meta, dict) or meta.get("branch_coverage") is not True:
        raise ValueError("Branch-enabled measurement is required")
    files = report.get("files")
    if not isinstance(files, dict) or not files:
        raise ValueError("Measured file inventory must be nonempty")
    total = dict.fromkeys(COUNTS, 0)
    for name, measured in files.items():
        if not isinstance(name, str) or not name.strip() or "\x00" in name or not isinstance(measured, dict):
            raise ValueError("Invalid measured file entry")
        values = counts(measured.get("summary"))
        for key in COUNTS:
            total[key] += values[key]
    if counts(report.get("totals")) != total:
        raise ValueError("Report totals do not match measured file summaries")
    line = metric(total["covered_lines"], total["num_statements"])
    branch = metric(total["covered_branches"], total["num_branches"])
    return {"ok": line["status"] == branch["status"] == "pass", "files": len(files),
            "requirement": "line > 80%; branch > 80%", "line": line, "branch": branch,
            "limits": LIMITS}


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        result = {"ok": False, "error": "Usage: check_coverage.py REPORT.json", "limits": LIMITS}
        code = 2
    else:
        try:
            result = evaluate(read_report(args[0]))
            code = 0 if result["ok"] else 1
        except (OSError, UnicodeError, ValueError, RecursionError):
            result = {"ok": False, "error": "Missing, malformed or inconsistent coverage report",
                      "limits": LIMITS}
            code = 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
