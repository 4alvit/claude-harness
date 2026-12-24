#!/usr/bin/env python3
"""Render the provider-candidate documentation SVGs using only the standard library.

Run from any directory. The inventory is derived from the bundled, hash-checked
catalog. This script never fetches data or changes a provider configuration.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from xml.sax.saxutils import escape


ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "catalogs" / "free-llm-apis"
ASSETS = ROOT / "docs" / "assets"


def text(x, y, value, css="body", anchor="start"):
    return (
        f'<text x="{x}" y="{y}" class="{css}" text-anchor="{anchor}">'
        f"{escape(str(value))}</text>"
    )


def rect(x, y, width, height, fill, stroke="none", radius=14):
    return (
        f'<rect x="{x}" y="{y}" width="{width}" height="{height}" '
        f'rx="{radius}" fill="{fill}" stroke="{stroke}"/>'
    )


def start(height, title, description):
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 {height}" '
        'role="img" aria-labelledby="title description">',
        f'<title id="title">{escape(title)}</title>',
        f'<desc id="description">{escape(description)}</desc>',
        """<defs>
  <marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0 0L8 4L0 8Z" fill="#53657a"/></marker>
  <pattern id="summary-hatch" patternUnits="userSpaceOnUse" width="6" height="6"><rect width="6" height="6" fill="#f2b84b"/><path d="M-1 1L1 -1M0 6L6 0M5 7L7 5" stroke="#8b5000" stroke-width="1"/></pattern>
