"""Bounded, process-owned stdio connection for the optional REA gateway."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import selectors
import signal
import subprocess
import time

MAX_FRAME = 16 * 1024 * 1024
MAX_STDERR = 1024 * 1024


def decode_message(raw):
    def fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate REA protocol field")
            result[key] = value
        return result
    def number(value):
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("Nonfinite REA protocol number")
        return parsed
    return json.loads(raw, object_pairs_hook=fields, parse_float=number,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite REA protocol number")))


class ReaTransport:
    def __init__(self, command, *, cwd, env, stderr_path: Path, timeout=180):
        self.timeout, self.counter, self.closed = timeout, 0, False
        self.buffer, self.stderr_bytes = bytearray(), 0
        self.stderr_truncated = False
        self.stderr = stderr_path.open("xb")
        self.selector = selectors.DefaultSelector()
        try:
            self.process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                            start_new_session=True)
        except BaseException:
            self.stderr.close()
            self.selector.close()
            raise
        for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
            os.set_blocking(stream.fileno(), False)
        self.selector.register(self.process.stdout, selectors.EVENT_READ, "stdout")
        self.selector.register(self.process.stderr, selectors.EVENT_READ, "stderr")

    def _write(self, message, deadline):
        data = json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode() + b"\n"
        if len(data) > MAX_FRAME:
            raise ValueError("REA request exceeds the transport frame limit")
        offset = 0
        while offset < len(data):
            if time.monotonic() >= deadline:
                raise TimeoutError("REA request write timed out; dispatch outcome may be unknown")
            try:
                offset += os.write(self.process.stdin.fileno(), data[offset:])
            except BlockingIOError:
                self._pump(min(deadline, time.monotonic() + .05))

    def _pump(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("REA operation timed out; inspect retained evidence before retrying")
        for key, _ in self.selector.select(min(remaining, .1)):
            chunk = os.read(key.fileobj.fileno(), 65536)
            if not chunk:
                self.selector.unregister(key.fileobj)
                if key.data == "stdout":
                    raise RuntimeError("REA connection closed; dispatch outcome may be unknown")
                continue
            if key.data == "stdout":
                self.buffer.extend(chunk)
                if len(self.buffer) > MAX_FRAME:
                    raise ValueError("REA output exceeds the transport frame limit")
            else:
                available = max(0, MAX_STDERR - self.stderr_bytes)
                self.stderr.write(chunk[:available])
                self.stderr.flush()
                self.stderr_bytes += min(available, len(chunk))
                self.stderr_truncated |= len(chunk) > available

    def request(self, method, params=None):
        if self.closed:
            raise RuntimeError("REA session is closed; no automatic reconnection or replay")
        self.counter += 1
        deadline = time.monotonic() + self.timeout
        try:
            self._write({"jsonrpc": "2.0", "id": self.counter, "method": method, "params": params or {}}, deadline)
            notifications = 0
            while True:
                while b"\n" not in self.buffer:
                    self._pump(deadline)
                line, _, rest = self.buffer.partition(b"\n")
                self.buffer = bytearray(rest)
                message = decode_message(line)
                if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
                    raise ValueError("Invalid REA protocol response")
                if "method" in message:
                    notifications += 1
                    if notifications > 4096:
                        raise ValueError("REA notification limit exceeded")
                    if "id" in message:
                        # No sampling, elicitation, roots or interactive authority
                        # is delegated to the upstream server.
                        self._write({"jsonrpc": "2.0", "id": message["id"], "error": {
                            "code": -32601, "message": "Client requests are not supported"}}, deadline)
                    continue
                if type(message.get("id")) is not int or message["id"] != self.counter:
                    raise ValueError("Unexpected REA response identity")
                if "error" in message:
                    raise RuntimeError("REA protocol error: " + json.dumps(message["error"])[:2048])
                if "result" not in message:
                    raise ValueError("REA response has no result")
                return message["result"]
        except BaseException:
            self.close()
            raise

    def initialize(self):
        try:
            result = self.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                "clientInfo": {"name": "harness-rea-extended", "version": "1"}})
            self._write({"jsonrpc": "2.0", "method": "notifications/initialized"}, time.monotonic() + self.timeout)
            return result
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.closed:
            return
        self.closed = True
        process = self.process
        try:
            process.stdin.close()
            # Keep the leader unreaped until its process group is cleaned. EOF
            # gives REA a chance to release its own analysis/runtime sessions.
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                    break
                time.sleep(.02)
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(process.pid, sig)
                except ProcessLookupError:
                    break
                except PermissionError:
                    rows = subprocess.check_output(["/bin/ps", "-axo", "pgid=,stat="], text=True, timeout=5)
                    if any(int(parts[0]) == process.pid and not parts[1].startswith("Z")
                           for row in rows.splitlines() if len(parts := row.split()) == 2):
                        raise
                    break
                if sig == signal.SIGTERM:
                    time.sleep(.05)
            process.wait(timeout=5)
        finally:
            self.selector.close()
            process.stdout.close()
            process.stderr.close()
            self.stderr.close()
