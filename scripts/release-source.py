#!/usr/bin/env python3
"""Build and verify deterministic, offline source-release bundles."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile


VERSION = re.compile(
    r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-(beta|rc)\.([1-9][0-9]*))?\Z")
OBJECT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
MAX_FILES = 20_000
MAX_BYTES = 256 * 1024 * 1024
MANIFEST_LIMIT = 16 * 1024 * 1024
RESERVED_ROOTS = {
    ".git", ".state", ".runs", ".venv", ".vendor", "runs",
    "artifact-output", "output", "node_modules",
}
MANIFEST_KEYS = {"schema_version", "artifact_kind", "version", "source", "archive", "files"}


class ReleaseError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ReleaseError(message)


def artifact_kind_for_version(version: str) -> str:
    match = VERSION.fullmatch(version)
    require(match is not None,
            "Version must be MAJOR.MINOR.PATCH, MAJOR.MINOR.PATCH-beta.N or MAJOR.MINOR.PATCH-rc.N")
    channel = match.group(4)
    return {None: "stable-release", "beta": "source-preview", "rc": "release-candidate"}[channel]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def safe_path(value: object) -> str:
    require(isinstance(value, str) and bool(value), "Archive path must be a nonempty string")
    require(len(value) <= 4096 and "\\" not in value, "Unsupported archive path")
    require(not any(ord(c) < 32 or ord(c) == 127 for c in value), "Control character in archive path")
    parts = value.split("/")
    require(all(part not in {"", ".", ".."} for part in parts), "Unsafe archive path")
    require(parts[0] not in RESERVED_ROOTS, "Runtime/private directory cannot be released")
    require(not any(part in {".git", "__pycache__", "node_modules"} for part in parts),
            "Generated/private directory cannot be released")
    require(not any(part == ".env" or (part.startswith(".env.") and part != ".env.example")
                    or part.endswith((".key", ".pem")) for part in parts),
            "Secret-shaped path cannot be released")
    return value


def git(repo: Path, *args: str, input_data: bytes | None = None) -> bytes:
    # File-backed input avoids duplex pipe backpressure with large batch requests.
    # In particular, macOS/Python 3.14 can block writing stdin while Git blocks
    # writing stdout, preventing communicate() from enforcing its timeout.
    with tempfile.TemporaryFile() as request:
        if input_data is not None:
            request.write(input_data)
            request.seek(0)
        try:
            # repo is the operator's own --source checkout, the arguments are reviewed literals, and git reads
            # the pathspec from stdin rather than from the caller.
            result = subprocess.run(  # NOSONAR
                ["git", "-C", str(repo), *args], stdin=request,
                env=dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
                         GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0"),
                capture_output=True, check=False, timeout=60)
        except subprocess.TimeoutExpired as exc:
            raise ReleaseError(f"Git command timed out after 60 seconds: {' '.join(args[:2])}") from exc
    require(result.returncode == 0, f"Git command failed: {' '.join(args[:2])}")
    return result.stdout


def file_record(path: str, mode: int, data: bytes) -> dict:
    return {"path": path, "mode": f"{mode:04o}", "bytes": len(data), "sha256": sha256(data)}


def directory_names(prefix: str, paths: list[str]) -> set[str]:
    names = {prefix}
    for path in paths:
        parts = path.split("/")
        names.update(prefix + "/" + "/".join(parts[:i]) for i in range(1, len(parts)))
    return names


def build(repo: Path, revision: str, version: str, output: Path) -> dict:
    artifact_kind = artifact_kind_for_version(version)
    require(OBJECT_ID.fullmatch(revision) is not None, "Use a full lowercase commit object ID")
    require(git(repo, "cat-file", "-t", revision).strip() == b"commit", "Revision must identify a commit")
    require(not output.exists() and not output.is_symlink(), "Output directory already exists")
    tree = git(repo, "rev-parse", f"{revision}^{{tree}}").decode().strip()
    epoch = int(git(repo, "show", "-s", "--format=%ct", revision))
    require(epoch >= 0, "Negative source timestamps are unsupported")
    objects = []
    for row in git(repo, "ls-tree", "-r", "-z", "--full-tree", revision).split(b"\0"):
        if not row:
            continue
        metadata, raw_path = row.split(b"\t", 1)
        mode, kind, oid = metadata.split()
        path = safe_path(raw_path.decode("utf-8"))
        require(kind == b"blob" and mode in {b"100644", b"100755"},
                f"Only regular source files are supported (no symlinks/submodules): {path}")
        objects.append((path, int(mode[-3:], 8), oid.decode("ascii")))
    require(0 < len(objects) <= MAX_FILES, "Source file count is outside supported limits")
    objects.sort()
    request = b"".join(oid.encode("ascii") + b"\n" for _, _, oid in objects)
    headers = git(repo, "cat-file", "--batch-check", input_data=request).splitlines()
    require(len(headers) == len(objects), "Git blob metadata is incomplete")
    total = 0
    for (_, _, oid), header in zip(objects, headers):
        fields = header.split()
        require(len(fields) == 3 and fields[:2] == [oid.encode("ascii"), b"blob"],
                "Invalid Git blob metadata")
        total += int(fields[2])
        require(total <= MAX_BYTES, "Source data exceeds supported bundle size")
    blob_stream = io.BytesIO(git(repo, "cat-file", "--batch", input_data=request))
    prefix = f"claude-harness-{version}"
    archive_name = prefix + "-source.tar.gz"
    files = []
    raw_tar = io.BytesIO()
    # Git blobs, not working-tree files: ignored and uncommitted data cannot leak.
    with tarfile.open(fileobj=raw_tar, mode="w", format=tarfile.PAX_FORMAT) as archive:
        for directory in sorted(directory_names(prefix, [item[0] for item in objects])):
            entry = tarfile.TarInfo(directory)
            entry.type, entry.mode, entry.mtime = tarfile.DIRTYPE, 0o755, epoch
            archive.addfile(entry)
        for (path, mode, _), header in zip(objects, headers):
            require(blob_stream.readline().rstrip(b"\n") == header, "Git blob metadata changed")
            size = int(header.split()[2])
            data = blob_stream.read(size)
            require(len(data) == size and blob_stream.read(1) == b"\n", "Git blob data is incomplete")
            entry = tarfile.TarInfo(prefix + "/" + path)
            entry.mode, entry.mtime, entry.size = mode, epoch, size
            # entry names come from git ls-tree of the repository being released: data from that repository's
            # own tree, not a path a caller supplies, and the archive is a record of it.
            archive.addfile(entry, io.BytesIO(data))  # NOSONAR
            files.append(file_record(path, mode, data))
    require(blob_stream.read(1) == b"", "Unexpected trailing Git blob data")
    require(raw_tar.tell() <= MAX_BYTES, "Source archive exceeds supported bundle size")
    compressed = io.BytesIO()
    # Gzip filename and wall-clock timestamp must not depend on the build host.
    with gzip.GzipFile(filename="", mode="wb", fileobj=compressed, mtime=0, compresslevel=9) as stream:
        stream.write(raw_tar.getvalue())
    archive_data = compressed.getvalue()
    manifest = {
        "schema_version": 1,
        "artifact_kind": artifact_kind,
        "version": version,
        "source": {"commit": revision, "tree": tree, "timestamp": epoch},
        "archive": {"name": archive_name, "prefix": prefix, "bytes": len(archive_data),
                    "sha256": sha256(archive_data)},
        "files": files,
    }
    manifest_data = canonical_json(manifest)
    require(len(manifest_data) <= MANIFEST_LIMIT, "Manifest exceeds supported size")
    checksums = checksum_text(archive_name, archive_data, manifest_data)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".source-bundle-", dir=output.parent))
    try:
        (temporary / archive_name).write_bytes(archive_data)  # NOSONAR
        (temporary / "release-manifest.json").write_bytes(manifest_data)
        (temporary / "SHA256SUMS").write_bytes(checksums)
        result = verify(temporary)
        require(not output.exists() and not output.is_symlink(), "Output directory already exists")
        temporary.rename(output)  # NOSONAR
        return result
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def checksum_text(name: str, archive_data: bytes, manifest_data: bytes) -> bytes:
    return (f"{sha256(archive_data)}  {name}\n"
            f"{sha256(manifest_data)}  release-manifest.json\n").encode("ascii")


def read_regular(path: Path, limit: int) -> bytes:
    require(not path.is_symlink(), f"Bundle file cannot be a symlink: {path.name}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)  # NOSONAR
    with os.fdopen(descriptor, "rb") as stream:
        metadata = os.fstat(stream.fileno())
        require(stat.S_ISREG(metadata.st_mode), f"Not a regular bundle file: {path.name}")
        require(metadata.st_size <= limit, f"Bundle file exceeds size limit: {path.name}")
        data = stream.read(limit + 1)
    require(len(data) <= limit, f"Bundle file exceeds size limit: {path.name}")
    return data


def unique_json(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON key")
        result[key] = value
    return result


def verify(bundle: Path) -> dict:
    manifest_data = read_regular(bundle / "release-manifest.json", MANIFEST_LIMIT)
    manifest = json.loads(manifest_data, object_pairs_hook=unique_json)
    require(isinstance(manifest, dict) and set(manifest) == MANIFEST_KEYS, "Unsupported manifest fields")
    require(type(manifest["schema_version"]) is int and manifest["schema_version"] == 1,
            "Unsupported manifest schema")
    version = manifest["version"]
    require(isinstance(version, str), "Invalid release version")
    artifact_kind = artifact_kind_for_version(version)
    require(manifest["artifact_kind"] == artifact_kind,
            "Artifact kind does not match the release channel")
    source = manifest["source"]
    require(isinstance(source, dict) and set(source) == {"commit", "tree", "timestamp"},
            "Invalid source provenance")
    require(all(isinstance(source[key], str) and OBJECT_ID.fullmatch(source[key]) is not None
                for key in ("commit", "tree")), "Invalid source object IDs")
    require(len(source["commit"]) == len(source["tree"]), "Source object formats differ")
    require(type(source["timestamp"]) is int and source["timestamp"] >= 0, "Invalid source timestamp")
    prefix = f"claude-harness-{version}"
    name = prefix + "-source.tar.gz"
    archive = manifest["archive"]
    require(isinstance(archive, dict) and set(archive) == {"name", "prefix", "bytes", "sha256"},
            "Invalid archive metadata")
    require(archive["name"] == name and archive["prefix"] == prefix, "Archive name does not match version")
    require(type(archive["bytes"]) is int and 0 <= archive["bytes"] <= MAX_BYTES, "Invalid archive size")
    require(isinstance(archive["sha256"], str) and DIGEST.fullmatch(archive["sha256"]) is not None,
            "Invalid archive digest")
    files = manifest["files"]
    require(isinstance(files, list) and 0 < len(files) <= MAX_FILES, "Invalid manifest file list")
    expected = {}
    for entry in files:
        require(isinstance(entry, dict) and set(entry) == {"path", "mode", "bytes", "sha256"},
                "Invalid file metadata")
        path = safe_path(entry["path"])
        require(path not in expected, "Duplicate manifest path")
        require(isinstance(entry["mode"], str) and entry["mode"] in {"0644", "0755"},
                "Unsupported source file permissions")
        require(type(entry["bytes"]) is int and 0 <= entry["bytes"] <= MAX_BYTES, "Invalid source file size")
        require(isinstance(entry["sha256"], str) and DIGEST.fullmatch(entry["sha256"]) is not None,
                "Invalid source file digest")
        expected[path] = entry
    require(sum(entry["bytes"] for entry in files) <= MAX_BYTES, "Source data exceeds supported size")
    archive_data = read_regular(bundle / name, MAX_BYTES)
    require(len(archive_data) == archive["bytes"] and sha256(archive_data) == archive["sha256"],
            "Archive size or SHA-256 mismatch")
    sums = read_regular(bundle / "SHA256SUMS", 4096)
    require(sums == checksum_text(name, archive_data, manifest_data), "SHA256SUMS mismatch")
    with gzip.GzipFile(fileobj=io.BytesIO(archive_data), mode="rb") as stream:
        tar_data = stream.read(MAX_BYTES + 1)
    require(len(tar_data) <= MAX_BYTES, "Expanded archive exceeds supported size")
    directories = directory_names(prefix, list(expected))
    seen = set()
    seen_files = set()
    seen_directories = set()
    with tarfile.open(fileobj=io.BytesIO(tar_data), mode="r:") as stream:
        for member in stream:
            require(len(seen) < MAX_FILES * 16, "Too many archive entries")
            path = safe_path(member.name)
            require(path not in seen, "Duplicate archive entry")
            seen.add(path)
            require(not member.linkname and member.type in {tarfile.DIRTYPE, tarfile.REGTYPE},
                    "Archive links and special files are forbidden")
            require(member.uid == member.gid == 0 and member.uname == member.gname == "",
                    "Unexpected archive ownership")
            require(member.mtime == source["timestamp"], "Unexpected archive timestamp")
            require(set(member.pax_headers) <= {"path"}, "Unsupported archive extended metadata")
            if member.isdir():
                require(path in directories and member.mode == 0o755 and member.size == 0,
                        "Unexpected archive directory or permissions")
                seen_directories.add(path)
                continue
            require(path.startswith(prefix + "/"), "File outside archive prefix")
            relative = safe_path(path[len(prefix) + 1:])
            require(relative in expected, "Unlisted archive file")
            metadata = expected[relative]
            require(member.mode == int(metadata["mode"], 8) and member.size == metadata["bytes"],
                    "Archive file permissions or size mismatch")
            content = stream.extractfile(member)
            require(content is not None, "Archive file has no content")
            require(sha256(content.read()) == metadata["sha256"], "Archive file SHA-256 mismatch")
            seen_files.add(relative)
        require(not any(tar_data[stream.offset:]), "Unexpected data after the archive entries")
    require(seen_files == set(expected) and seen_directories == directories, "Archive entries are incomplete")
    return {"artifact_kind": artifact_kind, "version": version, "commit": source["commit"],
            "tree": source["tree"], "files": len(files), "archive_sha256": archive["sha256"],
            "verification": "integrity-only; no signature, CI, installation or model attestation"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    builder = commands.add_parser("build", help="Package an exact Git commit without network or installation")
    builder.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    builder.add_argument("--commit", required=True, help="Full lowercase commit object ID")
    builder.add_argument("--version", required=True,
                         help="MAJOR.MINOR.PATCH[-beta.N|-rc.N] (without a v prefix)")
    builder.add_argument("--output-dir", required=True, type=Path, help="New, nonexistent directory")
    checker = commands.add_parser("verify", help="Check integrity and safe archive structure; does not extract")
    checker.add_argument("bundle", type=Path, help="Directory containing all three release files")
    args = parser.parse_args()
    try:
        result = (build(args.repo, args.commit, args.version, args.output_dir)
                  if args.command == "build" else verify(args.bundle))
    except (ReleaseError, OSError, ValueError, tarfile.TarError, EOFError) as exc:
        parser.exit(1, f"Source release failed: {exc}\n")
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
