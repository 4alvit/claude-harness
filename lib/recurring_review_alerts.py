"""Durable coalescing of host-observed review lifecycle failures.

This journal reserves notification bytes before the Telegram outbox handoff.
It never changes run results, retries work, or interprets model diagnostics.
"""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import math
import os
from pathlib import Path
import re
import shlex
import sqlite3
import stat
import time


COOLDOWN_SECONDS = 3600
LIFECYCLE_REASONS = frozenset({
    "worker_closure_unverified", "proxy_stream_closure_unverified",
    "missing_runner_receipt", "runner_receipt_mismatch",
    "launcher_deadline", "interrupted_attempt",
})
_CLEANUP_REASONS = frozenset({
    "worker_already_reaped", "process_inspection_unavailable",
    "worker_cleanup_deadline", "worker_group_permission_denied", "worker_cleanup_failed",
    "worker_reap_timeout", "liveness_seal_failed",
})


def lifecycle_identity(run):
    """Return a trusted grouping identity, or leave the occurrence ungrouped."""
    if not isinstance(run, dict) or run.get("state") != "uncertain":
        return None
    result = run.get("result")
    if not isinstance(result, dict) or result.get("host_task_label_version") != 1:
        return None
    decision = result.get("host_notification")
    if (not isinstance(decision, dict) or decision.get("version") != 3
            or decision.get("policy") != "inventory_owned_review"
            or type(decision.get("notify")) is not bool):
        return None
    incident = decision.get("incident")
    if not isinstance(incident, dict) or incident.get("state") != "uncertain":
        return None
    reason, cleanup = incident.get("reason"), decision.get("cleanup_reason")
    if not isinstance(reason, str) or reason not in LIFECYCLE_REASONS:
        return None
    if cleanup is not None and (not isinstance(cleanup, str) or cleanup not in _CLEANUP_REASONS):
        return None
    occurrence, job = run.get("occurrence_id"), run.get("job_id")
    repository = result.get("host_task_label")
    if (not isinstance(occurrence, str) or not re.fullmatch(r"occurrence-[0-9a-f]{32}", occurrence)
            or not isinstance(job, str) or not re.fullmatch(r"schedule-[0-9a-f]{32}", job)
            or not isinstance(repository, str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", repository)
            or any(part in {".", ".."} for part in repository.split("/"))):
        return None
    cleanup = cleanup or ""
    return {"occurrence_id": occurrence, "job_id": job, "repository": repository,
            "reason": reason, "cleanup_reason": cleanup, "notify": decision["notify"],
            "group_key": hashlib.sha256((reason + "\0" + cleanup).encode()).hexdigest()}


def grouped_notice(summary, root, state_dir):
    """Explain grouping without claiming that matching codes prove one cause."""
    text = (summary + "\nMatching worker/connection stop failures across repositories share "
            "one alert per hour. Every occurrence stays in local history.")
    command = shlex.join([str(Path(root) / "bin/harness-schedule"), "--state-dir",
                          str(Path(state_dir).absolute()), "runs", "--limit", "1000"])
    if len(command) <= 800 and not any(ord(char) < 32 for char in command):
        text += "\nRecent runs on the scheduler host:\n" + command
    return text


class ReviewAlertJournal:
    def __init__(self, state_dir, *, clock=None):
        self.clock = clock or time.time
        self.root = Path(state_dir).absolute()
        if any(path.is_symlink() for path in (self.root, *self.root.parents)):
            raise ValueError("Review alert state path must not contain symlinks")
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        info = self.root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("Review alert state must be an owned private directory")
        self.path = self.root / "journal.sqlite3"
        self._check_file(self.path, create=True)
        with self._db() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] > 1:
                raise ValueError("Review alert journal schema is newer than this client")
            db.execute("""CREATE TABLE IF NOT EXISTS groups (
                group_key TEXT PRIMARY KEY, reason TEXT NOT NULL, cleanup_reason TEXT NOT NULL,
                representative_occurrence TEXT NOT NULL, notice_key TEXT NOT NULL, notice_text TEXT NOT NULL,
                reserved_at REAL NOT NULL, handed_off_at REAL, cooldown_until REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS reservations (
                occurrence_id TEXT PRIMARY KEY, job_id TEXT NOT NULL, repository TEXT NOT NULL,
                group_key TEXT NOT NULL, reason TEXT NOT NULL, cleanup_reason TEXT NOT NULL,
                decision TEXT NOT NULL, notice_key TEXT, notice_text TEXT, representative_occurrence TEXT,
                reserved_at REAL NOT NULL, handed_off_at REAL, cooldown_until REAL)""")
            db.execute("PRAGMA user_version=1")

    @staticmethod
    def _check_file(path, *, create=False):
        flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | (os.O_CREAT if create else 0)
        try:
            fd = os.open(path, flags, 0o600)
        except FileNotFoundError:
            if not create:
                return
            raise
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise ValueError("Review alert files must be owned private regular files")
        finally:
            os.close(fd)

    @contextmanager
    def _db(self):
        self._check_file(self.path, create=True)
        for suffix in ("-journal", "-wal", "-shm"):
            self._check_file(Path(str(self.path) + suffix))
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _now(self):
        now = self.clock()
        if type(now) not in (int, float) or not math.isfinite(now) or now < 0:
            raise ValueError("Invalid review alert clock")
        return now

    def reserve(self, run, render_notice):
        """Freeze this occurrence's decision before an idempotent outbox enqueue."""
        identity = lifecycle_identity(run)
        if identity is None:
            raise ValueError("Occurrence has no groupable host lifecycle failure")
        with self._db() as db:
            prior = db.execute("SELECT * FROM reservations WHERE occurrence_id=?",
                               (identity["occurrence_id"],)).fetchone()
            if prior:
                return dict(prior)
            now = self._now()
            group = db.execute("SELECT * FROM groups WHERE group_key=?", (identity["group_key"],)).fetchone()
            if not identity["notify"]:
                choice = "host_suppressed"
            elif group and (group["handed_off_at"] is None or now < group["cooldown_until"]):
                choice = "cooldown"
            else:
                choice = "alert"
                text = render_notice()
                if (not isinstance(text, str) or not text.strip()
                        or len(text.encode("utf-16-le")) // 2 > 4000
                        or any(ord(char) < 32 and char not in "\n\t" for char in text)):
                    raise ValueError("Review alert notice must be bounded plain text")
                group = {"representative_occurrence": identity["occurrence_id"],
                         "notice_key": "schedule:" + identity["occurrence_id"], "notice_text": text,
                         "cooldown_until": now + COOLDOWN_SECONDS}
                db.execute("""INSERT INTO groups VALUES(?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(group_key) DO UPDATE SET
                    representative_occurrence=excluded.representative_occurrence,
                    notice_key=excluded.notice_key, notice_text=excluded.notice_text,
                    reserved_at=excluded.reserved_at, handed_off_at=NULL, cooldown_until=excluded.cooldown_until""",
                    (identity["group_key"], identity["reason"], identity["cleanup_reason"],
                     group["representative_occurrence"], group["notice_key"], text, now, None,
                     group["cooldown_until"]))
            db.execute("INSERT INTO reservations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (identity["occurrence_id"], identity["job_id"], identity["repository"],
                        identity["group_key"], identity["reason"], identity["cleanup_reason"], choice,
                        group["notice_key"] if group else None, group["notice_text"] if group else None,
                        group["representative_occurrence"] if group else None, now, None,
                        group["cooldown_until"] if group else None))
            return dict(db.execute("SELECT * FROM reservations WHERE occurrence_id=?",
                                   (identity["occurrence_id"],)).fetchone())

    def mark_enqueued(self, occurrence):
        """Start cooldown once; replay must not extend it or alter frozen text."""
        with self._db() as db:
            row = db.execute("SELECT * FROM reservations WHERE occurrence_id=?", (occurrence,)).fetchone()
            if row is None or row["decision"] != "alert":
                raise ValueError("Only a reserved review alert can be handed off")
            if row["handed_off_at"] is not None:
                return
            now = self._now()
            db.execute("UPDATE reservations SET handed_off_at=? WHERE occurrence_id=?", (now, occurrence))
            db.execute("""UPDATE groups SET handed_off_at=?,cooldown_until=?
                       WHERE group_key=? AND representative_occurrence=?""",
                       (now, now + COOLDOWN_SECONDS, row["group_key"], occurrence))

    def get(self, occurrence):
        with self._db() as db:
            row = db.execute("SELECT * FROM reservations WHERE occurrence_id=?", (occurrence,)).fetchone()
            return dict(row) if row else None


