"""Inspect a pinned public provider catalog without configuring inference."""
from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager
from datetime import date, datetime, timezone
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import time
import unicodedata

try:
    from .nofollow import open_directory_component
except ImportError:
    from nofollow import open_directory_component

ROOT = Path(__file__).resolve().parents[1]
BUNDLED = ROOT / "catalogs/free-llm-apis"
REPOSITORY = "https://github.com/mnfst/awesome-free-llm-apis"
HOST = "raw.githubusercontent.com"
MAX_CATALOG_BYTES = 2 * 1024 * 1024
MAX_BUNDLE_BYTES = 16 * 1024 * 1024
MAX_DEPTH = 12
SAFETY = {"selection_status": "candidate_only", "inference_allowed": False, "claims_verified": False}
QUALIFICATION = [
    "Check current official pricing, free-plan quota, account eligibility and overage behavior.",
    "Review the exact provider's data handling and permitted task scope.",
    "Confirm the exact endpoint/model, tools, tool results, streaming, modalities and context limits.",
    "Run an explicitly authorized bounded synthetic probe; retain failures and route evidence.",
    "Accept a scoped task through independent checks before adding a reviewed harness route.",
]


class DiscoveryError(ValueError):
    """The catalog or explicit discovery operation cannot be validated."""


def _reject(message):
    raise DiscoveryError(message)


def _text(value, *, maximum=8192):
    if (not isinstance(value, str) or not value or len(value) > maximum
            or any(unicodedata.category(char) in {"Cc", "Cf", "Cs"} for char in value)):
        _reject("Catalog contains an invalid, excessive or control-bearing string")
    return value


def _fields(value, expected):
    if not isinstance(value, dict) or set(value) != set(expected):
        _reject("Catalog contains missing or unsupported fields")


def _objects(value, maximum):
    if not isinstance(value, list) or len(value) > maximum:
        _reject("Catalog list is invalid or exceeds its bound")
    return value


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            _reject("Duplicate JSON field")
        result[key] = value
    return result


def _strict_json(raw, maximum):
    if not isinstance(raw, bytes) or len(raw) > maximum:
        _reject("Catalog exceeds its byte bound")
    try:
        text = raw.decode("utf-8")
        depth, quoted, escaped = 0, False, False
        for char in text:
            if quoted:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    quoted = False
            elif char == '"':
                quoted = True
            elif char in "[{":
                depth += 1
                if depth > MAX_DEPTH:
                    _reject("Catalog JSON nesting exceeds its bound")
            elif char in "]}":
                depth -= 1
        return json.loads(text, object_pairs_hook=_pairs,
                          parse_constant=lambda _: _reject("Nonfinite JSON number"),
                          parse_float=lambda _: _reject("Catalog numbers must be integers"))
    except (UnicodeError, ValueError, RecursionError) as error:
        if isinstance(error, DiscoveryError):
            raise
        raise DiscoveryError("Invalid UTF-8 catalog JSON") from None


