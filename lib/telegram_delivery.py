"""Private, durable Telegram notifications; uncertain sends are never replayed."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import ssl
import stat
import subprocess
import sys
import time

MAX_TEXT_UNITS = 4000
MAX_RESPONSE_BYTES = 256 * 1024
MAX_ATTEMPTS = 5
MAX_RECIPIENTS = 10


class DeliveryError(ValueError):
    """Messages must be safe to display; never include an underlying HTTP error."""


def _private_read(path, limit):
    try:
        # --config and --text-file are the operator's own flags; the reader is O_NOFOLLOW and requires an
        # owned, private regular file.
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # NOSONAR
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise DeliveryError("Telegram inputs must be user-owned private regular files (mode 600)")
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise DeliveryError("Telegram input exceeds its byte limit")
        return raw
    except OSError:
        raise DeliveryError("Cannot read the private Telegram input") from None


def _private_dir(path):
    path = Path(path)
    # The state directory comes from the same operator-supplied flag; it is created 0700 and re-checked
    # for ownership and mode immediately below.
    path.mkdir(mode=0o700, parents=True, exist_ok=True)  # NOSONAR
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise DeliveryError("Telegram state/config directory must be private (mode 700)")
    return path


def _private_file(path):
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            os.close(fd)
            raise DeliveryError("Telegram state files must be private regular files")
        return fd
    except OSError:
        raise DeliveryError("Cannot open the private Telegram state") from None


def _validate_chat_id(chat_id):
    if not isinstance(chat_id, str) or not re.fullmatch(r"[1-9][0-9]{0,15}", chat_id) or int(chat_id) >= 2**52:
        raise DeliveryError("Telegram chat_id must be the confirmed positive ID of your private chat")
    return chat_id


def _chat_ids(config):
    return [config["chat_id"]] if config["version"] == 1 else config["chat_ids"]


def _destination(chat_id):
    return hashlib.sha256(_validate_chat_id(chat_id).encode()).hexdigest()


def _validate_config(value):
    if not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] not in {1, 2}:
        raise DeliveryError("Invalid Telegram config version")
    recipient_field = "chat_id" if value["version"] == 1 else "chat_ids"
    if set(value) != {"version", "enabled", "token_file", recipient_field}:
        raise DeliveryError("Telegram config requires version, enabled, token_file and its recipient field only")
    if type(value["enabled"]) is not bool:
        raise DeliveryError("Invalid Telegram config version/enabled")
    if not isinstance(value["token_file"], str) or not Path(value["token_file"]).is_absolute():
        raise DeliveryError("Telegram token_file must be an absolute private file path")
    chat_ids = _chat_ids(value)
    if not isinstance(chat_ids, list) or not 1 <= len(chat_ids) <= MAX_RECIPIENTS:
        raise DeliveryError("Telegram config requires 1–10 private chat IDs")
    for chat_id in chat_ids:
        _validate_chat_id(chat_id)
    if len(set(chat_ids)) != len(chat_ids):
        raise DeliveryError("Telegram recipients must be distinct")
    return value


def load_config(path):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise DeliveryError("Duplicate Telegram configuration field")
            value[key] = item
        return value
    try:
        value = json.loads(_private_read(path, 8192), object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError):
        raise DeliveryError("Invalid private Telegram configuration JSON") from None
    return _validate_config(value)


def configure(path, token_file, chat_id=None, enabled=True, *, chat_ids=None):
    """Explicit host operation. Store a token reference, never its contents."""
    if chat_ids is not None and chat_id is not None:
        raise DeliveryError("Choose chat_id or chat_ids, not both")
    value = {"enabled": enabled, "token_file": str(token_file)}
    if chat_ids is None:
        value.update(version=1, chat_id=str(chat_id))
    else:
        value.update(version=2, chat_ids=chat_ids)
    _validate_config(value)
    _token(value)
    path = Path(path)
    _private_dir(path.parent)
    if path.exists() or path.is_symlink():
        _private_read(path, 8192)
    temporary = path.with_name(path.name + ".new-" + str(os.getpid()))
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(value, stream, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)  # NOSONAR
    finally:
        temporary.unlink(missing_ok=True)
    return {"configured": True, "enabled": enabled, "destination": "private_chat",
            "recipient_count": len(_chat_ids(value))}


def _token(config):
    try:
        token = _private_read(config["token_file"], 256).decode("ascii").strip()
    except UnicodeError:
        raise DeliveryError("Invalid Telegram token file") from None
    if not re.fullmatch(r"[0-9]{5,16}:[A-Za-z0-9_-]{20,200}", token):
        raise DeliveryError("Invalid Telegram token file")
    return token


def _send_http(token, payload, timeout):
    """Fixed origin, verified TLS, no redirects/proxy, no secret in returned errors."""
    context = ssl.create_default_context()
    connection = http.client.HTTPSConnection("api.telegram.org", timeout=timeout, context=context)
    try:
        connection.request("POST", "/bot" + token + "/sendMessage",
                           body=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            return 0, {}
        try:
            value = json.loads(raw)
        except (UnicodeError, json.JSONDecodeError):
            value = {}
        return response.status, value if isinstance(value, dict) else {}
    except (OSError, http.client.HTTPException):
        return 0, {}
    finally:
        connection.close()


def _send(token, payload, timeout):
    # Isolate DNS/TLS/response reads behind an overall deadline. Tokens travel
    # over private stdin, never a process argument or an environment variable.
    try:
        completed = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "_send"],
                                   input=json.dumps([token, payload, timeout]), text=True,
                                   capture_output=True, timeout=timeout, check=False)
        result = json.loads(completed.stdout)
        if completed.returncode == 0 and isinstance(result, list) and len(result) == 2:
            return result
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return 0, {}


def _classify(status, response, chat_id):
    result = response.get("result")
    if status == 200 and response.get("ok") is True and isinstance(result, dict):
        message_id, chat = result.get("message_id"), result.get("chat")
        if (type(message_id) is int and message_id > 0 and isinstance(chat, dict)
                and str(chat.get("id")) == chat_id and chat.get("type") == "private"):
            return "sent", "telegram_acknowledged", message_id, 0
        return "uncertain", "invalid_acknowledgement", None, 0
    error_code = response.get("error_code")
    if status == 429 and response.get("ok") is False and error_code == 429:
        params = response.get("parameters")
        delay = params.get("retry_after") if isinstance(params, dict) else None
        if type(delay) is int and 1 <= delay <= 86400:
            return "retry_wait", "telegram_rate_limited", None, delay
        return "failed", "invalid_rate_limit_receipt", None, 0
    if 400 <= status < 500 and response.get("ok") is False and error_code == status:
        return "failed", "telegram_rejected_" + str(status), None, 0
    # A timeout, gateway error or malformed success may follow delivery.
    return "uncertain", "delivery_not_confirmed", None, 0


class TelegramOutbox:
    _SCHEMA = """
        CREATE TABLE IF NOT EXISTS notifications (
            key TEXT NOT NULL, text TEXT NOT NULL, digest TEXT NOT NULL,
            destination TEXT NOT NULL, state TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, next_due REAL NOT NULL,
            message_id INTEGER, reason TEXT, created REAL NOT NULL, updated REAL NOT NULL,
            PRIMARY KEY(key,destination));
        CREATE TABLE IF NOT EXISTS delivery_events (
            id INTEGER PRIMARY KEY, key TEXT NOT NULL, destination TEXT NOT NULL,
            at REAL NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS delivery_limits (
            name TEXT PRIMARY KEY, blocked_until REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS delivery_supersessions (
            key TEXT NOT NULL, destination TEXT NOT NULL, replacement_key TEXT NOT NULL,
            replacement_message_id INTEGER NOT NULL, at REAL NOT NULL,
            PRIMARY KEY(key,destination));
        INSERT OR IGNORE INTO delivery_limits VALUES('outbox', 0);
    """

    def __init__(self, state_dir, config_path, *, transport=None, clock=None, timeout=15):
        self.root = _private_dir(state_dir)
        self.config_path = Path(config_path)
        self.transport = transport or _send
        self.clock = clock or time.time
        if type(timeout) not in (int, float) or not 1 <= timeout <= 30:
            raise DeliveryError("Telegram network timeout must be 1–30 seconds")
        self.timeout = timeout
        self.db_path = self.root / "outbox.sqlite3"
        os.close(_private_file(self.db_path))
        with self._locked() as db:
            self._initialize(db)
            # The lock covers network sends. Its release after process death means
            # any retained sending intent lost its acknowledgement.
            rows = db.execute("SELECT key,destination FROM notifications WHERE state='sending'").fetchall()
            for row in rows:
                self._update(db, row["key"], row["destination"], "uncertain", "interrupted_send")

    def _initialize(self, db):
        if db.execute("PRAGMA user_version").fetchone()[0] > 2:
            raise DeliveryError("Telegram outbox schema is newer than this client")
        columns = db.execute("PRAGMA table_info(notifications)").fetchall()
        legacy = columns and next(row["pk"] for row in columns if row["name"] == "destination") == 0
        if legacy:
            # The original destination fingerprints remain valid. Copy every
            # receipt and event in one transaction, before any network activity.
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS delivery_supersessions (
                    key TEXT PRIMARY KEY, replacement_key TEXT NOT NULL,
                    replacement_message_id INTEGER NOT NULL, at REAL NOT NULL);
                ALTER TABLE notifications RENAME TO notifications_legacy;
                ALTER TABLE delivery_events RENAME TO delivery_events_legacy;
                ALTER TABLE delivery_supersessions RENAME TO delivery_supersessions_legacy;
            """ + self._SCHEMA + """
                INSERT INTO notifications SELECT * FROM notifications_legacy;
                INSERT INTO delivery_events
                    SELECT e.id,e.key,n.destination,e.at,e.state,e.reason
                    FROM delivery_events_legacy e LEFT JOIN notifications_legacy n ON n.key=e.key;
                INSERT INTO delivery_supersessions
                    SELECT s.key,n.destination,s.replacement_key,s.replacement_message_id,s.at
                    FROM delivery_supersessions_legacy s LEFT JOIN notifications_legacy n ON n.key=s.key;
                DROP TABLE notifications_legacy;
                DROP TABLE delivery_events_legacy;
                DROP TABLE delivery_supersessions_legacy;
                PRAGMA user_version=2;
            """)
        else:
            db.executescript("BEGIN IMMEDIATE;" + self._SCHEMA + "PRAGMA user_version=2;")

    @contextmanager
    def _locked(self):
        fd = _private_file(self.root / "delivery.lock")
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise DeliveryError("Telegram delivery is busy; try the same operation later") from None
            db = sqlite3.connect(self.db_path, timeout=5)
            db.row_factory = sqlite3.Row
            try:
                yield db
                db.commit()
            finally:
                db.close()
        finally:
            os.close(fd)

    def _update(self, db, key, destination, state, reason, *, message_id=None, next_due=None):
        now = self.clock()
        db.execute("UPDATE notifications SET state=?,reason=?,message_id=?,next_due=?,updated=? WHERE key=? AND destination=?",
                   (state, reason, message_id, next_due if next_due is not None else now, now, key, destination))
        db.execute("INSERT INTO delivery_events(key,destination,at,state,reason) VALUES(?,?,?,?,?)",
                   (key, destination, now, state, reason))

    @staticmethod
    def _receipt(row):
        result = {name: row[name] for name in ("key", "destination", "state", "attempts", "next_due", "message_id", "reason")}
        if "replacement_key" in row.keys() and row["replacement_key"] is not None:
            result["replacement_key"] = row["replacement_key"]
            result["replacement_message_id"] = row["replacement_message_id"]
        return result

    @classmethod
    def _result(cls, rows):
        receipts = [cls._receipt(row) for row in rows]
        if len(receipts) == 1:
            return receipts[0]
        states = {row["state"] for row in receipts}
        return {"key": receipts[0]["key"], "state": next(iter(states)) if len(states) == 1 else "mixed",
                "deliveries": receipts}

    def enqueue(self, key, text):
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,160}", key):
            raise DeliveryError("Notification key must be a stable bounded host identifier")
        try:
            valid_text = (isinstance(text, str) and bool(text.strip())
                          and len(text.encode("utf-16-le")) // 2 <= MAX_TEXT_UNITS
                          and not any(ord(c) < 32 and c not in "\n\t" for c in text))
        except UnicodeError:
            valid_text = False
        if not valid_text:
            raise DeliveryError("Notification text must be 1–4000 UTF-16 units of plain text")
        config = load_config(self.config_path)
        digest = hashlib.sha256(text.encode()).hexdigest()
        destinations = {_destination(chat_id) for chat_id in _chat_ids(config)}
        with self._locked() as db:
            rows = db.execute("SELECT * FROM notifications WHERE key=? ORDER BY destination", (key,)).fetchall()
            if rows and (any(row["digest"] != digest for row in rows)
                         or not destinations.intersection(row["destination"] for row in rows)):
                raise DeliveryError("Notification key already belongs to different content or destination")
            if not rows:
                now = self.clock()
                for destination in sorted(destinations):
                    db.execute("INSERT INTO notifications(key,text,digest,destination,state,next_due,created,updated) "
                               "VALUES(?,?,?,?,?,?,?,?)", (key, text, digest, destination, "pending", now, now, now))
                    db.execute("INSERT INTO delivery_events(key,destination,at,state,reason) VALUES(?,?,?,?,?)",
                               (key, destination, now, "pending", "host_enqueued"))
                rows = db.execute("SELECT * FROM notifications WHERE key=? ORDER BY destination", (key,)).fetchall()
            # The first enqueue freezes the recipients. A retry after a config
            # change must never silently send historical content to a new chat.
            return self._result(rows)

    def flush(self, limit=5, *, key=None, chat_id=None):
        if type(limit) is not int or not 1 <= limit <= 20:
            raise DeliveryError("Delivery batch limit must be 1–20")
        selected = _destination(chat_id) if chat_id is not None else None
        config = load_config(self.config_path)
        if not config["enabled"]:
            return []
        token = _token(config)
        destinations = {_destination(chat_id): chat_id for chat_id in _chat_ids(config)}
        receipts = []
        with self._locked() as db:
            blocked_until = db.execute("SELECT blocked_until FROM delivery_limits WHERE name='outbox'").fetchone()[0]
            if blocked_until > self.clock():
                return []
            query = "SELECT * FROM notifications WHERE state IN ('pending','retry_wait') AND next_due<=?"
            params = [self.clock()]
            if key is not None:
                query += " AND key=?"
                params.append(key)
            if selected is not None:
                query += " AND destination=?"
                params.append(selected)
            rows = db.execute(query + " ORDER BY created,key,destination LIMIT ?", (*params, limit)).fetchall()
            for row in rows:
                key = row["key"]
                destination = row["destination"]
                rate_limited = False
                if destination not in destinations:
                    self._update(db, key, destination, "failed", "destination_changed")
                elif row["attempts"] >= MAX_ATTEMPTS:
                    self._update(db, key, destination, "failed", "attempt_budget_exhausted")
                else:
                    self._update(db, key, destination, "sending", "send_reserved")
                    db.execute("UPDATE notifications SET attempts=attempts+1 WHERE key=? AND destination=?", (key, destination))
                    db.commit()  # Durable intent before the external side effect.
                    recipient = destinations[destination]
                    payload = {"chat_id": recipient, "text": row["text"],
                               "link_preview_options": {"is_disabled": True}, "allow_paid_broadcast": False}
                    try:
                        status, response = self.transport(token, payload, self.timeout)
                        outcome, reason, message_id, delay = _classify(status, response, recipient)
                    except Exception:
                        outcome, reason, message_id, delay = "uncertain", "delivery_not_confirmed", None, 0
                    if outcome == "retry_wait":
                        rate_limited = True
                        # Flood control applies to the bot/chat, not just one
                        # queued message. Persist it before the next flush.
                        db.execute("UPDATE delivery_limits SET blocked_until=MAX(blocked_until,?) WHERE name='outbox'",
                                   (self.clock() + delay,))
                    if outcome == "retry_wait" and row["attempts"] + 1 >= MAX_ATTEMPTS:
                        outcome, reason, delay = "failed", "attempt_budget_exhausted", 0
                    self._update(db, key, destination, outcome, reason, message_id=message_id, next_due=self.clock() + delay)
                db.commit()
                receipts.append(self._receipt(db.execute("SELECT * FROM notifications WHERE key=? AND destination=?", (key, destination)).fetchone()))
                if rate_limited or receipts[-1]["state"] == "uncertain":
                    break  # Respect account throttling; do not amplify ambiguous failure.
        return receipts

    def list(self, limit=20):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise DeliveryError("Notification list limit must be 1–100")
        with self._locked() as db:
            return [self._receipt(row) for row in db.execute(
                "SELECT n.*,s.replacement_key,s.replacement_message_id FROM notifications n "
                "LEFT JOIN delivery_supersessions s ON n.key=s.key AND n.destination=s.destination "
                "ORDER BY n.created DESC,n.key,n.destination LIMIT ?", (limit,))]

    def get(self, key, *, chat_id=None):
        destination = _destination(chat_id) if chat_id is not None else None
        with self._locked() as db:
            return [self._receipt(row) for row in db.execute(
                "SELECT n.*,s.replacement_key,s.replacement_message_id FROM notifications n "
                "LEFT JOIN delivery_supersessions s ON n.key=s.key AND n.destination=s.destination "
                "WHERE n.key=? AND (? IS NULL OR n.destination=?) ORDER BY n.destination",
                (key, destination, destination))]

    @staticmethod
    def _select_recipient(db, key, chat_id):
        destination = _destination(chat_id) if chat_id is not None else None
        rows = db.execute("SELECT * FROM notifications WHERE key=? AND (? IS NULL OR destination=?)",
                          (key, destination, destination)).fetchall()
        if len(rows) != 1:
            raise DeliveryError("Select an existing notification recipient with chat_id")
        return rows[0]

    def supersede(self, keys, replacement_key, *, chat_id=None):
        """Resolve ambiguous notices with an acknowledged summary, never replay them.

        This records an operator decision about the replacement's content. It
        does not assert that the original notices were or were not delivered.
        """
        if (not isinstance(keys, list) or not 1 <= len(keys) <= 100
                or any(not isinstance(key, str) for key in keys)
                or not isinstance(replacement_key, str)
                or len(set(keys)) != len(keys) or replacement_key in keys):
            raise DeliveryError("Supersession requires 1–100 distinct original keys and a separate replacement")
        with self._locked() as db:
            replacement = self._select_recipient(db, replacement_key, chat_id)
            destination = replacement["destination"]
            if (replacement is None or replacement["state"] != "sent"
                    or replacement["reason"] != "telegram_acknowledged"
                    or type(replacement["message_id"]) is not int or replacement["message_id"] < 1):
                raise DeliveryError("Replacement summary needs an actual Telegram acknowledgement")
            rows = []
            for key in keys:
                row = db.execute("SELECT n.*,s.replacement_key,s.replacement_message_id FROM notifications n "
                                 "LEFT JOIN delivery_supersessions s ON n.key=s.key AND n.destination=s.destination "
                                 "WHERE n.key=? AND n.destination=?", (key, destination)).fetchone()
                if row is None or row["destination"] != replacement["destination"]:
                    raise DeliveryError("Original and replacement notices must exist for the same destination")
                if row["state"] == "superseded" and row["replacement_key"] == replacement_key:
                    rows.append(row)
                    continue
                if row["state"] not in {"uncertain", "failed"}:
                    raise DeliveryError("Only failed or uncertain notices can be superseded")
                rows.append(row)
            for row in rows:
                if row["state"] != "superseded":
                    db.execute("INSERT INTO delivery_supersessions VALUES(?,?,?,?,?)",
                               (row["key"], destination, replacement_key, replacement["message_id"], self.clock()))
                    self._update(db, row["key"], destination, "superseded", "operator_replaced_with_acknowledged_summary")
            return [self._receipt(row) for row in db.execute(
                "SELECT n.*,s.replacement_key,s.replacement_message_id FROM notifications n "
                "JOIN delivery_supersessions s ON n.key=s.key AND n.destination=s.destination "
                "WHERE s.replacement_key=? AND n.destination=? ORDER BY n.key",
                (replacement_key, destination)) if row["key"] in keys]

    def reconcile(self, key, decision, message_id=None, *, chat_id=None):
        if decision not in {"retry", "mark_sent", "abandon"}:
            raise DeliveryError("Unknown notification reconciliation decision")
        if decision == "mark_sent" and (type(message_id) is not int or message_id < 1):
            raise DeliveryError("Marking delivery requires the observed Telegram message_id")
        with self._locked() as db:
            row = self._select_recipient(db, key, chat_id)
            destination = row["destination"]
            if row is None or row["state"] not in {"uncertain", "failed"}:
                raise DeliveryError("Only failed or uncertain notifications can be reconciled")
            if decision == "retry" and row["attempts"] >= MAX_ATTEMPTS:
                raise DeliveryError("Notification attempt budget is exhausted")
            state = {"retry": "pending", "mark_sent": "sent", "abandon": "abandoned"}[decision]
            self._update(db, key, destination, state, "operator_" + decision, message_id=message_id)
            return self._receipt(db.execute("SELECT * FROM notifications WHERE key=? AND destination=?", (key, destination)).fetchone())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--state-dir", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    configure_parser = commands.add_parser("configure")
    configure_parser.add_argument("--token-file", required=True)
    configure_parser.add_argument("--chat-id", action="append", required=True,
                                  help="Confirmed private chat ID; repeat for additional recipients")
    configure_parser.add_argument("--disabled", action="store_true")
    enqueue_parser = commands.add_parser("enqueue")
    enqueue_parser.add_argument("--key", required=True)
    enqueue_parser.add_argument("--text-file", required=True)
    commands.add_parser("status")
    flush_parser = commands.add_parser("flush")
    flush_parser.add_argument("--limit", type=int, default=5)
    flush_parser.add_argument("--key")
    flush_parser.add_argument("--chat-id", help="Send only pending receipts for this private chat")
    test_parser = commands.add_parser("test", help="Explicitly send one synthetic test notification")
    test_parser.add_argument("--key", required=True, help="Reuse the same key when checking uncertain delivery")
    reconcile_parser = commands.add_parser("reconcile")
    reconcile_parser.add_argument("key")
    reconcile_parser.add_argument("--decision", required=True, choices=["retry", "mark_sent", "abandon"])
    reconcile_parser.add_argument("--message-id", type=int)
    reconcile_parser.add_argument("--chat-id", help="Required when the notification has multiple recipients")
    supersede_parser = commands.add_parser("supersede", help="Resolve ambiguous notices with an already delivered summary")
    supersede_parser.add_argument("keys", nargs="+")
    supersede_parser.add_argument("--replacement-key", required=True)
    supersede_parser.add_argument("--chat-id", help="Required when the replacement has multiple recipients")
    args = parser.parse_args(argv)
    if os.environ.get("HARNESS_RUN_DIR") or os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"):
        parser.error("Delegated workers cannot administer host Telegram delivery")
    try:
        if args.command == "configure":
            recipients = {"chat_id": args.chat_id[0]} if len(args.chat_id) == 1 else {"chat_ids": args.chat_id}
            result = configure(args.config, args.token_file, enabled=not args.disabled, **recipients)
        else:
            outbox = TelegramOutbox(args.state_dir, args.config)
            if args.command == "enqueue":
                result = outbox.enqueue(args.key, _private_read(args.text_file, 16000).decode("utf-8"))
            elif args.command == "status":
                config = load_config(args.config)
                result = {"configured": True, "enabled": config["enabled"], "destination": "private_chat",
                          "recipient_count": len(_chat_ids(config)),
                          "notifications": outbox.list()}
            elif args.command == "flush":
                result = outbox.flush(args.limit, key=args.key, chat_id=args.chat_id)
            elif args.command == "supersede":
                result = outbox.supersede(args.keys, args.replacement_key, chat_id=args.chat_id)
            elif args.command == "test":
                outbox.enqueue(args.key, "claude-harness: Telegram delivery test. No project data is included.")
                expected = {_destination(chat_id) for chat_id in _chat_ids(load_config(args.config))}
                if {row["destination"] for row in outbox.get(args.key)} != expected:
                    raise DeliveryError("This test key belongs to a different recipient snapshot; choose a new test key")
                outbox.flush(MAX_RECIPIENTS, key=args.key)
                result = outbox._result(outbox.get(args.key))
            else:
                result = outbox.reconcile(args.key, args.decision, args.message_id, chat_id=args.chat_id)
        print(json.dumps(result, indent=2))
        if args.command == "test" and result["state"] != "sent":
            return 2
        if args.command == "flush" and any(row["state"] in {"failed", "uncertain"} for row in result):
            return 2
        return 0
    except (DeliveryError, UnicodeError, sqlite3.Error, OSError):
        # No traceback or raw network/SQLite exception may include the token URL.
        print("Telegram operation failed; check private file permissions, configuration and retained delivery state.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if sys.argv[1:] == ["_send"]:
        if os.environ.get("HARNESS_RUN_DIR") or os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"):
            print("[0,{}]")
            raise SystemExit(2)
        try:
            request = json.loads(sys.stdin.read(32768))
            print(json.dumps(_send_http(*request)))
        except Exception:
            print("[0,{}]")
        raise SystemExit(0)
    raise SystemExit(main())
