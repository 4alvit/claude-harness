"""Bounded, sequential stdio MCP client for POSIX harness diagnostics.

An observed protocol error invalidates queued responses that have not yet been
returned. Normal EOF, by contrast, preserves complete responses already queued.
"""
import json
import os
import queue
import selectors
import subprocess
import threading
import time

MAX_MESSAGE_BYTES = 1024 * 1024
MAX_PENDING_MESSAGES = 64


class MCPClient:
    def __init__(self, command, timeout=30, stderr=None, env=None):
        self.timeout = timeout
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=stderr if stderr is not None else subprocess.DEVNULL,
                                        bufsize=0, env=env)
        self.messages = queue.Queue(maxsize=MAX_PENDING_MESSAGES)
        self.counter = 0
        self.closed = False
        self.reader_done = threading.Event()
        self._stop_reader = threading.Event()
        self._reader_error = None
        self._reader = threading.Thread(target=self._read, daemon=True, name="mcp-diagnostic-reader")
        self._reader.start()

    def _read(self):
        buffered = bytearray()
        try:
            # readline() can retain unlimited input and cannot be cancelled when
            # an exited server's descendant still holds the stdout pipe open.
            with selectors.DefaultSelector() as selector:
                selector.register(self.process.stdout, selectors.EVENT_READ)
                while not self._stop_reader.is_set():
                    if not selector.select(.1):
                        continue
                    chunk = os.read(self.process.stdout.fileno(), 65536)
                    if not chunk:
                        if buffered:
                            raise ValueError("incomplete JSON line from MCP server")
                        return
                    buffered.extend(chunk)
                    while (end := buffered.find(b"\n")) >= 0:
                        if end > MAX_MESSAGE_BYTES:
                            raise ValueError("MCP response exceeds the message limit")
                        line = bytes(buffered[:end])
                        del buffered[:end + 1]
                        message = json.loads(line.decode("utf-8"))
                        if not isinstance(message, dict):
                            raise ValueError("MCP response must be a JSON object")
                        try:
                            self.messages.put_nowait(message)
                        except queue.Full:
                            raise ValueError("MCP server exceeds the pending message limit") from None
                    if len(buffered) > MAX_MESSAGE_BYTES:
                        raise ValueError("MCP response exceeds the message limit")
        except (OSError, ValueError, RecursionError) as error:
            # Do not include the server's arbitrary output in diagnostics.
            self._reader_error = str(error) if type(error) is ValueError else "Invalid MCP server output"
        finally:
            self.reader_done.set()

    def _send(self, message, *, deadline, method):
        if self.closed:
            raise RuntimeError("MCP client is closed")
        if self._reader_error:
            raise RuntimeError(self._reader_error)
        try:
            descriptor = self.process.stdin.fileno()
            os.set_blocking(descriptor, False)
        except (OSError, ValueError):
            raise RuntimeError("MCP server input is closed") from None
        pending = memoryview((message + "\n").encode("utf-8"))
        with selectors.DefaultSelector() as selector:
            selector.register(descriptor, selectors.EVENT_WRITE)
            while pending:
                if self.closed:
                    raise RuntimeError("MCP client is closed")
                if self._reader_error:
                    raise RuntimeError(self._reader_error)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    # A partial JSON line cannot be followed by another request.
                    # Raw, unbuffered close cannot flush and block again.
                    self.process.stdin.close()
                    raise TimeoutError(method)
                try:
                    written = os.write(descriptor, pending)
                except BlockingIOError:
                    selector.select(min(.1, remaining))
                    continue
                except OSError:
                    raise RuntimeError("MCP server input is closed") from None
                if written == 0:
                    raise RuntimeError("MCP server input is closed")
                pending = pending[written:]

    def request(self, method, params=None):
        deadline = time.monotonic() + self.timeout
        self.counter += 1
        self._send(json.dumps({"jsonrpc": "2.0", "id": self.counter,
                               "method": method, "params": params or {}}), deadline=deadline, method=method)
        while True:
            if self._reader_error:
                raise RuntimeError(self._reader_error)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(method)
            try:
                msg = self.messages.get(timeout=min(.1, remaining))
            except queue.Empty:
                if self._reader_error:
                    raise RuntimeError(self._reader_error) from None
                if self.reader_done.is_set():
                    raise RuntimeError("MCP server output is closed") from None
                continue
            # The reader may have failed while this request waited in get().
            # Do not return a queued success from an already-invalid transport.
            if self._reader_error:
                raise RuntimeError(self._reader_error)
            if msg.get("id") == self.counter:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"]))
                return msg.get("result", {})

    def initialize(self):
        result = self.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                              "clientInfo": {"name": "claude-harness-doctor", "version": "1"}})
        self._send('{"jsonrpc":"2.0","method":"notifications/initialized"}',
                   deadline=time.monotonic() + self.timeout, method="notifications/initialized")
        return result

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            try:
                self.process.stdin.close()
            except (OSError, ValueError):
                pass
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.terminate()
                try:
                    self.process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait()
        finally:
            self._stop_reader.set()
            self._reader.join(timeout=1)
            self.process.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