SOURCE_REASONS = {
    'source_disabled': 'The GitHub inventory schedule is disabled.',
    'source_uncertain': 'A previous GitHub inventory attempt has an unverified outcome.',
    'source_exhausted': 'The GitHub inventory schedule has exhausted its run limit.',
    'inventory_missing': 'No GitHub inventory snapshot is available.',
    'inventory_invalid': 'The GitHub inventory timestamp or snapshot is invalid.',
    'inventory_expired': 'The GitHub inventory snapshot is older than the configured freshness limit.',
    'source_report_mismatch': 'The inventory snapshot and its completion report do not match.',
}


def source_notice(health, root, state_dir):
    reason = SOURCE_REASONS[health['reason']]
    occurrence = health.get('source_occurrence_id')
    target = (['inspect', occurrence] if isinstance(occurrence, str)
              and re.fullmatch(r'occurrence-[0-9a-f]{32}', occurrence)
              else ['status', health['source_job_id']])
    command = shlex.join([str(Path(root) / 'bin/harness-schedule'), '--state-dir',
                          str(Path(state_dir).absolute()), *target])
    if health.get('source_read_only') is True:
        recovery = 'This is a read-only inventory source. Inspect the retained collection and local scheduler before retrying.'
    else:
        recovery = 'If GitHub mutations were enabled, verify any uncertain write against GitHub before retrying.'
    return ('GitHub inventory needs attention\n' + reason +
            '\nDependent repository reviews are deferred; their results cannot establish current repository health.'
            '\nInspect the source schedule and restore fresh inventory before resuming reviews.'
            '\n' + recovery +
            '\nLocal inspection on the scheduler host:\n' + command)


