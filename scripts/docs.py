#!/usr/bin/env python3
"""Validate local documentation, render diagrams and export the maintained wiki."""
from __future__ import annotations

import argparse
import hashlib
import html
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/4alvit/claude-harness"
LINK = re.compile(r"!?\[[^\]\n]*\]\((<[^>]+>|[^\s)]+)(?:\s+[\"'][^\n)]*)?\)")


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
        match = re.match(r"#{1,6}\s+(.+?)\s*#*\s*$", line)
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


def documents(root):
    paths = set(root.glob("*.md")) | set((root / "docs").rglob("*.md"))
    tracked = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "*README*.md"],
                             capture_output=True, check=True).stdout
    paths.update(root / item.decode() for item in tracked.split(b"\0") if item)
    return sorted(path for path in paths if path.is_file())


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
    for error in errors:
        print(error, file=sys.stderr)
    print(f"Checked {len(files)} Markdown files; {len(errors)} issue(s).")
    return 1 if errors else 0


def svg(title, description, width, height, body):
    return f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">
<title id="title">{html.escape(title)}</title><desc id="description">{html.escape(description)}</desc>
<defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0 0L8 4L0 8" fill="#506176"/></marker></defs>
<style>text{{font-family:Arial,Helvetica,sans-serif;fill:#172637}}.heading{{font-size:25px;font-weight:700}}.label{{font-size:17px;font-weight:700}}.detail{{font-size:14px;fill:#40546a}}.arrow{{fill:none;stroke:#506176;stroke-width:2;marker-end:url(#arrow)}}</style>
<rect width="100%" height="100%" fill="#ffffff"/>{body}</svg>\n'''


def text(x, y, label, cls="detail"):
    return f'<text x="{x}" y="{y}" class="{cls}">{html.escape(label)}</text>'


def box(x, y, width, height, label, lines, accent=False):
    fill = "#e7f3ef" if accent else "#f3f6fa"
    result = f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="8" fill="{fill}" stroke="#b5c2d1"/>'
    result += text(x + 18, y + 30, label, "label")
    for index, line in enumerate(lines):
        result += text(x + 18, y + 55 + index * 21, line)
    return result


def arrow(path):
    return f'<path d="{path}" class="arrow"/>'


def render(root=ROOT):
    directory = root / "docs/assets"
    directory.mkdir(parents=True, exist_ok=True)
    body = text(40, 40, "Claude Harness: control, execution and evidence", "heading")
    body += box(40, 75, 1080, 78, "Parent clients", ["Claude CLI • Codex • OpenCode • agy   |   Native-only installations need only Claude CLI"], True)
    body += arrow("M295 153V207") + arrow("M865 153V207")
    body += box(40, 210, 510, 100, "MCP coordinator", ["Five compact tools; on-demand contracts", "Private pool, idempotency, queue and events"])
    body += box(610, 210, 510, 100, "Workbench", ["Authenticated browser UI, terminals and plans", "Own job store; configured execution adapters"])
    body += arrow("M295 310V372") + arrow("M865 310V342H690V372")
    body += box(40, 375, 690, 100, "Bounded execution", ["Explicit task, workdir, tool subset, model/backend and limits", "Selected capability instructions; retained task evidence"], True)
    body += arrow("M730 425H787")
    body += box(790, 375, 330, 100, "Retained evidence", ["Separate stores and run artifacts", "Reports, receipts and candidate code"])
    body += arrow("M145 475V552") + arrow("M385 475V552") + arrow("M625 475V552")
    body += box(40, 555, 210, 104, "Native Claude", ["Installed Claude CLI", "Native account policy"])
    body += box(280, 555, 210, 104, "Ordinary FCC", ["Dedicated proxy :18082", "Reviewed model route"])
    body += box(520, 555, 210, 104, "Optional routes", ["Local proxy :18083", "Gateway proxy :18084"])
    body += arrow("M955 475V552")
    body += box(790, 555, 330, 104, "Independent host review", ["Check output and actual effects", "Record acceptance separately"], True)
    body += text(40, 702, "Conceptual component map. Allowed roots and ordinary worktrees are not OS sandboxes.")
    diagrams = {"architecture.svg": svg("Claude Harness architecture", "Parent clients use separate MCP and Workbench control surfaces. Bounded execution selects native, FCC or optional routes; retained evidence is independently reviewed.", 1160, 730, body)}
    body = text(35, 42, "Delivery loop: each transition needs evidence", "heading")
    entries = [("Define", ["Goal + scope", "Acceptance criteria"]), ("Execute", ["Bounded worker", "Retained candidate"]), ("Verify", ["Host-run checks", "Independent review"]), ("Publish", ["Authorized push", "CI at exact head"])]
    for index, (label, lines) in enumerate(entries):
        x = 35 + index * 280
        body += box(x, 100, 245, 105, label, lines, index == 2)
        if index < 3:
            body += arrow(f"M{x+245} 150H{x+277}")
    body += arrow("M715 205V270H435V207")
    body += text(456, 258, "Failed checks: bounded repair")
    body += arrow("M435 205V320")
    body += box(300, 325, 540, 92, "Uncertain execution: inspect the original job", ["Preserve its key and effects; never automatically replay it."])
    body += text(35, 460, "Process completion, valid reporting and independent acceptance are separate facts. This is not an exhaustive state machine.")
    diagrams["delivery-cycle.svg"] = svg("Bounded delivery checkpoints", "Define, execute, verify and publish. Failed checks return to a bounded repair. Uncertain execution is inspected without automatic replay.", 1160, 490, body)
    body = text(40, 40, "Illustrative initial-request budget", "heading")
    body += text(40, 73, "Capacity: 200,000 policy units • requested output: 32,000 • uncertainty reserve: 15%")
    segments = [(100000, "Initial input ceiling", "#9ac8ba"), (32000, "Output", "#cad7e7"), (30000, "Uncertainty", "#b4c2d4"), (38000, "Remaining", "#edf1f6")]
    x = 40
    for amount, label, color in segments:
        width = amount / 200000 * 1080
        body += f'<rect x="{x}" y="120" width="{width}" height="95" fill="{color}" stroke="#ffffff"/>'
        body += text(x + 12, 152, label, "detail") + text(x + 12, 185, f"{amount:,}", "label")
        x += width
    for value in range(0, 200001, 50000):
        x = 40 + value / 200000 * 1080
        body += f'<path d="M{x} 216v8" stroke="#506176"/>'
        body += f'<text x="{x}" y="246" text-anchor="{"end" if value == 200000 else "start" if value == 0 else "middle"}" class="detail">{value:,}</text>'
    body += text(40, 285, "Horizontal axis: complete-request capacity (policy units; not measured tokenizer tokens).")
    body += text(40, 319, "Continued input allowance in this example: 200,000 − 32,000 − 30,000 = 138,000 units.")
    body += text(40, 352, "Source: lib/context_budget.py, policy 1. Static example; no claim about today's model catalog or task quality.")
    diagrams["context-budget.svg"] = svg("Illustrative request capacity allocation", "A 200000-unit example allocates 100000 to initial input, 32000 to output, 30000 to uncertainty and leaves 38000 units. The units are a policy estimate, not exact tokens.", 1160, 385, body)
    metrics_file = directory / "bundle-metrics.json"
    if metrics_file.exists():
        metrics = json.loads(metrics_file.read_text(encoding="utf-8"))
        body = text(40, 40, "Workbench initial JavaScript: localization size cost", "heading")
        body += text(40, 75, "Sum of initial assets, compressed separately with gzip level 9. Not a network latency benchmark.")
        for index, (label, key) in enumerate((("Baseline", "baseline"), ("Localized UI", "candidate_measurement"))):
            amount = metrics[key]["initial_gzip_bytes"]
            y = 112 + index * 84
            body += text(40, y + 31, label, "label")
            body += f'<rect x="240" y="{y}" width="{amount / 100000 * 790}" height="52" fill="{"#cad7e7" if index == 0 else "#9ac8ba"}"/>'
            body += text(250 + amount / 100000 * 790, y + 31, f"{amount:,} B", "detail")
        for value in range(0, 100001, 25000):
            x = 240 + value / 100000 * 790
            body += f'<text x="{x}" y="282" text-anchor="middle" class="detail">{value // 1000} kB</text>'
        body += text(240, 315, "Horizontal axis: initial JavaScript gzip size (decimal kB).")
        catalogs = metrics.get("optional_catalogs", {"ru": metrics.get("optional_russian", {})})
        body += text(40, 358, "Optional catalog downloads — only the requested language", "label")
        names = {"ru": "Russian", "de": "German", "es": "Spanish", "fr": "French"}
        y = 394
        for code, catalog in catalogs.items():
            body += text(40, y, names.get(code, code), "detail")
            body += text(240, y, f'{catalog["bytes"]:,} B raw / {catalog["gzip_bytes"]:,} B gzip', "detail")
            y += 31
        body += text(40, y + 14, f'Measured {metrics["date"]}. Source and method: docs/UI_PERFORMANCE.md and assets/bundle-metrics.json.')
        description = (f'Measured initial JavaScript: baseline {metrics["baseline"]["initial_gzip_bytes"]} bytes gzip; '
                       f'localized UI {metrics["candidate_measurement"]["initial_gzip_bytes"]} bytes gzip. '
                       'Additional language catalogs are separately loaded on demand.')
        diagrams["bundle-size.svg"] = svg("Initial JavaScript gzip size comparison", description, 1160, y + 44, body)
    for name, content in diagrams.items():
        (directory / name).write_text(content, encoding="utf-8")
    print(f"Rendered {len(diagrams)} SVG diagrams.")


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
    commands.add_parser("render")
    export = commands.add_parser("export-wiki")
    export.add_argument("--output", required=True, type=Path)
    export.add_argument("--ref", default="main")
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            return check()
        if args.command == "render":
            render()
        else:
            export_wiki(args.output, args.ref)
        return 0
    except (ValueError, OSError, KeyError) as error:
        print(f"Documentation command failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
