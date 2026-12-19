"""Bounded host-side GitHub observation and explicitly reviewed bot maintenance.

Remote issue/PR text is evidence, never executable policy. No model response is
accepted as permission to merge, dismiss an alert, or delete anything.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, urlencode

BOT_LOGIN = "californiantiramisu"
BOT_ID = 319626568
NAME = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
SHA = re.compile(r"[a-f0-9]{40}\Z")
MAX_BYTES = 16 * 1024 * 1024


class MaintenanceError(ValueError):
    """A required observation or policy is unavailable."""


class GitHubError(MaintenanceError):
    def __init__(self, message, *, status=None):
        super().__init__(message)
        self.status = status


class GitHubBudgetError(GitHubError):
    """Shared tick budget expired before admitting another external request."""


def _repo(value):
    if not isinstance(value, str) or len(value.split("/")) != 2 or not all(NAME.fullmatch(p) for p in value.split("/")):
        raise MaintenanceError("Expected an exact owner/repository name")
    return value


def get_notification_scope(config):
    """Read a host policy without adding defaults to persisted specifications."""
    scope = config.get('notification_scope', 'all')
    if not isinstance(scope, str) or scope not in {'all', 'actions_only'}:
        raise MaintenanceError('notification_scope must be all or actions_only')
    return scope


def validate_config(config):
    if not isinstance(config, dict):
        raise MaintenanceError("GitHub task must be an object")
    allowed = {"owners", "repositories", "follower_user", "code_scanning_repos", "apply_renovate", "auto_review_pins", "cleanup_merged_branches", "reviewed_prs", "max_merges", "max_requests", "include_archived", "notification_scope"}
    if set(config) - allowed:
        raise MaintenanceError("Unknown GitHub task option")
    get_notification_scope(config)
    owners = config.get("owners", [])
    if not isinstance(owners, list) or not 1 <= len(owners) <= 20 or any(not isinstance(x, str) or not NAME.fullmatch(x) for x in owners) or len(set(owners)) != len(owners):
        raise MaintenanceError("Supply 1-20 exact owner names")
    result = dict(config, owners=owners)
    for key in ("repositories", "code_scanning_repos"):
        entries = config.get(key, [])
        if not isinstance(entries, list) or len(entries) > 1000:
            raise MaintenanceError("Invalid repository allowlist")
        for name in entries:
            if _repo(name).split("/")[0] not in owners:
                raise MaintenanceError("Repository outside configured owners")
        result[key] = entries
    follower = config.get("follower_user")
    if follower is not None and (not isinstance(follower, str) or follower not in owners):
        raise MaintenanceError("Follower user must be an explicit configured owner")
    for key, default, upper in (("max_requests", 1000, 5000), ("max_merges", 2, 20)):
        value = config.get(key, default)
        if type(value) is not int or not 1 <= value <= upper:
            raise MaintenanceError("Invalid bounded GitHub limit: " + key)
        result[key] = value
    for key in ("apply_renovate", "auto_review_pins", "cleanup_merged_branches", "include_archived"):
        if type(config.get(key, False)) is not bool:
            raise MaintenanceError("Expected boolean: " + key)
        result[key] = config.get(key, False)
    reviewed = config.get("reviewed_prs", {})
    if not isinstance(reviewed, dict) or len(reviewed) > 100:
        raise MaintenanceError("Invalid host review manifest")
    for key, receipt in reviewed.items():
        try:
            repository, number = key.rsplit("#", 1)
            valid = _repo(repository).split("/")[0] in owners and int(number) > 0
        except (ValueError, AttributeError):
            valid = False
        if not valid or not isinstance(receipt, dict) or set(receipt) != {"head_sha", "files_sha256"} or not SHA.fullmatch(str(receipt["head_sha"])) or not re.fullmatch(r"[a-f0-9]{64}", str(receipt["files_sha256"])):
            raise MaintenanceError("Host review must bind exact PR, head SHA and file digest")
    result["reviewed_prs"] = reviewed
    return result


class GitHubClient:
    """Use the operator's gh authentication; never expose token or raw errors."""
    def __init__(self, *, deadline=None, max_requests=1000):
        self.deadline = deadline if deadline is not None else time.time() + 900
        self.max_requests = max_requests
        self.requests = 0

    def request(self, endpoint, *, method="GET", body=None):
        if self.requests >= self.max_requests or time.time() >= self.deadline:
            raise GitHubBudgetError("GitHub request budget exhausted")
        if endpoint.startswith(("http:", "https:", "/", "-")) or ".." in endpoint:
            raise GitHubError("Only bounded GitHub API paths are accepted")
        self.requests += 1
        argv = ["gh", "api", "--hostname", "github.com", "-H", "Accept: application/vnd.github+json", "-H", "X-GitHub-Api-Version: 2022-11-28", "--method", method, endpoint]
        data = None
        if body is not None:
            argv += ["--input", "-"]
            data = json.dumps(body).encode()
        environment = dict(os.environ, GH_PROMPT_DISABLED="1", GH_PAGER="cat")
        # Pipe JSON input only. Output is spooled so remote payloads cannot fill RAM.
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            try:
                child = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=output, stderr=errors, env=environment, start_new_session=True)
                try:
                    child.communicate(data, timeout=max(.01, min(30, self.deadline - time.time())))
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.communicate()
                    raise GitHubError("GitHub request timed out; write outcome may be uncertain") from None
            except FileNotFoundError:
                raise GitHubError("Install and authenticate gh CLI") from None
            if output.tell() > MAX_BYTES or errors.tell() > MAX_BYTES:
                raise GitHubError("GitHub response exceeded byte limit")
            output.seek(0)
            raw = output.read(MAX_BYTES + 1)
            if child.returncode:
                errors.seek(0)
                match = re.search(rb"HTTP (\d{3})", errors.read(MAX_BYTES))
                status = int(match.group(1)) if match else None
                raise GitHubError("GitHub request failed" + (f" (HTTP {status})" if status else ""), status=status)
        if not raw.strip():
            return None
        try:
            return json.loads(raw)
        except (ValueError, UnicodeError):
            raise GitHubError("GitHub returned invalid JSON") from None

    def pages(self, endpoint, *, field=None, max_pages=20):
        result = []
        for page in range(1, max_pages + 1):
            separator = "&" if "?" in endpoint else "?"
            data = self.request(endpoint + separator + urlencode({"per_page": 100, "page": page}))
            batch = data.get(field) if field and isinstance(data, dict) else data
            if not isinstance(batch, list):
                raise GitHubError("Unexpected paginated GitHub response")
            result.extend(batch)
            if len(batch) < 100:
                return result
        raise GitHubError("GitHub pagination limit reached; observation incomplete")

    def delete_branch_lease(self, repository, branch, sha):
        """Git's expected-old-SHA lease closes the REST ref-deletion race."""
        if self.requests >= self.max_requests or time.time() >= self.deadline:
            raise GitHubBudgetError("GitHub request budget exhausted")
        self.requests += 1
        _repo(repository)
        if not re.fullmatch(r"renovate/[A-Za-z0-9_./-]+", branch) or ".." in branch or not SHA.fullmatch(sha):
            raise GitHubError("Invalid branch cleanup lease")
        environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        environment.update(GH_PROMPT_DISABLED="1", GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        with tempfile.TemporaryDirectory(prefix="harness-cleanup-") as temp:
            template = Path(temp) / "empty-template"
            template.mkdir()
            commands = [["git", "init", "--bare", "--quiet", "--template=" + str(template), temp], ["git", "-C", temp,
                "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential",
                "-c", "core.hooksPath=" + os.devnull,
                "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
                "push", "--porcelain", "--force-with-lease=refs/heads/" + branch + ":" + sha,
                "https://github.com/" + repository + ".git", ":refs/heads/" + branch]]
            for argv in commands:
                if time.time() >= self.deadline:
                    raise GitHubError("Branch cleanup deadline exhausted")
                with tempfile.TemporaryFile() as output:
                    child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=output, stderr=output, env=environment, start_new_session=True)
                    try:
                        child.wait(timeout=max(.01, min(30, self.deadline - time.time())))
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        child.wait()
                        raise GitHubError("Branch deletion acknowledgement is uncertain") from None
                    if child.returncode:
                        raise GitHubError("Branch deletion rejected or acknowledgement unavailable")


