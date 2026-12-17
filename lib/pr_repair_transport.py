"""Credential-free transport for one isolated PR repair worker.

The short-lived bearer token only authorizes this task's input and result.
GitHub credentials and Kubernetes service-account credentials never enter here.
"""
from __future__ import annotations

import argparse
from collections import deque
import hashlib
import http.client
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import signal
import socket
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse

MAX_ARCHIVE = 512 * 1024 * 1024
MAX_EXTRACTED = 2 * 1024 * 1024 * 1024
MAX_FILES = 150000
MAX_RESULT = 4 * 1024 * 1024
MAX_SESSION = 3 * 1024 * 1024
TRANSFER_SECONDS = 180


def validate_link_graph(links):
    """Resolve the complete archive link graph without touching ambient files."""
    targets = {tuple(path.parts): PurePosixPath(target).parts for path, target in links}
    for relative, target in links:
        pending = deque((*relative.parent.parts, *PurePosixPath(target).parts))
        resolved, followed = [], 0
        while pending:
            part = pending.popleft()
            if part in ("", "."):
                continue
            if part == "..":
                if not resolved:
                    raise ValueError("Source symlink graph escapes checkout")
                resolved.pop()
                continue
            candidate = tuple((*resolved, part))
            if candidate in targets:
                followed += 1
                if followed > 40:
                    raise ValueError("Source symlink graph cycles or exceeds depth")
                pending.extendleft(reversed(targets[candidate]))
            else:
                resolved.append(part)


def extract_source(archive, destination):
    """Extract an owned archive without archive links or path traversal writes.

    Safe relative symlinks are created last. No member may traverse any symlink;
    hardlinks, devices, duplicate paths and escaping link destinations fail.
    """
    destination = Path(destination)
    destination.mkdir(mode=0o700, exist_ok=False)
    with tarfile.open(archive, "r:gz") as source:
        entries = []
        size = 0
        for member in source:
            # Validate before the iterator advances: advancing a compressed TAR
            # can traverse the preceding member's body to find the next header.
            if not (member.isfile() or member.isdir() or member.issym()):
                raise ValueError("Unsupported archive member")
            size += member.size
            if member.size < 0 or size > MAX_EXTRACTED:
                raise ValueError("Extracted source exceeds limit")
            if not member.isfile() and member.size:
                raise ValueError("Non-file archive member has a payload")
            entries.append(member)
            if len(entries) > MAX_FILES:
                raise ValueError("Source archive entry limit")
        if not entries or len(entries) > MAX_FILES:
            raise ValueError("Source archive entry limit")
        names, root, links, planned = set(), None, [], []
        for member in entries:
            raw = member.name.rstrip("/")
            path = PurePosixPath(raw)
            if path.is_absolute() or ".." in path.parts or "\\" in raw or not path.parts:
                raise ValueError("Unsafe archive path")
            if root is None:
                root = path.parts[0]
            if path.parts[0] != root:
                raise ValueError("Archive must have one source root")
            if len(path.parts) == 1:
                if not member.isdir():
                    raise ValueError("Archive root must be a directory")
                continue
            relative = PurePosixPath(*path.parts[1:])
            if relative in names or ".git" in relative.parts:
                raise ValueError("Duplicate or Git-control archive path")
            names.add(relative)
            if member.issym():
                target = PurePosixPath(member.linkname)
                if not member.linkname or target.is_absolute() or "\\" in member.linkname:
                    raise ValueError("Unsafe source symlink")
                links.append((relative, member.linkname))
            planned.append((relative, member))
        link_paths = {item[0] for item in links}
        for relative, _ in planned:
            if any(parent in link_paths for parent in relative.parents):
                raise ValueError("Archive member descends through symlink")
        validate_link_graph(links)
        for relative, member in planned:
            output = destination / relative
            if member.isdir():
                output.mkdir(parents=True, exist_ok=True, mode=0o755)
            elif member.isfile():
                output.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
                stream = source.extractfile(member)
                if stream is None:
                    raise ValueError("Missing archive payload")
                with stream, output.open("xb") as sink:
                    remaining = member.size
                    while remaining:
                        chunk = stream.read(min(1024 * 1024, remaining))
                        if not chunk:
                            raise ValueError("Truncated archive payload")
                        sink.write(chunk)
                        remaining -= len(chunk)
                output.chmod(0o755 if member.mode & 0o111 else 0o644)
        for relative, target in links:
            output = destination / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            output.symlink_to(target)
    return {"files": len(planned), "bytes": size}