</defs>
<style>
text{font-family:Arial,Helvetica,sans-serif;fill:#172b45}
.title{font-size:32px;font-weight:700}.heading{font-size:22px;font-weight:700}
.body{font-size:18px}.small{font-size:16px;fill:#41546b}.label{font-size:15px;font-weight:700;letter-spacing:.6px}
.number{font-size:36px;font-weight:700}.count{font-size:18px;font-weight:700}
.flow{fill:none;stroke:#53657a;stroke-width:2;marker-end:url(#arrow)}
.later{fill:none;stroke:#53657a;stroke-width:2;stroke-dasharray:6 5;marker-end:url(#arrow)}
</style>""",
        rect(0, 0, 1280, height, "#f7f9fe", radius=18),
        '<path d="M18 0H1262Q1280 0 1280 18V7H0V18Q0 0 18 0Z" fill="#3657d6"/>',
    ]


def render_flow(revision):
    out = start(
        902,
        "Provider candidates: discovery is separate from permission and acceptance",
        "A bundled pinned JSON catalog, or an explicitly fetched commit verified by SHA-256, "
        "feeds offline list and inspect commands. These produce candidate evidence only. "
        "Separate review must establish an eligible supported route; separately authorized "
        "bounded tests establish reachability; independent host checks establish task acceptance. "
        "Importing data never activates credentials or models, changes defaults or context, or adds MCP tools. "
        "Native Claude remains standalone.",
    )
    out += [
        text(42, 56, "Discover a candidate. Qualify a route. Verify a result.", "title"),
        text(42, 92, "Only the blue discovery area is performed by provider-candidates.", "body"),
        rect(42, 122, 574, 146, "#eaf0ff", "#bdcafa"),
        text(64, 154, "BUNDLED INPUT", "label"),
        text(64, 189, "Pinned data.json + source.json", "heading"),
        text(64, 220, f"Revision {revision[:12]} · recorded SHA-256", "body"),
        text(64, 247, "Original data and license; no upstream executable code", "small"),
        rect(648, 122, 590, 146, "#eaf0ff", "#bdcafa"),
        text(670, 154, "OPTIONAL NETWORK STEP · EXPLICIT FETCH", "label"),
        text(670, 189, "Exact commit + expected SHA-256", "heading"),
        text(670, 220, "Bounded HTTPS download → a new local snapshot", "body"),
        text(670, 247, "No automatic update, import, activation or provider call", "small"),
        '<path d="M329 268V295H640V320" class="flow"/>',
        '<path d="M943 268V295H640" fill="none" stroke="#53657a" stroke-width="2"/>',
        rect(42, 332, 1196, 112, "#eaf0ff", "#bdcafa"),
        text(66, 368, "OFFLINE DISCOVERY", "label"),
        text(66, 404, "list / inspect → source claims, exact model IDs, provenance and explicit unknowns", "heading"),
        text(66, 430, "candidate_only · claims_verified: false · inference_allowed: false", "small"),
        '<path d="M178 444V496" class="flow"/>',
        text(1238, 479, "Dashed arrows require separate review and authorized work", "small", "end"),
    ]
    stages = [
        (42, "#eaf0ff", "#bdcafa", "1  CANDIDATE", "A catalog entry", ["Exact provider + model ID", "Unverified upstream claims", "No inference permission"]),
        (351, "#f0eaff", "#cdbdec", "2  ELIGIBLE", "A supported route", ["Current price, terms, quota", "Reviewed adapter + policy", "Approved data and scope"]),
        (660, "#e3f5f0", "#a9d8c9", "3  REACHABLE", "An observed request", ["Explicit bounded live test", "Auth, stream + tool round trip", "Evidence retained with date"]),
        (969, "#fff2d9", "#e4c48a", "4  ACCEPTED", "A checked outcome", ["Host tests + diff review", "Task contract satisfied", "Acceptance by coordinator"]),
    ]
    for x, fill, stroke, label, heading, lines in stages:
        out += [rect(x, 509, 269, 204, fill, stroke), text(x + 18, 542, label, "label"), text(x + 18, 580, heading, "heading")]
        for n, line in enumerate(lines):
            out.append(text(x + 18, 616 + n * 29, line, "small"))
    for x in (311, 620, 929):
        out.append(f'<path d="M{x + 4} 607H{x + 32}" class="later"/>')
    out += [
        rect(42, 751, 1196, 111, "#fff", "#d4deec"),
        text(66, 786, "DISCOVERY DOES NOT CROSS THESE BOUNDARIES", "label"),
        text(66, 819, "No credentials activated · No model registration · No defaults, MCP tools or context changes", "body"),
        text(66, 846, "Native Claude remains standalone. Reachability does not prove correctness or future availability.", "small"),
        "</svg>",
    ]
    return "\n".join(out) + "\n"


def render_inventory(data, source):
    providers = data["providers"]
    counts = [(p["name"], sum(m.get("id") is not None for m in p["models"]), sum(m.get("id") is None for m in p["models"])) for p in providers]
    named = sum(row[1] for row in counts)
    summaries = sum(row[2] for row in counts)
    description = (
        f"The pinned catalog contains {len(providers)} providers, {named + summaries} model-array rows, "
        f"{named} rows with exact model IDs and {summaries} aggregate summary rows. "
        "The horizontal bars count stored rows, not verified availability, unique underlying models, "
        "quality, speed, or free tokens. "
        + "; ".join(f"{name}: {ids} candidate IDs, {aggregate} summary rows" for name, ids, aggregate in counts)
        + "."
    )
    out = start(1166, "Pinned provider catalog: inventory of stored rows", description)
    out += [
        text(42, 56, "What is actually in the pinned catalog?", "title"),
        text(42, 91, "Inventory counts only — not an availability check, quality ranking or speed benchmark.", "body"),
    ]
    cards = [(42, len(providers), "PROVIDERS", "#eaf0ff"), (351, named + summaries, "MODEL-ARRAY ROWS", "#f0eaff"), (660, named, "EXACT-ID CANDIDATES", "#e3f5f0"), (969, summaries, "AGGREGATE-ONLY ROWS", "#fff2d9")]
    for x, value, label, fill in cards:
        out += [rect(x, 121, 269, 101, fill), text(x + 18, 168, value, "number"), text(x + 18, 201, label, "label")]
    out += [
        rect(42, 243, 19, 16, "#3657d6", radius=2), text(71, 258, "Rows with exact model IDs", "small"),
        rect(365, 243, 19, 16, "url(#summary-hatch)", radius=2), text(394, 258, "Aggregate summaries (no model ID)", "small"),
        text(42, 302, "PROVIDER", "label"),
        text(978, 302, "IDs", "label", "middle"),
        text(1088, 302, "SUMMARIES", "label", "middle"),
        text(1203, 302, "ROWS", "label", "middle"),
    ]
    chart_x, unit = 335, 27
    for tick in range(0, 21, 5):
        x = chart_x + tick * unit
        out += [f'<path d="M{x} 337V1019" stroke="#dbe3ef" stroke-width="1"/>', text(x, 326, tick, "small", "middle")]
    for n, (name, ids, aggregate) in enumerate(counts):
        y = 341 + n * 40
        if n % 2 == 0:
            out.append(rect(32, y - 5, 1216, 37, "#ffffff", radius=4))
        out += [text(42, y + 20, name, "body"), rect(chart_x, y + 1, ids * unit, 25, "#3657d6", radius=2)]
        if aggregate:
            out.append(rect(chart_x + ids * unit, y + 1, aggregate * unit, 25, "url(#summary-hatch)", radius=0))
        out += [text(978, y + 20, ids, "count", "middle"), text(1088, y + 20, aggregate, "body", "middle"), text(1203, y + 20, ids + aggregate, "count", "middle")]
    out += [
        '<path d="M42 1040H1238" stroke="#d4deec"/>',
        text(42, 1074, f"Source: mnfst/awesome-free-llm-apis · data.json · commit {source['revision'][:12]}", "small"),
        text(42, 1102, f"Source lastUpdated: {data['lastUpdated']} · Captured: {source['retrieved_at']} · CC0-1.0", "small"),
        text(42, 1133, "A “+ more models” row counts once; its advertised number is not expanded into invented candidates.", "small"),
        "</svg>",
    ]
    return "\n".join(out) + "\n"


def render_outputs():
    raw = (CATALOG / "data.json").read_bytes()
    source = json.loads((CATALOG / "source.json").read_text(encoding="utf-8"))
    if hashlib.sha256(raw).hexdigest() != source["sha256"]:
        raise SystemExit("Catalog SHA-256 does not match source.json; no SVGs written")
    data = json.loads(raw)
    return {
        "provider-candidate-flow.svg": render_flow(source["revision"]),
        "provider-candidate-inventory.svg": render_inventory(data, source),
    }


def check_outputs(outputs):
    issues = []
    for filename, content in outputs.items():
        path = ASSETS / filename
        if not path.is_file():
            issues.append(f"Missing generated asset: docs/assets/{filename}")
        elif path.read_text(encoding="utf-8") != content:
            issues.append(f"Stale generated asset: docs/assets/{filename}")
    return issues


def ci_environment():
    return any(str(os.environ.get(name, "")).strip().lower() in {"1", "true", "yes"}
               for name in ("CI", "GITHUB_ACTIONS"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true",
                        help="Verify committed diagrams without writing")
    parser.add_argument("--allow-write", action="store_true",
                        help="Permit writing generated diagrams in a CI environment")
    args = parser.parse_args(argv)
    outputs = render_outputs()
    if args.check:
        issues = check_outputs(outputs)
        for issue in issues:
            print(issue, file=sys.stderr)
        print(f"Checked provider candidate SVGs; {len(issues)} issue(s).")
        return 1 if issues else 0
    if ci_environment() and not args.allow_write:
        print("Refusing to write generated documentation assets in CI; "
              "use --check or --allow-write", file=sys.stderr)
        return 2
    ASSETS.mkdir(parents=True, exist_ok=True)
    for filename, content in outputs.items():
        (ASSETS / filename).write_text(content, encoding="utf-8")
        print(f"Rendered docs/assets/{filename}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