def _private_directory(directory):
    directory = Path(directory)
    if directory.is_symlink():
        raise MaintenanceError("State directory must not be a symbolic link")
    # --state-dir is the operator's own flag for this maintenance CLI: the directory is created 0700 and
    # then re-checked for ownership and mode, and every record it holds is opened O_NOFOLLOW with the same checks.
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)  # NOSONAR
    if not directory.is_dir() or directory.stat().st_uid != os.getuid() or stat.S_IMODE(directory.stat().st_mode) & 0o077:
        raise MaintenanceError("State directory must be private and owned by this user")
    return directory


def _load(path, default):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # NOSONAR
    except FileNotFoundError:
        return default
    with os.fdopen(fd, "rb") as stream:
        meta = os.fstat(stream.fileno())
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > MAX_BYTES or meta.st_uid != os.getuid() or stat.S_IMODE(meta.st_mode) & 0o077:
            raise MaintenanceError("State file must be a bounded private regular file")
        try:
            return json.load(stream)
        except ValueError:
            raise MaintenanceError("State file contains invalid JSON") from None


def _save(path, data):
    encoded = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    if len(encoded) > MAX_BYTES:
        raise MaintenanceError("State exceeds byte limit")
    fd, name = tempfile.mkstemp(prefix=".github-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextmanager
def _lock(directory):
    fd = os.open(directory / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise MaintenanceError("Invalid state lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise MaintenanceError("Another GitHub observation is already running") from None
        yield
    finally:
        os.close(fd)


def discover_repositories(client, config):
    viewer = client.request("user")["login"]
    result = {}
    for owner in config["owners"]:
        info = client.request("users/" + owner)
        if info["type"] == "Organization":
            records = client.pages("orgs/" + owner + "/repos?type=all")
        elif owner.lower() == viewer.lower():
            records = client.pages("user/repos?affiliation=owner&visibility=all")
        else:
            records = client.pages("users/" + owner + "/repos?type=owner")
        for record in records:
            name = record["full_name"]
            if name.split("/")[0].lower() != owner.lower():
                continue
            if config["repositories"] and name not in config["repositories"]:
                continue
            if record.get("archived") and not config["include_archived"]:
                continue
            result[name] = record
    if config["repositories"] and set(config["repositories"]) != set(result):
        raise GitHubError("An allowlisted repository was not found in owner inventory")
    return result


def observe_repository(client, repository, info, old=None):
    prefix = "repos/" + _repo(repository)
    def issue_record(issue, number):
        return {"number": number, "state": issue["state"], "title": issue["title"],
                "url": issue["html_url"], "updated_at": issue.get("updated_at")}

    issues = {str(x["number"]): issue_record(x, x["number"])
              for x in client.pages(prefix + "/issues?state=open") if "pull_request" not in x}
    # An absent open issue is not automatically 'closed': confirm its actual state.
    for number, value in (old or {}).get("issues", {}).items():
        if number not in issues and value["state"] == "open":
            current = client.request(prefix + "/issues/" + number)
            issues[number] = issue_record(current, int(number))
        elif number not in issues:
            issues[number] = value
    pulls = client.pages(prefix + "/pulls?state=open")
    # Explicitly a bounded recent-run view; it does not claim complete CI history.
    runs = client.request(prefix + "/actions/runs?per_page=100").get("workflow_runs", [])
    latest = {}
    for run in runs:
        key = str(run["workflow_id"]) + ":" + str(run["head_branch"])
        if key not in latest:
            latest[key] = {k: run.get(k) for k in ("id", "workflow_id", "name", "event", "head_branch", "head_sha", "status", "conclusion", "html_url", "run_attempt", "created_at", "updated_at", "run_started_at")}
    forks = client.pages(prefix + "/forks?sort=newest") if info.get("forks_count", 0) else []
    return {"observed_at": datetime.now(timezone.utc).isoformat(), "stars": info.get("stargazers_count", 0), "forks": info.get("forks_count", 0), "fork_names": sorted(x["full_name"] for x in forks), "private": info.get("private", False), "archived": info.get("archived", False), "default_branch": info.get("default_branch"), "issues": issues, "pulls": {str(x["number"]): {"number": x["number"], "author": x["user"]["login"], "author_id": x["user"]["id"], "head_sha": x["head"]["sha"], "branch": x["head"]["ref"], "title": x["title"], "url": x["html_url"]} for x in pulls}, "latest_runs": latest}


def workflow_signal(row):
    """Stable alert identity; added observation context is not a CI change."""
    return {key: value for key, value in row.items()
            if key not in {'workflow_id', 'event', 'created_at', 'updated_at', 'run_started_at'}}


def _scanning_context(alert):
    tool, instance = alert.get('tool'), alert.get('most_recent_instance')
    tool = tool if isinstance(tool, dict) else {}
    instance = instance if isinstance(instance, dict) else {}
    return {'tool': tool.get('name'), 'ref': instance.get('ref'), 'commit_sha': instance.get('commit_sha')}


def diff_snapshots(previous, current):
    """First observations establish a baseline; unavailable sections don't erase it."""
    events = []
    if not previous:
        return events
    for name, data in current.get("repositories", {}).items():
        old = previous.get("repositories", {}).get(name)
        if not old:
            events.append({"kind": "repository_added", "repository": name})
            continue
        for key in ("stars", "forks"):
            if old.get(key) != data.get(key):
                events.append({"kind": key + "_changed", "repository": name, "before": old.get(key), "after": data.get(key)})
        for fork in sorted(set(data.get("fork_names", [])) - set(old.get("fork_names", []))):
            events.append({"kind": "new_fork", "repository": name, "fork": fork})
        for number, issue in data["issues"].items():
            prior = old.get("issues", {}).get(number)
            if prior is None or prior["state"] != issue["state"]:
                events.append({"kind": "issue_changed", "repository": name, "number": int(number), "before": prior["state"] if prior else None, "after": issue["state"], "url": issue["url"]})
        for number, pull in data["pulls"].items():
            prior = old.get("pulls", {}).get(number)
            if prior is None or prior["head_sha"] != pull["head_sha"]:
                events.append({"kind": "pull_request_changed", "repository": name, "number": int(number), "head_sha": pull["head_sha"], "url": pull["url"]})
        for key, run in data["latest_runs"].items():
            prior = old.get("latest_runs", {}).get(key)
            if prior is None or workflow_signal(prior) != workflow_signal(run):
                events.append({"kind": "workflow_changed", "repository": name, **run})
    if "followers" in current and "followers" in previous:
        for login in sorted(set(current["followers"]) - set(previous["followers"])):
            events.append({"kind": "new_follower", "login": login})
        for login in sorted(set(previous["followers"]) - set(current["followers"])):
            events.append({"kind": "follower_removed", "login": login})
    for name, alerts in current.get("code_scanning", {}).items():
        if name not in previous.get("code_scanning", {}):
            continue
        old = previous["code_scanning"][name]
        for number in sorted(set(alerts) - set(old)):
            events.append({"kind": "code_scanning_opened", "repository": name, **alerts[number]})
        for number in sorted(set(alerts) & set(old)):
            if any(alerts[number].get(field) != old[number].get(field)
                   for field in ('rule', 'severity', 'message', 'location')):
                events.append({"kind": "code_scanning_changed", "repository": name, **alerts[number]})
        for number in sorted(set(old) - set(alerts)):
            events.append({"kind": "code_scanning_no_longer_open", "repository": name, "number": int(number)})
    return events


def _workflow_needs_attention(run):
    """Only known routine states are quiet; unknown responses remain visible."""
    status, conclusion = run.get("status"), run.get("conclusion")
    return not ((status == "completed" and conclusion in ("success", "neutral", "cancelled", "skipped"))
                or (status in ("queued", "in_progress", "waiting", "pending", "requested") and conclusion is None))


def files_digest(files):
    """Bind every changed path, blob SHA and complete patch to a host review."""
    rows = []
    if not files or len(files) > 100:
        raise MaintenanceError("Review supports 1-100 changed files")
    for item in files:
        if not isinstance(item.get("patch"), str) or not item["patch"]:
            raise MaintenanceError("Missing/binary/truncated patch cannot be auto-reviewed")
        lines = item["patch"].splitlines()
        if (sum(line.startswith("+") for line in lines) != item.get("additions")
                or sum(line.startswith("-") for line in lines) != item.get("deletions")):
            raise MaintenanceError("Patch line counts do not cover the complete change")
        path = item["filename"]
        if path.startswith("/") or ".." in path.split("/"):
            raise MaintenanceError("Unsafe changed path")
        rows.append({k: item.get(k) for k in ("filename", "previous_filename", "sha", "status", "additions", "deletions", "changes", "patch")})
    return hashlib.sha256(json.dumps(sorted(rows, key=lambda x: x["filename"]), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def pins_only(files):
    """Recognize only same-source action SHA or same-image numeric tag updates.

    This is a deterministic host policy, not a safety claim about the dependency
    author's new code. Other semantic changes, new files and renamed files fail.
    """
    action = re.compile(r"(?P<prefix>\s*(?:-\s+)?uses:\s*)(?P<source>[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+)@(?P<pin>[a-fA-F0-9]{40})(?P<suffix>\s*(?:#\s*v?[0-9][A-Za-z0-9_.+ -]*)?)\Z")
    image = re.compile(r"(?P<prefix>\s*FROM\s+(?:--platform=[A-Za-z0-9_./-]+\s+)?)(?P<source>[A-Za-z0-9_./-]+):(?P<pin>v?[0-9][A-Za-z0-9_.-]*)(?:@sha256:(?P<digest>[a-f0-9]{64}))?(?P<suffix>\s+(?:AS|as)\s+[A-Za-z0-9_-]+)?\s*\Z")
    try:
        files_digest(files)
    except MaintenanceError:
        return False
    changed = 0
    for item in files:
        path = item["filename"]
        if item.get("status") != "modified" or item.get("previous_filename"):
            return False
        if re.fullmatch(r"\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml", path):
            pattern, action_file = action, True
        elif path == "Dockerfile" or path.endswith("/Dockerfile"):
            pattern, action_file = image, False
        else:
            return False
        removed, added = [], []
        def valid_group():
            if len(removed) != len(added):
                return False
            for old, new in zip(removed, added):
                before, after = pattern.fullmatch(old), pattern.fullmatch(new)
                if not before or not after:
                    return False
                if before["prefix"] != after["prefix"] or before["source"] != after["source"]:
                    return False
                if not action_file and before["suffix"] != after["suffix"]:
                    return False
                if not action_file and before["digest"] and not after["digest"]:
                    return False
            return True
        for line in item["patch"].splitlines() + ["@@ END @@"]:
            if line.startswith("@@") or line.startswith(" "):
                if not valid_group():
                    return False
                changed += len(removed)
                removed, added = [], []
            elif line.startswith("-"):
                removed.append(line[1:])
            elif line.startswith("+"):
                added.append(line[1:])
            elif line != "\\ No newline at end of file":
                return False
    return changed > 0


def _review_threads(client, repository, number):
    owner, name = repository.split("/")
    query = "query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){pullRequest(number:$number){reviewDecision reviewThreads(first:100){nodes{isResolved}pageInfo{hasNextPage}}}}}"
    data = client.request("graphql", method="POST", body={"query": query, "variables": {"owner": owner, "name": name, "number": number}})
    if data.get("errors"):
        raise GitHubError("Review thread query incomplete")
    pull = data["data"]["repository"]["pullRequest"]
    threads = pull["reviewThreads"]
    return pull.get("reviewDecision"), threads["pageInfo"]["hasNextPage"] or any(not t["isResolved"] for t in threads["nodes"])


def inspect_renovate(client, repository, number, receipt=None, *, auto_review_pins=False):
    prefix = "repos/" + _repo(repository)
    pull = client.request(prefix + "/pulls/" + str(number))
    reasons = []
    if pull["user"]["login"] != BOT_LOGIN or pull["user"]["id"] != BOT_ID:
        reasons.append("unexpected_author")
    if not pull["head"]["ref"].startswith("renovate/"):
        reasons.append("not_renovate_branch")
    if (pull["head"].get("repo") or {}).get("full_name") != repository or pull["base"]["repo"]["full_name"] != repository:
        reasons.append("cross_repository_pull")
    if pull["state"] != "open" or pull.get("draft") or pull.get("merged"):
        reasons.append("not_open_ready_pull")
    files = client.pages(prefix + "/pulls/" + str(number) + "/files", max_pages=2)
    digest = files_digest(files)
    head = pull["head"]["sha"]
    review_source = "explicit_host_review"
    if receipt is None and auto_review_pins and pins_only(files):
        receipt = {"head_sha": head, "files_sha256": digest}
        review_source = "deterministic_same_source_pin_policy"
    if not receipt or receipt != {"head_sha": head, "files_sha256": digest}:
        reasons.append("exact_host_review_required")
    checks = client.pages(prefix + "/commits/" + head + "/check-runs?filter=latest", field="check_runs")
    statuses = client.request(prefix + "/commits/" + head + "/status")
    contexts = statuses.get("statuses", [])
    if statuses.get("state") == "success" and statuses.get("total_count", len(contexts)) > len(contexts):
        contexts = client.pages(prefix + "/commits/" + head + "/status", field="statuses")
    if not checks and not contexts:
        reasons.append("no_ci_evidence")
    aggregate_failed = statuses.get("total_count", len(contexts)) > 0 and statuses.get("state") != "success"
    if aggregate_failed or any(x.get("status") != "completed" or x.get("conclusion") != "success" for x in checks) or any(x.get("state") != "success" for x in contexts):
        reasons.append("ci_not_all_success")
    waiting_only = ('ci_not_all_success' in reasons and bool(checks or contexts)
                    and statuses.get('state') in ('success', 'pending')
                    and statuses.get('total_count', len(contexts)) <= len(contexts)
                    and all((x.get('status') == 'completed' and x.get('conclusion') == 'success')
                            or (x.get('status') in ('queued', 'in_progress', 'waiting', 'pending', 'requested')
                                and x.get('conclusion') is None) for x in checks)
                    and all(x.get('state') in ('success', 'pending') for x in contexts))
    decision, unresolved = _review_threads(client, repository, number)
    if unresolved:
        reasons.append("unresolved_or_unbounded_review_threads")
    if decision == "CHANGES_REQUESTED":
        reasons.append("changes_requested")
    if not pull.get("mergeable") or pull.get("mergeable_state") not in ("clean", "blocked"):
        reasons.append("not_mergeable")
    return {"repository": repository, "number": number, "head_sha": head, "files_sha256": digest, "files": [x["filename"] for x in files], "review_source": review_source if receipt else None, "eligible_for_approval": not reasons, "blockers": reasons, "review_decision": decision, "url": pull["html_url"], **({'ci_waiting_only': True} if waiting_only else {})}


def cleanup_merged_branch(client, directory, repository, number, sha):
    """Delete only this merged Renovate head with a compare-and-swap Git lease."""
    path = directory / "cleanup.json"
    ledger = _load(path, {})
    key = repository + "#" + str(number) + "@" + sha
    if _load(directory / "actions.json", {}).get(key, {}).get("state") != "merged":
        return {"state": "cleanup_blocked", "reason": "no_adapter_merge_receipt"}
    if key in ledger:
        return ledger[key]
    prefix = "repos/" + _repo(repository)
    pull = client.request(prefix + "/pulls/" + str(number))
    branch = pull["head"]["ref"]
    if (not pull.get("merged") or pull["head"]["sha"] != sha
            or (pull["head"].get("repo") or {}).get("full_name") != repository
            or pull["base"]["repo"]["full_name"] != repository
            or not branch.startswith("renovate/")):
        return {"state": "cleanup_blocked", "reason": "not_exact_merged_renovate_head"}
    info = client.request(prefix)
    if branch == info["default_branch"]:
        return {"state": "cleanup_blocked", "reason": "default_branch"}
    try:
        current = client.request(prefix + "/branches/" + quote(branch, safe=""))
    except GitHubError as exc:
        if exc.status == 404:
            return {"state": "already_absent"}
        raise
    if current.get("protected") or current["commit"]["sha"] != sha:
        return {"state": "cleanup_blocked", "reason": "protected_or_moved_branch"}
    other = client.pages(prefix + "/pulls?" + urlencode({"state": "open", "head": repository.split("/")[0] + ":" + branch}))
    if other:
        return {"state": "cleanup_blocked", "reason": "other_open_pull_request"}
    ledger[key] = {"state": "cleanup_uncertain", "branch": branch, "sha": sha}
    _save(path, ledger)
    try:
        client.delete_branch_lease(repository, branch, sha)
        ledger[key]["state"] = "deleted"
        _save(path, ledger)
    except (GitHubError, OSError):
        pass
    return ledger[key]


def _cleanup_result(client, directory, repository, number, sha):
    try:
        return cleanup_merged_branch(client, directory, repository, number, sha)
    except (MaintenanceError, OSError, KeyError, TypeError):
        # The preceding merge remains acknowledged. A failed cleanup observation
        # does not turn it into a replay-safe whole-task failure.
        return {"state": "cleanup_unavailable"}


def apply_renovate(client, directory, repository, number, receipt=None, *, auto_review_pins=False, cleanup=False):
    """Journal before each write; lost acknowledgements block all automatic replay."""
    path = directory / "actions.json"
    ledger = _load(path, {})
    plan = inspect_renovate(client, repository, number, receipt, auto_review_pins=auto_review_pins)
    if plan["review_source"] == "deterministic_same_source_pin_policy":
        receipt = {"head_sha": plan["head_sha"], "files_sha256": plan["files_sha256"]}
    key = repository + "#" + str(number) + "@" + plan["head_sha"]
    prior = ledger.get(key)
    if prior:
        # A read can prove a merge succeeded even if the response was lost.
        current = client.request("repos/" + repository + "/pulls/" + str(number))
        if current.get("merged") and current["head"]["sha"] == plan["head_sha"]:
            ledger[key]["state"] = "merged"
            _save(path, ledger)
        if ledger[key]["state"] != "approved_waiting_gates":
            result = {**plan, "state": ledger[key]["state"], "mutation_started": True}
            if cleanup and result["state"] == "merged":
                result["cleanup"] = _cleanup_result(client, directory, repository, number, plan["head_sha"])
                if result["cleanup"]["state"] == "cleanup_uncertain":
                    result["state"] = "cleanup_uncertain"
            return result
    if not plan["eligible_for_approval"]:
        return {**plan, "state": "blocked", "mutation_started": False}
    prefix = "repos/" + repository + "/pulls/" + str(number)
    try:
        if not prior:
            ledger[key] = {"state": "approval_uncertain", "head_sha": plan["head_sha"], "review_source": plan["review_source"], "started_at": time.time()}
            _save(path, ledger)
            acknowledgement = client.request(prefix + "/reviews", method="POST", body={"event": "APPROVE", "commit_id": plan["head_sha"], "body": "Host-reviewed dependency update; exact revision, patch digest, CI and review-thread gates verified by claude-harness."})
            if (not isinstance(acknowledgement, dict) or type(acknowledgement.get("id")) is not int
                    or acknowledgement["id"] <= 0 or acknowledgement.get("state") != "APPROVED"
                    or acknowledgement.get("commit_id") != plan["head_sha"]):
                return {**plan, "state": "approval_uncertain", "mutation_started": True}
            ledger[key]["review_id"] = acknowledgement["id"]
            ledger[key]["state"] = "approved_waiting_gates"
            _save(path, ledger)
        fresh = inspect_renovate(client, repository, number, receipt)
        fresh["review_source"] = ledger[key].get("review_source", fresh["review_source"])
        current = client.request(prefix)
        if not fresh["eligible_for_approval"] or current["head"]["sha"] != plan["head_sha"] or current.get("mergeable_state") != "clean" or (fresh["review_decision"] not in ("APPROVED", None)):
            ledger[key]["state"] = "approved_waiting_gates"
            _save(path, ledger)
            return {**fresh, "state": "approved_waiting_gates", "mutation_started": True}
        ledger[key]["state"] = "merge_uncertain"
        _save(path, ledger)
        result = client.request(prefix + "/merge", method="PUT", body={"sha": plan["head_sha"], "merge_method": "squash"})
        if not result or result.get("merged") is not True:
            ledger[key]["state"] = "merge_rejected"
        else:
            ledger[key]["state"] = "merged"
        _save(path, ledger)
    except (MaintenanceError, KeyError, TypeError):
        return {**plan, "state": ledger[key]["state"], "mutation_started": True}
    result = {**plan, "state": ledger[key]["state"], "mutation_started": True}
    if cleanup and result["state"] == "merged":
        result["cleanup"] = _cleanup_result(client, directory, repository, number, plan["head_sha"])
        if result["cleanup"]["state"] == "cleanup_uncertain":
            result["state"] = "cleanup_uncertain"
    return result


def run_maintenance(config, state_dir, *, deadline=None, client=None):
    config = validate_config(config)
    directory = _private_directory(state_dir)
    client = client or GitHubClient(deadline=deadline, max_requests=config["max_requests"])
    with _lock(directory):
        previous = _load(directory / "snapshot.json", {})
        previous_report = _load(directory / "report.json", {})
        scope = {key: config.get(key) for key in ("owners", "repositories", "follower_user", "code_scanning_repos", "include_archived")}
        if previous and previous.get("scope") != scope:
            raise MaintenanceError("Observation scope changed; use a separate state directory")
        current = {"schema_version": 1, "scope": scope, "observed_at": datetime.now(timezone.utc).isoformat(), "repositories": {}, "code_scanning": {}}
        errors, actions, findings = [], [], []
        try:
            repos = discover_repositories(client, config)
        except GitHubError as exc:
            errors = [{"section": "inventory", "error": str(exc)}]
            report = {"status": "retryable_failure", "replay_safe": True, "summary": str(exc), "notification_text": "GitHub maintenance could not refresh inventory: " + str(exc), "errors": errors, "actions": [], "notify": errors != previous_report.get("errors")}
            report.update(notification_errors=[x for x in errors if x not in previous_report.get("errors", [])],
                          notification_actions=[], notification_owners=config["owners"])
            _save(directory / "report.json", report)
            return report
        for index, (name, info) in enumerate(sorted(repos.items()), 1):
            print(f"[github] observing {index}/{len(repos)} {name}", file=sys.stderr, flush=True)
            try:
                data = observe_repository(client, name, info, previous.get("repositories", {}).get(name))
                current["repositories"][name] = data
                for run in data["latest_runs"].values():
                    if run["status"] == "completed" and run["conclusion"] in ("failure", "timed_out", "action_required", "startup_failure"):
                        findings.append({"kind": "failed_workflow", "repository": name, **run, "next_step": "Inspect exact run logs and source; repair in a reviewed branch. No automatic blind rerun."})
                for pull in data["pulls"].values():
                    if pull["author_id"] == BOT_ID and pull["author"] == BOT_LOGIN and pull["branch"].startswith("renovate/"):
                        findings.append({"kind": "renovate_candidate", "repository": name, **pull})
                        receipt = config["reviewed_prs"].get(name + "#" + str(pull["number"]))
                        used = sum(x.get("mutation_started", False) for x in actions)
                        uncertain_action = any("uncertain" in x["state"] for x in actions)
                        if config["apply_renovate"] and (receipt or config["auto_review_pins"]) and used < config["max_merges"] and not uncertain_action:
                            actions.append(apply_renovate(client, directory, name, pull["number"], receipt, auto_review_pins=config["auto_review_pins"], cleanup=config["cleanup_merged_branches"]))
            except (GitHubError, MaintenanceError, KeyError, TypeError) as exc:
                errors.append({"repository": name, "error": str(exc) if isinstance(exc, MaintenanceError) else "Unexpected GitHub repository response"})
        follower = config.get("follower_user")
        if follower:
            try:
                current["followers"] = sorted(x["login"] for x in client.pages("users/" + follower + "/followers"))
            except GitHubError as exc:
                errors.append({"section": "followers", "error": str(exc)})
        for name in config["code_scanning_repos"]:
            try:
                alerts = client.pages("repos/" + name + "/code-scanning/alerts?state=open")
                current["code_scanning"][name] = {str(x["number"]): {"number": x["number"], "rule": x["rule"]["id"], "severity": x["rule"].get("security_severity_level"), "url": x["html_url"], "message": x.get("most_recent_instance", {}).get("message", {}).get("text", "")[:4000], "location": x.get("most_recent_instance", {}).get("location", {}), **_scanning_context(x)} for x in alerts}
                for alert in current["code_scanning"][name].values():
                    findings.append({"kind": "code_scanning_open", "repository": name, **alert})
            except GitHubError as exc:
                errors.append({"repository": name, "section": "code_scanning", "error": str(exc)})
        events = diff_snapshots(previous, current)
        current["observed_repositories"] = sorted(current["repositories"])
        current["observed_code_scanning"] = sorted(current["code_scanning"])
        # Preserve the last successful observation for temporarily unavailable sections.
        retained = dict(previous, **current)
        retained["repositories"] = {**previous.get("repositories", {}), **current["repositories"]}
        retained["code_scanning"] = {**previous.get("code_scanning", {}), **current["code_scanning"]}
        if "followers" not in current and "followers" in previous:
            retained["followers"] = previous["followers"]
        _save(directory / "snapshot.json", retained)
        mutation = any(x.get("mutation_started") for x in actions)
        uncertain = any("uncertain" in x["state"] for x in actions)
        counts = {"repositories": len(current["repositories"]), "inventory_repositories": len(repos), "failed_workflows": sum(x["kind"] == "failed_workflow" for x in findings), "renovate_candidates": sum(x["kind"] == "renovate_candidate" for x in findings), "open_code_scanning": sum(len(x) for x in current["code_scanning"].values()), "events": len(events), "errors": len(errors), "merged": sum(x["state"] == "merged" for x in actions)}
        summary_prefix = ("Baseline established. " if not previous else "Observation refreshed. ") + f"{counts['repositories']}/{counts['inventory_repositories']} repositories; "
        summary_suffix = f"{counts['renovate_candidates']} Renovate candidates; {counts['failed_workflows']} latest failed runs; {counts['open_code_scanning']} open scanning alerts; {counts['errors']} unavailable sections."
        summary = summary_prefix + f"{counts['events']} changes; " + summary_suffix
        # Keep the complete audit stream, including routine workflow changes,
        # while excluding those changes from both Telegram text and its trigger.
        notification_events = [event for event in events
                               if event.get("kind") != "workflow_changed" or _workflow_needs_attention(event)]
        attention_workflows = sum(_workflow_needs_attention(run)
                                  for data in current["repositories"].values() for run in data["latest_runs"].values())
        unclassified_workflows = attention_workflows - counts["failed_workflows"]
        notification_summary = summary_prefix + f"{len(notification_events)} relevant changes; " + summary_suffix
        if unclassified_workflows:
            notification_summary += f" {unclassified_workflows} unclassified workflow states need review."
        detail_lines = [json.dumps(x, ensure_ascii=False, sort_keys=True) for x in notification_events[:20]]
        report = {"schema_version": 1, "status": "uncertain" if uncertain else ("failed" if mutation and errors else "retryable_failure" if errors else "succeeded"), "replay_safe": not mutation, "baseline": not bool(previous), "counts": counts, "summary": summary, "notification_text": notification_summary + ("\n" + "\n".join(detail_lines) if detail_lines else ""), "events": events, "findings": findings, "actions": actions, "errors": errors, "observed_at": current["observed_at"], "requests": getattr(client, "requests", None), "ci_history_scope": "latest 100 runs per repository, latest record per workflow/branch"}
        report.update(notification_errors=[x for x in errors if x not in previous_report.get("errors", [])],
                      notification_actions=[x for x in actions if x not in previous_report.get("actions", [])],
                      notification_owners=config["owners"])
        if not previous:
            report['notification_findings'] = [x for x in findings if x['kind'] != 'failed_workflow'] + [
                {'kind': 'workflow_changed', 'repository': name, **run}
                for name, data in current['repositories'].items() for run in data['latest_runs'].values()
                if _workflow_needs_attention(run)]
        baseline_attention = not previous and (bool(findings) or attention_workflows > 0)
        report["notify"] = bool(baseline_attention or notification_events or errors != previous_report.get("errors", []) or actions != previous_report.get("actions", []))
        _save(directory / "report.json", report)
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, help="Host-owned JSON GitHub task config")
    parser.add_argument("--state-dir", required=True)
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if os.environ.get("HARNESS_RUN_DIR") or os.environ.get("CLAUDE_HARNESS_CURRENT_RUN_ID"):
        parser.error("Delegated workers cannot administer host GitHub maintenance")
    try:
        if not 1 <= args.timeout <= 7200:
            raise MaintenanceError("Timeout must be 1-7200 seconds")
        config = _load(Path(args.config), None)
        result = run_maintenance(config, args.state_dir, deadline=time.time() + args.timeout)
        print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else result["summary"])
        return 0 if result["status"] == "succeeded" else 2
    except (MaintenanceError, OSError) as exc:
        print("GitHub maintenance: " + str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