def parse_catalog(raw: bytes) -> dict:
    """Validate upstream's data schema; none of its claims become verified."""
    value = _strict_json(raw, MAX_CATALOG_BYTES)
    _fields(value, ("lastUpdated", "providers", "footnotes", "glossary"))
    try:
        stamp = _text(value["lastUpdated"], maximum=10)
        if date.fromisoformat(stamp).isoformat() != stamp:
            _reject("Invalid catalog update date")
    except ValueError:
        raise DiscoveryError("Invalid catalog update date") from None
    notes = set()
    for note in _objects(value["footnotes"], 1000):
        _fields(note, ("id", "text"))
        if type(note["id"]) is not int or not 1 <= note["id"] <= 10000 or note["id"] in notes:
            _reject("Invalid or duplicate footnote ID")
        notes.add(note["id"])
        _text(note["text"])
    providers, count = set(), 0
    for provider in _objects(value["providers"], 100):
        _fields(provider, ("name", "category", "country", "flag", "url", "baseUrl", "description", "footnoteRef", "models"))
        for field in ("name", "category", "country", "flag", "url", "baseUrl", "description"):
            _text(provider[field])
        key = provider["name"].casefold()
        if key in providers:
            _reject("Duplicate provider name")
        providers.add(key)
        if provider["category"] not in {"provider_api", "inference_provider"}:
            _reject("Unknown provider category")
        if not re.fullmatch(r"[A-Z]{2}", provider["country"]):
            _reject("Invalid provider country")
        reference = provider["footnoteRef"]
        if reference is not None and (type(reference) is not int or reference not in notes):
            _reject("Unknown provider footnote")
        identifiers = set()
        for model in _objects(provider["models"], 1000):
            count += 1
            if count > 5000:
                _reject("Catalog model count exceeds its bound")
            _fields(model, ("id", "name", "context", "maxOutput", "modality", "rateLimit"))
            for field in ("name", "context", "maxOutput", "modality", "rateLimit"):
                _text(model[field])
            if model["id"] is not None:
                identifier = _text(model["id"], maximum=512)
                if identifier in identifiers:
                    _reject("Duplicate model ID within a provider")
                identifiers.add(identifier)
    terms = set()
    for term in _objects(value["glossary"], 100):
        _fields(term, ("abbreviation", "meaning"))
        for field in term:
            _text(term[field])
        if term["abbreviation"] in terms:
            _reject("Duplicate glossary abbreviation")
        terms.add(term["abbreviation"])
    return value