class Broker:
    def __init__(self, url, task_id, token):
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("Invalid private broker URL")
        if len(task_id) != 32 or any(c not in "0123456789abcdef" for c in task_id):
            raise ValueError("Invalid task identity")
        self.url, self.task_id, self.token = url.rstrip("/"), task_id, token
        self.parsed = parsed

    def transfer(self, resource, *, output=None, payload=None):
        if resource not in {"input", "source", "result", "session"}:
            raise ValueError("Invalid broker resource")
        if resource == "session" and payload is None:
            raise ValueError("Session upload requires a payload")
        cap = MAX_ARCHIVE if resource == "source" else MAX_SESSION if resource == "session" else MAX_RESULT
        if (payload is not None and (resource not in {"result", "session"} or not isinstance(payload, bytes)
                                     or not 0 < len(payload) <= cap)):
            raise ValueError("Invalid broker request payload")
        deadline = time.monotonic() + TRANSFER_SECONDS
        connection_type = http.client.HTTPSConnection if self.parsed.scheme == "https" else http.client.HTTPConnection
        connection = connection_type(self.parsed.hostname, self.parsed.port,
                                     timeout=min(60, TRANSFER_SECONDS))
        watchdog = response = None
        try:
            # DNS resolution remains an OS call bounded externally by the Job.
            # Once connected, retain this actual socket rather than a reusable
            # numeric fd. Its watchdog bounds headers, uploads and slow reads.
            connection.connect()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Broker connect exhausted transfer deadline")
            owned_socket = connection.sock

            def interrupt_transfer():
                try:
                    owned_socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            watchdog = threading.Timer(remaining, interrupt_transfer)
            watchdog.daemon = True
            watchdog.start()
            path = self.parsed.path.rstrip("/") + f"/tasks/{self.task_id}/{resource}"
            connection.request("POST" if payload is not None else "GET", path, body=payload,
                headers={"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
            response = connection.getresponse()
            if response.status != 200:
                # http.client follows neither redirects nor environment proxies.
                raise urllib.error.HTTPError(self.url + path, response.status,
                                             "Broker request rejected", response.headers, None)
            lengths = response.headers.get_all("Content-Length", [])
            if (len(lengths) != 1 or not lengths[0].isascii() or not lengths[0].isdigit()
                    or response.headers.get("Transfer-Encoding") or int(lengths[0]) > cap):
                raise ValueError("Invalid broker response framing")
            expected = int(lengths[0])
            total, digest, chunks = 0, hashlib.sha256(), []
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Broker transfer deadline")
                chunk = response.read(min(1024 * 1024, cap + 1 - total))
                if time.monotonic() >= deadline:
                    raise TimeoutError("Broker transfer deadline")
                if not chunk:
                    break
                total += len(chunk)
                if total > cap:
                    raise ValueError("Broker response exceeded limit")
                digest.update(chunk)
                if output:
                    output.write(chunk)
                else:
                    chunks.append(chunk)
            if total != expected:
                raise ValueError("Truncated broker response")
            return digest.hexdigest() if output else b"".join(chunks)
        finally:
            if watchdog is not None:
                watchdog.cancel()
                watchdog.join(timeout=1)
            if response is not None:
                response.close()
            connection.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--broker", required=True)
    parser.add_argument("--task-id", required=True)
    args = parser.parse_args(argv)
    os.umask(0o077)
    token = os.environ.pop("HARNESS_TASK_TOKEN")
    if any(os.environ.get(key) for key in ("GH_TOKEN", "GITHUB_TOKEN", "BOT_PAT")):
        raise ValueError("Publishing credentials must not be present in a worker")
    broker = Broker(args.broker, args.task_id, token)
    task = json.loads(broker.transfer("input"))
    if task.get("task_id") != args.task_id:
        raise ValueError("Input task identity mismatch")
    with tempfile.TemporaryDirectory(prefix="pr-repair-") as temporary:
        root = Path(temporary)
        archive = root / "source.tar.gz"
        with archive.open("xb") as stream:
            digest = broker.transfer("source", output=stream)
        if digest != task["source_archive_sha256"]:
            raise ValueError("Source archive digest mismatch")
        extract_source(archive, root / "source")
        task["source_root"] = str(root / "source")
        job_input, job_output = root / "input.json", root / "result.json"
        job_input.write_text(json.dumps(task))
        command = [sys.executable, str(Path(__file__).with_name("pr_repair_worker.py")),
                   "--input", str(job_input), "--output", str(job_output)]
        # The worker owns bounded child process groups and its persisted deadline.
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)
        try:
            returncode = child.wait(timeout=task["timeout_seconds"] + 30)
        finally:
            if child.returncode is None:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                child.wait(timeout=4)
        if not job_output.is_file() or job_output.is_symlink() or job_output.stat().st_size > MAX_RESULT:
            raise ValueError("Worker did not return a bounded regular result")
        payload = job_output.read_bytes()
        record = json.loads(payload)
        if record.get("task_id") != args.task_id or record.get("base_sha") != task["base_sha"]:
            raise ValueError("Worker result identity mismatch")
        session_path = job_output.with_name("session.json")
        try:
            if (session_path.is_file() and not session_path.is_symlink()
                    and 0 < session_path.stat().st_size <= MAX_SESSION):
                session_payload = session_path.read_bytes()
                session_record = json.loads(session_payload)
                if (isinstance(session_record, dict)
                        and session_record.get("task_id") == args.task_id
                        and session_record.get("base_sha") == task["base_sha"]):
                    try:
                        broker.transfer("session", payload=session_payload)
                    except (OSError, ValueError, TimeoutError, urllib.error.URLError, http.client.HTTPException):
                        pass
        except (OSError, ValueError, TimeoutError, RecursionError, http.client.HTTPException):
            pass
        broker.transfer("result", payload=payload)
        return returncode


if __name__ == "__main__":
    raise SystemExit(main())
