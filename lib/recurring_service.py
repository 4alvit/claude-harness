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


def call(args, required=True):
    result = subprocess.run(args, capture_output=True, text=True, timeout=30)
    if required and result.returncode:
        # Do not echo an environment or service body containing private paths/configuration.
        raise ValueError("Service manager failed: " + " ".join(args[:3]))
    return result


def summarize_run(run, label=None):
    result = run.get("result") or {}
    if label is None and result.get("host_task_label_version") == 1:
        label = result.get("host_task_label")
    if (not isinstance(label, str) or not 1 <= len(label) <= 220
            or any(ord(char) < 32 for char in label)):
        label = run.get('job_id', 'task')
    decision = result.get('host_notification', {})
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


def deliver_completed(store, state, config):
    """Enqueue in completion order, then advance a private durable watermark."""
    from telegram_delivery import TelegramOutbox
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
        runs = store.list_runs(limit=100, after_sequence=sequence, ascending=True, terminal_only=True)
        for run in runs:
            decision = (run.get('result') or {}).get('host_notification', {})
            host_decided = (isinstance(decision, dict) and decision.get('version') in {1, 2}
                            and type(decision.get('notify')) is bool)
            if host_decided:
                current_policy = (decision.get('version') == 2
                                  and decision.get('policy') == 'inventory_owned_review')
                notify = decision['notify'] if current_policy else run.get('state') != 'succeeded' or decision['notify']
            else:
                notify = any(outcome.get("notify") is not False for outcome in run_outcomes(run))
            if notify:
                for key, text in social_notices(run):
                    outbox.enqueue(key, text)
                result = run.get('result') or {}
                inventory = (result.get('host_github_alert_version') == 1
                             and result.get('host_task_label_version') == 1
                             and result.get('host_task_label') == 'GitHub maintenance')
                text = result.get('host_github_alert_text') if inventory else summarize_run(run)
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


def tick(state, telegram_config=None, project_reviews_config=None, ensure_fcc_proxy=False):
    from recurring_tasks import RecurringStore
    store = RecurringStore(state)
    def progress(event):
        print(json.dumps(event, ensure_ascii=False), flush=True)
    # Apply pauses and validate the host policy before selecting any work.
    review_error = None
    if project_reviews_config:
        from recurring_analysis import sync_reviews
        try:
            print(json.dumps({"project_reviews": sync_reviews(store, project_reviews_config)}), flush=True)
        except (ValueError, OSError, KeyError, TypeError) as error:
            review_error = error
    if ensure_fcc_proxy and not review_error:
        try:
            call([str(ROOT / "bin/proxy"), "start"])
            print(json.dumps({"fcc_proxy": "owned_service_started_or_already_running"}), flush=True)
        except (ValueError, OSError, subprocess.SubprocessError) as error:
            review_error = error
    result = {"state": "policy_error"} if review_error else store.tick(progress=progress)
    print(json.dumps({"schedule": {key: result.get(key) for key in ("job_id", "state", "next_due")}}, ensure_ascii=False), flush=True)
    if telegram_config:
        receipts = deliver_completed(store, state, telegram_config)
        print(json.dumps({"telegram": receipts}, ensure_ascii=False), flush=True)
    if review_error:
        raise ValueError("Schedule policy or proxy preparation failed; pending notifications were processed") from review_error
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("install", "start", "stop", "status", "uninstall", "tick"))
    parser.add_argument("--state-dir", type=Path, default=DEFAULT_STATE)
    parser.add_argument("--telegram-config", type=Path)
    parser.add_argument("--project-reviews-config", type=Path)
    parser.add_argument("--poll-interval", type=int, default=60)
    parser.add_argument("--ensure-fcc-proxy", action="store_true", help="start the owned cloud proxy before ticks; omit on native-only hosts")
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
