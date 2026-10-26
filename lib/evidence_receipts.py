"""Source-bound evidence receipts and mechanical claim checks.

Receipts describe admitted tool responses, not delivery acknowledgement, model
understanding, or exhaustive diagnosis. They detect corruption and stale/cross-
run records; like worker reports, they do not authenticate against the OS user.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import stat

try:
    from .nofollow import open_directory_component
except ImportError:  # Direct entrypoints also put lib itself on sys.path.
    from nofollow import open_directory_component

RECEIPT_DIRECTORY = ".evidence-receipts"
MAX_SESSIONS = 32
MAX_CALLS = 256
MAX_RECORD_BYTES = 20 * 1024
MAX_RECEIPT_BYTES = 8 * 1024 * 1024
MAX_EXPORT_BYTES = 256 * 1024
HEX_ID = re.compile(r"[0-9a-f]{32}\Z")
SHA256 = re.compile(r"[0-9a-f]{64}\Z")


class EvidenceVerificationError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def reject(message="Evidence receipts are missing, unsafe or inconsistent; inspect the retained run without replaying task actions."):
    raise EvidenceVerificationError("INVALID_EVIDENCE_RECEIPTS", message)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def digest(value):
    return hashlib.sha256(value).hexdigest()


def _open_root(path):
    path = Path(path)
    if not path.is_absolute() or path != path.resolve(strict=True):
        reject()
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


def _private_directory(parent, name, *, create=False):
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent)
        except FileExistsError:
            pass
    fd = open_directory_component(name, dir_fd=parent)
    info = os.fstat(fd)
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(fd)
        reject()
    return fd


def _decode(data):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                reject()
            result[key] = value
        return result
    return json.loads(data, object_pairs_hook=pairs,
                      parse_constant=lambda _: reject())


def _read(fd, name):
    child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    try:
        before = os.fstat(child)
        if (not stat.S_ISREG(before.st_mode) or before.st_uid != os.getuid()
                or before.st_nlink != 1 or before.st_mode & 0o077
                or before.st_size > MAX_RECORD_BYTES):
            reject()
        with os.fdopen(child, "rb", closefd=False) as stream:
            raw = stream.read(MAX_RECORD_BYTES + 1)
        after = os.fstat(child)
        if (len(raw) > MAX_RECORD_BYTES
                or (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
                != (after.st_size, after.st_mtime_ns, after.st_ctime_ns)):
            reject()
        return raw, _decode(raw)
    finally:
        os.close(child)


def _write(fd, name, value, *, replace=False):
    raw = encoded(value)
    if len(raw) > MAX_RECORD_BYTES:
        reject("Evidence receipt exceeds its bound; narrow the source path or task.")
    temporary = ".tmp-" + secrets.token_hex(16)
    child = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o400, dir_fd=fd)
    try:
        with os.fdopen(child, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
        else:
            os.link(temporary, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            os.unlink(temporary, dir_fd=fd)
        os.fsync(fd)
    finally:
        try:
            os.unlink(temporary, dir_fd=fd)
        except FileNotFoundError:
            pass
    return digest(raw)


def _storage_bytes(root):
    total = 0
    for name in os.listdir(root):
        if not HEX_ID.fullmatch(name):
            reject()
        directory = _private_directory(root, name)
        try:
            entries = os.listdir(directory)
            if len(entries) > MAX_CALLS + 1:
                reject()
            for entry in entries:
                if entry != "head.json" and not re.fullmatch(r"0[0-9]{3}\.json", entry):
                    reject()
                info = os.stat(entry, dir_fd=directory, follow_symlinks=False)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                        or info.st_nlink != 1 or info.st_mode & 0o077
                        or info.st_size > MAX_RECORD_BYTES):
                    reject()
                total += info.st_size
                if total > MAX_RECEIPT_BYTES:
                    reject()
        finally:
            os.close(directory)
    return total


def record_response(artifacts, workdir, session_id, sequence, previous, name, arguments, result):
    """Persist an admitted response before returning it. Caller holds store lock."""
    parent = root = session = None
    try:
        parent = _open_root(artifacts)
        root = _private_directory(parent, RECEIPT_DIRECTORY, create=True)
        sessions = os.listdir(root)
        if any(not HEX_ID.fullmatch(item) for item in sessions) or len(sessions) > MAX_SESSIONS:
            reject()
        if session_id not in sessions and len(sessions) >= MAX_SESSIONS:
            reject("Evidence receipt session limit reached; start a bounded follow-up rather than reconnecting indefinitely.")
        session = _private_directory(root, session_id, create=True)
        entries = set(os.listdir(session))
        if sequence == 1:
            if entries or previous is not None:
                reject()
        else:
            _, head = _read(session, "head.json")
            if head != {"sequence": sequence - 1, "sha256": previous}:
                reject()
            if entries != {"head.json", *(f"{index:04}.json" for index in range(1, sequence))}:
                reject()
        if not 1 <= sequence <= MAX_CALLS:
            reject()
        receipt = {"version": 1, "artifact_root": str(artifacts), "workdir": str(workdir),
                   "session_id": session_id, "sequence": sequence, "previous_sha256": previous,
                   "tool": name, "arguments": arguments, "source_id": result["source_id"],
                   "result_sha256": digest(encoded(result))}
        # Account for both the immutable record and the new head before writing.
        if _storage_bytes(root) + len(encoded(receipt)) + 128 > MAX_RECEIPT_BYTES:
            reject("Evidence receipt storage limit reached; use a bounded follow-up rather than extending this run.")
        receipt_hash = _write(session, f"{sequence:04}.json", receipt)
        _write(session, "head.json", {"sequence": sequence, "sha256": receipt_hash}, replace=sequence > 1)
        return receipt_hash
    finally:
        for fd in (session, root, parent):
            if fd is not None:
                os.close(fd)


def _adapter():
    path = Path(__file__).resolve().parents[1] / "evidence" / "evidence_mcp.py"
    spec = importlib.util.spec_from_file_location("_harness_evidence_receipt_verifier", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _verified(artifact_dir):
    """Read bounded receipts and reconstruct every response from retained bytes."""
    artifacts = Path(artifact_dir)
    parent = root = None
    states, total, cache, snapshot_bytes = [], 0, {}, 0
    try:
        parent = _open_root(artifacts)
        try:
            root = _private_directory(parent, RECEIPT_DIRECTORY)
        except FileNotFoundError:
            return []
        names = sorted(os.listdir(root))
        if len(names) > MAX_SESSIONS or any(not HEX_ID.fullmatch(name) for name in names):
            reject()
        adapter = _adapter()
        for session_id in names:
            session = _private_directory(root, session_id)
            try:
                head_bytes, head = _read(session, "head.json")
                if (not isinstance(head, dict) or set(head) != {"sequence", "sha256"}
                        or type(head["sequence"]) is not int or not 1 <= head["sequence"] <= MAX_CALLS
                        or not isinstance(head["sha256"], str) or not SHA256.fullmatch(head["sha256"])):
                    reject()
                if set(os.listdir(session)) != {"head.json", *(f"{index:04}.json" for index in range(1, head["sequence"] + 1))}:
                    reject()
                replay = adapter.Session.__new__(adapter.Session)
                replay.artifacts, replay.coverage = artifacts, {}
                previous, workdir, sources, data_by_source = None, None, {}, {}
                searches = []
                output_bytes = 0
                response_counts = {}
                previous_response, response_run = None, 0
                repeated_responses, longest_response_run = 0, 0
                for sequence in range(1, head["sequence"] + 1):
                    raw, record = _read(session, f"{sequence:04}.json")
                    total += len(raw)
                    if total > MAX_RECEIPT_BYTES:
                        reject()
                    if (not isinstance(record, dict) or set(record) != {"version", "artifact_root", "workdir", "session_id", "sequence", "previous_sha256", "tool", "arguments", "source_id", "result_sha256"}
                            or type(record["version"]) is not int or record["version"] != 1
                            or record["artifact_root"] != str(artifacts) or record["session_id"] != session_id
                            or type(record["sequence"]) is not int or record["sequence"] != sequence
                            or record["previous_sha256"] != previous
                            or not isinstance(record["source_id"], str) or not SHA256.fullmatch(record["source_id"])
                            or not isinstance(record["result_sha256"], str) or not SHA256.fullmatch(record["result_sha256"])
                            or not isinstance(record["workdir"], str) or not Path(record["workdir"]).is_absolute()):
                        reject()
                    if workdir is not None and workdir != record["workdir"]:
                        reject()
                    workdir = record["workdir"]
                    replay.workdir = Path(workdir)
                    name = record["tool"]
                    args = adapter.arguments(name, record["arguments"])
                    if args != record["arguments"]:
                        reject()
                    source_id = record["source_id"]
                    if source_id not in cache:
                        directory = _private_directory(parent, ".evidence")
                        try:
                            header, data = replay.load(source_id, directory)
                        finally:
                            os.close(directory)
                        snapshot_bytes += len(data) + len(encoded(header)) + 4
                        if len(cache) >= adapter.MAX_SOURCES or snapshot_bytes > adapter.MAX_STORE:
                            reject()
                        cache[source_id] = (header, data)
                    header, data = cache[source_id]
                    if name == "evidence_index":
                        path = Path(args["path"])
                        if ".." in path.parts:
                            reject()
                        path = path if path.is_absolute() else replay.workdir / path
                        if str(path) != header["source_path"]:
                            reject()
                        result = {**replay.provenance(source_id, header), "snapshot_complete": True, "truncated": False}
                    else:
                        if args["source_id"] != source_id:
                            reject()
                        result = replay.retrieve_snapshot(name, args, header, data)
                    pending = replay.preview_coverage(name, result)
                    result["ok"] = True
                    result_bytes = encoded(result)
                    output_bytes += len(result_bytes)
                    if (digest(result_bytes) != record["result_sha256"]
                            or output_bytes > adapter.SESSION_OUTPUT
                            or len(encoded({"jsonrpc": "2.0", "id": None, "result": adapter.tool_result(result)})) > adapter.MAX_RESPONSE):
                        reject()
                    response_counts[name] = response_counts.get(name, 0) + 1
                    # Scope is admitted receipts, not all attempted calls. A
                    # changed result/source resets the chain even when the
                    # caller repeats exactly the same JSON arguments.
                    response_key = (name, digest(encoded(args)), source_id, record["result_sha256"])
                    response_run = response_run + 1 if response_key == previous_response else 1
                    repeated_responses += int(response_run > 1)
                    longest_response_run = max(longest_response_run, response_run)
                    previous_response = response_key
                    replay.coverage[source_id] = pending
                    sources[source_id] = {**replay.provenance(source_id, header), "session_id": session_id,
                                          "coverage": result["coverage"]}
                    data_by_source[source_id] = data
                    if name == "evidence_search":
                        # Retain bounded machine-derived scan facts, never the
                        # potentially large excerpts, for opt-in requirements.
                        searches.append({key: result[key] for key in (
                            "source_id", "query", "search_byte_start", "search_byte_end",
                            "searched_complete_snapshot", "total_matches")})
                    previous = digest(raw)
                if previous != head["sha256"] or _read(session, "head.json")[0] != head_bytes:
                    reject()
                states.append({"session_id": session_id, "sources": sources, "data": data_by_source,
                               "ranges": replay.coverage, "searches": searches,
                               "usage": {"admitted_responses": head["sequence"],
                                         "responses_by_tool": response_counts,
                                         "canonical_payload_utf8_bytes": output_bytes,
                                         "repeated_responses": repeated_responses,
                                         "longest_response_run": longest_response_run}})
            finally:
                os.close(session)
        if sorted(os.listdir(root)) != names:
            reject()
        return states
    finally:
        for fd in (root, parent):
            if fd is not None:
                os.close(fd)


def _usage(states):
    """Measure replayed payloads, not wire delivery, tokens or model inspection.

    Repeated responses count in full. Source text counts once per source identity
    across all verified sessions. This aggregation never changes the separate
    single-session coverage required when validating a worker's claims.
    """
    calls, payload_bytes, counts, ranges = 0, 0, {}, {}
    repeats, longest_run = 0, 0
    for state in states:
        usage = state["usage"]
        calls += usage["admitted_responses"]
        payload_bytes += usage["canonical_payload_utf8_bytes"]
        repeats += usage["repeated_responses"]
        longest_run = max(longest_run, usage["longest_response_run"])
        for name, count in usage["responses_by_tool"].items():
            counts[name] = counts.get(name, 0) + count
        for source_id, coverage in state["ranges"].items():
            ranges.setdefault(source_id, []).extend(coverage["text"])
    source_bytes = 0
    for spans in ranges.values():
        end = 0
        for left, right in sorted(spans):
            source_bytes += max(0, right - max(left, end))
            end = max(end, right)
    return {"scope": "verified_evidence_receipts", "admitted_responses": calls,
            "responses_by_tool": dict(sorted(counts.items())),
            "canonical_payload_utf8_bytes": payload_bytes,
            "unique_returned_source_bytes": source_bytes,
            "source_identity_count": len(ranges), "session_count": len(states),
            "repetition": {"scope": "consecutive_admitted_responses_per_session",
                           "repeated_response_count": repeats,
                           "longest_identical_run": longest_run,
                           "advisory": "inspect_repeated_evidence" if longest_run >= 3 else None,
                           "task_progress_inferred": False},
            "delivery_acknowledged": False, "model_tokens_measured": False}


def _inspection(states):
    result = {"schema_version": 1, "status": "unavailable", "sessions": [], "sources": [],
              "claims_verified": False, "usage": None,
              "narrative_verified": False, "independently_accepted": False}
    if states:
        result.update(status="verified", sessions=[state["session_id"] for state in states],
                      sources=[source for state in states for source in state["sources"].values()],
                      usage=_usage(states))
    return result


def _bounded_export(result):
    # Range-only references can expand into repeated source quotations. Bound
    # the complete canonical result, not only the worker's compact input.
    if len(encoded(result)) > MAX_EXPORT_BYTES:
        raise EvidenceVerificationError(
            "EVIDENCE_EXPORT_TOO_LARGE",
            "Canonical evidence exceeds the 256 KiB export limit; use fewer or shorter citations and inspect retained evidence in smaller scopes without replaying task actions.")
    return result


def inspect_evidence(artifact_dir):
    """Return machine-derived facts; never accept prose or infer task success."""
    try:
        return _bounded_export(_inspection(_verified(artifact_dir)))
    except EvidenceVerificationError as error:
        result = _inspection([])
        result.update(status="invalid", code=error.code, error=str(error))
        return result
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        result = _inspection([])
        result.update(status="invalid", code="INVALID_EVIDENCE_RECEIPTS",
                      error="Evidence receipts could not be verified; inspect the retained run without replaying task actions.")
        return result


def _verify_claims(states, claims):
    """Check claims against one already reconstructed receipt state."""
    try:
        if len(states) != 1:
            raise EvidenceVerificationError("EVIDENCE_SESSION_UNVERIFIED", "Evidence claims require exactly one verified evidence session; do not combine reconnect coverage or replay task actions to repair a report.")
        state = states[0]
        if not isinstance(claims, list) or not 1 <= len(claims) <= 32:
            raise EvidenceVerificationError("INVALID_EVIDENCE_CLAIMS", "Supply 1 to 32 evidence claims, one for every observed source.")
        actual, seen, verified = state["sources"], set(), []
        for claim in claims:
            if (not isinstance(claim, dict) or set(claim) != {"source_id", "read_complete", "citations"}
                    or not isinstance(claim["source_id"], str) or claim["source_id"] not in actual
                    or claim["source_id"] in seen or type(claim["read_complete"]) is not bool
                    or not isinstance(claim["citations"], list) or len(claim["citations"]) > 16):
                raise EvidenceVerificationError("INVALID_EVIDENCE_CLAIMS", "Each observed source needs one claim with source_id, boolean read_complete and at most 16 citations; unknown or duplicate sources are not accepted.")
            source_id = claim["source_id"]
            source, data = actual[source_id], state["data"][source_id]
            if claim["read_complete"] != source["coverage"]["read_tool_complete"]:
                raise EvidenceVerificationError("FALSE_EVIDENCE_COVERAGE", "read_complete must match cumulative evidence_read coverage; a search, excerpt or EOF page does not establish a complete source read.")
            citations = []
            for citation in claim["citations"]:
                required = {"byte_start", "byte_end"}
                if (not isinstance(citation, dict) or not required <= set(citation)
                        or set(citation) - (required | {"quote", "line_start", "line_end"})
                        or ("line_start" in citation) != ("line_end" in citation)
                        or type(citation["byte_start"]) is not int or type(citation["byte_end"]) is not int
                        or not 0 <= citation["byte_start"] < citation["byte_end"] <= len(data)
                        or citation["byte_end"] - citation["byte_start"] > 8192
                        or ("quote" in citation and (not isinstance(citation["quote"], str)
                                                     or not 1 <= len(citation["quote"]) <= 2048))):
                    raise EvidenceVerificationError("INVALID_EVIDENCE_CITATION", "Citations require bounded byte_start/byte_end for at most 2048 characters; an exact quote and both physical line numbers are optional.")
                start, end = citation["byte_start"], citation["byte_end"]
                try:
                    quote = data[start:end].decode("utf-8")
                except UnicodeError as error:
                    raise EvidenceVerificationError("INVALID_EVIDENCE_CITATION", "Citation offsets must be UTF-8 boundaries in the retained source.") from error
                if len(quote) > 2048:
                    raise EvidenceVerificationError("INVALID_EVIDENCE_CITATION", "Each citation is limited to 2048 source characters; use a smaller exact range.")
                if (("quote" in citation and citation["quote"] != quote)
                        or not any(left <= start and end <= right for left, right in state["ranges"][source_id]["text"])):
                    raise EvidenceVerificationError("FALSE_EVIDENCE_CITATION", "Quote and byte range must match retained UTF-8 text actually returned by evidence tools; do not reconstruct missing text.")
                line_start = data.count(b"\n", 0, start) + 1
                line_end = data.count(b"\n", 0, end - 1) + 1
                if "line_start" in citation and (type(citation["line_start"]) is not int
                        or type(citation["line_end"]) is not int
                        or citation["line_start"] != line_start or citation["line_end"] != line_end):
                    raise EvidenceVerificationError("FALSE_EVIDENCE_LINE", "Use physical source line numbers from evidence tools, not printed record identifiers; omit both optional line fields if unknown.")
                citations.append({**citation, "quote": quote, "line_start": line_start, "line_end": line_end})
            seen.add(source_id)
            verified.append({"source_id": source_id, "sha256": source["sha256"], "source_bytes": source["source_bytes"],
                             "read_complete": claim["read_complete"], "coverage": source["coverage"], "citations": citations})
        if seen != set(actual):
            raise EvidenceVerificationError("MISSING_EVIDENCE_SOURCE", "Include exactly one claim for every source observed by this evidence session.")
        return verified
    except EvidenceVerificationError:
        raise
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError) as error:
        raise EvidenceVerificationError("INVALID_EVIDENCE_RECEIPTS", "Evidence claims could not be verified against retained receipts and source bytes; inspect the run without replaying actions.") from error


def verify_evidence_report(artifact_dir, claims, *, contract=None):
    """Return canonical inspection and claims from one coherent receipt replay."""
    try:
        states = _verified(artifact_dir)
        verified = _verify_claims(states, claims)
        result = {**_inspection(states), "claims": verified, "claims_verified": True}
        if contract is not None:
            if __package__:
                from . import evidence_task_contracts
            else:
                import evidence_task_contracts
            result["task_verification"] = evidence_task_contracts.evaluate(states, verified, contract)
        return _bounded_export(result)
    except EvidenceVerificationError:
        raise
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, RecursionError) as error:
        raise EvidenceVerificationError("INVALID_EVIDENCE_RECEIPTS", "Evidence claims could not be verified against retained receipts and source bytes; inspect the run without replaying actions.") from error


def verify_claims(artifact_dir, claims):
    """Backward-compatible claims-only view of the same mechanical verification."""
    return verify_evidence_report(artifact_dir, claims)["claims"]
