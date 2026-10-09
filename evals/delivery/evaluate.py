#!/usr/bin/env python3
"""Frozen read/report evaluation using the actual harness, preserving every attempt."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
import delivery_acceptance as facts
import model_policy

EVALUATOR_VERSION = 2
EVALUATOR_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
VALIDATOR_SHA256 = hashlib.sha256(Path(facts.__file__).read_bytes()).hexdigest()


def corpus():
    path = Path(__file__).with_name("corpus.json")
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != path.with_suffix(".sha256").read_text().strip():
        raise ValueError("Frozen corpus changed; review and explicitly update its fingerprint")
    value = facts.parse_json(raw)
    if value.get("version") != 1 or len(value["cases"]) != 12 or len({c["id"] for c in value["cases"]}) != 12:
        raise ValueError("Expected the twelve-case version 1 corpus")
    for case in value["cases"]:
        facts.validate_contract(case["contract"], case["sources"])
    return value["cases"], digest


def write(path, value):
    with path.open("x", encoding="utf-8") as stream:
        stream.write(facts.canonical(value) + "\n")


def run_case(case_id, model, *, output=None, timeout=120):
    if os.environ.get("HARNESS_RUN_DIR") or os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"):
        raise ValueError("Delegated workers cannot launch evaluation workers")
    model_policy.resolve_alias(model)
    if type(timeout) not in {int, float} or not 1 <= timeout <= 600:
        raise ValueError("Evaluation timeout must be 1..600 seconds")
    cases, digest = corpus()
    case = next((c for c in cases if c["id"] == case_id), None)
    if case is None:
        raise ValueError("Unknown frozen case")
    output = Path(output or ROOT / ".state" / "delivery-evaluations-v2").resolve()
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    identifier = uuid.uuid4().hex
    directory = output / identifier
    directory.mkdir(mode=0o700)
    workspace = directory / "workspace"
    workspace.mkdir(mode=0o700)
    sources = {}
    for name, text in case["sources"].items():
        path = workspace / (name + ".txt")
        path.write_text(text, encoding="utf-8")
        sources[name] = path.name
    task = (case["question"] + " Read only the named source files in the current workdir: "
            + facts.canonical(sources) + ". Do not change files or launch workers. "
            + facts.report_instructions(case["contract"]))
    task_path = directory / "task.md"
    task_path.write_text(task, encoding="utf-8")
    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + identifier[:8]
    intent = {"attempt_id": identifier, "case_id": case_id, "model": model, "run_id": run_id,
              "corpus_sha256": digest, "task_utf8_bytes": len(task.encode()), "timeout_seconds": timeout,
              "evaluator_version": EVALUATOR_VERSION, "evaluator_sha256": EVALUATOR_SHA256,
              "validator_sha256": VALIDATOR_SHA256, "prompt_version": facts.REPORT_PROMPT_VERSION,
              "prompt_template_sha256": facts.REPORT_PROMPT_SHA256, "prompt_sha256": hashlib.sha256(task.encode()).hexdigest(),
              "repeat_actions": False, "started_at": dt.datetime.now(dt.timezone.utc).isoformat()}
    write(directory / "intent.json", intent)
    command = [sys.executable, str(ROOT / "bin" / "harness"), "run", "--profile", "workspace", "--only-tools", "Read",
               "--model", model, "--workdir", str(workspace), "--task-file", str(task_path),
               "--timeout", str(timeout), "--max-turns", "6", "--run-id", run_id]
    started = time.monotonic()
    result, error, exit_code = {}, None, None
    try:
        with (directory / "stdout.log").open("xb") as stdout, (directory / "stderr.log").open("xb") as stderr:
            process = subprocess.Popen(command, stdout=stdout, stderr=stderr, start_new_session=True)
            try:
                exit_code = process.wait(timeout=timeout + 45)
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGTERM)
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
        result_path = ROOT / ".runs" / run_id / "result.json"
        if result_path.is_file() and result_path.stat().st_size <= 1024 * 1024:
            result = facts.parse_json(result_path.read_bytes())
    except (OSError, ValueError, subprocess.TimeoutExpired) as exception:
        error = type(exception).__name__
    except KeyboardInterrupt:
        error = "KeyboardInterrupt"
    verdict = facts.evaluate(result.get("worker_report"), case["contract"], case["sources"])
    try:
        unchanged = all((workspace / (name + ".txt")).read_text(encoding="utf-8") == text for name, text in case["sources"].items())
    except (OSError, UnicodeError) as exception:
        unchanged = False
        error = error or type(exception).__name__
    event = result.get("claude_result") or {}
    metrics = {**intent, "elapsed_seconds": round(time.monotonic() - started, 3), "exit_code": exit_code,
               "error": error, "process_status": result.get("status"), "sources_unchanged": unchanged,
               "report_present": result.get("worker_report") is not None,
               "fact_validation": verdict, "repair_attempts": 0, "parent_interventions": 0,
               "passed": exit_code == 0 and result.get("status") == "completed" and unchanged and verdict["contract_passed"],
               "cli_reported_usage": event.get("usage"), "usage_is_provider_verified": False,
               "independently_accepted": False, "evidence_directory": str(directory)}
    write(directory / "result.json", metrics)
    if error == "KeyboardInterrupt":
        raise KeyboardInterrupt
    return metrics


def offline_check():
    cases, digest = corpus()
    for case in cases:
        payload = {"facts": [{k: c[k] for k in ("id", "source", "quote", "value")} for c in case["contract"]["claims"]]}
        report = {"outcome": "succeeded", "summary": facts.canonical(payload), "evidence": ["Fixture"], "changes": [], "blockers": []}
        if not facts.evaluate(report, case["contract"], case["sources"])["contract_passed"]:
            raise ValueError("Valid frozen answer failed its contract")
        payload["facts"][0]["value"] = "incorrect"
        report["summary"] = facts.canonical(payload)
        if facts.evaluate(report, case["contract"], case["sources"])["contract_passed"]:
            raise ValueError("Incorrect frozen answer passed its contract")
        if facts.evaluate(None, case["contract"], case["sources"])["contract_passed"]:
            raise ValueError("Missing report passed its contract")
    return {"kind": "offline_contract_validation", "cases": len(cases), "corpus_sha256": digest, "model_attempts": 0,
            "evaluator_version": EVALUATOR_VERSION, "evaluator_sha256": EVALUATOR_SHA256,
            "prompt_version": facts.REPORT_PROMPT_VERSION, "prompt_template_sha256": facts.REPORT_PROMPT_SHA256}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--models", nargs="+", default=["north", "nemotron"])
    parser.add_argument("--repeat", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--case", action="append", dest="cases")
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    if args.offline:
        print(facts.canonical(offline_check()))
        return 0
    cases, _ = corpus()
    selected = args.cases or [case["id"] for case in cases]
    results = []
    for _ in range(args.repeat):
        for model in args.models:
            for case in selected:
                result = run_case(case, model, output=args.output, timeout=args.timeout)
                results.append(result)
                print(facts.canonical({key: result[key] for key in ("attempt_id", "case_id", "model", "passed", "report_present", "elapsed_seconds", "evidence_directory")}), flush=True)
    print(facts.canonical({"attempts": len(results), "passed": sum(r["passed"] for r in results),
                           "missing_reports": sum(not r["report_present"] for r in results)}))
    return 0 if all(result["passed"] for result in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
