#!/usr/bin/env python3
"""Validate local documentation, render diagrams and export the maintained wiki."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/4alvit/claude-harness"
LINK = re.compile(r"!?\[[^\]\n]*\]\((<[^>]+>|[^\s)]+)(?:\s+[\"'][^\n)]*)?\)")
DOCUMENT_EXCLUDES = {
    "node_modules", "__pycache__", "venv", "vendor", "runtime", "cache",
    "runs", "artifact-output", "output", "build", "dist", "coverage", "htmlcov",
}
REQUIRED_DOCUMENTS = {
    "docs/SECURITY.md": (
        "Reporting a vulnerability",
        "Supported versions",
        "Scope",
        "Handling secrets",
    ),
}


def unfenced(text):
    """Mask fenced examples, retaining positions for source-preserving rewrites."""
    lines, fence = [], None
    for line in text.splitlines(keepends=True):
        found = re.match(r"\s{0,3}(`{3,}|~{3,})", line)
        if found:
            mark = found.group(1)
            if fence is None:
                fence = mark
            elif mark[0] == fence[0] and len(mark) >= len(fence):
                fence = None
            lines.append(re.sub(r"[^\n\r]", " ", line))
        else:
            lines.append(line if fence is None else re.sub(r"[^\n\r]", " ", line))
    return "".join(lines)


def prose(text):
    """Mask code while preserving original link offsets."""
    return re.sub(r"(`+).*?\1", lambda match: " " * len(match.group(0)), unfenced(text))


def anchors(text):
    found, counts = set(), {}
    # Preserve inline-code words in headings, unlike link scanning.
    for line in unfenced(text).splitlines():
        match = re.match(r"#{1,6}\s+(.+?)(?:\s+#+)?$", line.rstrip())
        if not match:
            continue
        label = re.sub(r"<[^>]*>", "", match.group(1))
        label = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", label)
        slug = re.sub(r"[^\w\- ]", "", html.unescape(label).lower()).replace(" ", "-")
        count = counts.get(slug, 0)
        counts[slug] = count + 1
        found.add(f"{slug}-{count}" if count else slug)
    found.update(re.findall(r'(?:id|name)=[\"\']([^\"\']+)[\"\']', unfenced(text)))
    return found


def normalized_heading(value):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", value.casefold()).split())


def headings(text):
    found = []
    for line in unfenced(text).splitlines():
        match = re.match(r"#{1,6}\s+(.+?)(?:\s+#+)?$", line.rstrip())
        if match:
            found.append(normalized_heading(re.sub(r"<[^>]*>", "", match.group(1))))
    return found


def check_required_documents(root, errors):
    for relative, sections in REQUIRED_DOCUMENTS.items():
        path = root / relative
        if not path.is_file():
            errors.append(f"Missing required document: {relative}")
            continue
        content = path.read_text(encoding="utf-8")
        found = headings(content)
        for section in sections:
            wanted = normalized_heading(section)
            if not any(wanted in heading for heading in found):
                errors.append(f"{relative}: missing required section: {section}")


def documents(root):
    """Find source docs in a checkout or an archive, without following links."""
    root = Path(root)
    tracked = None
    # A source archive may itself be inside another checkout. Only this root's
    # marker selects Git mode; a broken marker or missing Git is still an error.
    if os.path.lexists(root / ".git"):
        output = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "*README*.md"],
                                capture_output=True, check=True).stdout
        tracked = {item.decode("utf-8") for item in output.split(b"\0") if item}

    def walk_error(error):
        raise error

    paths = []
    for directory, directories, filenames in os.walk(root, onerror=walk_error, followlinks=False):
        current = Path(directory)
        directories[:] = [name for name in directories
                          if not name.startswith(".") and name not in DOCUMENT_EXCLUDES
                          and not (current / name).is_symlink()]
        for name in filenames:
            if name.startswith(".") or not name.endswith(".md"):
                continue
            path = current / name
            relative = path.relative_to(root)
            source_doc = len(relative.parts) == 1 or relative.parts[0] == "docs"
            readme = ("README" in name if tracked is None else relative.as_posix() in tracked)
            if (source_doc or readme) and not path.is_symlink() and path.is_file():
                paths.append(path)
    return sorted(paths)


def check(root=ROOT):
    errors, cache = [], {}
    files = documents(root)
    for path in files:
        text = path.read_text(encoding="utf-8")
        for match in LINK.finditer(prose(text)):
            raw = match.group(1).strip("<>")
            target = urlsplit(raw)
            if target.scheme or target.netloc:
                continue
            destination = (path.parent / unquote(target.path)).resolve() if target.path else path
            try:
                destination.relative_to(root.resolve())
            except ValueError:
                errors.append(f"{path.relative_to(root)}: link leaves repository: {raw}")
                continue
            if not destination.exists():
                errors.append(f"{path.relative_to(root)}: missing target: {raw}")
            elif target.fragment and destination.suffix == ".md":
                if destination not in cache:
                    cache[destination] = anchors(destination.read_text(encoding="utf-8"))
                if unquote(target.fragment) not in cache[destination]:
                    errors.append(f"{path.relative_to(root)}: missing heading: {raw}")
    manifest = root / "docs/i18n/languages.json"
    if manifest.exists():
        languages = json.loads(manifest.read_text(encoding="utf-8"))["languages"]
        codes, headings = set(), []
        for language in languages:
            code = language["code"]
            if code in codes:
                errors.append(f"Duplicate documentation language: {code}")
            codes.add(code)
            for relative in [language["readme"], *language.get("guides", [])]:
                if not (root / relative).is_file():
                    errors.append(f"Missing {code} document: {relative}")
            readme = root / language["readme"]
            if not readme.is_file():
                continue
            content = readme.read_text(encoding="utf-8")
            headings.append(len(re.findall(r"^## ", content, re.M)))
            for other in languages:
                if f'({other["readme"]})' not in content:
                    errors.append(f"{language['readme']}: missing language link to {other['readme']}")
        if len(set(headings)) > 1:
            errors.append("Translated READMEs have different level-two section counts")
    else:
        errors.append("Missing documentation language manifest")
    for path in (root / "docs/assets").glob("*.svg"):
        try:
            tree = ET.parse(path).getroot()
            tags = {element.tag.rsplit("}", 1)[-1] for element in tree.iter()}
            if not {"title", "desc"} <= tags:
                errors.append(f"{path.relative_to(root)}: missing accessible title/description")
            if tags & {"script", "foreignObject"}:
                errors.append(f"{path.relative_to(root)}: active SVG content is not allowed")
            for element in tree.iter():
                if any(key.rsplit("}", 1)[-1].lower().startswith("on") for key in element.attrib):
                    errors.append(f"{path.relative_to(root)}: SVG event handler is not allowed")
        except ET.ParseError as error:
            errors.append(f"{path.relative_to(root)}: invalid SVG: {error}")
    check_required_documents(root, errors)
    for error in errors:
        print(error, file=sys.stderr)
    print(f"Checked {len(files)} Markdown files; {len(errors)} issue(s).")
    return 1 if errors else 0


# Diagram colors use dark text on light panels. Labels, borders and arrowheads
# carry the meaning as well as color; no diagram relies on hue alone.
PALETTE = {
    "blue": ("#eef4ff", "#175cd3"),
    "teal": ("#e8f8f4", "#087f75"),
    "purple": ("#f3efff", "#6941c6"),
    "amber": ("#fff5e6", "#a34b08"),
    "rose": ("#fff0f3", "#be3455"),
    "slate": ("#f0f3f8", "#52647c"),
}


def svg(title, description, width, height, body):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">
<title id="title">{html.escape(title)}</title><desc id="description">{html.escape(description)}</desc>
<defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0 0L8 4L0 8" fill="#52647c"/></marker><linearGradient id="accent"><stop stop-color="#175cd3"/><stop offset=".5" stop-color="#087f75"/><stop offset="1" stop-color="#6941c6"/></linearGradient></defs>
<style>text{{font-family:Arial,Helvetica,sans-serif;fill:#172b45}}.heading{{font-size:27px;font-weight:700;letter-spacing:-.4px}}.label{{font-size:19px;font-weight:700}}.detail{{font-size:15px;fill:#40546c}}.small{{font-size:13px;fill:#40546c}}.value{{font-size:25px;font-weight:700}}.kicker{{font-size:12px;font-weight:700;letter-spacing:1.4px;fill:#52647c}}.arrow{{fill:none;stroke:#52647c;stroke-width:2;stroke-linejoin:round;marker-end:url(#arrow)}}.grid{{stroke:#dbe3ef;stroke-width:1;stroke-dasharray:3 5}}</style>
<rect width="100%" height="100%" rx="18" fill="#f8faff"/><rect width="100%" height="7" fill="url(#accent)"/>{body}</svg>\n'''


def text(x, y, label, cls="detail", anchor=None):
    align = f' text-anchor="{anchor}"' if anchor else ""
    return f'<text x="{x}" y="{y}" class="{cls}"{align}>{html.escape(label)}</text>'


def box(x, y, width, height, label, lines, accent=False, tone=None):
    fill, edge = PALETTE[tone or ("teal" if accent else "blue")]
    result = f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="12" fill="{fill}" stroke="{edge}" stroke-opacity=".35"/>'
    result += f'<path d="M{x+1} {y+16}v{height-32}" stroke="{edge}" stroke-width="4" stroke-linecap="round"/>'
    result += text(x + 20, y + 32, label, "label")
    for index, line in enumerate(lines):
        result += text(x + 20, y + 59 + index * 22, line)
    return result


def arrow(path, dashed=False):
    dash = ' stroke-dasharray="5 5"' if dashed else ""
    return f'<path d="{path}" class="arrow"{dash}/>'


def diagram_header(title, subtitle):
    return text(40, 48, title, "heading") + text(40, 80, subtitle)


def _render_diagrams(root=ROOT):
    directory = root / "docs/assets"
    diagrams = {}
    body = diagram_header("Claude Harness: control, execution and evidence", "Separate control surfaces. Explicit routes. Independently checked results.")
    body += arrow("M305 196V242") + arrow("M895 196V242")
    body += arrow("M305 355V397") + arrow("M895 355V378H555V397")
    body += arrow("M730 455H777")
    body += arrow("M145 510V582") + arrow("M385 510V582") + arrow("M625 510V582") + arrow("M970 510V582")
    body += box(40, 108, 1120, 88, "Parent clients", ["Claude CLI · Codex · OpenCode · agy   |   Native-only installations need only Claude CLI"], tone="purple")
    body += box(40, 245, 530, 110, "MCP coordinator", ["Five compact tools; on-demand contracts", "Private pool, idempotency, queue and events"], tone="blue")
    body += box(630, 245, 530, 110, "Workbench", ["Authenticated browser UI, terminals and plans", "Own job store; configured execution adapters"], tone="teal")
    body += box(40, 400, 690, 110, "Bounded execution", ["Explicit task, workdir, tool subset, model/backend and limits", "Selected capability instructions; retained task evidence"], tone="blue")
    body += box(780, 400, 380, 110, "Retained evidence", ["Separate stores and run artifacts", "Reports, receipts and candidate code"], tone="amber")
    body += box(40, 585, 210, 110, "Native Claude", ["Installed Claude CLI", "Native account policy"], tone="purple")
    body += box(280, 585, 210, 110, "Ordinary FCC", ["Dedicated proxy :18082", "Reviewed model route"], tone="blue")
    body += box(520, 585, 210, 110, "Optional routes", ["Local proxy :18083", "Gateway proxy :18084"], tone="rose")
    body += box(780, 585, 380, 110, "Independent host review", ["Check output and actual effects", "Record acceptance separately"], tone="teal")
    body += text(40, 740, "ISOLATION BOUNDARY", "kicker")
    body += text(40, 766, "Conceptual component map. Allowed roots and ordinary worktrees are not OS sandboxes.")
    diagrams["architecture.svg"] = svg("Claude Harness architecture", "Parent clients use separate MCP and Workbench control surfaces. Bounded execution selects native, FCC or optional routes. Evidence and actual effects require independent host review; acceptance is recorded separately. Allowed roots and ordinary worktrees are not OS sandboxes.", 1200, 795, body)

    body = diagram_header("Delivery checkpoints: evidence before progress", "A short overview of the delivery loop; each stage leaves something the next stage can inspect.")
    entries = [("01  Define", ["Goal and allowed scope", "Acceptance criteria"], "purple"), ("02  Execute", ["Bounded worker", "Retained candidate"], "blue"), ("03  Verify", ["Host-run checks", "Independent review"], "teal"), ("04  Publish", ["Authorized push", "CI at the exact commit"], "rose")]
    for index, (label, lines, tone) in enumerate(entries):
        x = 40 + index * 288
        body += box(x, 135, 256, 125, label, lines, tone=tone)
        if index < 3:
            body += arrow(f"M{x+256} 195H{x+285}")
    body += arrow("M744 260V328H456V263")
    body += text(775, 298, "Failed checks:")
    body += text(775, 323, "scoped repair, then check again.")
    body += arrow("M365 260V335H300V438H325", dashed=True)
    body += box(328, 385, 544, 106, "Uncertain execution? Inspect the original job.", ["Preserve its key, evidence and effects.", "Do not automatically replay a possible mutation."], tone="amber")
    body += text(40, 540, "PROCESS EXIT ≠ TASK SUCCESS ≠ OWNER ACCEPTANCE", "kicker")
    body += text(40, 568, "This is a conceptual checkpoint map, not an exhaustive state machine. Installation is a separate operation.")
    diagrams["delivery-cycle.svg"] = svg("Bounded delivery checkpoints", "Define, execute, verify and publish. Failed checks return to a scoped repair. Uncertain execution is inspected without automatic replay. Process completion, task success and owner acceptance are distinct. Publication does not install a runtime.", 1200, 600, body)

    body = diagram_header("Context budget: reserve room before a worker starts", "Illustrative policy example: 200,000-unit capacity · 32,000 requested output · 15% uncertainty reserve")
    segments = [(100000, "Initial input ceiling", "blue"), (32000, "Output", "teal"), (30000, "Uncertainty", "amber"), (38000, "Remaining", "purple")]
    x = 40
    for amount, label, tone in segments:
        width = amount / 200000 * 1120
        fill, edge = PALETTE[tone]
        body += f'<rect x="{x}" y="136" width="{width}" height="114" fill="{fill}" stroke="#ffffff" stroke-width="3"/>'
        body += f'<rect x="{x}" y="136" width="{width}" height="6" fill="{edge}"/>'
        body += text(x + 15, 178, label) + text(x + 15, 216, f"{amount:,}", "value")
        x += width
    for value in range(0, 200001, 50000):
        x = 40 + value / 200000 * 1120
        body += f'<path d="M{x} 252v8" stroke="#52647c"/>'
        body += text(x, 284, f"{value:,}", anchor="end" if value == 200000 else "start" if value == 0 else "middle")
    body += text(40, 315, "Horizontal axis: complete-request capacity in policy units, not measured tokenizer tokens.")
    body += box(40, 355, 545, 111, "Continuation ceiling in this example", ["200,000 − 32,000 − 30,000 = 138,000 units", "The initial input ceiling is a separate limit."], tone="teal")
    body += box(615, 355, 545, 111, "What this figure does not measure", ["No tokenizer benchmark or task-quality score.", "No claim about today’s available model catalog."], tone="amber")
    body += text(40, 510, "Source: lib/context_budget.py, policy 1. Values are an explicit static example, not production telemetry.")
    diagrams["context-budget.svg"] = svg("Illustrative request capacity allocation", "A 200000-unit example allocates 100000 to initial input, 32000 to output, 30000 to uncertainty and leaves 38000 units. The continuation ceiling is 138000 units. Units are a policy estimate, not exact tokens or a quality benchmark.", 1200, 545, body)

    body = diagram_header("Agent delivery: a goal survives every review and repair", "The implementer proposes a result. Independent checks and an explicit acceptance decision establish what can advance.")
    upper = [
        ("01  Goal and contract", ["Scope + stop criteria", "Time / turn / tool limits"], "purple"),
        ("02  Bounded worker", ["Implement and document", "Retain changes + evidence"], "blue"),
        ("03  Host-run checks", ["Tests + relevant checks", "Inspect actual effects"], "teal"),
        ("04  Independent review", ["Another agent or reviewer", "Challenge claims + scope"], "teal"),
    ]
    for index, (label, lines, tone) in enumerate(upper):
        x = 40 + index * 288
        body += box(x, 130, 256, 125, label, lines, tone=tone)
        if index < 3:
            body += arrow(f"M{x+256} 190H{x+285}")
    body += arrow("M980 255V330H456V258")
    body += text(680, 309, "Findings → bounded repair → rerun checks and review", anchor="middle")
    body += arrow("M1032 255V397")
    lower = [
        ("08  Authorized merge", ["Checks + review ready", "No unresolved blockers"], "rose"),
        ("07  Exact-commit CI", ["Check the pushed revision", "Repair failures, rerun CI"], "blue"),
        ("06  Authorized push", ["Publish reviewed changes", "Keep a traceable revision"], "rose"),
        ("05  Owner acceptance", ["Explicit recorded decision", "Separate from agent report"], "purple"),
    ]
    for index, (label, lines, tone) in enumerate(lower):
        x = 40 + index * 288
        body += box(x, 400, 256, 125, label, lines, tone=tone)
        if index > 0:
            body += arrow(f"M{x} 460H{x-29}")
    body += arrow("M168 525V566")
    body += box(40, 570, 1120, 80, "Next iteration: same goal, fresh evidence", ["Continue only within the authorized iteration and time budget; preserve the original goal and stop criteria."], tone="purple")
    body += box(40, 677, 1120, 80, "Uncertain execution: pause advancement, inspect the original job", ["Preserve the job key and possible effects. Never replay a mutation merely to obtain a cleaner report."], tone="amber")
    body += text(40, 792, "Publication is not installation. Upgrade, reconnect and live-check the runtime separately when authorized.")
    diagrams["agent-workflow.svg"] = svg("Agent implementation, independent review and authorized delivery", "A goal with scope and limits goes to a bounded implementation worker, host-run checks, and an independent reviewer. Findings return to bounded repair and renewed checks. Owner acceptance is recorded separately from an agent report. Authorized push is followed by CI on the exact pushed commit and authorized merge. Further iterations retain the same goal and authorized budget. Uncertain executions are inspected without automatic replay. Runtime installation is a separate authorized operation.", 1200, 825, body)

    metrics_file = directory / "bundle-metrics.json"
    if metrics_file.exists():
        metrics = json.loads(metrics_file.read_text(encoding="utf-8"))
        before = metrics["baseline"]["initial_gzip_bytes"]
        after = metrics["candidate_measurement"]["initial_gzip_bytes"]
        delta = after - before
        raw_delta = metrics["candidate_measurement"]["initial_bytes"] - metrics["baseline"]["initial_bytes"]
        maximum = ((max(before, after) + 24999) // 25000) * 25000
        body = diagram_header("Workbench initial JavaScript: a measured language cost", "Initial static import closure only · gzip level 9, each asset compressed separately · zero-based size axis")
        for index in range(5):
            value = maximum * index / 4
            x = 255 + value / maximum * 760
            body += f'<path d="M{x} 114V293" class="grid"/>'
            body += text(x, 322, f"{value / 1000:g} kB", anchor="middle")
        for index, (label, amount, tone) in enumerate((("Baseline", before, "blue"), ("Five-language UI", after, "teal"))):
            y = 133 + index * 87
            body += text(40, y + 34, label, "label")
            width = amount / maximum * 760
            body += f'<rect x="255" y="{y}" width="{width}" height="52" rx="6" fill="{PALETTE[tone][1]}"/>'
            body += text(270 + width, y + 34, f"{amount:,} B", "label")
        body += text(255, 355, "Horizontal axis: initial JavaScript gzip size (decimal kB).")
        body += box(40, 395, 350, 109, f"{delta:+,} B gzip", [f"{delta / before * 100:+.2f}% initial compressed size", "Compared with the measured baseline"], tone="teal")
        body += box(425, 395, 350, 109, f"{raw_delta:+,} B raw", ["Initial JavaScript before compression", "Same build and gzip method"], tone="blue")
        body += box(810, 395, 350, 109, "Extra locales are lazy", ["Only the selected catalog is loaded", "No locale catalog for English"], tone="purple")
        body += text(40, 548, f'Measured {metrics["date"]}. Source: docs/assets/bundle-metrics.json and docs/UI_PERFORMANCE.md.')
        body += text(40, 575, "File-size evidence only: this is not a download-time, latency, quality or coverage benchmark.")
        diagrams["bundle-size.svg"] = svg("Initial JavaScript gzip size comparison", f"Measured initial JavaScript: baseline {before} bytes gzip; five-language UI {after} bytes gzip; increase {delta} bytes. The axis begins at zero. Extra language catalogs are separately loaded on demand. This measures file size, not network latency or quality.", 1200, 608, body)

        catalogs = metrics.get("optional_catalogs", {"ru": metrics.get("optional_russian", {})})
        maximum = ((max(item["gzip_bytes"] for item in catalogs.values()) + 4999) // 5000) * 5000
        body = diagram_header("Language payloads: download only the language you choose", "English uses the built-in source strings. Each additional catalog is a separate, optional JavaScript import.")
        labels = {"en": "English · en", "ru": "Russian · ru", "de": "German · de", "es": "Spanish · es", "fr": "French · fr"}
        tones = {"en": "slate", "ru": "teal", "de": "purple", "es": "amber", "fr": "rose"}
        rows = [("en", 0)] + [(code, item["gzip_bytes"]) for code, item in catalogs.items()]
        chart_bottom = 136 + (len(rows) - 1) * 78 + 52
        for index in range(5):
            value = maximum * index / 4
            x = 270 + value / maximum * 760
            body += f'<path d="M{x} 120V{chart_bottom}" class="grid"/>'
            body += text(x, chart_bottom + 30, f"{value / 1000:g} kB", anchor="middle")
        for index, (code, amount) in enumerate(rows):
            y = 136 + index * 78
            body += text(40, y + 30, labels.get(code, code), "label")
            width = amount / maximum * 760
            if amount:
                body += f'<rect x="270" y="{y}" width="{width}" height="44" rx="6" fill="{PALETTE[tones.get(code, "blue")][1]}"/>'
            body += text(285 + width, y + 30, f"{amount:,} B" + (" extra" if code == "en" else ""), "label")
        body += text(270, chart_bottom + 62, "Horizontal axis: additional locale JavaScript gzip size (decimal kB).")
        y = chart_bottom + 102
        body += box(40, y, 545, 107, "One catalog per selected language", ["Switching languages fetches its optional module.", "Already loaded modules are reused by the browser."], tone="teal")
        body += box(615, y, 545, 107, "Raw evidence keeps its original text", ["User tasks, commands, logs and model output", "are not passed through UI translation catalogs."], tone="purple")
        body += text(40, y + 148, f'Measured {metrics["date"]} · gzip level 9 per file · initial UI: {after:,} B gzip, excluding these catalogs.')
        body += text(40, y + 175, "Source: docs/assets/bundle-metrics.json. Compression sizes are not a promise about network transfer or speed.")
        description = "; ".join(f"{labels.get(code, code)}: {amount} extra bytes gzip" for code, amount in rows)
        diagrams["language-payloads.svg"] = svg("Optional language catalog gzip sizes", description + ". The axis begins at zero. Only selected catalogs are loaded. User content and evidence remain in their original language.", 1200, y + 210, body)
    body = diagram_header("Android tasks: one explicit target, observed results", "Optional ARTEMIS profiles. The parent coordinates; the worker uses individual device tools.")
    body += box(40, 120, 330, 120, "Select the task", ["Native Claude or FCC worker", "Exact tools, time and turn limits"], tone="purple")
    body += arrow("M372 180H423")
    body += box(425, 120, 330, 120, "Choose device tools", ["mobile-observe: 2 read tools", "mobile: 13 atomic tools"], tone="blue")
    body += arrow("M757 180H808")
    body += box(810, 120, 350, 120, "Check target and scope", ["Session lock and Android identity", "Explicit applications and origins"], tone="teal")
    body += arrow("M985 242V298")
    body += box(650, 300, 510, 120, "One bound ADB transport", ["Helper HTTP and screenshot capture", "No separate helper forward or automatic repair"], tone="blue")
    body += arrow("M648 360H583")
    body += box(40, 300, 540, 120, "Observe after an action", ["Dispatch success does not prove application success", "Unknown outcome: inspect before any retry"], tone="amber")
    body += box(40, 470, 540, 105, "Explicit installation", ["Pinned upstream and separate Python environment", "No device setup or global MCP changes by default"], tone="teal")
    body += box(620, 470, 540, 105, "Private screen content", ["Images can include overlays and system bars", "A cloud worker receives selected observations"], tone="rose")
    body += text(40, 620, "NO MOBILE TOOLS IN DEFAULT PROFILES OR FULL", "kicker")
    body += text(40, 648, "The adapter coordinates cooperating workers; it is not an OS sandbox or an autonomous ARTEMIS planner.")
    diagrams["mobile-artemis.svg"] = svg("Optional ARTEMIS Android workflow", "A bounded native or FCC worker selects two observation tools or thirteen atomic tools. An exclusive session lock and identity checks select one ADB transport for helper HTTP and screenshots. Observe results after dispatch; unknown actions are not replayed automatically. Installation is explicit and screens may contain private content. Default profiles and full do not include these tools.", 1200, 680, body)
    return diagrams


def render(root=ROOT):
    directory = root / "docs/assets"
    diagrams = _render_diagrams(root)
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in diagrams.items():
        (directory / name).write_text(content, encoding="utf-8")
    print(f"Rendered {len(diagrams)} SVG diagrams.")


def check_render(root=ROOT):
    directory = root / "docs/assets"
    diagrams = _render_diagrams(root)
    issues = []
    for name, content in diagrams.items():
        path = directory / name
        if not path.is_file():
            issues.append(f"Missing generated asset: docs/assets/{name}")
        elif path.read_text(encoding="utf-8") != content:
            issues.append(f"Stale generated asset: docs/assets/{name}")
    return issues


def ci_environment():
    return any(str(os.environ.get(name, "")).strip().lower() in {"1", "true", "yes"}
               for name in ("CI", "GITHUB_ACTIONS"))


def export_wiki(output, ref, root=ROOT):
    root = root.resolve()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]*", ref) or ".." in ref:
        raise ValueError("Use a Git branch, tag or full commit SHA for --ref")
    output = Path(output).resolve()
    if output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError("Wiki output must be absent or an empty directory")
    wiki = root / "docs/wiki"
    staged = {}
    for path in sorted(wiki.glob("*.md")):
        def replacement(match):
            raw = match.group(1).strip("<>")
            url = urlsplit(raw)
            if url.scheme or url.netloc or not url.path:
                return None
            destination = (path.parent / unquote(url.path)).resolve()
            relative = destination.relative_to(root.resolve())
            suffix = ("?" + url.query if url.query else "") + ("#" + url.fragment if url.fragment else "")
            if destination.parent == wiki and destination.suffix == ".md":
                target = f"{REPOSITORY}/wiki/{quote(destination.stem)}{suffix}"
            else:
                if match.group(0).startswith("!"):
                    query = [(key, value) for key, value in parse_qsl(url.query, keep_blank_values=True) if key != "raw"]
                    suffix = "?" + urlencode([*query, ("raw", "true")]) + (("#" + url.fragment) if url.fragment else "")
                target = f"{REPOSITORY}/blob/{quote(ref, safe='')}/{quote(relative.as_posix())}{suffix}"
            return target
        content = path.read_text(encoding="utf-8")
        for match in reversed(list(LINK.finditer(prose(content)))):
            target = replacement(match)
            if target is not None:
                content = content[:match.start(1)] + target + content[match.end(1):]
        staged[path.name] = content
    if not staged:
        raise ValueError("No wiki pages found")
    output.mkdir(parents=True, exist_ok=True)
    for name, content in staged.items():
        (output / name).write_text(content, encoding="utf-8")
    manifest = {"repository": REPOSITORY, "ref": ref,
                "files": {name: hashlib.sha256(value.encode()).hexdigest() for name, value in staged.items()},
                "published": False}
    (output / "export-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Exported {len(staged)} wiki pages to {output}; no publication performed.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    render_command = commands.add_parser("render")
    render_command.add_argument("--check", action="store_true",
                                help="Verify committed generated diagrams without writing")
    render_command.add_argument("--allow-write", action="store_true",
                                help="Permit writing generated diagrams in a CI environment")
    export = commands.add_parser("export-wiki")
    export.add_argument("--output", required=True, type=Path)
    export.add_argument("--ref", default="main")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            return check()
        if args.command == "render":
            if args.check:
                issues = check_render()
                for issue in issues:
                    print(issue, file=sys.stderr)
                print(f"Checked generated documentation SVGs; {len(issues)} issue(s).")
                return 1 if issues else 0
            if ci_environment() and not args.allow_write:
                raise ValueError("Refusing to write generated documentation assets in CI; "
                                 "use --check or --allow-write")
            render()
        else:
            export_wiki(args.output, args.ref)
        return 0
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        print(f"Documentation command failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
