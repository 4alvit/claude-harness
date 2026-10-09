"""Deterministic, source-bound fact contracts; never an application acceptance claim."""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

import run_reports

MAX_SOURCE_BYTES = 64 * 1024
MAX_CLAIMS = 24
_IDENTIFIER = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
_NUMBER = re.compile(r"(?<![\w.])[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?(?![\w.])")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def parse_json(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError("Duplicate JSON field")
            value[key] = item
        return value
    return json.loads(raw, object_pairs_hook=pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Nonfinite JSON")))


def validate_contract(contract, sources):
    """Pin expected quotes/numbers to host-selected source excerpts, not model claims."""
    if (not isinstance(sources, dict) or not sources or len(sources) > 24
            or any(not isinstance(k, str) or not _IDENTIFIER.fullmatch(k) or not isinstance(v, str) for k, v in sources.items())
            or sum(len(value.encode("utf-8")) for value in sources.values()) > MAX_SOURCE_BYTES):
        raise ValueError("Expected 1..24 named source excerpts within 64 KiB")
    if (not isinstance(contract, dict) or set(contract) != {"version", "claims"}
            or type(contract["version"]) is not int or contract["version"] != 1
            or not isinstance(contract["claims"], list) or not 1 <= len(contract["claims"]) <= MAX_CLAIMS):
        raise ValueError("Expected fact contract version 1 with 1..24 claims")
    identifiers = set()
    for claim in contract["claims"]:
        if (not isinstance(claim, dict) or set(claim) != {"id", "source", "kind", "quote", "value"}
                or not isinstance(claim["id"], str) or not _IDENTIFIER.fullmatch(claim["id"])
                or claim["id"] in identifiers or not isinstance(claim["source"], str) or claim["source"] not in sources
                or not isinstance(claim["kind"], str) or claim["kind"] not in {"quote", "number"}
                or not isinstance(claim["quote"], str) or not claim["quote"] or len(claim["quote"].encode()) > 2048
                or claim["quote"] not in sources[claim["source"]]
                or not isinstance(claim["value"], str) or not claim["value"] or len(claim["value"].encode()) > 2048):
            raise ValueError("Fact must have a unique ID and an exact quote from its named source")
        if claim["kind"] == "quote":
            if claim["value"] != claim["quote"]:
                raise ValueError("Quote fact value must equal its exact source quote")
        else:
            try:
                expected = Decimal(claim["value"])
                if not expected.is_finite() or not any(Decimal(match.group()) == expected for match in _NUMBER.finditer(claim["quote"])):
                    raise ValueError("Numeric fact must appear in its source quote")
            except InvalidOperation as error:
                raise ValueError("Numeric fact value must be finite decimal text") from error
        identifiers.add(claim["id"])
    # The worker must repeat exact source quotations in its structured summary.
    # Reject a contract that cannot possibly fit the report schema before launch.
    expected_facts = [{key: claim[key] for key in ("id", "source", "quote", "value")}
                      for claim in contract["claims"]]
    try:
        run_reports.validate_report({"outcome": "succeeded", "summary": canonical({"facts": expected_facts}),
                                     "evidence": ["Pinned source contract"], "changes": [], "blockers": []})
    except run_reports.ReportError as error:
        raise ValueError("Fact contract cannot fit the bounded report schema; split the task or shorten excerpts") from error
    return contract


def evaluate(report, contract, sources):
    """Check every requested fact. Returned pass only covers this explicit contract."""
    validate_contract(contract, sources)
    failures = []
    try:
        report = run_reports.validate_report(report)
        if report["outcome"] != "succeeded":
            failures.append("report_not_succeeded")
        payload = parse_json(report["summary"])
        if not isinstance(payload, dict) or set(payload) != {"facts"} or not isinstance(payload["facts"], list):
            raise ValueError("Invalid fact report")
        facts = {}
        for fact in payload["facts"]:
            if (not isinstance(fact, dict) or set(fact) != {"id", "source", "quote", "value"}
                    or not all(isinstance(value, str) for value in fact.values()) or fact["id"] in facts):
                raise ValueError("Invalid or repeated fact")
            facts[fact["id"]] = fact
        expected_ids = {claim["id"] for claim in contract["claims"]}
        if set(facts) != expected_ids:
            failures.append("missing_or_unrequested_facts")
        for claim in contract["claims"]:
            fact = facts.get(claim["id"])
            if fact is None:
                continue
            if fact["source"] != claim["source"] or fact["quote"] != claim["quote"]:
                failures.append(claim["id"] + ":false_citation")
            same = fact["value"] == claim["value"]
            if claim["kind"] == "number":
                try:
                    same = Decimal(fact["value"]).is_finite() and Decimal(fact["value"]) == Decimal(claim["value"])
                except InvalidOperation:
                    same = False
            if not same:
                failures.append(claim["id"] + ":wrong_value")
    except (ValueError, TypeError, KeyError, RecursionError):
        failures.append("missing_or_invalid_fact_report")
    return {"schema_version": 1, "contract_passed": not failures, "failures": failures,
            "contract_sha256": hashlib.sha256(canonical(contract).encode()).hexdigest(),
            "sources_sha256": hashlib.sha256(canonical(sources).encode()).hexdigest(),
            "independently_accepted": False}


REPORT_PROMPT_VERSION = 2
REPORT_PROMPT_TEMPLATE = (
    "Complete the reporting tool exactly once. Its summary field MUST be a STRING containing serialized JSON, "
    "not an object: serialize an object with only a facts array into the summary string. "
    "Every fact has exactly id, source, quote and value (all strings). "
    "Quote verbatim from the named source. When the question asks for a sentence, quote only the shortest complete "
    "sentence supporting the requested fact; do not add neighboring sentences. For a requested code assignment, "
    "quote only that source line without line-number prefixes or a trailing newline. "
    "For kind quote, value MUST equal quote character for character. For kind number, value MUST be the numeric "
    "decimal text only, without units. Do not invent facts. If evidence is insufficient, report blocked. "
    "Requested facts: "
)
REPORT_PROMPT_SHA256 = hashlib.sha256(REPORT_PROMPT_TEMPLATE.encode()).hexdigest()


def report_instructions(contract):
    fields = [{"id": c["id"], "source": c["source"], "kind": c["kind"]} for c in contract["claims"]]
    return REPORT_PROMPT_TEMPLATE + canonical(fields)
