"""Host-authored evidence requirements over one verified receipt replay.

These predicates check selected evidence, not prose, reasoning, application
behavior or general task completeness. Callers retain process-failure semantics.
"""
from __future__ import annotations

import hashlib
from pathlib import PurePosixPath
import re

if __package__:
    from .operation_contracts import dumps, validate
else:
    from operation_contracts import dumps, validate

MAX_CONTRACT_BYTES = 16 * 1024
MAX_REQUIREMENTS = 24
_BASE = {
    "id": {"type": "string", "pattern": r"^[A-Za-z0-9_.-]{1,64}$", "maxLength": 64},
    "source_path": {"type": "string", "minLength": 1, "maxLength": 4096},
    "source_sha256": {"type": "string", "pattern": r"^[0-9a-f]{64}$", "maxLength": 64},
}


def _requirement(kind, extra=None):
    properties = {**_BASE, "kind": {"const": kind}, **(extra or {})}
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


CONTRACT_SCHEMA = {
    "type": "object", "properties": {
        "version": {"type": "integer", "const": 1},
        "requirements": {"type": "array", "minItems": 1, "maxItems": MAX_REQUIREMENTS,
                         "items": {"oneOf": [
                             _requirement("complete_line", {"contains": {"type": "string", "minLength": 1, "maxLength": 512}}),
                             _requirement("read_complete"),
                             _requirement("literal_search", {"query": {"type": "string", "minLength": 1, "maxLength": 512}}),
                         ]}},
    }, "required": ["version", "requirements"], "additionalProperties": False,
}


def validate_contract(contract):
    """Validate bounded explicit predicates without reading mutable source files."""
    validate(contract, CONTRACT_SCHEMA)
    if len(dumps(contract).encode("utf-8")) > MAX_CONTRACT_BYTES:
        raise ValueError("Evidence contract exceeds 16 KiB of canonical UTF-8 JSON")
    identifiers = set()
    for requirement in contract["requirements"]:
        if (not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", requirement["id"])
                or not re.fullmatch(r"[0-9a-f]{64}", requirement["source_sha256"])):
            raise ValueError("Evidence requirement ID or source SHA-256 is invalid")
        path = requirement["source_path"]
        if (not path.startswith("/") or path.startswith("//") or str(PurePosixPath(path)) != path
                or ".." in PurePosixPath(path).parts or len(path.encode("utf-8")) > 4096):
            raise ValueError("Evidence source_path must be an exact absolute normalized path within 4096 UTF-8 bytes")
        if requirement["id"] in identifiers:
            raise ValueError("Evidence requirement IDs must be unique")
        identifiers.add(requirement["id"])
        field = "contains" if requirement["kind"] == "complete_line" else "query"
        if field in requirement:
            value = requirement[field]
            if len(value.encode("utf-8")) > 512 or field == "contains" and any(char in value for char in "\r\n"):
                raise ValueError("Evidence literals must fit 512 UTF-8 bytes; complete_line contains must be single-line")
    return contract


def contract_digest(contract):
    validate_contract(contract)
    return hashlib.sha256(dumps(contract).encode("utf-8")).hexdigest()


def contract_instructions(contract):
    """Expose only compact opt-in requirements; hashes stay in host evidence."""
    validate_contract(contract)
    kinds = {item["kind"] for item in contract["requirements"]}
    rules = ["Host evidence requirements (not permission to expand task scope):"]
    if "complete_line" in kinds:
        rules.append("complete_line: cite one entire physical line containing the literal, including its trailing LF/CRLF if present; a query substring or neighboring lines do not qualify.")
    if "read_complete" in kinds:
        rules.append("read_complete: evidence_read must cover the complete retained source; search or index is insufficient.")
    if "literal_search" in kinds:
        rules.append("literal_search: run the exact case-sensitive literal query from offset 0; the host verifies the scan range and count.")
    rules.append("Use ordinary evidence_claims; do not invent extra report fields or repeat task actions to repair a report.")
    rules.append(dumps([{key: value for key, value in item.items() if key != "source_sha256"}
                       for item in contract["requirements"]]))
    return "\n".join(rules)


def _check(requirement, state, claims):
    sources = [item for item in state["sources"].values()
               if item["source_path"] == requirement["source_path"]]
    if not sources:
        return {"code": "source_not_observed"}
    if len(sources) != 1:
        return {"code": "ambiguous_source"}
    source = sources[0]
    if source["sha256"] != requirement["source_sha256"]:
        return {"code": "source_hash_mismatch"}
    source_id = source["source_id"]
    claim = claims.get(source_id)
    if claim is None:
        return {"code": "source_claim_missing"}
    kind = requirement["kind"]
    if kind == "read_complete":
        return ({"source_id": source_id, "read_complete": True} if claim["read_complete"] is True
                else {"code": "read_incomplete"})
    if kind == "literal_search":
        for search in state.get("searches", []):
            if (search["source_id"] == source_id and search["query"] == requirement["query"]
                    and search["search_byte_start"] == 0 and search["search_byte_end"] == source["source_bytes"]
                    and search["searched_complete_snapshot"] is True):
                return dict(search)
        return {"code": "complete_literal_search_missing"}
    data = state["data"][source_id]
    literal = requirement["contains"].encode("utf-8")
    for citation in claim["citations"]:
        start, end = citation["byte_start"], citation["byte_end"]
        if ((start == 0 or data[start - 1:start] == b"\n")
                and (end == len(data) or data[end - 1:end] == b"\n")
                and b"\n" not in data[start:end - 1] and literal in data[start:end]):
            return {"source_id": source_id, **{key: citation[key] for key in
                    ("byte_start", "byte_end", "line_start", "line_end")}}
    return {"code": "complete_line_not_cited"}


def evaluate(states, canonical_claims, contract):
    """Check explicit requirements using trusted replay state and verified claims."""
    validate_contract(contract)
    claims = {item["source_id"]: item for item in canonical_claims}
    results = []
    for requirement in contract["requirements"]:
        checked = (_check(requirement, states[0], claims) if len(states) == 1
                   else {"code": "evidence_session_unverified"})
        results.append({"id": requirement["id"], "kind": requirement["kind"],
                        "passed": "code" not in checked, **checked})
    return {"contract_sha256": contract_digest(contract),
            "requirements_passed": all(item["passed"] for item in results), "requirements": results,
            "narrative_verified": False, "independently_accepted": False}
