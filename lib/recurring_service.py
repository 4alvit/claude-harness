"""User-level timer for durable harness schedules (launchd or systemd)."""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import shutil
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LABEL = "local.claude-harness.schedule"
DEFAULT_STATE = Path.home() / ".local/state/claude-harness/schedules"


def private_directory(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise ValueError("State path must not contain symlinks")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise ValueError("State directory must be an owned real directory")
    if info.st_mode & 0o077:
        raise ValueError("State directory must be private (chmod 700)")
    return path


def atomic_config(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Refusing symlink service configuration")
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError("Existing timer configuration differs; uninstall first (state is preserved)")
        return
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)


def command_args(root, state, python, telegram_config=None, project_reviews_config=None, ensure_fcc_proxy=False):
    args = [str(python), str(root / "bin/harness-schedule-service"), "tick", "--state-dir", str(state)]
    if telegram_config is not None:
        args += ["--telegram-config", str(Path(telegram_config).absolute())]
    if project_reviews_config is not None:
        args += ["--project-reviews-config", str(Path(project_reviews_config).absolute())]
    if ensure_fcc_proxy:
        args.append("--ensure-fcc-proxy")
    return args


def launchd_config(root, state, python, telegram_config=None, interval=60, project_reviews_config=None, ensure_fcc_proxy=False):
    return plistlib.dumps({"Label": LABEL, "ProgramArguments": command_args(root, state, python, telegram_config, project_reviews_config, ensure_fcc_proxy),
        "WorkingDirectory": str(root), "RunAtLoad": True, "StartInterval": interval,
        "ProcessType": "Background", "Umask": 0o077,
        "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + str(Path.home() / ".local/bin")},
        "StandardOutPath": str(state / "service.stdout.log"),
        "StandardErrorPath": str(state / "service.stderr.log")})


def systemd_quote(value):
    value = str(value)
    if any(ord(c) < 32 for c in value):
        raise ValueError("Control characters in service path")
    return '\"' + value.replace("\\", "\\\\").replace('\"', '\\\"').replace("%", "%%").replace("$", "$$") + '\"'


def systemd_configs(root, state, python, telegram_config=None, interval=60, project_reviews_config=None, ensure_fcc_proxy=False):
    if ensure_fcc_proxy:
        raise ValueError("Linux requires a separately managed persistent FCC proxy; the oneshot cgroup must not own it")
    args = " ".join(systemd_quote(x) for x in command_args(root, state, python, telegram_config, project_reviews_config, ensure_fcc_proxy))
    service = ("[Unit]\nDescription=Run one durable harness schedule tick\n"
        "[Service]\nType=oneshot\nUMask=0077\nTimeoutStartSec=infinity\n"
        "KillMode=control-group\nEnvironment=PATH=/usr/local/bin:/usr/bin:/bin:%h/.local/bin\n"
        f"WorkingDirectory={systemd_quote(root)}\nExecStart={args}\n")
    timer = ("[Unit]\nDescription=Poll durable harness schedules\n[Timer]\n"
        f"OnBootSec={interval}s\nOnUnitInactiveSec={interval}s\nAccuracySec=1s\n"
        f"Unit={LABEL}.service\n[Install]\nWantedBy=timers.target\n")
    return service.encode(), timer.encode()


def call(args, required=True, *, timeout=30):
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if required and result.returncode:
        # Do not echo an environment or service body containing private paths/configuration.
        raise ValueError("Service manager failed: " + " ".join(args[:3]))
    return result


_REVIEW_REASONS = {
    "prelaunch_rejected": "The review could not start because the local launcher rejected it.",
    "missing_runner_receipt": "The host could not read a valid completion record from the review runner.",
    "runner_receipt_mismatch": "The review runner's completion records did not match.",
    "worker_closure_unverified": "The host could not confirm that the review worker stopped.",
    "proxy_stream_closure_unverified": "The host could not confirm that the model connection closed.",
    "launcher_deadline": "The review launcher exceeded its time limit; completion was not confirmed.",
    "interrupted_attempt": "The scheduler lost track of an active review attempt before recording its outcome.",
    "executor_exception": "The local review executor stopped with an error before confirming the outcome.",
    "total_deadline": "The review reached its total time limit.",
    "attempt_deadline_exceeded": "The review attempt exceeded its time limit.",
    "attempts_or_time_exhausted": "The review reached its attempt or time limit without completing.",
    "replay_not_safe": "The host could not establish that another review attempt was safe.",
    "closed_read_only_attempt_unsuccessful": "The review worker stopped without completing the review successfully.",
}


def summarize_review_run(run, label, state_dir=None):
    """Render version-3 host decisions without publishing diagnostic/model prose."""
    decision = run["result"]["host_notification"]
    incident = decision.get("incident")
    reason = incident.get("reason") if isinstance(incident, dict) else None
    if reason == "attempts_or_time_exhausted":
        last_reason = decision.get("last_attempt_reason")
        if isinstance(last_reason, str) and last_reason in _REVIEW_REASONS:
            reason = last_reason
    detail = (_REVIEW_REASONS.get(reason) if isinstance(reason, str) else None)
    if reason == "worker_closure_unverified" and decision.get("cleanup_reason") == "process_inspection_unavailable":
        detail = "The host could not inspect the worker process, so it could not verify that the worker stopped."
    elif (isinstance(reason, str) and reason in {"worker_closure_unverified", "proxy_stream_closure_unverified"}
          and decision.get("cleanup_reason") == "liveness_seal_failed"):
        detail = "The host could not close and verify the model connection."
    if detail is None:
        detail = "The automated review did not complete. Inspect the retained host result for the cause."

    paused = run.get("state") == "uncertain"
    attempts, limit = decision.get("attempts"), decision.get("max_attempts")
    counted = type(attempts) is int and type(limit) is int and 0 <= attempts <= limit and 1 <= limit <= 5
    count = f" after {attempts} of {limit} allowed attempts" if counted else ""
    if paused:
        progress = f"Automatic retries are paused{count}."
        action = ("Verify that the local worker and model connection have stopped, then reconcile "
                  "this occurrence before resuming the schedule.")
    else:
        progress = f"Automatic retries for this occurrence are finished{count}."
        if decision.get("retry_state") == "exhausted":
            progress += " Its attempt or time limit was reached."
        action = "Inspect the local evidence and resolve the failure before starting another review."

    reference = ""
    occurrence = run.get("occurrence_id")
    if isinstance(occurrence, str) and re.fullmatch(r"occurrence-[0-9a-f]{32}", occurrence):
        if state_dir is not None:
            state = str(Path(state_dir).absolute())
            command = shlex.join([str(ROOT / "bin/harness-schedule"), "--state-dir", state, "inspect", occurrence])
            if len(command) <= 800 and not any(ord(char) < 32 for char in command):
                reference = "\nLocal evidence (run on the scheduler host):\n" + command
        if not reference:
            reference = "\nFind this occurrence in the scheduler's local run history: " + occurrence
    return (f"Automated review {'paused' if paused else 'stopped'} · {label}\n"
            f"{detail}\n{progress}\nAction: {action}{reference}")


def summarize_run(run, label=None, state_dir=None):
    result = run.get("result") or {}
    if label is None and result.get("host_task_label_version") == 1:
        label = result.get("host_task_label")
    if (not isinstance(label, str) or not 1 <= len(label) <= 220
            or any(ord(char) < 32 for char in label)):
        label = run.get('job_id', 'task')
    decision = result.get('host_notification', {})
    if (isinstance(decision, dict) and decision.get('version') == 3
            and decision.get('policy') == 'inventory_owned_review' and run.get('state') != 'succeeded'):
        return summarize_review_run(run, label, state_dir)
    if (isinstance(decision, dict) and decision.get('version') == 2
            and decision.get('policy') == 'inventory_owned_review' and run.get('state') != 'succeeded'):
        status = 'uncertain' if run.get('state') == 'uncertain' else 'failed'
        advice = ('Inspect the retained run before retrying.' if status == 'uncertain'
                  else 'The automated review did not complete. Inspect the retained run.')
        link = ('\nhttps://github.com/' + label if re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', label)
                and all(part not in {'.', '..'} for part in label.split('/')) else '')
        occurrence = run.get('occurrence_id', '')
        reference = ('\nRun: ' + occurrence if re.fullmatch(r'occurrence-[0-9a-f]{32}', occurrence) else '')
        return f'Harness review {status} · {label}\n{advice}{link}{reference}'
    text = result.get("notification_text") or result.get("summary")
    report = result.get("report")
    model_report = isinstance(report, dict)
    draft_notice = "Model draft retained locally; its conclusions require separate review."
    if model_report:
        # A label does not make contradictory or instruction-bearing prose safe
        # to republish. Explicitly reviewed summaries use a separate outbox key.
        text = draft_notice + "\nNo independently verified finding summary is included."
    if not isinstance(text, str):
        text = "Harness task finished; inspect local retained evidence."
    facts = result.get('host_observations')
    counters = ('workflow_sample_count', 'failed_workflow_count', 'cancelled_workflow_count',
                'skipped_workflow_count', 'pending_workflow_count', 'action_required_workflow_count')
    host_facts_valid = (isinstance(facts, dict) and facts.get('version') == 1
            and all(type(facts.get(name)) is int and facts[name] >= 0 for name in counters)
            and facts.get('code_scanning_status') in {'current', 'not_established'}
            and (facts['code_scanning_status'] != 'current'
                 or type(facts.get('open_scanning_count')) is int and facts['open_scanning_count'] >= 0))
    if host_facts_valid:
        scanning = ('outside the configured observation scope' if facts.get('code_scanning_requested') is False else
                    str(facts['open_scanning_count']) + ' open in observed scope'
                    if facts.get('code_scanning_status') == 'current'
                    else 'unknown; current scan was not established')
        observed = (f"Host observations · retained GitHub sample ({facts['workflow_sample_count']} workflow/branch rows):\n"
                    f"Failed {facts['failed_workflow_count']}; cancelled {facts['cancelled_workflow_count']}; "
                    f"skipped {facts['skipped_workflow_count']}; pending {facts['pending_workflow_count']}; "
                    f"action required {facts['action_required_workflow_count']}.\n"
                    f"Code scanning: {scanning}.\n"
                    "Scope: metadata only; source code and full history were not reviewed.\n")
        if not facts.get('metadata_current'):
            observed += 'Metadata freshness is not established.\n'
        text = observed + (draft_notice if model_report else
                           "No model draft is attached to this result. Inspect the local run before acting.")
    occurrence = run.get('occurrence_id')
    reference = ("\nOccurrence: " + occurrence if (model_report or host_facts_valid) and isinstance(occurrence, str)
                 and re.fullmatch(r'occurrence-[0-9a-f]{32}', occurrence) else "")
    # Results are plain text, never Telegram Markdown/HTML or executable instructions.
    return (f"Harness · {label} · {run.get('state', 'unknown')}\n" + text)[:1700 - len(reference)] + reference


def run_outcomes(run):
    """Include earlier observations that a later attempt may have superseded."""
    for attempt in run.get("attempt_records", []):
        if isinstance(attempt, dict) and isinstance(attempt.get("result"), dict):
            yield attempt["result"]
    yield run.get("result") or {}


def social_notices(run):
    """Retain every observed social change across retries, once per occurrence."""
    result = run.get('result')
    if (isinstance(result, dict) and result.get('host_task_label_version') == 1
            and result.get('host_task_label') == 'GitHub maintenance'
            and result.get('host_github_alert_version') == 1
            and result.get('host_github_notification_scope') == 'actions_only'):
        return
    kinds = {"stars_changed", "forks_changed", "new_fork", "new_follower", "follower_removed"}
    seen = set()
    for outcome in run_outcomes(run):
        for event in outcome.get("events", []):
            if not isinstance(event, dict) or event.get("kind") not in kinds:
                continue
            digest = hashlib.sha256(json.dumps(event, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            if digest in seen:
                continue
            seen.add(digest)
            kind = event["kind"]
            repository = str(event.get("repository", ""))[:220]
            if kind in {"stars_changed", "forks_changed"}:
                detail = f"{repository}: {kind.split('_')[0]} {event.get('before')} → {event.get('after')}"
            elif kind == "new_fork":
                detail = f"{repository}: new fork {str(event.get('fork', ''))[:220]}"
            else:
                detail = f"{kind.replace('_', ' ')}: {str(event.get('login', ''))[:100]}"
            yield "schedule:" + run["occurrence_id"] + ":event:" + digest, "GitHub · " + detail[:700]


def source_delivery_context(store, health):
    """Bind source notices to current host policy and its exact stopped run."""
    if not isinstance(health, dict):
        return health
    health = {key: value for key, value in health.items()
              if key not in {'source_read_only', 'source_occurrence_id'}}
    source = health.get('source_job_id')
    if (not isinstance(source, str) or not re.fullmatch(r'schedule-[0-9a-f]{32}', source)
            or not isinstance(health.get('state'), str)
            or health['state'] not in {'source_blocked', 'waiting_for_inventory'}):
        return health
    try:
        status, spec = store.status(source), store.specification(source)
    except (ValueError, OSError, KeyError, TypeError):
        return health
    if (not isinstance(status, dict) or status.get('job_id') != source
            or not isinstance(spec, dict) or spec.get('kind') != 'github-maintenance'
            or not isinstance(spec.get('task'), dict)):
        return health
    health['source_read_only'] = all(spec['task'].get(flag, False) is False for flag in
                                   ('apply_renovate', 'auto_review_pins', 'cleanup_merged_branches'))
    run = status.get('run')
    occurrence = status.get('last_run')
    if (status.get('state') in {'uncertain', 'exhausted'}
            and health.get('reason') == 'source_' + status['state'] and not status.get('active_run')
            and isinstance(occurrence, str) and re.fullmatch(r'occurrence-[0-9a-f]{32}', occurrence)
            and isinstance(run, dict) and run.get('occurrence_id') == occurrence
            and run.get('state') in {'failed', 'uncertain'}):
        health['source_occurrence_id'] = occurrence
    return health


def deliver_completed(store, state, config, *, source_health=None):
    """Enqueue in completion order, then advance a private durable watermark."""
    from telegram_delivery import TelegramOutbox
    from recurring_review_alerts import ReviewAlertJournal, SourceAlertJournal, grouped_notice, lifecycle_identity, source_notice
    lock = os.open(state / "delivery.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(lock)
        return {"state": "busy"}
    try:
        cursor = state / "delivery.cursor"
        if cursor.exists():
            with os.fdopen(os.open(cursor, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError("Delivery cursor must be a regular file")
                sequence = int(stream.read(64))
        else:
            sequence = 0
        outbox = TelegramOutbox(state / "telegram", config)
        source_completion = None
        if source_health is not None:
            source_health = source_delivery_context(store, source_health)
            sources = SourceAlertJournal(state / 'review-alerts')
            notice = sources.observe(source_health, lambda: source_notice(source_health, ROOT, state))
            if notice is not None:
                outbox.enqueue(notice['notice_key'], notice['notice_text'])
                sources.mark_source_enqueued(notice['notice_key'])
            if (isinstance(source_health, dict) and source_health.get('source_occurrence_id')
                    and sources.source_handed_off(source_health)):
                source_completion = (source_health['source_job_id'], source_health['source_occurrence_id'])
        review_journal = None
        runs = store.list_runs(limit=100, after_sequence=sequence, ascending=True, terminal_only=True)
        for run in runs:
            decision = (run.get('result') or {}).get('host_notification', {})
            host_decided = (isinstance(decision, dict) and decision.get('version') in {1, 2, 3}
                            and type(decision.get('notify')) is bool)
            if host_decided:
                current_policy = (decision.get('version') in {2, 3}
                                  and decision.get('policy') == 'inventory_owned_review')
                notify = decision['notify'] if current_policy else run.get('state') != 'succeeded' or decision['notify']
            else:
                notify = any(outcome.get("notify") is not False for outcome in run_outcomes(run))
            reservation = None
            if lifecycle_identity(run) is not None:
                if review_journal is None:
                    review_journal = ReviewAlertJournal(state / "review-alerts")
                reservation = review_journal.reserve(run, lambda: grouped_notice(
                    summarize_run(run, state_dir=state), ROOT, state))
            if notify:
                for key, text in social_notices(run):
                    outbox.enqueue(key, text)
            if reservation is not None:
                if reservation['decision'] == 'alert':
                    outbox.enqueue(reservation['notice_key'], reservation['notice_text'])
                    review_journal.mark_enqueued(run['occurrence_id'])
            elif notify:
                result = run.get('result') or {}
                inventory = (result.get('host_github_alert_version') == 1
                             and result.get('host_task_label_version') == 1
                             and result.get('host_task_label') == 'GitHub maintenance')
                duplicate = (inventory and result.get('host_github_generic_only') is True
                             and run.get('state') in {'failed', 'uncertain'}
                             and source_completion == (run.get('job_id'), run.get('occurrence_id')))
                text = (None if duplicate else result.get('host_github_alert_text')) if inventory else summarize_run(run, state_dir=state)
                if isinstance(text, str) and text:
                    outbox.enqueue("schedule:" + run["occurrence_id"], text)
            sequence = run["sequence"]
            # Crash after enqueue is safe: the outbox rejects duplicate keys.
            temporary = cursor.with_suffix(".tmp")
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w") as stream:
                stream.write(str(sequence))
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(cursor)
        return {"completed_enqueued_through": sequence, "delivery": outbox.flush(limit=5)}
    finally:
        os.close(lock)



def execute_with_fcc_proxy(spec, model, context, *, clock):
    """Prepare only a selected FCC attempt; no model has started on rejection."""
    from recurring_tasks import execute_task
    if spec['kind'] == 'model-analysis' and model['backend'] == 'fcc':
        try:
            remaining = context['deadline'] - clock()
            if remaining <= 0:
                raise TimeoutError('Attempt deadline before proxy preparation')
            call([str(ROOT / 'bin/proxy'), 'start'], timeout=min(30, remaining))
            if clock() >= context['deadline']:
                raise TimeoutError('Attempt deadline during proxy preparation')
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            result = {'status': 'retryable_failure', 'replay_safe': True,
                      'reason': 'prelaunch_rejected', 'prelaunch_stage': 'fcc_proxy',
                      'worker_launch_attempted': False, 'error_type': type(error).__name__}
            print(json.dumps({'fcc_proxy': 'prelaunch_rejected', 'error_type': result['error_type']}), flush=True)
            return result
        print(json.dumps({'fcc_proxy': 'owned_service_started_or_already_running'}), flush=True)
    return execute_task(spec, model, context)


def tick(state, telegram_config=None, project_reviews_config=None, ensure_fcc_proxy=False):
    from recurring_tasks import RecurringStore
    store = RecurringStore(state)
    def progress(event):
        print(json.dumps(event, ensure_ascii=False), flush=True)
    # Apply pauses and validate the host policy before selecting any work.
    review_error = None
    review_health = None
    if project_reviews_config:
        from recurring_analysis import sync_reviews
        try:
            review_health = sync_reviews(store, project_reviews_config)
            print(json.dumps({"project_reviews": review_health}), flush=True)
        except (ValueError, OSError, KeyError, TypeError) as error:
            review_error = error
    dispatch_options = {'progress': progress}
    if ensure_fcc_proxy:
        dispatch_options['executor'] = lambda spec, model, context: execute_with_fcc_proxy(
            spec, model, context, clock=store.clock)
    if review_health and review_health.get('excluded_job_ids'):
        dispatch_options['excluded_job_ids'] = review_health['excluded_job_ids']
    result = {"state": "policy_error"} if review_error else store.tick(**dispatch_options)
    # tick also recovers interrupted attempts before selecting work. Recheck
    # every result, including idle/busy or an unrelated job, so source recovery
    # is reflected in this tick's single source-health notice.
    if not review_error and review_health and review_health.get('source_job_id'):
        try:
            review_health = sync_reviews(store, project_reviews_config)
            print(json.dumps({'project_reviews': review_health}), flush=True)
        except (ValueError, OSError, KeyError, TypeError) as error:
            review_error = error
    print(json.dumps({"schedule": {key: result.get(key) for key in ("job_id", "state", "next_due")}}, ensure_ascii=False), flush=True)
    if telegram_config:
        if not review_health or not review_health.get('source_job_id'):
            receipts = deliver_completed(store, state, telegram_config)
        else:
            receipts = deliver_completed(store, state, telegram_config, source_health=review_health)
        print(json.dumps({"telegram": receipts}, ensure_ascii=False), flush=True)
    if review_error:
        raise ValueError("Schedule policy failed; pending notifications were processed") from review_error
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("install", "start", "stop", "status", "uninstall", "tick"))
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--telegram-config", type=Path)
    parser.add_argument("--project-reviews-config", type=Path)
    parser.add_argument("--poll-interval", type=int, default=60)
    parser.add_argument("--ensure-fcc-proxy", action="store_true", help="start the owned cloud proxy before selected FCC attempts; omit on native-only hosts")
    args = parser.parse_args()
    if args.ensure_fcc_proxy and sys.platform != "darwin":
        parser.error("--ensure-fcc-proxy is macOS-only; manage the persistent proxy separately on Linux")
    if os.environ.get("HARNESS_RUN_DIR") or os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"):
        parser.error("Delegated workers cannot administer host schedules")
    if not 10 <= args.poll_interval <= 3600:
        parser.error("Poll interval must be 10..3600 seconds")
    try:
        state = private_directory(args.state_dir)
        if args.command == "tick":
            tick(state, args.telegram_config, args.project_reviews_config, args.ensure_fcc_proxy)
            return 0
        if sys.platform == "darwin":
            domain = f"gui/{os.getuid()}"
            target = domain + "/" + LABEL
            path = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
            if args.command == "install":
                atomic_config(path, launchd_config(ROOT, state, sys.executable, args.telegram_config, args.poll_interval, args.project_reviews_config, args.ensure_fcc_proxy))
                if call(["launchctl", "print", target], False).returncode:
                    call(["launchctl", "bootstrap", domain, str(path)])
            elif args.command == "start":
                if call(["launchctl", "print", target], False).returncode:
                    call(["launchctl", "bootstrap", domain, str(path)])
                call(["launchctl", "kickstart", target])
            elif args.command in {"stop", "uninstall"}:
                call(["launchctl", "bootout", target], False)
                if call(["launchctl", "print", target], False).returncode == 0:
                    raise ValueError("Timer still loaded; state was preserved")
                if args.command == "uninstall":
                    path.unlink(missing_ok=True)
            else:
                result = call(["launchctl", "print", target], False)
                for line in result.stdout.splitlines():
                    if line.strip().startswith(("state =", "pid =", "last exit code =", "runs =")):
                        print(line.strip())
                if result.returncode:
                    print("Timer is not loaded")
                    return 1
        elif sys.platform.startswith("linux"):
            directory = Path.home() / ".config/systemd/user"
            paths = [directory / (LABEL + suffix) for suffix in (".service", ".timer")]
            timer = LABEL + ".timer"
            if not shutil.which("systemctl"):
                raise ValueError("systemctl unavailable; invoke tick from your reviewed supervisor")
            if args.command == "install":
                values = systemd_configs(ROOT, state, sys.executable, args.telegram_config, args.poll_interval, args.project_reviews_config, args.ensure_fcc_proxy)
                for path, raw in zip(paths, values):
                    atomic_config(path, raw)
                call(["systemctl", "--user", "daemon-reload"])
                call(["systemctl", "--user", "enable", "--now", timer])
            elif args.command == "start":
                call(["systemctl", "--user", "start", timer])
            elif args.command in {"stop", "uninstall"}:
                call(["systemctl", "--user", "disable", "--now", timer])
                call(["systemctl", "--user", "stop", LABEL + ".service"])
                if args.command == "uninstall":
                    for path in paths:
                        path.unlink(missing_ok=True)
                    call(["systemctl", "--user", "daemon-reload"])
            else:
                result = call(["systemctl", "--user", "is-active", timer], False)
                print(result.stdout.strip())
                return result.returncode
        else:
            raise ValueError("Timer installation supports macOS launchd and Linux systemd --user")
        print("Schedule timer: " + args.command + "; persisted task state is preserved")
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(2, f"Schedule service error: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
