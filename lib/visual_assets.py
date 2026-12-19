"""Local, operator-attested visual identity and content-bound SVG checks.

This module neither generates media nor grants approval authority. A successful
check concerns a bounded source snapshot; visibility and layout need review.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import secrets
import stat
import sys
import xml.etree.ElementTree as ET

from .nofollow import open_directory_component

MAX_JSON = 2 * 1024 * 1024
MAX_ASSET = 20 * 1024 * 1024
MAX_SVG = 1024 * 1024
MAX_RECORDS = 128
SLOTS = ("palette", "typography", "logo")
NAME = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")
COLOR = re.compile(r"#[0-9a-fA-F]{6}\Z")
NS = "{http://www.w3.org/2000/svg}"
TAGS = {"svg", "g", "rect", "circle", "ellipse", "line", "polyline", "polygon", "path", "text", "tspan", "title", "desc"}
ATTRS = {"id", "width", "height", "viewBox", "x", "y", "x1", "x2", "y1", "y2", "cx", "cy", "r", "rx", "ry", "d", "points", "dx", "dy", "transform", "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-dasharray", "fill-rule", "opacity", "fill-opacity", "stroke-opacity", "font-family", "font-size", "font-weight", "font-style", "text-anchor", "dominant-baseline", "role", "aria-label", "aria-labelledby"}


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def name(value):
    if not isinstance(value, str) or not NAME.fullmatch(value):
        raise ValueError("Expected a lowercase identifier of at most 64 characters")
    return value


def relative_path(value):
    if not isinstance(value, str) or not value or len(value) > 512 or "\\" in value or "\x00" in value:
        raise ValueError("Expected a bounded project-relative path")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts) or PurePosixPath(value).is_absolute():
        raise ValueError("Paths must be relative without dot or parent components")
    if parts[0] == ".state":
        raise ValueError("Visual inputs cannot refer to the state directory")
    return parts


def _open_root(root):
    root = Path(root)
    if not root.is_absolute() or ".." in root.parts:
        raise ValueError("Project root must be an absolute path without parent components")
    fd = open_directory_component("/")
    try:
        for part in root.parts[1:]:
            child = open_directory_component(part, dir_fd=fd)
            os.close(fd)
            fd = child
        return fd
    except BaseException:
        os.close(fd)
        raise


def _read_at(parent, filename, limit):
    # filename is a reviewed asset name read relative to the already-opened project directory; O_NOFOLLOW
    # plus the regular-file, size and mtime checks below bound it.
    fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)  # NOSONAR
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode) or before.st_size > limit:
            raise ValueError("Input must be a bounded regular file")
        raw = stream.read(limit + 1)
        after = os.fstat(stream.fileno())
        if len(raw) > limit or (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError("Input exceeded its bound or changed while being read")
        return raw


def read_input(root_fd, path, limit=MAX_ASSET):
    parts = relative_path(path)
    fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            child = open_directory_component(part, dir_fd=fd)
            os.close(fd)
            fd = child
        return _read_at(fd, parts[-1], limit)
    finally:
        os.close(fd)


def _json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON keys are not accepted")
            result[key] = value
        return result
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                          parse_constant=lambda value: (_ for _ in ()).throw(ValueError("Non-finite JSON number")))
    except (UnicodeError, RecursionError) as error:
        raise ValueError("Expected bounded UTF-8 JSON") from error


@contextmanager
def store(root, create=False):
    """Lock a pinned state directory, never following a path component."""
    root_fd = _open_root(root)
    state_fd = lock_fd = None
    try:
        state_fd = os.dup(root_fd)
        for part in (".state", "visual-assets"):
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=state_fd)
                except FileExistsError:
                    pass
            child = open_directory_component(part, dir_fd=state_fd)
            os.close(state_fd)
            state_fd = child
        lock_fd = os.open("lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=state_fd)
        info = os.fstat(lock_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("State lock must be a regular single-link file")
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            state = _json(_read_at(state_fd, "state.json", MAX_JSON))
        except FileNotFoundError:
            if not create:
                raise ValueError("Visual state is not initialized; run init first") from None
            state = {"schema": 1, "slots": {}, "artifacts": {}}
        if (not isinstance(state, dict) or set(state) != {"schema", "slots", "artifacts"}
                or type(state["schema"]) is not int or state["schema"] != 1 or not isinstance(state["slots"], dict)
                or not set(state["slots"]) <= set(SLOTS) or not isinstance(state["artifacts"], dict)
                or len(state["artifacts"]) > MAX_RECORDS):
            raise ValueError("Invalid visual state schema")
        validate_state(state)
        yield root_fd, state_fd, state
    finally:
        if lock_fd is not None:
            os.close(lock_fd)
        if state_fd is not None:
            os.close(state_fd)
        os.close(root_fd)


def save(state_fd, state):
    raw = encoded(state)
    if len(raw) > MAX_JSON:
        raise ValueError("Visual state size limit reached")
    filename = ".stage-" + secrets.token_hex(12)
    fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=state_fd)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(filename, "state.json", src_dir_fd=state_fd, dst_dir_fd=state_fd)
        os.fsync(state_fd)
    finally:
        try:
            os.unlink(filename, dir_fd=state_fd)
        except FileNotFoundError:
            pass


def initialize(root):
    with store(root, create=True) as (_, state_fd, state):
        save(state_fd, state)
    return {"schema": 1, "state_path": ".state/visual-assets/state.json"}


def _revision(value):
    if type(value) is not int or value < 0:
        raise ValueError("Expected revision must be a nonnegative integer")
    return value


def approve(root, slot, value, expected_revision, approved_by):
    if slot not in SLOTS or not isinstance(value, dict) or not value or len(value) > 16:
        raise ValueError("Expected a supported slot and a nonempty bounded object")
    if not isinstance(approved_by, str) or not 1 <= len(approved_by.strip()) <= 120 or any(ord(c) < 32 for c in approved_by):
        raise ValueError("An explicit operator attestation name is required")
    _revision(expected_revision)
    with store(root) as (root_fd, state_fd, state):
        if slot == "logo":
            if set(value) != {"path"}:
                raise ValueError("Logo requires only a project-relative path")
            raw = read_input(root_fd, value["path"])
            value = {"path": value["path"], "sha256": digest(raw)}
        else:
            for key, item in value.items():
                name(key)
                if slot == "palette":
                    if not isinstance(item, str) or not COLOR.fullmatch(item):
                        raise ValueError("Palette colors must be six-digit hex values")
                elif not isinstance(item, str) or not 1 <= len(item) <= 120 or any(ord(c) < 32 for c in item):
                    raise ValueError("Typography values must be bounded font names")
            value = {key: item.lower() if slot == "palette" else item for key, item in value.items()}
        old = state["slots"].get(slot)
        revision = old["revision"] if old else 0
        if expected_revision != revision:
            raise ValueError("Slot revision changed; inspect status before approving again")
        value_hash = digest(encoded(value))
        if old and old["sha256"] == value_hash:
            return old
        result = {"revision": revision + 1, "kind": slot, "value": value, "sha256": value_hash,
                  "approved_by": approved_by.strip(), "approved_at": now(),
                  "approval_kind": "operator_attestation"}
        state["slots"][slot] = result
        save(state_fd, state)
        return result


def validate_checks(checks):
    if not isinstance(checks, dict) or set(checks) != {"width", "height", "text", "colors", "fonts"}:
        raise ValueError("SVG checks require width, height, text, colors and fonts")
    for key in ("width", "height"):
        value = checks[key]
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= 10000:
            raise ValueError("SVG dimensions must be finite positive numbers up to 10000")
    for key in ("text", "colors", "fonts"):
        if not isinstance(checks[key], list) or len(checks[key]) > 64 or any(
                not isinstance(item, str) or not item or len(item) > 1000 for item in checks[key]):
            raise ValueError("SVG check lists must contain at most 64 bounded strings")
        if key != "text" and len(set(checks[key])) != len(checks[key]):
            raise ValueError("Duplicate SVG expectations are not accepted")
    if any(not COLOR.fullmatch(color) for color in checks["colors"]):
        raise ValueError("Expected colors must be six-digit hex values")
    return {**checks, "colors": [color.lower() for color in checks["colors"]]}


def validate_state(state):
    """Reject corrupted state instead of interpreting it as a current receipt."""
    def revision(value):
        return type(value) is int and value > 0

    def fingerprint(value):
        return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{64}", value))

    for key, slot in state["slots"].items():
        if (not isinstance(slot, dict) or slot.get("kind") != key or not revision(slot.get("revision"))
                or not isinstance(slot.get("value"), dict) or not slot["value"]
                or slot.get("approval_kind") != "operator_attestation"
                or not isinstance(slot.get("approved_by"), str) or not slot["approved_by"].strip()
                or slot.get("sha256") != digest(encoded(slot["value"]))):
            raise ValueError("Invalid identity slot state")
        if key == "logo":
            if set(slot["value"]) != {"path", "sha256"} or not fingerprint(slot["value"]["sha256"]):
                raise ValueError("Invalid logo source state")
            relative_path(slot["value"]["path"])
        else:
            for field, value in slot["value"].items():
                name(field)
                if not isinstance(value, str) or not value or (key == "palette" and not COLOR.fullmatch(value)):
                    raise ValueError("Invalid palette or typography state")
    for identifier, artifact in state["artifacts"].items():
        name(identifier)
        if (not isinstance(artifact, dict) or not revision(artifact.get("revision"))
                or not fingerprint(artifact.get("sha256"))
                or not isinstance(artifact.get("dependencies"), dict) or not artifact["dependencies"]
                or not set(artifact["dependencies"]) <= set(SLOTS)):
            raise ValueError("Invalid artifact state")
        relative_path(artifact["path"])
        validate_checks(artifact["checks"])
        for snapshot in artifact["dependencies"].values():
            if (not isinstance(snapshot, dict) or set(snapshot) != {"revision", "sha256"}
                    or not revision(snapshot["revision"]) or not fingerprint(snapshot["sha256"])):
                raise ValueError("Invalid dependency snapshot")
        receipt = artifact["verification"]
        if receipt is not None:
            if (not isinstance(receipt, dict) or receipt.get("sha256") != artifact["sha256"]
                    or receipt.get("revision") != artifact["revision"]
                    or type(receipt.get("structural_passed")) is not bool
                    or not isinstance(receipt.get("checks"), dict) or not receipt["checks"]
                    or any(type(value) is not bool for value in receipt["checks"].values())
                    or receipt["structural_passed"] != all(receipt["checks"].values())
                    or receipt.get("visual_review") != "required"):
                raise ValueError("Invalid or mismatched verification receipt")


def _slot_current(root_fd, slot):
    if slot["kind"] != "logo":
        return True
    try:
        return digest(read_input(root_fd, slot["value"]["path"])) == slot["value"]["sha256"]
    except (OSError, ValueError):
        return False


def register(root, identifier, path, dependencies, checks, expected_revision=0):
    name(identifier)
    relative_path(path)
    if not path.lower().endswith(".svg"):
        raise ValueError("Only SVG artifacts are supported by this verifier")
    if (not isinstance(dependencies, list) or not dependencies or len(set(dependencies)) != len(dependencies)
            or not set(dependencies) <= set(SLOTS)):
        raise ValueError("Declare one or more unique supported identity dependencies")
    checks = validate_checks(checks)
    _revision(expected_revision)
    with store(root) as (root_fd, state_fd, state):
        old = state["artifacts"].get(identifier)
        revision = old["revision"] if old else 0
        if revision != expected_revision:
            raise ValueError("Artifact revision changed; inspect status before registering again")
        if not old and len(state["artifacts"]) >= MAX_RECORDS:
            raise ValueError("Artifact record limit reached")
        snapshots = {}
        for dependency in dependencies:
            if dependency not in state["slots"] or not _slot_current(root_fd, state["slots"][dependency]):
                raise ValueError("Dependency is unapproved or its source changed: " + dependency)
            slot = state["slots"][dependency]
            snapshots[dependency] = {"revision": slot["revision"], "sha256": slot["sha256"]}
        for dependency, check in (("palette", "colors"), ("typography", "fonts")):
            if dependency in snapshots and not set(checks[check]) <= set(state["slots"][dependency]["value"].values()):
                raise ValueError("SVG expectations conflict with the approved " + dependency)
        raw = read_input(root_fd, path, MAX_SVG)
        result = {"revision": revision + 1, "path": path, "sha256": digest(raw), "dependencies": snapshots,
                  "checks": checks, "registered_at": now(), "verification": None}
        state["artifacts"][identifier] = result
        save(state_fd, state)
        return result


def _dimensions(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:\d+(?:\.\d+)?|\.\d+)(?:px)?", value):
        return None
    return float(value.removesuffix("px"))


def inspect_svg(raw, checks):
    """Inspect only source declarations, not visibility, font availability or pixels."""
    try:
        text = raw.decode("utf-8")
    except UnicodeError as error:
        raise ValueError("SVG must use UTF-8") from error
    if len(raw) > MAX_SVG or "\x00" in text or re.search(r"<!|<\?", text):
        raise ValueError("SVG declarations, processing instructions and entities are unsupported")
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, RecursionError) as error:
        raise ValueError("SVG is not well-formed XML") from error
    if root.tag != NS + "svg":
        raise ValueError("Expected a namespaced SVG root")
    nodes = list(root.iter())
    if len(nodes) > 5000:
        raise ValueError("SVG element limit exceeded")
    colors, fonts, texts = set(), set(), []
    stack = [(root, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > 64 or node.tag not in {NS + tag for tag in TAGS}:
            raise ValueError("Unsupported SVG element or nesting depth")
        for key, value in node.attrib.items():
            if key not in ATTRS or len(value) > 200000 or "url(" in value.lower() or "\\" in value:
                raise ValueError("Unsupported SVG attribute or reference")
            if key in ("fill", "stroke"):
                if value not in ("none", "inherit") and not COLOR.fullmatch(value):
                    raise ValueError("SVG paint requires explicit six-digit hex, none or inherit")
                if COLOR.fullmatch(value):
                    colors.add(value.lower())
            if key == "font-family":
                if not value or any(char in value for char in "'\",;()"):
                    raise ValueError("SVG requires a single explicit font family")
                fonts.add(value)
        if node.tag == NS + "text":
            texts.append("".join(node.itertext()))
        stack.extend((child, depth + 1) for child in node)
    actual = {"width": _dimensions(root.get("width")), "height": _dimensions(root.get("height")),
              "text": texts, "colors": sorted(colors), "fonts": sorted(fonts)}
    results = {"width": actual["width"] == checks["width"], "height": actual["height"] == checks["height"],
               "text": sorted(texts) == sorted(checks["text"]),
               "colors": colors == set(checks["colors"]), "fonts": fonts == set(checks["fonts"])}
    return {"checks": results, "observed": actual, "structural_passed": all(results.values()),
            "visual_review": "required", "scope": "source declarations only; visibility, layout, font availability and glyph coverage are not verified"}


def _artifact_status(root_fd, state, artifact):
    stale = [key for key, snapshot in artifact["dependencies"].items()
             if key not in state["slots"] or snapshot != {field: state["slots"][key][field] for field in ("revision", "sha256")}
             or not _slot_current(root_fd, state["slots"][key])]
    try:
        raw = read_input(root_fd, artifact["path"], MAX_SVG)
        changed = digest(raw) != artifact["sha256"]
    except (OSError, ValueError):
        changed = True
    receipt = artifact["verification"]
    status = "stale" if stale else "changed" if changed else "unverified" if receipt is None else "current" if receipt["structural_passed"] else "failed"
    return {"status": status, "stale_dependencies": stale, "content_changed": changed,
            "revision": artifact["revision"], "path": artifact["path"], "sha256": artifact["sha256"],
            "verification": receipt, "visual_review": "required"}


def status(root):
    with store(root) as (root_fd, _, state):
        return {"slots": {key: {**slot, "source_current": _slot_current(root_fd, slot)} for key, slot in state["slots"].items()},
                "artifacts": {key: _artifact_status(root_fd, state, artifact) for key, artifact in state["artifacts"].items()}}


def verify(root, identifier):
    name(identifier)
    with store(root) as (root_fd, state_fd, state):
        if identifier not in state["artifacts"]:
            raise ValueError("Unknown artifact")
        artifact = state["artifacts"][identifier]
        current = _artifact_status(root_fd, state, artifact)
        if current["stale_dependencies"] or current["content_changed"]:
            return {**current, "structural_passed": False, "reason": "Inspect changes and explicitly register a new revision before verification"}
        raw = read_input(root_fd, artifact["path"], MAX_SVG)
        if digest(raw) != artifact["sha256"]:
            raise ValueError("Artifact changed during verification")
        try:
            receipt = inspect_svg(raw, artifact["checks"])
        except ValueError as error:
            receipt = {"structural_passed": False, "checks": {"supported_svg": False},
                       "reason": str(error), "visual_review": "required"}
        receipt.update(sha256=artifact["sha256"], revision=artifact["revision"], checked_at=now())
        artifact["verification"] = receipt
        save(state_fd, state)
        return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, help="Existing absolute project root")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init")
    commands.add_parser("status")
    approval = commands.add_parser("approve")
    approval.add_argument("--slot", choices=SLOTS, required=True)
    approval.add_argument("--value-file", required=True, help="Project-relative JSON input")
    approval.add_argument("--expected-revision", type=int, required=True)
    approval.add_argument("--approved-by", required=True)
    registration = commands.add_parser("register")
    registration.add_argument("--id", required=True)
    registration.add_argument("--path", required=True)
    registration.add_argument("--depends", nargs="+", choices=SLOTS, required=True)
    registration.add_argument("--checks-file", required=True, help="Project-relative JSON input")
    registration.add_argument("--expected-revision", type=int, default=0)
    verification = commands.add_parser("verify")
    verification.add_argument("--id", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command in ("approve", "register"):
            root_fd = _open_root(args.project)
            try:
                input_value = _json(read_input(root_fd, args.value_file if args.command == "approve" else args.checks_file, 65536))
            finally:
                os.close(root_fd)
        if args.command == "init":
            result = initialize(args.project)
        elif args.command == "status":
            result = status(args.project)
        elif args.command == "approve":
            result = approve(args.project, args.slot, input_value, args.expected_revision, args.approved_by)
        elif args.command == "register":
            result = register(args.project, args.id, args.path, args.depends, input_value, args.expected_revision)
        else:
            result = verify(args.project, args.id)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 2 if result.get("structural_passed") is False else 0
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        print(json.dumps({"error": str(error), "structural_passed": False}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
