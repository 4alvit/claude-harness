"""Optional, explicitly operated Ollama runtime; no import-time work or downloads.

Only this module owns its child process. It never adopts another Ollama service,
changes a global setting, reads FCC credentials, or installs a login service.
"""
from __future__ import annotations

import argparse
import errno
from contextlib import contextmanager
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
VERSION = "0.40.3"
ARCHIVE_URL = f"https://github.com/ollama/ollama/releases/download/v{VERSION}/ollama-darwin.tgz"
ARCHIVE_SHA256 = "a2d1d906a2c8febd9cb18f5c183854d0a6db5dc522940d68b0c0ed048e8dfdea"
ARCHIVE_BYTES = 167455486
BASE_URL = "http://127.0.0.1:11435"
PORT = 11435
SOURCE_MODEL = "qwen3-coder:30b"
SOURCE_DIGEST = "06c1097efce0431c2045fe7b2e5108366e43bee1b4603a7aded8f21689e90bca"
MODEL = "harness-qwen3-coder:30b-64k"
IMPORTED_MODEL = "harness-qwen3.8:27b-q4km-64k"
IMPORTED_SOURCE_MODEL = "harness-qwen3.8:27b-q4km-source"
IMPORTED_GGUF_SHA256 = "bc7a6cf2bcc78d1190aaf04d1ab1c5cb845b6ff23aa0e7d24fe0d2ea6d3a7c7c"
IMPORTED_GGUF_BYTES = 18498573856
IMPORTED_TEMPLATE_SHA256 = "514d5304fcac63bda60e6faf860d5657010cf43cbc4c633c8bf678ee184e7a37"
CONTEXT_LENGTH = 65536
MAX_COMPLETION_TOKENS = 4096
MAX_JSON_BYTES = 4 * 1024 * 1024
MIN_DOWNLOAD_FREE_BYTES = 24 * 1024**3
DOWNLOAD_TIMEOUT_SECONDS = 4 * 3600
PROGRESS_INTERVAL_SECONDS = 30


class LocalModelError(RuntimeError):
    """Safe operational message: never include response bodies or environment."""


def state_dir(root: Path = ROOT) -> Path:
    return Path(root) / ".state" / "local-model"


def install_dir(root: Path = ROOT) -> Path:
    return Path(root) / ".vendor" / f"ollama-{VERSION}"


def binary_path(root: Path = ROOT) -> Path:
    return install_dir(root) / "ollama"


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _private_dirs(root: Path) -> None:
    for folder in (state_dir(root), state_dir(root) / "home", state_dir(root) / "models", state_dir(root) / "tmp"):
        if folder.is_symlink():
            raise LocalModelError("Local runtime directories must not be symlinks")
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        folder.chmod(0o700)


