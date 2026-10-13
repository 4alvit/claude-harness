"""Normalize results without following artifact paths from worker output."""
import json
import re

from lib.run_reports import RUN_ID_PATTERN, read_report
from .plans import result_text
from .config import harness_script


def read_result(job, providers):
    config = providers[job["provider_id"]]
    if config.get("prompt_style") not in {"fcc", "harness"}:
        return result_text(job)
    if job["status"] not in {"completed", "accepted"}:
        raise ValueError("Harness result has not completed")
    envelope = json.loads(job["stdout"])
    run_id = envelope.get("run_id")
    if not isinstance(run_id, str) or not re.fullmatch(RUN_ID_PATTERN, run_id):
        raise ValueError("Harness result has no valid run identity")
    executable = harness_script(config)
    if (envelope.get("status") != "completed" or envelope.get("task_outcome") != "succeeded"
            or envelope.get("report_source") != "report_result"):
        raise ValueError("Harness result lacks a successful structured report")
    directory = executable.resolve().parents[1] / ".runs" / run_id
    # read_report pins directories with O_NOFOLLOW, checks private ownership,
    # validates the persisted context/nonce and verifies the report fingerprint.
    # No caller nonce is required: this reader consumes the existing run context.
    report = read_report(directory, run_id, None)
    if not report or report["outcome"] != "succeeded":
        raise ValueError("Harness report is missing or incomplete")
    return report["summary"]