class SourceAlertJournal(ReviewAlertJournal):
    """Frozen source-health notices, with exact bindings for new stopped runs."""
    def __init__(self, state_dir, *, clock=None):
        super().__init__(state_dir, clock=clock)
        with self._db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS source_health (
                source_id TEXT PRIMARY KEY, reason TEXT NOT NULL, generation INTEGER NOT NULL,
                notice_key TEXT, observed_at REAL NOT NULL)''')
            db.execute('''CREATE TABLE IF NOT EXISTS source_notices (
                notice_key TEXT PRIMARY KEY, source_id TEXT NOT NULL, reason TEXT NOT NULL,
                notice_text TEXT NOT NULL, reserved_at REAL NOT NULL, handed_off_at REAL)''')
            # Bind only newly reserved notices. Legacy bytes and delivery keys
            # remain untouched and cannot prove ownership of an occurrence.
            db.execute('''CREATE TABLE IF NOT EXISTS source_notice_occurrences (
                notice_key TEXT PRIMARY KEY, occurrence_id TEXT NOT NULL)''')

    @staticmethod
    def _occurrence(health):
        occurrence = health.get('source_occurrence_id') if isinstance(health, dict) else None
        return (occurrence if isinstance(occurrence, str)
                and re.fullmatch(r'occurrence-[0-9a-f]{32}', occurrence) else None)

    def observe(self, health, render_notice):
        if not isinstance(health, dict):
            return None
        source = health.get('source_job_id')
        if not isinstance(source, str) or not re.fullmatch(r'schedule-[0-9a-f]{32}', source):
            return None
        state = health.get('state')
        if not isinstance(state, str):
            return None
        if state == 'synchronized':
            reason = ''
        elif state in {'source_blocked', 'waiting_for_inventory'}:
            reason = health.get('reason')
            if not isinstance(reason, str) or reason not in SOURCE_REASONS:
                return None
        else:
            return None
        occurrence = self._occurrence(health)
        with self._db() as db:
            prior = db.execute('SELECT * FROM source_health WHERE source_id=?', (source,)).fetchone()
            if prior and prior['reason'] == reason:
                if not reason:
                    return None
                row = db.execute('SELECT * FROM source_notices WHERE notice_key=?',
                                 (prior['notice_key'],)).fetchone()
                binding = db.execute('SELECT occurrence_id FROM source_notice_occurrences WHERE notice_key=?',
                                     (prior['notice_key'],)).fetchone()
                # Repeated A stays quiet; a distinct, host-bound B gets its own
                # inspect command even if no healthy tick separated the runs.
                # Never regenerate a legacy unbound notice merely to bind it.
                if binding is None or occurrence is None or binding[0] == occurrence:
                    return dict(row) if row and row['handed_off_at'] is None else None
            generation = prior['generation'] + 1 if prior else 1
            now = self._now()
            key = f'source:{source}:{generation}' if reason else None
            if reason:
                text = render_notice()
                if (not isinstance(text, str) or not text.strip()
                        or len(text.encode('utf-16-le')) // 2 > 4000
                        or any(ord(c) < 32 and c not in '\n\t' for c in text)):
                    raise ValueError('Source notice must be bounded plain text')
                db.execute('INSERT INTO source_notices VALUES(?,?,?,?,?,NULL)',
                           (key, source, reason, text, now))
                if occurrence is not None:
                    db.execute('INSERT INTO source_notice_occurrences VALUES(?,?)', (key, occurrence))
            db.execute('''INSERT INTO source_health VALUES(?,?,?,?,?) ON CONFLICT(source_id)
                       DO UPDATE SET reason=excluded.reason,generation=excluded.generation,
                       notice_key=excluded.notice_key,observed_at=excluded.observed_at''',
                       (source, reason, generation, key, now))
            return dict(db.execute('SELECT * FROM source_notices WHERE notice_key=?', (key,)).fetchone()) if key else None

    def mark_source_enqueued(self, key):
        with self._db() as db:
            row = db.execute('SELECT * FROM source_notices WHERE notice_key=?', (key,)).fetchone()
            if row is None:
                raise ValueError('Source notice was not reserved')
            if row['handed_off_at'] is None:
                db.execute('UPDATE source_notices SET handed_off_at=? WHERE notice_key=?', (self._now(), key))

    def source_handed_off(self, health):
        """A completion may defer only to an existing durable source notice."""
        occurrence = self._occurrence(health)
        if occurrence is None:
            return False
        source, reason = health.get('source_job_id'), health.get('reason')
        if (not isinstance(source, str) or not re.fullmatch(r'schedule-[0-9a-f]{32}', source)
                or not isinstance(reason, str) or reason not in SOURCE_REASONS):
            return False
        with self._db() as db:
            row = db.execute('''SELECT n.handed_off_at FROM source_health h
                JOIN source_notices n ON n.notice_key=h.notice_key
                JOIN source_notice_occurrences o ON o.notice_key=n.notice_key
                WHERE h.source_id=? AND h.reason=? AND n.source_id=? AND n.reason=?
                AND o.occurrence_id=?''',
                (source, reason, source, reason, occurrence)).fetchone()
            return row is not None and row['handed_off_at'] is not None
