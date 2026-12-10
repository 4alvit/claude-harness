"""Opt-in quoted media jobs; operator receipts never imply artifact acceptance."""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import runpy
import selectors
import stat
import subprocess
import time
import uuid

from nofollow import open_directory_component

LIMIT = 65536
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,62}\Z")
JOB_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}\Z")
TERMINAL = {"completed", "succeeded", "failed", "canceled", "cancelled"}
REMOTE_STATES = TERMINAL | {"pending", "queued", "processing", "running", "created"}


def encoded(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def parse(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON field")
            result[key] = value
        return result
    try:
        return json.loads(raw, object_pairs_hook=pairs,
                          parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite JSON value")))
    except (UnicodeError, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("Expected bounded JSON output; check the selected CLI contract") from exc


def number(value, label, minimum=0, maximum=1000000):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be a finite number")
    if not minimum <= value <= maximum:
        raise ValueError(f"{label} is outside the supported range")
    return value


def pointer(document, path, *, single_job=False):
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 200:
        raise ValueError("Response pointers must be nonempty JSON pointers of at most 200 characters")
    for part in path[1:].split("/"):
        if re.search(r"~(?![01])", part):
            raise ValueError("Invalid JSON pointer escape")
        key = part.replace("~1", "/").replace("~0", "~")
        try:
            if single_job and isinstance(document, list) and len(document) != 1:
                raise ValueError("Expected exactly one returned job")
            document = document[int(key)] if isinstance(document, list) and key.isdecimal() else document[key]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ValueError("Configured response pointer is missing; recheck the CLI contract") from exc
    return document


def directory(path):
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Use an absolute directory path without traversal or symlinks")
    fd = open_directory_component(path.anchor)
    try:
        for part in path.parts[1:]:
            child = open_directory_component(part, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def read_file(path, limit=LIMIT):
    path = Path(path)
    parent = directory(path.parent)
    try:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                raise ValueError("Expected a bounded regular file")
            raw = stream.read(limit + 1)
            if len(raw) > limit:
                raise ValueError("File grew beyond its size limit")
            return raw
    finally:
        os.close(parent)


def request_spec(value):
    if not isinstance(value, dict) or set(value) != {"model", "prompt", "parameters"}:
        raise ValueError("Request requires exactly model, prompt and parameters")
    if not isinstance(value["model"], str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,79}", value["model"]):
        raise ValueError("Use an explicit model identifier")
    if "auto" in value["model"].split("_"):
        raise ValueError("Automatic model selection is not supported")
    prompt = value["prompt"]
    if (not isinstance(prompt, str) or not 1 <= len(prompt.encode()) <= 8192 or prompt.startswith("@")
            or any(ord(c) < 32 and c not in "\n\t" for c in prompt)):
        raise ValueError("Prompt must be literal text of 1..8192 bytes")
    params = value["parameters"]
    if not isinstance(params, dict) or not set(params) <= {"aspect_ratio", "resolution", "quality", "duration", "seed", "mode", "batch_size"}:
        raise ValueError("Unsupported parameter; file inputs and arbitrary flags are not accepted")
    for key, item in params.items():
        if key == "batch_size":
            if type(item) is not int or item != 1:
                raise ValueError("Only batch_size=1 is supported")
        elif key in {"duration", "seed"}:
            number(item, key, 0 if key == "seed" else .1, 2147483647 if key == "seed" else 600)
        elif not isinstance(item, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_:.-]{0,49}", item):
            raise ValueError("Model parameters must be bounded literal values")
    return value


def cli_identity(path):
    raw = read_file(Path(path), 200 * 1024 * 1024)
    if not os.access(path, os.X_OK):
        raise ValueError("Selected CLI is not executable")
    return hashlib.sha256(raw).hexdigest()


def require_fresh_approval(record):
    current = time.time()
    if (current >= record["approval"]["expires_at"]
            or not 0 <= current - record["quote"]["at"] <= 600):
        raise ValueError("Approval or quote expired; obtain a fresh quote and approval")


@lru_cache(maxsize=1)
def _process_cleanup():
    # Share the runner's bounded, unreaped-leader process-group contract.
    return runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin" / "harness"),
                         run_name="media_process_cleanup")["terminate_group"]


def run_cli(path, args, timeout):
    """Read bounded pipes without retaining or printing provider diagnostics."""
    number(timeout, "timeout", .05, 120)
    if (not callable(getattr(os, "waitid", None))
            or not all(hasattr(os, name) for name in ("WNOWAIT", "P_PID", "WEXITED", "WNOHANG"))):
        raise ValueError("Safe CLI process-group cleanup requires waitid/WNOWAIT support")
    cleanup = _process_cleanup()  # Resolve before creating any owned process.
    environment = {"HOME": os.path.expanduser("~"), "PATH": os.defpath + ":/opt/homebrew/bin:/usr/local/bin",
                   "LANG": "en_US.UTF-8", "NO_COLOR": "1"}
    child = subprocess.Popen([path, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=environment, start_new_session=True)
    output = bytearray()
    total = 0
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selected:
            selected.register(child.stdout, selectors.EVENT_READ)
            selected.register(child.stderr, selectors.EVENT_READ)
            while selected.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError("CLI deadline exceeded; inspect retained job state before retrying")
                for key, _ in selected.select(min(remaining, .1)):
                    chunk = os.read(key.fileobj.fileno(), 8192)
                    if not chunk:
                        selected.unregister(key.fileobj)
                        continue
                    total += len(chunk)
                    if total > LIMIT:
                        raise ValueError("CLI output exceeded 64 KiB; output was discarded")
                    if key.fileobj is child.stdout:
                        output.extend(chunk)
            # Observe exit without reaping: reserve this PID until the final
            # group signal, including when descendants closed their pipes.
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ValueError("CLI deadline exceeded")
                if os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                    break
                time.sleep(min(.025, remaining))
    finally:
        try:
            receipt = cleanup(child, verify=True)
            if (not isinstance(receipt, dict)
                    or any(receipt.get(key) is not True for key in
                           ("cleanup_complete", "owned_group_stopped", "leader_reaped"))
                    or type(child.returncode) is not int):
                raise ValueError("CLI process-group cleanup could not be verified")
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ValueError("CLI process-group cleanup could not be verified") from None
        finally:
            child.stdout.close()
            child.stderr.close()
    if child.returncode:
        raise ValueError(f"CLI failed with exit status {child.returncode}; provider diagnostics were not retained")
    return bytes(output)


class JobStore:
    """Per-project private receipts. Local operators, not worker models, approve."""
    def __init__(self, root, name, *, timeout=30):
        if not NAME.fullmatch(name):
            raise ValueError("Job name must use 1..63 lowercase letters, digits or hyphens")
        number(timeout, "timeout", .05, 120)
        self.root, self.name, self.timeout = Path(root), name, timeout

    @contextmanager
    def locked(self):
        root = directory(self.root)
        private = state = lock = None
        try:
            try:
                os.mkdir(".state", 0o700, dir_fd=root)
            except FileExistsError:
                pass
            private = open_directory_component(".state", dir_fd=root)
            try:
                os.mkdir("higgsfield-jobs", 0o700, dir_fd=private)
            except FileExistsError:
                pass
            state = open_directory_component("higgsfield-jobs", dir_fd=private)
            info = os.fstat(state)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError(".state/higgsfield-jobs must be owned by this user with permissions 0700")
            lock = os.open(".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=state)
            info = os.fstat(lock)
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                    or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError("Invalid media state lock")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("Another media operation is active; try again after it finishes") from exc
            yield state
        finally:
            if lock is not None:
                os.close(lock)
            if state is not None:
                os.close(state)
            if private is not None:
                os.close(private)
            os.close(root)

    def load(self, fd):
        source = os.open(self.name + ".json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(source, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > LIMIT
                    or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600):
                raise ValueError("Invalid retained job file")
            raw = stream.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError("Retained job file exceeds size limit")
        result = parse(raw)
        if not isinstance(result, dict) or result.get("schema") != 1 or result.get("name") != self.name:
            raise ValueError("Invalid retained job schema")
        request_spec(result["request"])
        if result["request_sha256"] != digest(result["request"]):
            raise ValueError("Retained request was changed")
        if result["intent_sha256"] != digest(intent(result)):
            raise ValueError("Retained command, response mapping or account home was changed")
        return result

    def save(self, fd, value):
        raw = encoded(value)
        if len(raw) > LIMIT:
            raise ValueError("Retained job exceeds size limit")
        stage = ".stage-" + uuid.uuid4().hex
        out = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(out, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(stage, self.name + ".json", src_dir_fd=fd, dst_dir_fd=fd)
            os.fsync(fd)
        finally:
            try:
                os.unlink(stage, dir_fd=fd)
            except FileNotFoundError:
                pass

    def call(self, record, args):
        if record["account_home"] != os.path.expanduser("~"):
            raise ValueError("CLI account home changed; prepare a new intent after review")
        if cli_identity(record["cli"]) != record["cli_sha256"]:
            raise ValueError("CLI binary changed; prepare a new intent after review")
        if args[:2] == ["generate", "create"]:
            require_fresh_approval(record)
        return run_cli(record["cli"], args, self.timeout)

    def prepare(self, cli, request, pointers):
        request = request_spec(request)
        if set(pointers) != {"credits", "job", "status_job", "status"}:
            raise ValueError("Specify credits, create-job, status-job and status JSON pointers")
        for value in pointers.values():
            try:
                pointer({}, value)
            except ValueError as exc:
                if str(exc).startswith("Configured"):
                    continue
                raise
        record = {"schema": 1, "name": self.name, "request": request,
                  "request_sha256": digest(request), "cli": str(Path(cli)),
                  "cli_sha256": cli_identity(cli), "pointers": pointers,
                  "status": "prepared", "created_at": time.time(), "live_contract_verified": False,
                  "account_home": os.path.expanduser("~")}
        raw = self.call(record, ["version"])
        version = re.search(rb"\bv?\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?\b", raw)
        if not version:
            raise ValueError("CLI version was not recognizable")
        record["cli_version"] = version.group().decode("ascii")
        record["version_sha256"] = hashlib.sha256(raw).hexdigest()
        record["intent_sha256"] = digest(intent(record))
        with self.locked() as fd:
            try:
                os.stat(self.name + ".json", dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                self.save(fd, record)
            else:
                raise ValueError("Job name already exists; retained intents cannot be overwritten")
        return public(record)

    def arguments(self, record, operation):
        request = record["request"]
        return ["generate", operation, request["model"], "--prompt=" + request["prompt"],
                *["--" + key + "=" + str(value) for key, value in sorted(request["parameters"].items())], "--json"]

    def account(self, record):
        value = parse(self.call(record, ["account", "status", "--json"]))
        if not isinstance(value, dict) or not value:
            raise ValueError("Account status must be a nonempty JSON object")
        return digest(value)

    def quote(self):
        with self.locked() as fd:
            record = self.load(fd)
            if record["status"] not in {"prepared", "quoted", "approved"}:
                raise ValueError("Cannot requote an attempted job; inspect or resume it")
            record["status"] = "prepared"
            record.pop("approval", None)
            self.save(fd, record)
            account = self.account(record)
            raw = self.call(record, self.arguments(record, "cost"))
            credits = number(pointer(parse(raw), record["pointers"]["credits"]), "quoted credits")
            quote = {"credits": credits, "account_sha256": account,
                     "response_sha256": hashlib.sha256(raw).hexdigest(), "at": time.time(),
                     "request_sha256": record["request_sha256"], "intent_sha256": record["intent_sha256"]}
            record.update(status="quoted", quote=quote, quote_sha256=digest(quote))
            record.pop("approval", None)
            self.save(fd, record)
            return public(record)

    def approve(self, request_sha256, quote_sha256, max_credits, expires_in=300):
        number(max_credits, "maximum credits")
        number(expires_in, "approval lifetime", 1, 1800)
        with self.locked() as fd:
            record = self.load(fd)
            if (record["status"] != "quoted" or request_sha256 != record["request_sha256"]
                    or quote_sha256 != record["quote_sha256"]):
                raise ValueError("Approval must match the current quoted request and quote hashes")
            if not 0 <= time.time() - record["quote"]["at"] <= 600:
                raise ValueError("Quote is stale; obtain a fresh quote")
            if record["quote"]["credits"] > max_credits:
                raise ValueError("Quote exceeds the selected credit ceiling")
            record.update(status="approved", approval={"quote_sha256": quote_sha256,
                          "max_credits": max_credits, "expires_at": time.time() + expires_in})
            self.save(fd, record)
            return public(record)

    def submit(self):
        with self.locked() as fd:
            record = self.load(fd)
            if record["status"] != "approved":
                raise ValueError("Only an approved, never-attempted intent may be submitted")
            require_fresh_approval(record)
            if (record["approval"]["quote_sha256"] != digest(record["quote"])
                    or record["quote"]["intent_sha256"] != record["intent_sha256"]
                    or record["quote"]["credits"] > record["approval"]["max_credits"]):
                raise ValueError("Quote changed after approval")
            if self.account(record) != record["quote"]["account_sha256"]:
                raise ValueError("Account, balance or billing context changed; obtain a fresh quote")
            require_fresh_approval(record)
            # Persist BEFORE spawning: later crashes must never authorize replay.
            record.update(status="submission_unknown", attempted_at=time.time())
            self.save(fd, record)
            raw = self.call(record, self.arguments(record, "create"))
            value = parse(raw)
            if isinstance(value, list) and len(value) != 1:
                raise ValueError("Multiple or missing jobs returned; inspect provider account and reconcile")
            identifier = pointer(value, record["pointers"]["job"], single_job=True)
            if not isinstance(identifier, str) or not JOB_ID.fullmatch(identifier):
                raise ValueError("Submission response lacks a valid job ID; reconcile the retained intent")
            record.update(status="submitted", job_id=identifier, submit_response_sha256=hashlib.sha256(raw).hexdigest())
            self.save(fd, record)
            return public(record)

    def reconcile(self, job_id, request_sha256):
        if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
            raise ValueError("Invalid observed job ID")
        with self.locked() as fd:
            record = self.load(fd)
            if record["status"] != "submission_unknown" or request_sha256 != record["request_sha256"]:
                raise ValueError("Only an uncertain submission with its confirmed request hash may be reconciled")
            record.update(status="submitted", job_id=job_id, reconciliation="operator_attested", reconciled_at=time.time())
            self.save(fd, record)
            return public(record)

    def poll(self):
        with self.locked() as fd:
            record = self.load(fd)
            if "job_id" not in record:
                raise ValueError("No retained job ID; reconcile an uncertain submission before polling")
            if record["status"] in TERMINAL:
                return public(record)
            raw = self.call(record, ["generate", "get", record["job_id"], "--json"])
            value = parse(raw)
            if pointer(value, record["pointers"]["status_job"]) != record["job_id"]:
                raise ValueError("Status response belongs to a different job")
            remote = pointer(value, record["pointers"]["status"])
            if not isinstance(remote, str) or remote not in REMOTE_STATES:
                raise ValueError("Unknown remote status; retained job ID remains available for inspection")
            record.update(status=remote, observed_at=time.time(), status_response_sha256=hashlib.sha256(raw).hexdigest())
            self.save(fd, record)
            return public(record)

    def status(self):
        with self.locked() as fd:
            return public(self.load(fd))


def intent(record):
    return {key: record[key] for key in ("request", "pointers", "cli", "cli_sha256", "account_home")}


def public(record):
    """Return receipts, not prompts, credentials, account details or result URLs."""
    fields = ("name", "status", "request_sha256", "quote_sha256", "quote", "approval", "cli_version",
              "cli_sha256", "job_id", "attempted_at", "observed_at", "reconciliation", "live_contract_verified")
    return {**{key: record[key] for key in fields if key in record},
            "artifact_verified": False, "budget_scope": "quoted estimate, not a provider-enforced spending cap"}
