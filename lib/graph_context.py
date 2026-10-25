"""Opt-in source excerpts from an existing Graphify graph; no extractor or worker."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess

VERSION = "0.9.95"
MAX_GRAPH = 8 * 1024 * 1024
MAX_MANIFEST = 512 * 1024
MAX_FILES, MAX_FILE, MAX_TOTAL = 512, 2 * 1024 * 1024, 32 * 1024 * 1024
MAX_NODES, MAX_LINKS = 20000, 40000
MAX_OUTPUT, MAX_EXCERPT = 30000, 2048
HASH = re.compile(r"[a-f0-9]{64}\Z")
REVISION = re.compile(r"[a-f0-9]{40}\Z")
LOCATION = re.compile(r"L([1-9][0-9]{0,8})(?:-L?([1-9][0-9]{0,8}))?\Z")
SUPPORTED = {".py", ".tf"}
EXCLUSIONS = ["YAML/Actions semantics", "Jinja/generated source", "Terraform mock tests",
              "remote module resolution", "Python dynamic/cross-file calls",
              "inferred relations", "complete dependency or correctness claims"]


class GraphContextError(ValueError):
    """Stable errors never echo file contents, graph attributes or credentials."""
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def fail(code):
    raise GraphContextError(code)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      allow_nan=False, separators=(",", ":")).encode("utf-8")


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def source_fingerprint(files):
    """Hash the sorted explicit path/content-hash list, not ambient repository files."""
    return digest(encoded(sorted(files, key=lambda item: item["path"])))


def relative_path(value):
    if (not isinstance(value, str) or not value or len(value) > 1024
            or value.startswith("/") or "\\" in value or ":" in value
            or any(ord(char) < 32 for char in value)
            or any(part in {"", ".", "..", ".git"} for part in value.split("/"))):
        fail("INVALID_SOURCE_PATH")
    return value


def directory(path, *, dir_fd=None):
    """Pin and independently compare a real directory before/after opening it."""
    before = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
    if not stat.S_ISDIR(before.st_mode):
        fail("UNSAFE_DIRECTORY")
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
    try:
        opened = os.fstat(fd)
        after = os.stat(path, dir_fd=dir_fd, follow_symlinks=False)
        identity = lambda info: (info.st_dev, info.st_ino, info.st_mode)
        if identity(before) != identity(opened) or identity(opened) != identity(after):
            fail("SOURCE_CHANGED")
        return fd
    except BaseException:
        os.close(fd)
        raise


def open_root(root):
    path = Path(root)
    if not path.is_absolute() or ".." in path.parts:
        fail("ABSOLUTE_ROOT_REQUIRED")
    fd = directory(path.anchor)
    try:
        for part in path.parts[1:]:
            next_fd = directory(part, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def read_relative(root_fd, path, maximum):
    parts = relative_path(path).split("/")
    fd = os.dup(root_fd)
    try:
        for part in parts[:-1]:
            next_fd = directory(part, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        before = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(before.st_mode) or before.st_size > maximum:
            fail("UNSAFE_OR_OVERSIZED_FILE")
        opened = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(opened, "rb") as stream:
            info = os.fstat(stream.fileno())
            identity = lambda item: (item.st_dev, item.st_ino, item.st_mode,
                                     item.st_size, item.st_mtime_ns, item.st_ctime_ns)
            if identity(before) != identity(info):
                fail("SOURCE_CHANGED")
            raw = stream.read(maximum + 1)
            after = os.fstat(stream.fileno())
            named = os.stat(parts[-1], dir_fd=fd, follow_symlinks=False)
            if identity(info) != identity(after) or identity(after) != identity(named):
                fail("SOURCE_CHANGED")
        if len(raw) > maximum:
            fail("UNSAFE_OR_OVERSIZED_FILE")
        return raw
    finally:
        os.close(fd)


def read_document(path, maximum):
    path = Path(path)
    fd = open_root(path.parent)
    try:
        raw = read_relative(fd, path.name, maximum)
    finally:
        os.close(fd)
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                fail("DUPLICATE_JSON_KEY")
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=unique,
                           parse_constant=lambda _: fail("INVALID_JSON"))
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        fail("INVALID_JSON")
    return value, raw


def check_manifest(manifest, expected_revision):
    fields = {"schema_version", "repository", "revision", "tool", "graph_sha256",
              "extraction_exit_code", "source_fingerprint", "files"}
    if (not isinstance(manifest, dict) or set(manifest) != fields
            or type(manifest["schema_version"]) is not int or manifest["schema_version"] != 1
            or type(manifest["extraction_exit_code"]) is not int or manifest["extraction_exit_code"] != 0
            or not isinstance(expected_revision, str) or not REVISION.fullmatch(expected_revision)
            or manifest["revision"] != expected_revision):
        fail("INVALID_OR_STALE_MANIFEST")
    if (not isinstance(manifest["repository"], str) or len(manifest["repository"]) > 256
            or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", manifest["repository"])):
        fail("INVALID_REPOSITORY")
    tool = manifest["tool"]
    if (not isinstance(tool, dict) or set(tool) != {"name", "version", "dependency_lock_sha256"}
            or tool["name"] != "graphifyy" or tool["version"] != VERSION
            or not isinstance(tool["dependency_lock_sha256"], str)
            or not HASH.fullmatch(tool["dependency_lock_sha256"])):
        fail("UNSUPPORTED_PRODUCER")
    for key in ("graph_sha256", "source_fingerprint"):
        if not isinstance(manifest[key], str) or not HASH.fullmatch(manifest[key]):
            fail("INVALID_DIGEST")
    files = manifest["files"]
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_FILES:
        fail("SOURCE_COUNT_LIMIT")
    seen = set()
    for item in files:
        if (not isinstance(item, dict) or set(item) != {"path", "sha256"}
                or not isinstance(item["sha256"], str) or not HASH.fullmatch(item["sha256"])):
            fail("INVALID_SOURCE_MANIFEST")
        path = relative_path(item["path"])
        if path in seen:
            fail("DUPLICATE_SOURCE")
        seen.add(path)
    if source_fingerprint(files) != manifest["source_fingerprint"]:
        fail("SOURCE_FINGERPRINT_MISMATCH")


def check_git(root, revision):
    """Archives need no .git; an existing checkout must additionally match HEAD."""
    marker = Path(root) / ".git"
    if not marker.exists() and not marker.is_symlink():
        return "producer_assertion_only"
    if marker.is_symlink():
        fail("UNSAFE_GIT_DIRECTORY")
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    result = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=" + os.devnull,
                             "-C", str(root), "rev-parse", "--verify", "HEAD"],
                            env=environment, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=5, check=False)
    if result.returncode or result.stdout.strip() != revision.encode("ascii"):
        fail("GIT_REVISION_MISMATCH")
    return "head_matches_producer_assertion"


def capture(root_fd, files):
    sources, total = {}, 0
    for item in files:
        raw = read_relative(root_fd, item["path"], MAX_FILE)
        total += len(raw)
        if total > MAX_TOTAL:
            fail("SOURCE_BYTE_LIMIT")
        if digest(raw) != item["sha256"]:
            fail("SOURCE_CHANGED")
        if Path(item["path"]).suffix in SUPPORTED:
            try:
                text = raw.decode("utf-8")
            except UnicodeError:
                fail("INVALID_SOURCE_TEXT")
            if "\0" in text:
                fail("INVALID_SOURCE_TEXT")
            # Graphify's parser locations count physical LF boundaries, not
            # form-feed or Unicode separators that str.splitlines also treats
            # as new lines. Preserve CRLF and every source byte in excerpts.
            pieces = text.split("\n")
            lines = [piece + "\n" for piece in pieces[:-1]]
            if pieces[-1]:
                lines.append(pieces[-1])
            sources[item["path"]] = (lines, item["sha256"])
    return sources


def check_graph(graph):
    if (not isinstance(graph, dict) or graph.get("graph") != {"schema_version": 1, "graphify_version": VERSION}
            or type(graph.get("graph", {}).get("schema_version")) is not int
            or not isinstance(graph.get("nodes"), list) or not isinstance(graph.get("links"), list)):
        fail("UNSUPPORTED_GRAPH_SCHEMA")
    if len(graph["nodes"]) > MAX_NODES or len(graph["links"]) > MAX_LINKS:
        fail("GRAPH_COUNT_LIMIT")
    nodes = {}
    for node in graph["nodes"]:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str) or not 1 <= len(node["id"]) <= 512:
            fail("INVALID_GRAPH_NODE")
        if node["id"] in nodes:
            fail("DUPLICATE_GRAPH_NODE")
        nodes[node["id"]] = node
    for item in [*graph["nodes"], *graph["links"]]:
        if not isinstance(item, dict):
            fail("INVALID_GRAPH_RECORD")
        if item.get("source_file") is not None and not isinstance(item["source_file"], str):
            fail("INVALID_GRAPH_RECORD")
        if item.get("source_location") is not None and not isinstance(item["source_location"], str):
            fail("INVALID_GRAPH_RECORD")
        if item.get("source_file"):
            relative_path(item["source_file"])
    for link in graph["links"]:
        if any(not isinstance(link.get(key), str) or len(link[key]) > 512 for key in ("source", "target", "relation")):
            fail("INVALID_GRAPH_RECORD")
    return nodes


def location(item, sources):
    path = item.get("source_file")
    if path not in sources:
        fail("UNSUPPORTED_OR_UNSCOPED_SOURCE")
    match = LOCATION.fullmatch(item.get("source_location") or "")
    if not match:
        fail("MISSING_OR_INVALID_LINE")
    start, end = int(match[1]), int(match[2] or match[1])
    lines, sha = sources[path]
    if not 1 <= start <= end <= len(lines) or end - start >= 8:
        fail("LINE_OUT_OF_RANGE")
    text = "".join(lines[start - 1:end])
    if not text.strip() or len(text.encode("utf-8")) > MAX_EXCERPT:
        fail("EMPTY_OR_OVERSIZED_EXCERPT")
    return {"path": path, "line_start": start, "line_end": end,
            "source_sha256": sha, "text": text}


def relation_context(link, nodes, sources):
    source, target = nodes.get(link.get("source")), nodes.get(link.get("target"))
    if not source or not target:
        fail("MISSING_ENDPOINT")
    if any(item.get("_origin") != "ast" for item in (link, source, target)) or link.get("confidence") != "EXTRACTED":
        fail("UNSUPPORTED_RELATION_ORIGIN")
    source_path, target_path = source.get("source_file"), target.get("source_file")
    if not isinstance(source_path, str) or not isinstance(target_path, str) or link.get("source_file") != source_path:
        fail("UNSUPPORTED_RELATION_SCOPE")
    relation = link.get("relation")
    suffixes = (Path(source_path).suffix, Path(target_path).suffix)
    supported = ((relation == "calls" and suffixes == (".py", ".py") and source_path == target_path)
                 or (relation == "references" and suffixes == (".tf", ".tf"))
                 or (relation == "module_source" and suffixes == (".tf", ".tf") and target.get("type") == "module"))
    if not supported:
        fail("UNSUPPORTED_RELATION")
    return {"relation": relation, "claim_status": "unverified_graph_hint",
            "source": location(source, sources), "target": location(target, sources),
            "reference": location(link, sources)}


def build_context(*, root, graph_path, manifest_path, expected_revision, paths,
                  max_output=MAX_OUTPUT, max_relations=16):
    if type(max_output) is not int or not 4096 <= max_output <= MAX_OUTPUT or type(max_relations) is not int or not 1 <= max_relations <= 32:
        fail("INVALID_OUTPUT_LIMIT")
    if not isinstance(paths, list) or not 1 <= len(paths) <= 16:
        fail("EXPLICIT_PATHS_REQUIRED")
    selected = sorted({relative_path(path) for path in paths})
    manifest, _ = read_document(manifest_path, MAX_MANIFEST)
    check_manifest(manifest, expected_revision)
    if not set(selected).issubset({item["path"] for item in manifest["files"]}):
        fail("REQUEST_OUTSIDE_MANIFEST")
    graph, raw = read_document(graph_path, MAX_GRAPH)
    if digest(raw) != manifest["graph_sha256"]:
        fail("GRAPH_DIGEST_MISMATCH")
    nodes = check_graph(graph)
    root_fd = open_root(root)
    try:
        git_status = check_git(root, expected_revision)
        sources = capture(root_fd, manifest["files"])
        result = {"schema_version": 1, "status": "unavailable", "advisory_only": True,
                  "repository": manifest["repository"], "revision": expected_revision,
                  "graph_sha256": manifest["graph_sha256"], "source_fingerprint": manifest["source_fingerprint"],
                  "revision_check": git_status, "selected_paths": selected,
                  "revision_provenance": "producer_asserted_not_authenticated; source files are not compared to Git blobs",
                  "coverage": {"complete": False, "exclusions": EXCLUSIONS,
                               "unsupported_requested_paths": [path for path in selected if Path(path).suffix not in SUPPORTED]},
                  "verification": "Only source bytes and ranges verified; graph relations require independent host verification.",
                  "fallback": "read_current_source_with_targeted_search",
                  "relations": [], "omitted": {}, "truncated": False}
        omitted = Counter()
        for link in graph["links"]:
            if link.get("source_file") not in selected:
                continue
            try:
                context = relation_context(link, nodes, sources)
            except GraphContextError as error:
                omitted[error.code] += 1
                continue
            if len(result["relations"]) >= max_relations:
                omitted["OUTPUT_LIMIT"] += 1
                continue
            result["relations"].append(context)
            # Reserve room for all fixed omission counters and final status.
            if len(encoded(result)) + 1024 > max_output:
                result["relations"].pop()
                omitted["OUTPUT_LIMIT"] += 1
        result["status"] = "available" if result["relations"] else "unavailable"
        result["omitted"] = dict(sorted(omitted.items()))
        result["truncated"] = bool(omitted["OUTPUT_LIMIT"])
        capture(root_fd, manifest["files"])
        check_git(root, expected_revision)
        final_fd = open_root(root)
        try:
            before, after = os.fstat(root_fd), os.fstat(final_fd)
            if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
                fail("SOURCE_CHANGED")
        finally:
            os.close(final_fd)
        if len(encoded(result)) + 1 > max_output:
            fail("OUTPUT_LIMIT")
        return result
    finally:
        os.close(root_fd)
