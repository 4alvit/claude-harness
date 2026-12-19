"""Offline, pinned model-tokenizer diagnostics; never authorize a provider request.

The measured strings are canonical request JSON with image transport removed.
They are not the provider's chat template, visual tokens, usage, or billable input.
Only the explicit ``fetch`` CLI action below has a network code path.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
from pathlib import Path
import stat
import tempfile
import subprocess
import sys
import threading

BACKEND_VERSION = "0.23.3"
METHOD = "pinned_model_tokenizer_json_diagnostic_v1"
MAX_ASSET_BYTES = 32 * 1024 * 1024
MAX_TEXT_BYTES = 256 * 1024
COUNT_TIMEOUT_SECONDS = 3
_COUNT_SLOTS = threading.BoundedSemaphore(2)
MAX_HELPER_BYTES = 4 * MAX_TEXT_BYTES + 16384
DEFAULT_CACHE = Path(__file__).resolve().parents[1] / ".state" / "tokenizers"
# Official model-author assets checked on 2026-10-05. A route mapping describes
# the requested model, not proof of a hosted endpoint's checkpoint or template.
REGISTRY = {
    "north": {
        "route": "cohere/north-mini-code:free",
        "repo": "CohereLabs/North-Mini-Code-1.0",
        "revision": "d11e61a842617a22dc328552fa5bb86231ee4f37",
        "sha256": "14bd1c49d7d11874921d324986713df4be21cd06060530c497dacef99919b7a5",
        "bytes": 28217141,
    },
    "nemotron": {
        "route": "nvidia/nemotron-3-super-120b-a12b:free",
        "repo": "nvidia/NVIDIA-Nemotron-3-Super-120B-A12B-FP8",
        "revision": "744b1880a37996c5d56bf454ae164dfd74d77c4e",
        "sha256": "623c34567aebb18582765289fbe23d901c62704d6518d71866e0e58db892b5b7",
        "bytes": 17077484,
    },
}
HEALTH_KEYS = frozenset({
    "tokenizer_status", "tokenizer_method", "tokenizer_backend",
    "tokenizer_fingerprint", "tokenizer_source", "tokenizer_exact_request",
    "tokenizer_anthropic_json_tokens", "tokenizer_converted_json_tokens",
})


class TokenizerUnavailable(ValueError):
    """Fixed status codes only; no input, exception details, or local paths."""


def _backend():
    try:
        backend = importlib.import_module("tokenizers")
    except ImportError:
        raise TokenizerUnavailable("backend_unavailable") from None
    if getattr(backend, "__version__", None) != BACKEND_VERSION:
        raise TokenizerUnavailable("backend_version_mismatch")
    return backend


def _asset_path(entry, cache_dir):
    return Path(cache_dir) / (entry["sha256"] + ".json")


def _read_asset(entry, cache_dir):
    # Hash bytes actually read on every measurement. No previous ready status
    # survives an on-disk replacement, and no downloaded model code executes.
    try:
        # cache_dir is the reviewed --cache-dir and the filename is the registry entry's sha256 plus .json;
        # the read is O_NOFOLLOW and every byte is checked against that digest below.
        fd = os.open(_asset_path(entry, cache_dir), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # NOSONAR
    except FileNotFoundError:
        raise TokenizerUnavailable("asset_missing") from None
    except OSError:
        raise TokenizerUnavailable("asset_invalid") from None
    try:
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size != entry["bytes"] or info.st_size > MAX_ASSET_BYTES:
                raise TokenizerUnavailable("asset_invalid")
            raw = stream.read(MAX_ASSET_BYTES + 1)
    except OSError:
        raise TokenizerUnavailable("asset_invalid") from None
    if len(raw) != entry["bytes"] or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
        raise TokenizerUnavailable("asset_invalid")
    return raw


def _load(entry, cache_dir):
    backend = _backend()
    raw = _read_asset(entry, cache_dir)
    try:
        tokenizer = backend.Tokenizer.from_str(raw.decode("utf-8"))
        tokenizer.no_truncation()
        tokenizer.no_padding()
    except Exception:
        raise TokenizerUnavailable("asset_invalid") from None
    return tokenizer


def _run_count(entry, cache_dir, anthropic_json, converted_json):
    # Concurrent HTTP requests may arrive outside the coordinator. Diagnostics
    # must not fan out into unbounded native-tokenizer processes or memory use.
    if not _COUNT_SLOTS.acquire(blocking=False):
        raise TokenizerUnavailable("busy")
    try:
        return _run_count_child(entry, cache_dir, anthropic_json, converted_json)
    finally:
        _COUNT_SLOTS.release()


def _run_count_child(entry, cache_dir, anthropic_json, converted_json):
    # A native regex/BPE implementation may be slow on adversarial text. A
    # thread timeout cannot stop it: use a short-lived child, killed on timeout.
    # -I excludes caller PYTHONPATH; the selected interpreter's installed pinned
    # backend is used. No source text, stdin, or exceptions are logged.
    request = json.dumps({"entry": entry, "cache_dir": str(cache_dir),
                          "anthropic": anthropic_json, "converted": converted_json}, ensure_ascii=False)
    try:
        process = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "_count"],
                                 input=request, text=True, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, timeout=COUNT_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise TokenizerUnavailable("timeout") from None
    except OSError:
        raise TokenizerUnavailable("helper_unavailable") from None
    try:
        response = json.loads(process.stdout)
        status = response["status"]
        if process.returncode != 0:
            if status not in {"asset_missing", "asset_invalid", "backend_unavailable", "backend_version_mismatch", "tokenization_failed"}:
                status = "tokenization_failed"
            raise TokenizerUnavailable(status)
        if status != "ready":
            raise ValueError
        incoming, converted = response["incoming"], response["converted"]
        if type(incoming) is not int or incoming < 0 or (converted is not None and (type(converted) is not int or converted < 0)):
            raise ValueError
        return incoming, converted
    except TokenizerUnavailable:
        raise
    except (ValueError, TypeError, KeyError):
        raise TokenizerUnavailable("tokenization_failed") from None


def _disable_helper_network():
    # Child-local guard also applies under -I, where caller sitecustomize is
    # intentionally ignored. The helper needs only local asset reads and pipes.
    import socket

    def denied(*args, **kwargs):
        raise OSError("Tokenizer helper network access is disabled")

    socket.socket.connect = denied
    socket.socket.connect_ex = denied
    socket.create_connection = denied
    socket.getaddrinfo = denied


def _count_main():
    _disable_helper_network()
    try:
        raw = sys.stdin.buffer.read(MAX_HELPER_BYTES + 1)
        if len(raw) > MAX_HELPER_BYTES:
            raise TokenizerUnavailable("tokenization_failed")
        request = json.loads(raw)
        # The parent supplies only its reviewed entry. The child accepts no
        # executable code, remote loader, callback, or template from the asset.
        tokenizer = _load(request["entry"], request["cache_dir"])
        incoming = len(tokenizer.encode(request["anthropic"], add_special_tokens=False).ids)
        text = request["converted"]
        converted = None if text is None else len(tokenizer.encode(text, add_special_tokens=False).ids)
        print(json.dumps({"status": "ready", "incoming": incoming, "converted": converted}))
        return 0
    except Exception as error:
        status = str(error) if isinstance(error, TokenizerUnavailable) else "tokenization_failed"
        print(json.dumps({"status": status}))
        return 2


def diagnostics(selection: dict, anthropic_json: str, converted_json: str | None = None, *, cache_dir=None) -> dict:
    """Measure bounded complete strings, with a content-free honest fallback.

    A 256 KiB cap per serialization bounds native tokenizer work and output
    allocation. No chunks, truncation, prompt cache, downloads, or model code.
    A short-lived process bounds native encoding to three seconds and releases
    the tokenizer afterward; no request or tokenizer objects persist in memory.
    """
    result = {"tokenizer_status": "unsupported_route", "tokenizer_method": METHOD,
              "tokenizer_exact_request": False,
              "tokenizer_anthropic_json_tokens": None, "tokenizer_converted_json_tokens": None}
    route = selection.get("catalog_id")
    entry = next((entry for entry in REGISTRY.values() if entry["route"] == route), None)
    if entry is None:
        return result
    result.update(tokenizer_fingerprint=entry["sha256"],
                  tokenizer_source=f"{entry['repo']}@{entry['revision']}",
                  tokenizer_backend=f"tokenizers/{BACKEND_VERSION}")
    if selection.get("fcc_model") != "open_router/" + route or selection.get("hugging_face_id") != entry["repo"]:
        result["tokenizer_status"] = "route_mismatch"
        return result
    if any(len(value.encode("utf-8")) > MAX_TEXT_BYTES for value in (anthropic_json, converted_json) if value is not None):
        result["tokenizer_status"] = "input_limit"
        return result
    try:
        _backend()  # Missing optional backend falls back without spawning.
        incoming, converted = _run_count(entry, DEFAULT_CACHE if cache_dir is None else cache_dir, anthropic_json, converted_json)
        result.update(tokenizer_status="ready", tokenizer_anthropic_json_tokens=incoming,
                      tokenizer_converted_json_tokens=converted)
    except TokenizerUnavailable as error:
        result["tokenizer_status"] = str(error)
    except Exception:
        result["tokenizer_status"] = "tokenization_failed"
    return result


def fetch_asset(alias: str, *, cache_dir=None):
    """Explicit setup only: retrieve one reviewed immutable public asset."""
    import urllib.request
    entry = REGISTRY[alias]
    cache = DEFAULT_CACHE if cache_dir is None else Path(cache_dir)
    url = f"https://huggingface.co/{entry['repo']}/resolve/{entry['revision']}/tokenizer.json"
    with urllib.request.urlopen(url, timeout=30) as response:
        raw = response.read(MAX_ASSET_BYTES + 1)
    if len(raw) != entry["bytes"] or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
        raise TokenizerUnavailable("download_fingerprint_mismatch")
    # cache is that same reviewed directory: created 0700 here, and the asset name is the registry digest.
    cache.mkdir(parents=True, exist_ok=True, mode=0o700)  # NOSONAR
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=cache, prefix=".tokenizer-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, _asset_path(entry, cache))  # NOSONAR
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return {"status": "asset_ready", "alias": alias, "sha256": entry["sha256"],
            "bytes": len(raw), "source": url}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("status", "fetch"))
    parser.add_argument("model", choices=tuple(REGISTRY))
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE)
    args = parser.parse_args(argv)
    try:
        if args.action == "fetch":
            result = fetch_asset(args.model, cache_dir=args.cache_dir)
        else:
            entry = REGISTRY[args.model]
            result = diagnostics({"catalog_id": entry["route"], "fcc_model": "open_router/" + entry["route"], "hugging_face_id": entry["repo"]}, "{}", cache_dir=args.cache_dir)
        print(json.dumps(result, indent=2))
        return 0 if result.get("status") == "asset_ready" or result.get("tokenizer_status") == "ready" else 2
    except Exception as error:
        # The exception from a downloader/backend can contain a URL or content.
        print(json.dumps({"status": str(error) if isinstance(error, TokenizerUnavailable) else "setup_failed"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(_count_main() if sys.argv[1:] == ["_count"] else main())