def _revision(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        _reject("Revision must be an exact 40-character lowercase Git commit ID")
    return value


def _sha256(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        _reject("Expected SHA-256 must be 64 lowercase hexadecimal characters")
    return value


def _url(revision):
    return f"https://{HOST}/mnfst/awesome-free-llm-apis/{_revision(revision)}/data.json"


def _source(value, raw):
    _fields(value, ("schema_version", "repository", "revision", "path", "url", "sha256", "retrieved_at", "license"))
    if (type(value["schema_version"]) is not int or value["schema_version"] != 1
            or value["repository"] != REPOSITORY or value["path"] != "data.json"
            or value["license"] != "CC0-1.0" or value["url"] != _url(value["revision"])):
        _reject("Catalog source does not match the fixed upstream repository")
    if _sha256(value["sha256"]) != hashlib.sha256(raw).hexdigest():
        _reject("Catalog SHA-256 does not match its source record")
    try:
        stamp = _text(value["retrieved_at"], maximum=40)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", stamp):
            _reject("Catalog retrieval time must be explicit UTC")
        datetime.fromisoformat(stamp[:-1] + "+00:00")
    except ValueError:
        raise DiscoveryError("Invalid catalog retrieval time") from None
    return value


@contextmanager
def _parent(path):
    path = Path(path)
    if ".." in path.parts:
        _reject("Catalog paths cannot contain parent traversal")
    path = Path(os.path.abspath(path))
    descriptor = None
    try:
        descriptor = open_directory_component(path.anchor)
        for part in path.parts[1:-1]:
            child = open_directory_component(part, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor, path.name
    except OSError:
        raise DiscoveryError("Catalog file or network operation failed; use regular files through real directories") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def _read_regular(path, maximum):
    with _parent(path) as (parent, name):
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        try:
            before = os.fstat(descriptor)
            if not stat.S_ISREG(before.st_mode) or before.st_size > maximum:
                _reject("Catalog input must be a bounded regular file, not a link or device")
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                raw = stream.read(maximum + 1)
            after = os.fstat(descriptor)
            if (len(raw) > maximum or len(raw) != after.st_size
                    or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                    != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
                _reject("Catalog input changed while reading or exceeded its bound")
            return raw
        finally:
            os.close(descriptor)


def load_catalog(catalog_file=None) -> dict:
    """Load the bundled snapshot or one self-contained explicitly selected bundle."""
    if catalog_file is None:
        raw = _read_regular(BUNDLED / "data.json", MAX_CATALOG_BYTES)
        source = _strict_json(_read_regular(BUNDLED / "source.json", 16384), 16384)
    else:
        bundle = _strict_json(_read_regular(catalog_file, MAX_BUNDLE_BYTES), MAX_BUNDLE_BYTES)
        _fields(bundle, ("schema_version", "source", "catalog_text"))
        if type(bundle["schema_version"]) is not int or bundle["schema_version"] != 1 or not isinstance(bundle["catalog_text"], str):
            _reject("Invalid catalog bundle schema")
        try:
            raw = bundle["catalog_text"].encode("utf-8")
        except UnicodeError:
            raise DiscoveryError("Invalid catalog bundle text") from None
        source = bundle["source"]
    return {"source": _source(source, raw), "catalog": parse_catalog(raw)}


def _registry():
    """Read only the literal source registry; never import provider runtimes."""
    try:
        tree = ast.parse(_read_regular(ROOT / "lib/model_policy.py", 256 * 1024))
        values = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                  and any(isinstance(target, ast.Name) and target.id == "REGISTRY" for target in node.targets)]
        if len(values) != 1 or not isinstance(values[0], dict):
            return None
        registry = values[0]
        return {entry["id"]: alias for alias, entry in registry.items()
                if isinstance(alias, str) and isinstance(entry, dict) and isinstance(entry.get("id"), str)}
    except (OSError, ValueError, SyntaxError, TypeError, AttributeError):
        return None


def _candidates(loaded, provider=None):
    providers = loaded["catalog"]["providers"]
    if provider is not None:
        _text(provider, maximum=256)
        providers = [item for item in providers if item["name"].casefold() == provider.casefold()]
        if not providers:
            _reject("Unknown provider; use its exact catalog name")
    registry = _registry()
    for item in providers:
        for model in item["models"]:
            if model["id"] is None:
                continue
            matching_provider = item["name"] == "OpenRouter" and item["baseUrl"] == "https://openrouter.ai/api/v1"
            alias = registry.get(model["id"]) if matching_provider and registry is not None else None
            overlap = ("not_assessed" if not matching_provider else "source_registry_unavailable" if registry is None
                       else "source_registry_match" if alias is not None else "no_exact_source_registry_match")
            yield {**SAFETY, "provider": item["name"], "model_id": model["id"], "name": model["name"],
                   "claims": {"context": model["context"], "max_output": model["maxOutput"],
                              "modality": model["modality"], "rate_limit": model["rateLimit"],
                              "provider_description": item["description"], "base_url": item["baseUrl"],
                              "signup_url": item["url"]},
                   "existing_route_check": overlap,
                   "existing_route": None if alias is None else {"backend": "fcc", "selector": alias,
                       "match": "source_registry_match", "availability_verified": False},
                   "qualification_required": QUALIFICATION}


def _envelope(loaded):
    return {"schema_version": 1, **SAFETY, "source": loaded["source"],
            "source_integrity": "sha256_matches_record; provenance is not independently authenticated",
            "catalog_updated_claim": loaded["catalog"]["lastUpdated"]}


def list_candidates(loaded, provider=None, limit=20, offset=0) -> dict:
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or not 0 <= offset <= 5000:
        _reject("Limit must be 1..100 and offset 0..5000")
    rows = sorted(_candidates(loaded, provider), key=lambda row: (row["provider"].casefold(), row["model_id"]))
    return {**_envelope(loaded), "total": len(rows), "offset": offset, "limit": limit,
            "candidates": rows[offset:offset + limit], "qualification_required": QUALIFICATION}


def inspect_candidate(loaded, provider, model) -> dict:
    _text(model, maximum=512)
    rows = [row for row in _candidates(loaded, provider) if row["model_id"] == model]
    if len(rows) != 1:
        _reject("Unknown exact model ID for the selected provider")
    item = next(item for item in loaded["catalog"]["providers"] if item["name"] == rows[0]["provider"])
    notes = [note["text"] for note in loaded["catalog"]["footnotes"] if note["id"] == item["footnoteRef"]]
    return {**_envelope(loaded), "candidate": rows[0], "provider_notes_claims": notes,
            "qualification_required": QUALIFICATION}


def _download_once(revision, timeout):
    connection = http.client.HTTPSConnection(HOST, timeout=timeout)
    deadline = time.monotonic() + timeout
    try:
        connection.request("GET", _url(revision).split(HOST, 1)[1],
                           headers={"Accept": "application/json", "Accept-Encoding": "identity", "User-Agent": "claude-harness-provider-discovery/1"})
        response = connection.getresponse()
        if response.status != 200:
            _reject("Fixed catalog fetch requires HTTP 200; redirects and retries are disabled")
        lengths = response.headers.get_all("Content-Length", [])
        if (len(lengths) > 1 or (lengths and (not lengths[0].isascii() or not lengths[0].isdecimal()
                or int(lengths[0]) > MAX_CATALOG_BYTES))):
            _reject("Invalid or excessive catalog Content-Length")
        encodings = response.headers.get_all("Content-Encoding", [])
        transfers = response.headers.get_all("Transfer-Encoding", [])
        if len(encodings) > 1 or (encodings and encodings[0].lower() != "identity"):
            _reject("Encoded catalog responses are unsupported")
        if len(transfers) > 1 or (transfers and (transfers[0].lower() != "chunked" or lengths)):
            _reject("Ambiguous catalog response framing")
        raw = bytearray()
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _reject("Catalog response exceeded its read deadline")
            if connection.sock is not None:
                connection.sock.settimeout(remaining)
            chunk = response.read1(min(65536, MAX_CATALOG_BYTES + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
            if len(raw) > MAX_CATALOG_BYTES:
                _reject("Catalog response exceeds its byte bound")
        if lengths and len(raw) != int(lengths[0]):
            _reject("Truncated catalog response")
        return bytes(raw)
    finally:
        connection.close()


def _download(revision, timeout):
    # The parent deadline covers DNS, TLS and headers, not just socket-idle time.
    # The child has no inherited environment, provider imports or inference path.
    command = [sys.executable, "-E", "-s", "-S", str(Path(__file__).resolve()),
               "--_fetch-child", _revision(revision), str(timeout)]
    try:
        # The child is this file under -E -s -S with an empty environment, and the revision is already the
        # validated 40-hex commit id from _revision(), so it cannot be read as an option.
        result = subprocess.run(command, env={}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,  # NOSONAR
                                stderr=subprocess.DEVNULL, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise DiscoveryError("Catalog fetch exceeded its total deadline; child stopped") from None
    if result.returncode != 0 or len(result.stdout) > MAX_CATALOG_BYTES:
        _reject("Fixed catalog fetch failed; no redirect or retry was attempted")
    return result.stdout


def _download_child(revision, timeout):
    try:
        sys.stdout.buffer.write(_download_once(_revision(revision), float(timeout)))
        return 0
    except (DiscoveryError, OSError, ValueError, http.client.HTTPException):
        return 2


def fetch_catalog(revision, expected_sha256, output, timeout=30) -> dict:
    """Fetch exactly one pinned data file into a new bundle; never activate it."""
    _revision(revision)
    _sha256(expected_sha256)
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 1 <= timeout <= 120:
        _reject("Fetch timeout must be 1..120 seconds")
    # Check before the download; atomic hard-link publication also refuses replacement.
    with _parent(output) as (parent, name):
        try:
            os.stat(name, dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            _reject("Output already exists; choose a new bundle path")
        raw = _download(revision, timeout)
        parse_catalog(raw)
        source = {"schema_version": 1, "repository": REPOSITORY, "revision": revision, "path": "data.json",
                  "url": _url(revision), "sha256": expected_sha256,
                  "retrieved_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), "license": "CC0-1.0"}
        _source(source, raw)
        bundle = json.dumps({"schema_version": 1, "source": source, "catalog_text": raw.decode("utf-8")}, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
        if len(bundle) > MAX_BUNDLE_BYTES:
            _reject("Catalog bundle exceeds its byte bound")
        temporary = ".provider-candidates-" + secrets.token_hex(16) + ".tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(bundle)
                stream.flush()
                os.fsync(stream.fileno())
            os.link(temporary, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
        finally:
            os.unlink(temporary, dir_fd=parent)
    return {"schema_version": 1, **SAFETY, "source": source, "output": str(Path(output).absolute()), "activated": False}


def _render(result):
    print("Provider candidates — catalog claims only; inference is disabled.")
    print(f"Source revision: {result['source']['revision']}  SHA-256: {result['source']['sha256']}")
    if "output" in result:
        print(f"Saved new bundle: {result['output']} (not activated)")
        return
    if "total" in result:
        print(f"Showing {len(result['candidates'])} of {result['total']} candidates; offset {result['offset']}.")
    for row in result.get("candidates", [result.get("candidate")]):
        claims = row["claims"]
        print(f"\n{row['provider']} / {row['model_id']}")
        print(f"  Claims: {claims['modality']}; context {claims['context']}; output {claims['max_output']}")
        print(f"  Quota claim: {claims['rate_limit']}")
        if row["existing_route"]:
            print(f"  Source registry overlap: FCC {row['existing_route']['selector']}; availability unverified")
        if "candidate" in result:
            print(f"  Provider claim: {claims['provider_description']}")
            print(f"  Listed endpoint: {claims['base_url']}\n  Listed signup: {claims['signup_url']}")
    for note in result.get("provider_notes_claims", []):
        print(f"\nProvider note (unverified): {note}")
    print("\nBefore using a candidate:")
    for step in result["qualification_required"]:
        print(f"- {step}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("list", "inspect", "fetch"):
        child = commands.add_parser(command)
        child.add_argument("--json", action="store_true", help="Print machine-readable JSON")
        if command != "fetch":
            child.add_argument("--catalog-file", type=Path, help="Explicit self-contained catalog bundle; default is the bundled snapshot")
            child.add_argument("--provider", required=command == "inspect", help="Exact catalog provider name (case-insensitive)")
        if command == "list":
            child.add_argument("--limit", type=int, default=20)
            child.add_argument("--offset", type=int, default=0)
        elif command == "inspect":
            child.add_argument("--model", required=True, help="Exact model ID within that provider")
        else:
            child.add_argument("--revision", required=True)
            child.add_argument("--sha256", required=True, help="Expected SHA-256 of raw upstream data.json")
            child.add_argument("--output", required=True, type=Path, help="New bundle file; existing paths are never overwritten")
            child.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args(argv)
    try:
        if os.environ.get("HARNESS_RUN_DIR") or os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"):
            _reject("Provider discovery is a host operation, unavailable to delegated workers")
        if args.command == "fetch":
            result = fetch_catalog(args.revision, args.sha256, args.output, args.timeout)
        else:
            loaded = load_catalog(args.catalog_file)
            result = (list_candidates(loaded, args.provider, args.limit, args.offset) if args.command == "list"
                      else inspect_candidate(loaded, args.provider, args.model))
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        else:
            _render(result)
        return 0
    except (DiscoveryError, OSError, http.client.HTTPException) as error:
        message = str(error) if isinstance(error, DiscoveryError) else "Catalog file or network operation failed; no route was activated"
        if args.json:
            print(json.dumps({"schema_version": 1, **SAFETY, "error": message}))
        else:
            print(f"Provider discovery failed: {message}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "--_fetch-child":
        raise SystemExit(_download_child(sys.argv[2], sys.argv[3]))
    raise SystemExit(main())
