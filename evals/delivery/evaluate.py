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
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
import delivery_acceptance as facts
import execution_backend
import model_policy
import workflow_checks

EVALUATOR_VERSION = 3
MAX_MODELS = 16
CONTROLLER_STOP_GRACE_SECONDS = 10
EVALUATOR_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
VALIDATOR_SHA256 = hashlib.sha256(Path(facts.__file__).read_bytes()).hexdigest()


class EvaluationTerminated(KeyboardInterrupt):
    """SIGTERM requested a stop; owned cleanup and the attempt receipt finished."""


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


def plan(*, models=None, cases=None, repeat=3, timeout=120, backend="fcc", auth=None):
    """Validate the entire frozen matrix without credentials, writes or inference."""
    if backend not in execution_backend.BACKENDS:
        raise ValueError("Evaluation backend must be fcc or claude-native")
    if backend == "fcc" and auth is not None:
        raise ValueError("--auth applies only to the claude-native backend")
    if backend == "claude-native":
        auth = "subscription" if auth is None else auth
        if auth not in execution_backend.AUTH_MODES:
            raise ValueError("Native authentication must be subscription or api")
    if type(timeout) not in {int, float} or not 1 <= timeout <= 600:
        raise ValueError("Evaluation timeout must be 1..600 seconds")
    if type(repeat) is not int or not 1 <= repeat <= 10:
        raise ValueError("Evaluation repeat must be 1..10")
    models = (["north", "nemotron"] if backend == "fcc" else ["sonnet"]) if models is None else models
    if (not isinstance(models, list) or not 1 <= len(models) <= MAX_MODELS
            or any(not isinstance(model, str) for model in models) or len(set(models)) != len(models)):
        raise ValueError("Provide 1..16 unique model names")
    for model in models:
        if backend == "claude-native":
            execution_backend.native_model(model)
        else:
            model_policy.resolve_alias(model)
    frozen, digest = corpus()
    known = {case["id"] for case in frozen}
    cases = [case["id"] for case in frozen] if cases is None else cases
    if (not isinstance(cases, list) or not cases or any(not isinstance(case, str) for case in cases)
            or len(set(cases)) != len(cases) or any(case not in known for case in cases)):
        raise ValueError("Provide unique known frozen cases")
    return {"kind": "delivery_evaluation_plan", "requested_backend": backend, "requested_auth": auth,
            "models": list(models), "cases": list(cases), "repeat": repeat, "timeout_seconds": timeout,
            "profile": "workspace", "only_tools": ["Read"], "max_turns": 6,
            "attempts": len(models) * len(cases) * repeat, "model_attempts": 0,
            "corpus_sha256": digest, "evaluator_version": EVALUATOR_VERSION,
            "evaluator_sha256": EVALUATOR_SHA256, "validator_sha256": VALIDATOR_SHA256,
            "prompt_version": facts.REPORT_PROMPT_VERSION, "prompt_template_sha256": facts.REPORT_PROMPT_SHA256,
            "validation_scope": "frozen corpus and request syntax; no runtime, credentials or provider availability check"}


def wait_for_exit(process, timeout, *, termination=None):
    """Observe without reaping: cleanup still owns the leader's PID and PGID."""
    deadline = time.monotonic() + timeout
    while True:
        if termination is not None and termination["requested"]:
            raise EvaluationTerminated
        if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(process.args, timeout)
        time.sleep(min(.05, remaining))


