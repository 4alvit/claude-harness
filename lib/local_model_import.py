"""Explicit, pinned GGUF import and reversible local model selection.

The caller holds the local lifecycle lock. No import-time filesystem or network
work occurs; a model name or filename cannot authorize arbitrary weights.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time

if __package__:
    from . import local_model_runtime as runtime
else:
    import local_model_runtime as runtime

IMPORT_TIMEOUT_SECONDS = 1800
MAX_METADATA_BYTES = 32 * 1024 * 1024


class _Progress:
    def __init__(self):
        self.started = time.monotonic()
        self.stage = "staging local weights"
        self.completed = 0
        self.stop = threading.Event()

    def __enter__(self):
        self.thread = threading.Thread(target=self._heartbeat, daemon=True)
        self.thread.start()
        self.report()
        return self

    def __exit__(self, *args):
        self.stop.set()
        self.thread.join(timeout=2)

    def _heartbeat(self):
        while not self.stop.wait(runtime.PROGRESS_INTERVAL_SECONDS):
            self.report()

    def report(self):
        print(f"Local GGUF import: {self.stage}; verified {self.completed / 1024**3:.2f} GiB; "
              f"elapsed {int(time.monotonic() - self.started)}s (no model download)",
              file=sys.stderr, flush=True)

    def check(self):
        if time.monotonic() - self.started >= IMPORT_TIMEOUT_SECONDS:
            raise runtime.LocalModelError("Local GGUF import deadline expired; active configuration was not changed")


def _regular(path: Path):
    try:
        info = path.lstat()
    except OSError:
        raise runtime.LocalModelError("Cannot inspect the local GGUF file") from None
    if not stat.S_ISREG(info.st_mode) or info.st_size != runtime.IMPORTED_GGUF_BYTES:
        raise runtime.LocalModelError("Expected a regular GGUF with the exact reviewed byte size; symlinks are refused")
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _clone_file(source: Path, destination: Path):
    """Request APFS copy-on-write explicitly; never fall back to a full copy."""
    try:
        subprocess.run(["/bin/cp", "-c", str(source), str(destination)], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
    except (OSError, subprocess.SubprocessError):
        raise runtime.LocalModelError(
            "APFS clone failed; keep the GGUF and installation on the same clone-capable volume. "
            "No full-size copy or old-model deletion was attempted") from None


def _metadata(stream):
    """Read bounded GGUF metadata, skipping token arrays without loading them."""
    formats = {0: "B", 1: "b", 2: "H", 3: "h", 4: "I", 5: "i", 6: "f", 7: "?", 10: "Q", 11: "q", 12: "d"}

    def take(size):
        if size < 0 or stream.tell() + size > MAX_METADATA_BYTES:
            raise ValueError()
        data = stream.read(size)
        if len(data) != size:
            raise ValueError()
        return data

    def number(kind):
        return struct.unpack("<" + kind, take(struct.calcsize("<" + kind)))[0]

    def string(keep=True):
        size = number("Q")
        if size > MAX_METADATA_BYTES or stream.tell() + size > MAX_METADATA_BYTES:
            raise ValueError()
        if keep:
            if size > 1024 * 1024:
                raise ValueError()
            return take(size).decode("utf-8")
        stream.seek(size, 1)

    def value(kind, keep=True, depth=0):
        if depth > 2:
            raise ValueError()
        if kind in formats:
            return number(formats[kind])
        if kind == 8:
            return string(keep)
        if kind != 9:
            raise ValueError()
        element, count = number("I"), number("Q")
        if count > 1000000:
            raise ValueError()
        if element in formats:
            size = count * struct.calcsize("<" + formats[element])
            if stream.tell() + size > MAX_METADATA_BYTES:
                raise ValueError()
            stream.seek(size, 1)
        else:
            for _ in range(count):
                value(element, False, depth + 1)

    if take(4) != b"GGUF" or number("I") != 3:
        raise ValueError()
    tensors, count = number("Q"), number("Q")
    if not 1 <= tensors <= 20000 or not 1 <= count <= 1000:
        raise ValueError()
    result = {}
    for _ in range(count):
        key = string()
        if key in result:
            raise ValueError()
        result[key] = value(number("I"))
    return result


def _verify_blob(path: Path, progress: _Progress):
    before = _regular(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns) != before:
            raise runtime.LocalModelError("Local GGUF changed while opening it")
        progress.stage = "checking SHA-256"
        progress.completed = 0
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            progress.check()
            digest.update(chunk)
            progress.completed += len(chunk)
        if digest.hexdigest() != runtime.IMPORTED_GGUF_SHA256:
            raise runtime.LocalModelError("Local GGUF SHA-256 does not match the reviewed model; configuration unchanged")
        stream.seek(0)
        try:
            metadata = _metadata(stream)
        except (OSError, ValueError, UnicodeError, struct.error):
            raise runtime.LocalModelError("Invalid or oversized GGUF metadata") from None
        template = metadata.get("tokenizer.chat_template")
        if (metadata.get("general.architecture") != "qwen35" or metadata.get("general.file_type") != 15
                or metadata.get("qwen35.context_length") != 262144
                or not isinstance(template, str)
                or hashlib.sha256(template.encode()).hexdigest() != runtime.IMPORTED_TEMPLATE_SHA256):
            raise runtime.LocalModelError("GGUF architecture, quantization or tool template does not match the reviewed model")
    if _regular(path) != before:
        raise runtime.LocalModelError("Local GGUF changed during verification")


def _stage_blob(source: Path, root: Path, progress: _Progress) -> Path:
    source = Path(os.path.abspath(source.expanduser()))
    before = _regular(source)
    blobs = runtime.state_dir(root) / "models" / "blobs"
    if blobs.is_symlink():
        raise runtime.LocalModelError("Model blob directory must not be a symlink")
    blobs.mkdir(mode=0o700, exist_ok=True)
    destination = blobs / ("sha256-" + runtime.IMPORTED_GGUF_SHA256)
    if destination.exists() or destination.is_symlink():
        _verify_blob(destination, progress)
        return destination
    fd, temporary_name = tempfile.mkstemp(prefix=".gguf-import-", dir=blobs)
    os.close(fd)
    temporary = Path(temporary_name)
    temporary.unlink()
    try:
        _clone_file(source, temporary)
        temporary.chmod(0o600)
        if _regular(source) != before:
            raise runtime.LocalModelError("Source GGUF changed during staging")
        _verify_blob(temporary, progress)
        # Publish without replacing another process's existing blob.
        os.link(temporary, destination, follow_symlinks=False)
    except FileExistsError:
        raise runtime.LocalModelError("Model blob appeared during import; inspect it and retry") from None
    finally:
        temporary.unlink(missing_ok=True)
    return destination


def _activate(config: dict, previous: dict | None, root: Path):
    path = runtime.state_dir(root) / "config.json"
    if runtime._read_json(path, optional=True) != previous:
        raise runtime.LocalModelError("Local model configuration changed concurrently; selection was preserved")
    if previous is not None and previous["model"] != config["model"]:
        runtime._write_json(runtime.state_dir(root) / "previous-config.json", previous)
    runtime._write_json(path, config)


def import_model(path: Path, root: Path = runtime.ROOT) -> dict:
    """Clone and verify one reviewed GGUF, create private tags, then select it."""
    runtime._require_native_host()
    runtime._private_dirs(root)
    previous = runtime._read_json(runtime.state_dir(root) / "config.json", optional=True)
    if previous is not None:
        runtime.validate_config(previous)
    owner = runtime._require_server(root)
    with _Progress() as progress:
        _stage_blob(path, root, progress)
        if previous is not None and previous["model"] == runtime.IMPORTED_MODEL:
            try:
                runtime.verify_record(previous, root)
            except runtime.LocalModelError:
                # Explicit import may repair its own tags, preserving the prior
                # selection retained for rollback. Ordinary start never repairs.
                pass
            else:
                return {"status": "configured", "changed": False, **previous}
        progress.stage = "creating reviewed local model tags"
        progress.report()
        parameters = {"num_ctx": runtime.CONTEXT_LENGTH, "draft_num_predict": 0}
        creates = [
            {"model": name,
             "files": {"reviewed-local.gguf": "sha256:" + runtime.IMPORTED_GGUF_SHA256},
             "parameters": parameters, "stream": False}
            for name in (runtime.IMPORTED_SOURCE_MODEL, runtime.IMPORTED_MODEL)
        ]
        for request in creates:
            progress.check()
            if runtime._require_server(root) != owner:
                raise runtime.LocalModelError("Owned local server changed during import; configuration unchanged")
            if runtime._api("/api/create", request, timeout=180).get("status") != "success":
                raise runtime.LocalModelError("Local model creation failed; active configuration unchanged")
        config = {"schema_version": 2, "provider": "ollama", "base_url": runtime.BASE_URL,
                  "model": runtime.IMPORTED_MODEL, "source_model": runtime.IMPORTED_SOURCE_MODEL,
                  "source_digest": runtime._tag_digest(runtime.IMPORTED_SOURCE_MODEL),
                  "model_digest": runtime._tag_digest(runtime.IMPORTED_MODEL),
                  "source_kind": "local_gguf", "gguf_sha256": runtime.IMPORTED_GGUF_SHA256,
                  "gguf_bytes": runtime.IMPORTED_GGUF_BYTES, "context_length": runtime.CONTEXT_LENGTH,
                  "max_completion_tokens": runtime.MAX_COMPLETION_TOKENS, "ollama_version": runtime.VERSION,
                  "archive_url": runtime.ARCHIVE_URL, "archive_sha256": runtime.ARCHIVE_SHA256}
        progress.stage = "checking model capabilities before activation"
        runtime.verify_record(config, root)
        progress.check()
        if runtime._require_server(root) != owner:
            raise runtime.LocalModelError("Owned local server changed during import; configuration unchanged")
        _activate(config, previous, root)
        progress.stage = "configured; inference and tool use still need testing"
        progress.report()
    return {"status": "configured", "changed": True, "previous_model_retained": previous is not None, **config}


def rollback(root: Path = runtime.ROOT) -> dict:
    """Restore the previous selection only after checking its retained models."""
    current = runtime.load_config(root)
    previous = runtime.validate_config(runtime._read_json(runtime.state_dir(root) / "previous-config.json"))
    runtime.verify_record(previous, root)
    _activate(previous, current, root)
    return {"status": "configured", "changed": previous != current, "operation": "rollback", **previous}
