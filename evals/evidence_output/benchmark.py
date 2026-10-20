#!/usr/bin/env python3
"""Compare verified evidence payload bytes on a fixed synthetic log, offline."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
import evidence_receipts as receipts

spec = importlib.util.spec_from_file_location("benchmark_evidence_adapter", ROOT / "evidence/evidence_mcp.py")
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)

QUERY = "RARE_ERROR_9381"
EXPECTED_LINE = "000987 ERROR RARE_ERROR_9381 operation=charge café=oui ответ=нет 日本語=確認 🔋\n"


class BenchmarkError(ValueError):
    """The fixed task or its canonical usage could not be verified."""


def corpus():
    """Stable multilingual bytes, including a rare error late in the file."""
    return "".join(
        EXPECTED_LINE if index == 987 else
        f"{index:06d} INFO operation=sample café=oui ответ=да 日本語=正常 🔋\n"
        for index in range(1200)
    ).encode("utf-8")


def _require(condition, message):
    if not condition:
        raise BenchmarkError(message)


def run_strategy(workdir, artifacts, strategy):
    """Execute one deterministic retrieval policy; do not invoke any model."""
    _require(strategy in {"complete_read", "focused_lookup"}, "Unknown retrieval strategy")
    workdir, artifacts = Path(workdir), Path(artifacts)
    data = (workdir / "synthetic.log").read_bytes()
    _require(data == corpus(), "Synthetic corpus changed")
    session = adapter.Session(workdir, artifacts)
    calls, payload_bytes = {}, 0

    def call(name, arguments):
        nonlocal payload_bytes
        result = session.call(name, arguments)
        calls[name] = calls.get(name, 0) + 1
        payload_bytes += len(receipts.encoded(result))
        return result

    source = call("evidence_index", {"path": "synthetic.log"})
    source_id = source["source_id"]
    if strategy == "complete_read":
        offset, chunks = 0, []
        while True:
            page = call("evidence_read", {"source_id": source_id, "offset": offset, "max_bytes": 8192})
            chunks.append(page["text"].encode("utf-8"))
            if page["page_reaches_eof"]:
                break
            _require(page["next_offset"] > offset, "Read did not advance")
            offset = page["next_offset"]
        observed = b"".join(chunks)
        _require(observed == data, "Complete read omitted or altered source bytes")
        match = observed.index(QUERY.encode("utf-8"))
        start = observed.rfind(b"\n", 0, match) + 1
        end = observed.index(b"\n", match) + 1
        quote = observed[start:end].decode("utf-8")
    else:
        search = call("evidence_search", {"source_id": source_id, "query": QUERY, "limit": 1})
        _require(search["total_matches"] == 1 and search["matches_complete"], "Rare error lookup was incomplete")
        line = search["matches"][0]["containing_line"]
        _require(line["complete"], "Lookup did not return a complete line")
        start, end = line["byte_start"], line["byte_end"]
        page = call("evidence_read", {"source_id": source_id, "offset": start, "max_bytes": end - start})
        quote = page["text"]

    _require(quote == EXPECTED_LINE, "Retrieval returned the wrong error line")
    claim = {"source_id": source_id, "read_complete": strategy == "complete_read",
             "citations": [{"byte_start": start, "byte_end": end, "quote": quote}]}
    contract = {"version": 1, "requirements": [{
        "id": "exact-error-line", "source_path": str(workdir / "synthetic.log"),
        "source_sha256": hashlib.sha256(data).hexdigest(), "kind": "complete_line", "contains": QUERY,
    }]}
    verified = receipts.verify_evidence_report(artifacts, [claim], contract=contract)
    _require(verified.get("status") == "verified" and verified.get("claims_verified") is True,
             "Evidence claims were not verified")
    _require(verified.get("task_verification", {}).get("requirements_passed") is True,
             "The complete-line task contract did not pass")
    _require(verified["claims"][0]["citations"][0]["quote"] == EXPECTED_LINE,
             "Canonical citation does not match the fixed answer")
    usage = verified.get("usage")
    _require(isinstance(usage, dict) and usage.get("scope") == "verified_evidence_receipts",
             "Canonical usage metrics are missing")
    expected_counts = {
        "admitted_responses": sum(calls.values()), "responses_by_tool": calls,
        "canonical_payload_utf8_bytes": payload_bytes, "source_identity_count": 1, "session_count": 1,
    }
    _require(all(usage.get(key) == value for key, value in expected_counts.items()),
             "Canonical usage does not match admitted responses")
    returned = usage.get("unique_returned_source_bytes")
    _require(type(returned) is int and 0 < returned <= len(data), "Invalid returned-source byte count")
    _require(returned == verified["sources"][0]["coverage"]["returned_text_bytes"],
             "Canonical usage and source coverage disagree")
    _require((returned == len(data)) == (strategy == "complete_read"), "Unexpected source coverage")
    _require(usage.get("model_tokens_measured") is False and usage.get("delivery_acknowledged") is False,
             "Usage overstates its measurement boundary")
    return {"strategy": strategy, "exact_quote_verified": True, "task_contract_passed": True,
            "read_complete": claim["read_complete"], "usage": usage}


def run_benchmark():
    data = corpus()
    with tempfile.TemporaryDirectory(prefix="harness-evidence-output-") as directory:
        root = Path(directory).resolve()
        workdir = root / "work"
        workdir.mkdir()
        (workdir / "synthetic.log").write_bytes(data)
        results = []
        for strategy in ("complete_read", "focused_lookup"):
            artifacts = root / strategy
            artifacts.mkdir()
            results.append(run_strategy(workdir, artifacts, strategy))
    baseline, focused = (item["usage"]["canonical_payload_utf8_bytes"] for item in results)
    return {"schema_version": 1, "status": "passed", "kind": "offline_evidence_output_comparison",
            "source": {"sha256": hashlib.sha256(data).hexdigest(), "utf8_bytes": len(data), "lines": 1200},
            "task": "Quote the complete line containing RARE_ERROR_9381", "results": results,
            "comparison": {"focused_payload_smaller": focused < baseline,
                           "canonical_payload_bytes_saved": baseline - focused,
                           "canonical_payload_reduction_percent": round(100 * (baseline - focused) / baseline, 2)},
            "model_attempts": 0, "model_quality_measured": False,
            "measurement": "Successful admitted canonical JSON payloads only; excludes errors, MCP framing, provider history and model tokens."}


def main():
    argparse.ArgumentParser(description=__doc__).parse_args()
    try:
        result = run_benchmark()
    except (BenchmarkError, receipts.EvidenceVerificationError, OSError, KeyError, UnicodeError) as error:
        print(json.dumps({"status": "failed", "error": type(error).__name__}, separators=(",", ":")))
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