def stop_controller(process):
    """Allow the harness to clean its separately grouped worker before reaping.

    Its worker cleanup has an eight-second bound. The controller therefore
    receives a longer, bounded cooperative grace before final group cleanup.
    """
    if process.returncode is not None:
        return
    try:
        if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is None:
            os.kill(process.pid, signal.SIGTERM)
            try:
                wait_for_exit(process, CONTROLLER_STOP_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                pass
    finally:
        workflow_checks._cleanup()(process)


def run_case(case_id, model, *, output=None, timeout=120, backend="fcc", auth=None):
    """Own termination handling until child cleanup and receipt persistence finish."""
    managed = threading.current_thread() is threading.main_thread()
    termination = {"requested": False, "managed": managed}

    def requested(_number, _frame):
        # Do not raise inside Popen, cleanup or receipt writes. In particular,
        # a second TERM must not abandon the controller's bounded shutdown.
        termination["requested"] = True

    # Library callers may use a worker thread (for example a provider host).
    # Python only allows the main thread to own process signal handlers. Keep
    # those callers compatible and label their external termination boundary.
    previous = signal.signal(signal.SIGTERM, requested) if managed else None
    try:
        result = _run_case(case_id, model, output=output, timeout=timeout, backend=backend,
                           auth=auth, termination=termination)
    finally:
        if managed:
            signal.signal(signal.SIGTERM, previous)
    if termination["requested"]:
        raise EvaluationTerminated
    return result


def _run_case(case_id, model, *, output, timeout, backend, auth, termination):
    if os.environ.get("HARNESS_RUN_DIR") or os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"):
        raise ValueError("Delegated workers cannot launch evaluation workers")
    selection = plan(models=[model], cases=[case_id], repeat=1, timeout=timeout, backend=backend, auth=auth)
    if not all(hasattr(os, name) for name in ("waitid", "WNOWAIT", "P_PID", "WEXITED", "WNOHANG")):
        raise ValueError("Evaluation requires waitid/WNOWAIT for bounded owned-process cleanup")
    frozen, digest = corpus()
    case = next(c for c in frozen if c["id"] == case_id)
    output = Path(output or ROOT / ".state" / "delivery-evaluations-v3").resolve()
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
              "requested_backend": selection["requested_backend"], "requested_auth": selection["requested_auth"],
              "sigterm_handling": "scoped_main_thread" if termination["managed"] else "caller_owned_non_main_thread",
              "corpus_sha256": digest, "task_utf8_bytes": len(task.encode()), "timeout_seconds": timeout,
              "evaluator_version": EVALUATOR_VERSION, "evaluator_sha256": EVALUATOR_SHA256,
              "validator_sha256": VALIDATOR_SHA256, "prompt_version": facts.REPORT_PROMPT_VERSION,
              "prompt_template_sha256": facts.REPORT_PROMPT_SHA256, "prompt_sha256": hashlib.sha256(task.encode()).hexdigest(),
              "repeat_actions": False, "started_at": dt.datetime.now(dt.timezone.utc).isoformat()}
    write(directory / "intent.json", intent)
    command = [sys.executable, str(ROOT / "bin" / "harness"), "run", "--profile", "workspace", "--only-tools", "Read",
               "--backend", backend,
               "--model", model, "--workdir", str(workspace), "--task-file", str(task_path),
               "--timeout", str(timeout), "--max-turns", "6", "--run-id", run_id]
    if backend == "claude-native":
        command += ["--auth", selection["requested_auth"]]
    started = time.monotonic()
    result, error, exit_code = {}, None, None
    try:
        with (directory / "stdout.log").open("xb") as stdout, (directory / "stderr.log").open("xb") as stderr:
            if termination["requested"]:
                raise EvaluationTerminated
            # command is the reviewed harness argv this evaluator builds from its own selection, not from the
            # case payload; no shell is involved.
            process = subprocess.Popen(command, stdout=stdout, stderr=stderr, start_new_session=True)  # NOSONAR
            try:
                wait_for_exit(process, timeout + 45, termination=termination)
            finally:
                # Shared runner cleanup sends its final signal before reaping,
                # including normal exits with surviving descendants. All waits
                # are bounded; an already-reaped PID is never signalled.
                stop_controller(process)
                exit_code = process.returncode
        result_path = ROOT / ".runs" / run_id / "result.json"
        if result_path.is_file() and result_path.stat().st_size <= 1024 * 1024:
            parsed = facts.parse_json(result_path.read_bytes())
            if (not isinstance(parsed, dict)
                    or (parsed.get("claude_result") is not None and not isinstance(parsed["claude_result"], dict))):
                raise ValueError("Evaluation result and optional Claude result must be JSON objects")
            result = parsed
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired) as exception:
        error = type(exception).__name__
    except EvaluationTerminated:
        error = "SIGTERM"
    except KeyboardInterrupt:
        error = "KeyboardInterrupt"
    verdict = facts.evaluate(result.get("worker_report"), case["contract"], case["sources"])
    try:
        unchanged = all((workspace / (name + ".txt")).read_text(encoding="utf-8") == text for name, text in case["sources"].items())
    except (OSError, UnicodeError) as exception:
        unchanged = False
        error = error or type(exception).__name__
    event = result.get("claude_result") or {}
    if termination["requested"]:
        error = "SIGTERM"
    metrics = {**intent, "elapsed_seconds": round(time.monotonic() - started, 3), "exit_code": exit_code,
               "error": error, "process_status": result.get("status"), "sources_unchanged": unchanged,
               "termination_signal": signal.SIGTERM if error == "SIGTERM" else None,
               "report_present": result.get("worker_report") is not None,
               "fact_validation": verdict, "repair_attempts": 0, "parent_interventions": 0,
               "passed": error is None and exit_code == 0 and result.get("status") == "completed" and unchanged and verdict["contract_passed"],
               "cli_reported_usage": event.get("usage"), "usage_is_provider_verified": False,
               "independently_accepted": False, "evidence_directory": str(directory)}
    write(directory / "result.json", metrics)
    if error == "SIGTERM":
        raise EvaluationTerminated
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--plan", action="store_true", help="Validate the full matrix without launching models or creating evidence")
    parser.add_argument("--backend", choices=execution_backend.BACKENDS, default="fcc")
    parser.add_argument("--auth", choices=execution_backend.AUTH_MODES, help="Native authentication; defaults to subscription")
    parser.add_argument("--models", nargs="+", help="Defaults to north/nemotron for FCC or sonnet for native Claude")
    parser.add_argument("--repeat", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--case", action="append", dest="cases")
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.offline:
        print(facts.canonical(offline_check()))
        return 0
    try:
        selection = plan(models=args.models, cases=args.cases, repeat=args.repeat, timeout=args.timeout,
                         backend=args.backend, auth=args.auth)
    except ValueError as error:
        parser.error(str(error))
    if args.plan:
        print(facts.canonical(selection))
        return 0
    os.umask(0o077)
    results = []
    for _ in range(selection["repeat"]):
        for model in selection["models"]:
            for case in selection["cases"]:
                result = run_case(case, model, output=args.output, timeout=args.timeout,
                                  backend=selection["requested_backend"], auth=selection["requested_auth"])
                results.append(result)
                print(facts.canonical({key: result[key] for key in ("attempt_id", "case_id", "model", "requested_backend", "requested_auth", "passed", "report_present", "elapsed_seconds", "evidence_directory")}), flush=True)
    print(facts.canonical({"attempts": len(results), "passed": sum(r["passed"] for r in results),
                           "requested_backend": selection["requested_backend"], "requested_auth": selection["requested_auth"],
                           "missing_reports": sum(not r["report_present"] for r in results)}))
    return 0 if all(result["passed"] for result in results) else 2


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except EvaluationTerminated:
        raise SystemExit(128 + signal.SIGTERM)
