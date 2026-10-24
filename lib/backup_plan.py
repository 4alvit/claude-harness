"""Plan narrow upgrade-backup exclusions; never copy, remove, or stop anything."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

from gateway_pilot import REPOSITORY, REVISION
from token_accounting import REGISTRY

ROOT = Path(__file__).resolve().parents[1]
SHA256 = re.compile(r"[0-9a-f]{64}\Z")
# Stock Git templates only. Unknown template revisions are retained conservatively.
GIT_TEMPLATE_HASHES = {
    "applypatch-msg.sample": "0223497a0b8b033aa58a3a521b8629869386cf7ab0e2f101963d328aa62193f7",
    "commit-msg.sample": "efc1401b0e99d1ff51494d154d98b46c1e99059bcd8bf9f73cecde19fd3eb23b",
    "fsmonitor-watchman.sample": "9159720099ad5595b8e66645cbfd47763c1e920f46e0b50ae75e642bbec57ef0",
    "post-update.sample": "81765af2daef323061dcbc5e61fc16481cb74b3bac9ad8a174b186523586f6c5",
    "pre-applypatch.sample": "e15c5b469ea3e0a695bea6f2c82bcf8e62821074939ddd85b77e0007ff165475",
    "pre-commit.sample": "57185b7b9f05239d7ab52db045f5b89eb31348d7b2177eab214f5eb872e1971b",
    "pre-merge-commit.sample": "d3825a70337940ebbd0a5c072984e13245920cdf8898bd225c8d27a6dfc9cb53",
    "pre-push.sample": "ecce9c7e04d3f5dd9d8ada81753dd1d549a9634b26770042b58dda00217d086a",
    "pre-rebase.sample": "4febce867790052338076f4e66cc47efb14879d18097d1d61c8261859eaaa7b3",
    "pre-receive.sample": "a4c3d2b9c7bb3fd8d1441c31bd4ee71a595d66b44fcf49ddb310252320169989",
    "prepare-commit-msg.sample": "e9ddcaa4189fddd25ed97fc8c789eca7b6ca16390b2392ae3276f0c8e1aa4619",
    "push-to-checkout.sample": "a53d0741798b287c6dd7afa64aee473f305e65d3f49463bb9d7408ec3b12bf5f",
    "sendemail-validate.sample": "44ebfc923dc5466bc009602f0ecf067b9c65459abfe8868ddc49b78e6ced7a92",
    "update.sample": "8d5f2fa83e103cf08b57eaa67521df9194f45cbdbcb37da52ad586097a14d106",
}
GIT_DESCRIPTION = b"Unnamed repository; edit this file 'description' to name the repository.\n"
GIT_EXCLUDE = (b"# git ls-files --others --exclude-from=.git/info/exclude\n"
               b"# Lines that start with '#' are comments.\n"
               b"# For a project mostly in C, the following would be a good set of\n"
               b"# exclude patterns (uncomment them if you want to use them):\n# *.[oa]\n# *~\n")


class BackupPlanError(ValueError):
    """A backup exclusion could not be verified."""


def _canonical(path):
    path = Path(path).expanduser().absolute()
    if path.resolve() != path:
        raise BackupPlanError("Backup inputs must use canonical paths without symlinks")
    return path


def _git(root, *arguments):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment["GIT_OPTIONAL_LOCKS"] = "0"
    result = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", *arguments],
        cwd=root, stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
        env=environment, check=False,
    )
    if result.returncode:
        raise BackupPlanError("Git could not verify the backup source")
    return result.stdout


def _clean(root):
    return not _git(root, "status", "--porcelain", "--untracked-files=all", "--ignored")


def _file_digest(path, *, gguf=False):
    path = _canonical(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise BackupPlanError("Backup assets must be regular files")
        digest = hashlib.sha256()
        first = stream.read(4)
        if gguf and first != b"GGUF":
            raise BackupPlanError("A model exclusion requires a GGUF weight file")
        digest.update(first)
        count = len(first)
        while chunk := stream.read(8 * 1024 * 1024):
            count += len(chunk)
            digest.update(chunk)
        after = os.fstat(stream.fileno())
        stable = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns, value.st_ctime_ns)
        if stable(before) != stable(after) or count != before.st_size:
            raise BackupPlanError("Backup asset changed while it was being verified")
    return digest.hexdigest(), count


def _source(root):
    if not root.is_dir() or not (root / ".git").is_dir() or (root / ".git").is_symlink():
        raise BackupPlanError("Use a primary clone with its own real .git directory")
    if _git(root, "status", "--porcelain", "--untracked-files=all"):
        raise BackupPlanError("Preserve uncommitted/untracked source before making this plan")
    if any(item and item[:1] != b"H" for item in _git(root, "ls-files", "-v", "-z").split(b"\0")):
        raise BackupPlanError("Primary index has hidden or special file states to preserve")
    return _git(root, "rev-parse", "HEAD").decode().strip()


def _gateway_metadata(gitdir):
    """Do not mistake clean tracked files for disposable local Git metadata."""
    files = {"HEAD", "FETCH_HEAD", "config", "description", "index", "packed-refs", "shallow"}
    directories = {"branches", "hooks", "info", "logs", "objects", "refs"}
    for parent, child_dirs, child_files in os.walk(gitdir, followlinks=False):
        for name in child_dirs + child_files:
            entry = Path(parent) / name
            mode = entry.lstat().st_mode
            if not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise BackupPlanError("Gateway has linked or special Git metadata to preserve")
            if entry.parent == gitdir and name not in (directories if stat.S_ISDIR(mode) else files):
                raise BackupPlanError("Gateway has unrecognized local Git metadata to preserve")
            relative = entry.relative_to(gitdir).as_posix()
            if relative.startswith("objects/"):
                pattern = (r"objects/(?:[0-9a-f]{2}|pack|info)" if stat.S_ISDIR(mode) else
                           r"objects/(?:[0-9a-f]{2}/[0-9a-f]{38}|pack/pack-[0-9a-f]{40}\.(?:pack|idx|rev|bitmap))")
                if not re.fullmatch(pattern, relative):
                    raise BackupPlanError("Gateway has unrecognized Git object metadata to preserve")
    for name in ("branches", "objects/info"):
        directory = gitdir / name
        if directory.exists() and any(directory.iterdir()):
            raise BackupPlanError("Gateway has additional Git metadata to preserve")
    info = gitdir / "info"
    if info.exists() and any(entry.name != "exclude" for entry in info.iterdir()):
        raise BackupPlanError("Gateway has local Git info files to preserve")
    for name, expected in (("description", GIT_DESCRIPTION), ("info/exclude", GIT_EXCLUDE)):
        path = gitdir / name
        if path.exists() and _file_digest(path) != (hashlib.sha256(expected).hexdigest(), len(expected)):
            raise BackupPlanError("Gateway has modified Git templates to preserve")
    hooks = gitdir / "hooks"
    if hooks.exists():
        for entry in hooks.iterdir():
            if entry.name not in GIT_TEMPLATE_HASHES or _file_digest(entry)[0] != GIT_TEMPLATE_HASHES[entry.name]:
                raise BackupPlanError("Gateway has custom Git hooks to preserve")


def _gateway(root):
    path = root / ".state/gateway-pilot/source"
    if _canonical(path) != path or not (path / ".git").is_dir() or (path / ".git").is_symlink():
        raise BackupPlanError("Gateway source is not a standalone canonical clone")
    _gateway_metadata(path / ".git")
    if _git(path, "rev-parse", "HEAD").decode().strip() != REVISION:
        raise BackupPlanError("Gateway source is not at the pinned revision")
    if _git(path, "config", "--local", "--get", "remote.origin.url").decode().strip() != REPOSITORY:
        raise BackupPlanError("Gateway source has a different origin")
    if not _clean(path):
        raise BackupPlanError("Gateway has edited, untracked, or ignored files")
    flags = _git(path, "ls-files", "-v", "-z").split(b"\0")
    if any(item and item[:1] != b"H" for item in flags):
        raise BackupPlanError("Gateway index has hidden or special file states")
    references = _git(path, "for-each-ref", "--format=%(refname)").decode().splitlines()
    for directory in (path / ".git/refs", path / ".git/logs"):
        for entry in directory.rglob("*"):
            if not entry.is_file():
                continue
            relative = entry.relative_to(path / ".git").as_posix().removeprefix("logs/")
            if relative != "HEAD" and relative not in references:
                raise BackupPlanError("Gateway has unrecognized Git reference metadata to preserve")
    for reference in references:
        if not reference.startswith("refs/remotes/origin/"):
            raise BackupPlanError("Gateway has local Git references to preserve")
        _git(path, "merge-base", "--is-ancestor", reference, REVISION)
    allowed_config = {"core.repositoryformatversion", "core.filemode", "core.bare", "core.logallrefupdates",
                      "core.ignorecase", "core.precomposeunicode", "remote.origin.url", "remote.origin.fetch"}
    local_config = set(_git(path, "config", "--local", "--name-only", "--list").decode().splitlines())
    if local_config - allowed_config:
        raise BackupPlanError("Gateway has custom Git configuration to preserve")
    if _git(path, "fsck", "--unreachable", "--no-reflogs"):
        raise BackupPlanError("Gateway has unreachable Git objects to preserve")
    if (path / ".git/worktrees").exists() or (path / ".git/objects/info/alternates").exists():
        raise BackupPlanError("Gateway has linked worktrees or external Git objects")
    return {"path": ".state/gateway-pilot/source", "kind": "pinned_git_checkout",
            "restore": {"repository": REPOSITORY, "revision": REVISION}}


def create_plan(root=ROOT, *, model_copies=None, external_states=None, include_model_weights=False):
    root = _canonical(root)
    commit = _source(root)
    excluded, retained = [], []
    for digest, supplied in sorted((model_copies or {}).items()):
        if not SHA256.fullmatch(digest):
            raise BackupPlanError("Model-copy keys must be full lowercase SHA-256 digests")
        source = _canonical(supplied)
        if source == root or root in source.parents:
            raise BackupPlanError("Model restore copies must be outside the backed-up clone")
        relative = ".state/local-model/models/blobs/sha256-" + digest
        actual, size = _file_digest(root / relative, gguf=True)
        copied, copied_size = _file_digest(source, gguf=True)
        if actual != digest or copied != digest or size != copied_size:
            raise BackupPlanError("Model weight and retained restore copy must match the declared SHA-256")
        excluded.append({"path": relative, "kind": "model_weight", "sha256": digest,
                         "bytes": size, "restore": {"path": str(source), "must_retain": True}})
    for path in sorted((root / ".state/local-model/models/blobs").glob("sha256-*")):
        if path.name.removeprefix("sha256-") in (model_copies or {}):
            continue
        try:
            with os.fdopen(os.open(_canonical(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
                if stat.S_ISREG(os.fstat(stream.fileno()).st_mode) and stream.read(4) == b"GGUF":
                    retained.append({"path": str(path.relative_to(root)), "reason": "model_restore_copy_not_supplied"})
        except (OSError, BackupPlanError):
            retained.append({"path": str(path.relative_to(root)), "reason": "model_asset_not_verified"})
    for entry in REGISTRY.values():
        relative = ".state/tokenizers/" + entry["sha256"] + ".json"
        path = root / relative
        if not path.exists() and not path.is_symlink():
            continue
        try:
            digest, size = _file_digest(path)
            if digest != entry["sha256"] or size != entry["bytes"]:
                raise BackupPlanError("Tokenizer differs from its pinned asset")
            excluded.append({"path": relative, "kind": "pinned_tokenizer", "sha256": digest,
                             "bytes": size, "restore": {"repository": entry["repo"],
                             "revision": entry["revision"], "asset": "tokenizer.json"}})
        except (OSError, BackupPlanError) as error:
            retained.append({"path": relative, "reason": type(error).__name__})
    gateway = root / ".state/gateway-pilot/source"
    if gateway.exists() or gateway.is_symlink():
        try:
            excluded.append(_gateway(root))
        except (OSError, BackupPlanError, subprocess.TimeoutExpired):
            retained.append({"path": ".state/gateway-pilot/source", "reason": "source_not_reproducible"})
    external = {}
    for label, supplied in sorted((external_states or {}).items()):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", label):
            raise BackupPlanError("External-state labels must use simple lowercase names")
        path = _canonical(supplied)
        if path == root or root in path.parents:
            raise BackupPlanError("External state must be outside the primary clone")
        external[label] = {"path": str(path), "directory_exists": path.is_dir(),
                           "archived_by_this_plan": False}
    roots = [name for name in (".git", ".state", ".runs", "runs") if (root / name).exists()]
    roots += sorted(path.name for path in root.glob("mcp*.json"))
    return {"schema_version": 1, "purpose": "upgrade_state_backup", "root": str(root),
            "source_commit": commit, "archive_roots": roots,
            "excluded": sorted(excluded, key=lambda item: item["path"]), "retained": retained,
            "external_state": external, "quiescence_verified": False,
            "include_model_weights": bool(include_model_weights),
            "complete_installation_backup": False}


def verify_plan(plan, *, output_dir=None):
    if not isinstance(plan, dict) or plan.get("schema_version") != 1:
        raise BackupPlanError("Unsupported backup plan")
    if not isinstance(plan.get("excluded"), list) or any(not isinstance(entry, dict) for entry in plan["excluded"]):
        raise BackupPlanError("Backup exclusions must be a list of records")
    if not isinstance(plan.get("external_state"), dict) or any(
            not isinstance(entry, dict) for entry in plan["external_state"].values()):
        raise BackupPlanError("External state must contain named records")
    copies = {}
    for entry in plan.get("excluded", []):
        if entry.get("kind") == "model_weight":
            if entry["sha256"] in copies:
                raise BackupPlanError("Duplicate model exclusion")
            copies[entry["sha256"]] = entry["restore"]["path"]
    external = {label: entry["path"] for label, entry in plan.get("external_state", {}).items()}
    if type(plan.get("include_model_weights")) is not bool:
        raise BackupPlanError("Model inclusion policy must be explicit")
    current = create_plan(plan["root"], model_copies=copies, external_states=external,
                          include_model_weights=plan["include_model_weights"])
    if current != plan:
        raise BackupPlanError("Backup plan is stale or edited; create and review a new plan")
    if any(not entry["directory_exists"] for entry in current["external_state"].values()):
        raise BackupPlanError("A configured external state directory is missing")
    if not current["include_model_weights"] and any(
            entry["reason"].startswith("model_") for entry in current["retained"]):
        raise BackupPlanError("Supply retained model copies or explicitly plan with --include-model-weights")
    if output_dir is not None:
        output = _canonical(output_dir)
        inputs = [Path(current["root"])] + [Path(item["path"]) for item in current["external_state"].values()]
        if any(output == source or source in output.parents for source in inputs):
            raise BackupPlanError("Backup output must be outside every archived input directory")
    return [entry["path"] for entry in current["excluded"]]


def _pairs(values):
    result = {}
    for value in values:
        key, separator, path = value.partition("=")
        if not separator or not key or not path or key in result:
            raise BackupPlanError("Use unique NAME=/absolute/path pairs")
        result[key] = path
    return result


def _read_manifest(path):
    limit = 1024 * 1024
    with os.fdopen(os.open(_canonical(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise BackupPlanError("Backup plan must be a regular file of at most 1 MiB")
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise BackupPlanError("Backup plan grew beyond 1 MiB")
    return json.loads(raw)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create", help="Print a JSON plan; no files are changed")
    create.add_argument("--root", type=Path, default=ROOT)
    create.add_argument("--model-copy", action="append", default=[], metavar="SHA256=/PATH")
    create.add_argument("--include-model-weights", action="store_true",
                        help="Explicitly allow copying weights lacking a verified external restore copy")
    create.add_argument("--external-state", action="append", default=[], metavar="NAME=/PATH")
    verify = commands.add_parser("verify", help="Recheck a saved plan and print exact tar exclusions")
    verify.add_argument("manifest", type=Path)
    verify.add_argument("--output-dir", type=Path,
                        help="Reject archive output inside the clone or any external state input")
    args = parser.parse_args(argv)
    try:
        if args.command == "create":
            print(json.dumps(create_plan(args.root, model_copies=_pairs(args.model_copy),
                                         external_states=_pairs(args.external_state),
                                         include_model_weights=args.include_model_weights), indent=2))
        else:
            plan = _read_manifest(args.manifest)
            exclusions = verify_plan(plan, output_dir=args.output_dir)
            for path in exclusions:
                print(path)
    except (BackupPlanError, OSError, KeyError, TypeError, json.JSONDecodeError,
            subprocess.TimeoutExpired) as error:
        parser.exit(1, "Backup plan could not be verified: " + str(error) + "\n")


if __name__ == "__main__":
    main()