def _write_json(path: Path, value: dict) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".local-model-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as output:
            json.dump(value, output, sort_keys=True, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _read_json(path: Path, *, optional: bool = False) -> dict | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            metadata = os.fstat(stream.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_JSON_BYTES:
                raise LocalModelError("Invalid local runtime state file")
            content = stream.read(MAX_JSON_BYTES + 1)
        if len(content) > MAX_JSON_BYTES:
            raise LocalModelError("Invalid local runtime state file")
        value = json.loads(content)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except FileNotFoundError:
        if optional:
            return None
        raise LocalModelError("Local model is not configured; run the explicit setup commands") from None
    except (OSError, ValueError):
        raise LocalModelError("Cannot read valid local runtime state") from None


def validate_config(value: dict) -> dict:
    """Accept only the legacy registry pin or the separately reviewed GGUF pin."""
    if not isinstance(value, dict):
        raise LocalModelError("Invalid local model configuration")
    fixed = {"schema_version": 1, "provider": "ollama", "base_url": BASE_URL,
             "model": MODEL, "source_model": SOURCE_MODEL, "source_digest": SOURCE_DIGEST,
             "context_length": CONTEXT_LENGTH, "max_completion_tokens": MAX_COMPLETION_TOKENS,
             "ollama_version": VERSION, "archive_url": ARCHIVE_URL, "archive_sha256": ARCHIVE_SHA256}
    dynamic = {"model_digest"}
    if value.get("schema_version") == 2:
        fixed.update(schema_version=2, model=IMPORTED_MODEL,
                     source_model=IMPORTED_SOURCE_MODEL, source_kind="local_gguf",
                     gguf_sha256=IMPORTED_GGUF_SHA256, gguf_bytes=IMPORTED_GGUF_BYTES)
        fixed.pop("source_digest")
        dynamic.add("source_digest")
    if any(type(value.get(key)) is not type(expected) or value.get(key) != expected for key, expected in fixed.items()):
        raise LocalModelError("Local model configuration does not match this reviewed runtime")
    if any(not isinstance(value.get(key), str) or not re.fullmatch(r"[0-9a-f]{64}", value[key]) for key in dynamic):
        raise LocalModelError("Local model configuration has no valid model digest")
    if set(value) != set(fixed) | dynamic:
        raise LocalModelError("Local model configuration contains unsupported fields")
    return value


def load_config(root: Path = ROOT) -> dict:
    """Read only; does not contact a server or install/pull a missing model."""
    return validate_config(_read_json(state_dir(root) / "config.json"))


def configured_model_name(root: Path = ROOT) -> str:
    """Display hint only; selection still requires the full verified config."""
    try:
        return load_config(root)["model"]
    except LocalModelError:
        return MODEL


def runtime_environment(root: Path = ROOT) -> dict[str, str]:
    """Deliberate allowlist, not a copy of the caller's credentials/proxies."""
    folder = state_dir(root).resolve()
    return {"HOME": str(folder / "home"), "TMPDIR": str(folder / "tmp"),
            "PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LANG": "en_US.UTF-8",
            "OLLAMA_HOST": BASE_URL, "OLLAMA_MODELS": str(folder / "models"),
            "OLLAMA_NO_CLOUD": "1", "OLLAMA_NUM_PARALLEL": "1",
            "OLLAMA_MAX_LOADED_MODELS": "1", "OLLAMA_CONTEXT_LENGTH": str(CONTEXT_LENGTH),
            "OLLAMA_MAX_QUEUE": "4", "OLLAMA_KEEP_ALIVE": "5m",
            "OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0",
            "NO_PROXY": "*", "no_proxy": "*"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise LocalModelError("Local model server redirects are not allowed")


def _opener(*, local: bool = True):
    # ProxyHandler({}) also bypasses macOS system proxy discovery.
    handlers = [urllib.request.ProxyHandler({})]
    if local:
        handlers.append(_NoRedirect())
    return urllib.request.build_opener(*handlers)


def _api(path: str, payload: dict | None = None, *, timeout: float = 5,
         method: str | None = None) -> dict:
    if not re.fullmatch(r"/api/[a-z]+", path):
        raise LocalModelError("Unsupported local API path")
    if method is not None and (method != "DELETE" or path != "/api/delete"):
        raise LocalModelError("Unsupported local API method")
    request = urllib.request.Request(BASE_URL + path,
        data=None if payload is None else json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method=method)
    try:
        with _opener().open(request, timeout=timeout) as response:
            body = response.read(MAX_JSON_BYTES + 1)
        if len(body) > MAX_JSON_BYTES:
            raise LocalModelError("Local model server response exceeds its size limit")
        # Ollama's successful DELETE handler returns an empty HTTP 200 body.
        if method == "DELETE" and not body:
            return {}
        value = json.loads(body)
        if not isinstance(value, dict) or value.get("error"):
            raise LocalModelError("Local model server returned an error or invalid response")
        return value
    except (OSError, ValueError, urllib.error.URLError):
        raise LocalModelError("Local model server request failed; inspect its private log") from None


def process_identity(pid: int) -> dict | None:
    if type(pid) is not int or pid < 2:
        return None
    try:
        def field(name):
            return subprocess.check_output(["/bin/ps", "-p", str(pid), "-o", name + "="],
                text=True, stderr=subprocess.DEVNULL, timeout=3).strip()
        command, started = field("command"), field("lstart")
        return {"command": command, "started": started} if command and started else None
    except (OSError, subprocess.SubprocessError):
        return None


def _same_process(state: dict | None, root: Path) -> bool:
    if not state or state.get("base_url") != BASE_URL:
        return False
    observed = process_identity(state.get("pid"))
    return bool(observed and observed == state.get("identity") and
                observed["command"] == f"{binary_path(root).resolve()} serve")


def _owns_listener(state: dict) -> bool:
    tool = shutil.which("lsof", path="/usr/sbin:/usr/bin:/sbin:/bin")
    if tool is None:
        raise LocalModelError("lsof is required to verify ownership of the local listener")
    try:
        result = subprocess.run([tool, "-nP", "-a", "-p", str(state["pid"]),
            "-iTCP:11435", "-sTCP:LISTEN", "-Fn"], capture_output=True, text=True, timeout=3)
        return result.returncode == 0 and "n127.0.0.1:11435" in result.stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return False


def _require_server(root: Path) -> dict:
    state = _read_json(state_dir(root) / "server.json", optional=True)
    if not _same_process(state, root) or not _owns_listener(state):
        raise LocalModelError("Owned local model server is not ready; run bin/local-model serve")
    if _api("/api/version").get("version") != VERSION:
        raise LocalModelError("Local model server version does not match the reviewed pin")
    return state


def _tag_digest(name: str) -> str:
    rows = _api("/api/tags").get("models")
    if not isinstance(rows, list):
        raise LocalModelError("Local server returned an invalid model inventory")
    matches = [row for row in rows if isinstance(row, dict) and row.get("name") == name]
    if len(matches) != 1 or not isinstance(matches[0].get("digest"), str) or not re.fullmatch(r"[0-9a-f]{64}", matches[0]["digest"]):
        raise LocalModelError("Required local model is missing or ambiguous; no model was downloaded")
    return matches[0]["digest"]


def _check_model_info(info: dict) -> None:
    if info.get("remote_model") or info.get("remote_host"):
        raise LocalModelError("Cloud-backed model aliases are forbidden")
    capabilities = info.get("capabilities")
    if not isinstance(capabilities, list) or not {"completion", "tools"}.issubset(capabilities):
        raise LocalModelError("Local model does not declare completion and tool capabilities")
    parameters = info.get("parameters")
    if not isinstance(parameters, str):
        raise LocalModelError("Local model has no inspectable context parameters")
    matches = re.findall(r"(?m)^num_ctx\s+(\d+)\s*$", parameters)
    if matches != [str(CONTEXT_LENGTH)]:
        raise LocalModelError("Local model context does not match its configured admission limit")


def verify_config(root: Path = ROOT) -> dict:
    """Fresh local metadata + ownership evidence; neither inference nor download."""
    config = load_config(root)
    verify_record(config, root)
    return {**config, "verified_at": _now()}


def verify_record(config: dict, root: Path = ROOT) -> None:
    """Verify an explicit record before activating or rolling back to it."""
    validate_config(config)
    _require_server(root)
    if _tag_digest(config["model"]) != config["model_digest"] or _tag_digest(config["source_model"]) != config["source_digest"]:
        raise LocalModelError("Local model digest changed; refusing the unreviewed model")
    info = _api("/api/show", {"model": config["model"]})
    _check_model_info(info)
    if config["schema_version"] == 2:
        for name, digest in ((config["model"], config["model_digest"]),
                             (config["source_model"], config["source_digest"])):
            _verify_imported_manifest(name, digest, root)
        model_info, details = info.get("model_info"), info.get("details")
        if (not isinstance(model_info, dict) or not isinstance(details, dict)
                or model_info.get("general.architecture") != "qwen35"
                or details.get("quantization_level") != "Q4_K_M"):
            raise LocalModelError("Imported local model architecture or quantization changed")
        if re.findall(r"(?m)^draft_num_predict\s+(\d+)\s*$", info["parameters"]) != ["0"]:
            raise LocalModelError("Imported local model speculative decoding must remain disabled")


def _verify_imported_manifest(name: str, digest: str, root: Path) -> None:
    """Bind API identity to a bounded local manifest and the reviewed GGUF layer."""
    if name not in {IMPORTED_MODEL, IMPORTED_SOURCE_MODEL}:
        raise LocalModelError("Unreviewed imported model tag")
    model, tag = name.split(":")
    folder = state_dir(root) / "models"
    # Ollama 0.40.3 stores local tags as controlled relative symlinks to
    # content-addressed manifest blobs. Do not follow arbitrary tag links.
    tag_path = folder / "manifests-v2" / "ollama.com" / "library" / model / tag
    path = folder / "blobs" / ("sha256-" + digest)
    target = "../../../../blobs/sha256-" + digest
    try:
        if any(parent.is_symlink() for item in (path, tag_path) for parent in item.parents
               if parent != root and parent.is_relative_to(root)):
            raise ValueError()
        if not stat.S_ISLNK(tag_path.lstat().st_mode) or os.readlink(tag_path) != target:
            raise ValueError()
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_JSON_BYTES:
                raise ValueError()
            body = stream.read(MAX_JSON_BYTES + 1)
        if len(body) > MAX_JSON_BYTES or hashlib.sha256(body).hexdigest() != digest:
            raise ValueError()
        manifest = json.loads(body)
        layers = manifest.get("layers") if isinstance(manifest, dict) else None
        if not isinstance(layers, list) or not all(isinstance(layer, dict) for layer in layers):
            raise ValueError()
        models = [layer for layer in layers if layer.get("mediaType") == "application/vnd.ollama.image.model"]
        if (len(models) != 1 or models[0].get("digest") != "sha256:" + IMPORTED_GGUF_SHA256
                or type(models[0].get("size")) is not int or models[0]["size"] != IMPORTED_GGUF_BYTES
                or any(layer.get("mediaType") in {"application/vnd.ollama.image.adapter",
                    "application/vnd.ollama.image.projector"} for layer in layers)):
            raise ValueError()
        blob = folder / "blobs" / ("sha256-" + IMPORTED_GGUF_SHA256)
        if blob.parent.is_symlink() or not stat.S_ISREG(blob.lstat().st_mode) or blob.stat().st_size != IMPORTED_GGUF_BYTES:
            raise ValueError()
        if os.readlink(tag_path) != target:
            raise ValueError()
    except (OSError, ValueError):
        raise LocalModelError("Imported model manifest is not bound to the reviewed local GGUF") from None


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as data:
        for chunk in iter(lambda: data.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _macho_architectures(path: Path) -> list[str]:
    """Inspect bounded Mach-O headers; never execute the downloaded program."""
    thin = {b"\xcf\xfa\xed\xfe": "<", b"\xfe\xed\xfa\xcf": ">",
            b"\xce\xfa\xed\xfe": "<", b"\xfe\xed\xfa\xce": ">"}
    fat = {b"\xca\xfe\xba\xbe": (">", False), b"\xbe\xba\xfe\xca": ("<", False),
           b"\xca\xfe\xba\xbf": (">", True), b"\xbf\xba\xfe\xca": ("<", True)}
    names = {0x0100000C: "arm64", 0x01000007: "x86_64", 12: "arm", 7: "x86"}
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as binary:
            info = os.fstat(binary.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size < 28:
                raise ValueError()
            header = binary.read(8)
            if header[:4] in thin:
                cpus = [struct.unpack(thin[header[:4]] + "I", header[4:])[0]]
            elif header[:4] in fat:
                endian, wide = fat[header[:4]]
                count = struct.unpack(endian + "I", header[4:])[0]
                if not 1 <= count <= 32:
                    raise ValueError()
                layout = endian + ("IIQQII" if wide else "IIIII")
                entry_size = struct.calcsize(layout)
                table = binary.read(entry_size * count)
                if len(table) != entry_size * count:
                    raise ValueError()
                cpus = []
                for index in range(count):
                    cpu, _, offset, size, *_ = struct.unpack_from(layout, table, index * entry_size)
                    if offset < 8 + entry_size * count or size < 28 or offset + size > info.st_size:
                        raise ValueError()
                    binary.seek(offset)
                    nested = binary.read(8)
                    if nested[:4] not in thin or struct.unpack(thin[nested[:4]] + "I", nested[4:])[0] != cpu:
                        raise ValueError()
                    cpus.append(cpu)
            else:
                raise ValueError()
        return sorted({names.get(cpu, f"cpu-{cpu}") for cpu in cpus})
    except (OSError, ValueError, struct.error):
        raise LocalModelError("Invalid native Mach-O executable in the Ollama installation") from None


def _architecture_metadata(directory: Path) -> dict:
    architectures = {name: _macho_architectures(directory / name) for name in ("ollama", "llama-server")}
    if any("arm64" not in values for values in architectures.values()):
        raise LocalModelError("Ollama and its inference runner must both include native arm64 code")
    return {"architectures": architectures, "native_arm64": True,
            "active_gpu_verified": False,
            "verification_scope": "static executable architecture; live Metal inference is a separate check"}


def _extract_archive(archive: Path, destination: Path) -> None:
    with tarfile.open(archive, "r:gz") as package:
        members = package.getmembers()
        if len(members) > 2000 or sum(item.size for item in members) > 1024**3:
            raise LocalModelError("Unexpected Ollama archive size")
        for item in members:
            path = PurePosixPath(item.name)
            if path.is_absolute() or ".." in path.parts or not (item.isfile() or item.isdir() or item.issym() or item.islnk()):
                raise LocalModelError("Unsafe path or special file in Ollama archive")
        try:
            package.extractall(destination, filter="data")
        except (tarfile.TarError, OSError):
            raise LocalModelError("Unsafe or invalid Ollama archive") from None


def _require_native_host() -> None:
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise LocalModelError(
            "The optional Ollama runtime requires native arm64 Python on Apple Silicon macOS; Rosetta/x86_64 is unsupported")


def install(root: Path = ROOT) -> dict:
    _require_native_host()
    _private_dirs(root)
    destination = install_dir(root)
    if destination.exists():
        metadata = _check_install(root)
        return {"status": "installed", "version": VERSION, "changed": False, **metadata}
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix=".ollama-install-", dir=destination.parent) as temporary:
        temporary = Path(temporary)
        archive = temporary / "download.tgz"
        size = 0
        try:
            with _opener(local=False).open(ARCHIVE_URL, timeout=60) as response, archive.open("wb") as output:
                while chunk := response.read(1024 * 1024):
                    size += len(chunk)
                    if size > ARCHIVE_BYTES:
                        raise LocalModelError("Ollama archive exceeds the pinned size")
                    output.write(chunk)
        except (OSError, urllib.error.URLError):
            raise LocalModelError("DIRECT Ollama archive download failed") from None
        if size != ARCHIVE_BYTES or _hash_file(archive) != ARCHIVE_SHA256:
            raise LocalModelError("Ollama archive checksum or size mismatch")
        stage = temporary / "runtime"
        stage.mkdir(mode=0o700)
        _extract_archive(archive, stage)
        if not (stage / "ollama").is_file() or (stage / "ollama").is_symlink():
            raise LocalModelError("Ollama archive has no expected CLI binary")
        metadata = _architecture_metadata(stage)
        files = {str(path.relative_to(stage)): _hash_file(path) for path in stage.rglob("*") if path.is_file()}
        _write_json(stage / "installation.json", {"version": VERSION, "archive_sha256": ARCHIVE_SHA256,
                    "archive_url": ARCHIVE_URL, "files": files})
        stage.rename(destination)
    return {"status": "installed", "version": VERSION, "changed": True, **metadata}


def _check_install(root: Path = ROOT) -> dict:
    destination = install_dir(root)
    receipt = _read_json(destination / "installation.json")
    if any(receipt.get(key) != expected for key, expected in
           (("version", VERSION), ("archive_sha256", ARCHIVE_SHA256), ("archive_url", ARCHIVE_URL))):
        raise LocalModelError("Installed Ollama receipt does not match the reviewed archive")
    files = receipt.get("files")
    if not isinstance(files, dict) or not {"ollama", "llama-server"}.issubset(files) or len(files) > 2000:
        raise LocalModelError("Installed Ollama file inventory is invalid")
    for name, digest in files.items():
        path = destination / name
        if not path.resolve().is_relative_to(destination.resolve()) or not path.is_file() or _hash_file(path) != digest:
            raise LocalModelError("Installed Ollama files changed; inspect the isolated installation")
    return _architecture_metadata(destination)


def _port_available() -> bool:
    # BSD permits a reusable loopback bind beside a wildcard listener. Only
    # an actively refused connection establishes that no listener answered;
    # timeouts and other errors are inconclusive and must fail closed.
    with socket.socket() as connection:
        connection.settimeout(0.25)
        try:
            if connection.connect_ex(("127.0.0.1", PORT)) != errno.ECONNREFUSED:
                return False
        except OSError:
            return False
    with socket.socket() as probe:
        try:
            # Match the server's address-reuse policy: closed connections in
            # TIME_WAIT must not look like an active listener after shutdown.
            # Do not use SO_REUSEPORT, which could share a live listener.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", PORT))
            return True
        except OSError:
            return False


def serve(root: Path = ROOT, *, preserve_cache: bool = False) -> dict:
    _require_native_host()
    _private_dirs(root)
    old = _read_json(state_dir(root) / "server.json", optional=True)
    if _same_process(old, root):
        _require_server(root)
        return {"status": "running", "pid": old["pid"], "base_url": BASE_URL, "started": False}
    if not _port_available():
        raise LocalModelError("Port 11435 is occupied; refusing to adopt or stop another server")
    _check_install(root)
    environment = runtime_environment(root)
    if preserve_cache:
        # A temporary uninstall server must not prune unrelated partial data.
        environment["OLLAMA_NOPRUNE"] = "1"
    with (state_dir(root) / "server.log").open("ab") as log:
        os.chmod(log.name, 0o600)
        child = subprocess.Popen([str(binary_path(root).resolve()), "serve"],
            env=environment, cwd=state_dir(root), stdin=subprocess.DEVNULL,
            stdout=log, stderr=log, start_new_session=True, close_fds=True)
    identity = None
    expected_command = f"{binary_path(root).resolve()} serve"
    identity_deadline = time.monotonic() + 5
    while time.monotonic() < identity_deadline and child.poll() is None:
        observed = process_identity(child.pid)
        if observed and observed["command"] == expected_command:
            identity = observed
            break
        time.sleep(0.05)
    if identity is None:
        # The child handle is still ours even before process identity stabilizes.
        child.terminate()
        child.wait(timeout=10)
        raise LocalModelError("Local model server exited before its identity could be recorded")
    state = {"pid": child.pid, "identity": identity, "base_url": BASE_URL}
    try:
        _write_json(state_dir(root) / "server.json", state)
    except OSError:
        # The detached child must not outlive a failed ownership publication.
        # Keep using the Popen handle; never discover or signal another server.
        try:
            child.terminate()
            child.wait(timeout=10)
        except (OSError, subprocess.SubprocessError):
            raise LocalModelError(
                f"Cannot persist local server ownership; cleanup incomplete for owned child pid={child.pid}") from None
        raise LocalModelError("Cannot persist local server ownership; the started child was stopped") from None
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline and child.poll() is None:
        try:
            _require_server(root)
            return {"status": "running", "pid": child.pid, "base_url": BASE_URL, "started": True}
        except LocalModelError:
            time.sleep(0.2)
    if child.poll() is not None:
        (state_dir(root) / "server.json").unlink(missing_ok=True)
        raise LocalModelError("Local model server exited; inspect its private server.log")
    raise LocalModelError("Owned local server is still starting; inspect status before retrying (no duplicate started)")


def stop(root: Path = ROOT, *, expected_state: dict | None = None) -> dict:
    path = state_dir(root) / "server.json"
    state = _read_json(path, optional=True)
    if expected_state is not None and state != expected_state:
        raise LocalModelError("Server ownership changed before cleanup; no signal sent")
    if not _same_process(state, root):
        path.unlink(missing_ok=True)
        return {"status": "stopped", "signalled": False}
    # Unlike requests, shutdown can stop our known child even if its HTTP loop
    # failed to start. PID + process-start + exact private binary are required.
    if not _same_process(state, root):
        raise LocalModelError("Server identity changed before shutdown; no signal sent")
    try:
        os.kill(state["pid"], signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if not _same_process(state, root):
            path.unlink(missing_ok=True)
            return {"status": "stopped", "signalled": True}
        time.sleep(0.1)
    raise LocalModelError("SIGTERM sent; owned server has not exited. No SIGKILL sent")


class _DownloadProgress:
    """Bounded numeric progress, including a heartbeat if the stream stalls."""

    def __init__(self, *, clock=None, stream=None):
        self.clock = clock or time.monotonic
        self.stream = stream or sys.stderr
        self.started = self.clock()
        self.last_print = self.started
        self.latest = None
        self.digest = None
        self.retry_pending = False
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.thread = None

    def __enter__(self):
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.stop_event.set()
        self.thread.join(timeout=2)

    def _run(self):
        while not self.stop_event.wait(1):
            self.heartbeat()

    def update(self, event):
        total, completed = event.get("total"), event.get("completed")
        if type(total) is int and type(completed) is int and total > 0 and 0 <= completed <= total:
            digest = event.get("digest")
            if not isinstance(digest, str) or not re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", digest):
                digest = None
            with self.lock:
                first = self.latest is None
                if not first and digest is not None and digest == self.digest and completed < self.latest[0]:
                    self.retry_pending = True
                self.latest = (completed, total)
                self.digest = digest
                if first:
                    self._print(self.clock())

    def heartbeat(self):
        with self.lock:
            now = self.clock()
            if now - self.last_print >= PROGRESS_INTERVAL_SECONDS:
                self._print(now)

    def _print(self, now):
        elapsed = int(now - self.started)
        if self.latest is None:
            progress = "waiting for progress"
        else:
            completed, total = self.latest
            progress = f"{completed / 1024**3:.2f} / {total / 1024**3:.2f} GiB ({completed * 100 / total:.1f}%)"
        if self.retry_pending:
            print("Ollama is retrying data: its reported completed-byte count decreased for the same layer. "
                  "Final integrity verification is still pending.", file=self.stream, flush=True)
            self.retry_pending = False
        print(f"Model download: {progress}; elapsed {elapsed // 60}m {elapsed % 60}s", file=self.stream, flush=True)
        self.last_print = now


def download_model(root: Path = ROOT) -> dict:
    """Explicit network operation; only this entry point can pull model weights."""
    _require_server(root)
    if (state_dir(root) / "config.json").exists():
        saved = _read_json(state_dir(root) / "config.json")
        try:
            verified = verify_config(root)
        except LocalModelError:
            if saved.get("schema_version") == 2:
                raise LocalModelError("Imported model verification failed; repair with local-model import. "
                                      "The registry model was not downloaded or selected") from None
            # This explicit download command may repair missing/changed local
            # assets; ordinary verification and inference never take this path.
            pass
        else:
            return {"status": "configured", "changed": False,
                    **{key: value for key, value in verified.items() if key != "verified_at"}}
    if shutil.disk_usage(state_dir(root)).free < MIN_DOWNLOAD_FREE_BYTES:
        raise LocalModelError("Model download requires at least 24 GiB of available disk space")
    request = urllib.request.Request(BASE_URL + "/api/pull", data=json.dumps(
        {"model": SOURCE_MODEL, "stream": True}).encode(), headers={"Content-Type": "application/json"})
    deadline = time.monotonic() + DOWNLOAD_TIMEOUT_SECONDS
    succeeded = False
    print("Fetching the pinned local model through DIRECT transport...", file=sys.stderr, flush=True)
    try:
        with _DownloadProgress() as progress, _opener().open(request, timeout=300) as response:
            while line := response.readline(MAX_JSON_BYTES + 1):
                if len(line) > MAX_JSON_BYTES or time.monotonic() > deadline:
                    raise LocalModelError("Local model download exceeded its time or response limit")
                event = json.loads(line)
                if not isinstance(event, dict) or event.get("error"):
                    raise LocalModelError("Local model download failed; inspect the private server log")
                progress.update(event)
                succeeded = event.get("status") == "success"
    except (OSError, ValueError, urllib.error.URLError):
        raise LocalModelError("DIRECT model download failed; no model configuration was approved") from None
    if not succeeded or _tag_digest(SOURCE_MODEL) != SOURCE_DIGEST:
        raise LocalModelError("Downloaded model does not match the reviewed source digest")
    source_info = _api("/api/show", {"model": SOURCE_MODEL})
    if source_info.get("remote_host") or source_info.get("remote_model"):
        raise LocalModelError("Downloaded source is a cloud alias, not local weights")
    result = _api("/api/create", {"model": MODEL, "from": SOURCE_MODEL,
        "parameters": {"num_ctx": CONTEXT_LENGTH}, "stream": False}, timeout=60)
    if result.get("status") != "success":
        raise LocalModelError("Could not create the fixed-context local alias")
    digest = _tag_digest(MODEL)
    _check_model_info(_api("/api/show", {"model": MODEL}))
    config = {"schema_version": 1, "provider": "ollama", "base_url": BASE_URL,
        "model": MODEL, "source_model": SOURCE_MODEL, "source_digest": SOURCE_DIGEST,
        "model_digest": digest, "context_length": CONTEXT_LENGTH,
        "max_completion_tokens": MAX_COMPLETION_TOKENS, "ollama_version": VERSION,
        "archive_url": ARCHIVE_URL, "archive_sha256": ARCHIVE_SHA256}
    _write_json(state_dir(root) / "config.json", config)
    return {"status": "configured", "changed": True, **config}


def status(root: Path = ROOT) -> dict:
    state = _read_json(state_dir(root) / "server.json", optional=True)
    value = {"status": "stopped", "installed": binary_path(root).is_file(),
             "configured": (state_dir(root) / "config.json").is_file(), "base_url": BASE_URL}
    if value["installed"]:
        try:
            value.update(_architecture_metadata(install_dir(root)))
        except LocalModelError:
            value.update(native_arm64=False, active_gpu_verified=False)
    if _same_process(state, root):
        value.update(status="unready", pid=state["pid"])
        try:
            _require_server(root)
            value["status"] = "running"
        except LocalModelError:
            pass
    return value


@contextmanager
def _lock(root: Path):
    _private_dirs(root)
    with (state_dir(root) / "control.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LocalModelError("Another local model lifecycle operation is in progress") from None
        yield


def main(argv=None, *, setup: bool = False) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "download") if setup else
        ("install", "uninstall", "start", "stop", "status", "serve", "check", "verify", "import", "rollback"))
    parser.add_argument("gguf", nargs="?", type=Path, help="Reviewed GGUF path; required only for import")
    args = parser.parse_args(argv)
    if (args.action == "import") != (args.gguf is not None):
        parser.error("Only import requires a GGUF path")
    actions = {"install": install, "download": download_model, "serve": serve,
               "stop": stop, "status": status, "check": _check_install, "verify": verify_config}
    if not setup:
        if __package__:
            from . import local_model_lifecycle
        else:
            import local_model_lifecycle
        actions.update(install=local_model_lifecycle.install,
                       start=local_model_lifecycle.start,
                       uninstall=local_model_lifecycle.uninstall)
        if __package__:
            from . import local_model_import
        else:
            import local_model_import
        actions.update({"import": lambda: local_model_import.import_model(args.gguf),
                        "rollback": local_model_import.rollback})
    try:
        os.umask(0o077)
        if args.action in {"status", "check", "verify"}:
            result = actions[args.action]()
        else:
            with _lock(ROOT):
                result = actions[args.action]()
        print(json.dumps(result, sort_keys=True))
        return 0
    except (LocalModelError, OSError, subprocess.SubprocessError):
        # Only our own curated exception text is safe for terminal diagnostics.
        error = sys.exc_info()[1]
        print("local-model: " + (str(error) if isinstance(error, LocalModelError) else "Local operation failed; inspect private runtime state"), file=sys.stderr)
        return 2
