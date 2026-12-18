"""Private task broker and isolated Kubernetes jobs for GitHub PR repair.

This module runs on the trusted controller. It never imports or executes source
from a pull request. Job identities and source downloads survive controller
restarts; an uncertain Kubernetes create is reconciled by its deterministic name.
"""
from __future__ import annotations

import hashlib
import hmac
import http.server
import json
import os
from pathlib import Path
import re
import secrets
import selectors
import signal
import socket
import shutil
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from github_maintenance import SHA as GH_SHA, _repo as GH_REPO
MAX_ARCHIVE = 512 * 1024 * 1024
MAX_RESULT = 4 * 1024 * 1024
TASK_ID = re.compile(r"[0-9a-f]{32}\Z")
REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def atomic_json(path, value):
    temporary = path.with_name(path.name + "." + secrets.token_hex(8))
    try:
        with temporary.open("xb") as stream:
            stream.write(canonical(value))
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(0o600)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(path, limit=MAX_RESULT):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
        raise ValueError("Invalid broker state file")
    return json.loads(path.read_bytes())


def download_source(repository, sha, output, *, timeout=180):
    """One bounded gh stream; no shell, Git hooks, archive execution or retries."""
    if not REPOSITORY.fullmatch(repository) or not SHA.fullmatch(sha):
        raise ValueError("Invalid source identity")
    command = ["gh", "api", "--hostname", "github.com",
               f"repos/{repository}/tarball/{sha}"]
    end, size, digest = time.monotonic() + timeout, 0, hashlib.sha256()
    child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, start_new_session=True)
    selector = selectors.DefaultSelector()
    try:
        os.set_blocking(child.stdout.fileno(), False)
        selector.register(child.stdout, selectors.EVENT_READ)
        with output.open("xb") as sink:
            while selector.get_map():
                if time.monotonic() >= end:
                    raise TimeoutError("Source download deadline")
                for key, _ in selector.select(min(.2, max(0, end - time.monotonic()))):
                    chunk = os.read(key.fd, 1024 * 1024)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        break
                    size += len(chunk)
                    if size > MAX_ARCHIVE:
                        raise ValueError("Source archive exceeds download limit")
                    sink.write(chunk)
                    digest.update(chunk)
            code = child.wait(timeout=max(.01, end - time.monotonic()))
            if code != 0 or size == 0:
                raise ValueError("GitHub source archive unavailable")
        return {"sha256": digest.hexdigest(), "bytes": size}
    finally:
        # Do not signal a numeric group after its leader was reaped.
        if child.returncode is None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=4)
        selector.close()
        child.stdout.close()


class KubernetesError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


class BrokerServer(http.server.ThreadingHTTPServer):
    """Bound concurrent request handlers, including slow incomplete headers."""
    daemon_threads = True

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(8)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


class KubernetesClient:
    def __init__(self, *, server=None, token_file=None, ca_file=None):
        service = Path("/var/run/secrets/kubernetes.io/serviceaccount")
        host = os.environ.get("KUBERNETES_SERVICE_HOST", "")
        self.server = server or f"https://{host}:{os.environ.get('KUBERNETES_SERVICE_PORT', '443')}"
        self.token_file = Path(token_file or service / "token")
        self.context = ssl.create_default_context(cafile=str(ca_file or service / "ca.crt"))

    def request(self, path, *, method="GET", body=None):
        if not path.startswith("/apis/batch/v1/namespaces/") or ".." in path:
            raise ValueError("Unsupported Kubernetes API path")
        request = urllib.request.Request(self.server + path, method=method,
            data=canonical(body) if body is not None else None,
            headers={"Authorization": "Bearer " + self.token_file.read_text().strip(),
                     "Content-Type": "application/json"})
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect(),
                                            urllib.request.HTTPSHandler(context=self.context))
        try:
            with opener.open(request, timeout=30) as response:
                raw = response.read(MAX_RESULT + 1)
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            raise KubernetesError("Kubernetes request rejected", status) from None
        except (OSError, urllib.error.URLError):
            raise KubernetesError("Kubernetes request outcome uncertain") from None
        if len(raw) > MAX_RESULT:
            raise KubernetesError("Kubernetes response exceeds limit")
        return json.loads(raw)


def validate_image_pull_secrets(value):
    """Validate ordered namespace-local Secret names without reading credentials."""
    if not isinstance(value, list):
        raise ValueError("Worker image pull secrets must be a list")
    name_pattern = r"[a-z0-9](?:[-a-z0-9]*[a-z0-9])?(?:\.[a-z0-9](?:[-a-z0-9]*[a-z0-9])?)*"
    if any(not isinstance(name, str) or len(name) > 253
           or not re.fullmatch(name_pattern, name) for name in value):
        raise ValueError("Worker image pull secrets must be DNS subdomain names")
    if len(set(value)) != len(value):
        raise ValueError("Worker image pull secrets must be unique")
    return list(value)


def validate_worker_serial_domain(config):
    """Keep NUC workers in an exact shared or dedicated serial domain."""
    domain = config.get("worker_serial_domain")
    nuc = config.get("worker_runtime_class") == "harness-pr-repair-nuc"
    if not nuc and "worker_serial_domain" not in config:
        return None
    if (not nuc or domain not in ("nuc-kvm", "harness-pr-repair-nuc") or config.get("namespace") != "harness-pr-repair"
            or config.get("worker_node_selector") != {"kubernetes.io/hostname": "nuc", "kubernetes.io/arch": "amd64"}):
        raise ValueError("Invalid NUC worker serial domain or placement")
    return domain


def validate_worker_queue_timeout(config):
    """Additional finite Job wall time; the Pod execution limit stays fixed."""
    value = config.get("worker_queue_timeout_seconds", 0)
    if type(value) is not int or not 0 <= value <= 3600:
        raise ValueError("Invalid worker queue timeout")
    return value


def job_manifest(task, token, config):
    queue_timeout = validate_worker_queue_timeout(config)
    serial_domain = validate_worker_serial_domain(config)
    pull_secrets = validate_image_pull_secrets(config.get("worker_image_pull_secrets", []))
    image = config["worker_image"]
    if not re.fullmatch(r"[^\s]+@sha256:[0-9a-f]{64}", image):
        raise ValueError("Worker image must have an immutable digest")
    task_id = task["task_id"]
    if not TASK_ID.fullmatch(task_id):
        raise ValueError("Invalid task identity")
    labels = {"app.kubernetes.io/name": "harness-pr-repair-worker", "task-id": task_id}
    if serial_domain:
        labels["private-runners.github.io/serial-domain"] = serial_domain
    security = {"allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
                "capabilities": {"drop": ["ALL"]}}
    shared = [{"name": "workspace", "subPath": name, "mountPath": path} for name, path in (
        ("runs", "/opt/harness/.runs"), ("state", "/opt/harness/.state"),
        ("runtime", "/opt/harness/runs"))]
    volumes = [{"name": "workspace", "emptyDir": {"sizeLimit": "5Gi"}}]
    common_env = [{"name": "HOME", "value": "/home/alvit"},
                  {"name": "PYTHONDONTWRITEBYTECODE", "value": "1"},
                  {"name": "FCC_PYTHON", "value": "/opt/runtime/bin/python"}]
    worker = {"name": "worker", "image": image, "securityContext": security,
        "command": ["/opt/runtime/bin/python", "/opt/harness/lib/pr_repair_transport.py"],
        "args": ["--broker", config["broker_url"], "--task-id", task_id],
        "env": common_env + [{"name": "HARNESS_TASK_TOKEN", "value": token}],
        "volumeMounts": shared + [{"name": "workspace", "subPath": "worker-home", "mountPath": "/home/alvit"},
                                    {"name": "workspace", "subPath": "scratch", "mountPath": "/tmp"}],
        "resources": {"requests": {"cpu": "250m", "memory": "512Mi", "ephemeral-storage": "1Gi"},
                      "limits": {"cpu": "2", "memory": "2Gi", "ephemeral-storage": "5Gi"}}}
    proxy = {"name": "model-proxy", "image": image, "restartPolicy": "Always",
        "securityContext": security,
        "command": ["/opt/runtime/bin/python", "/opt/harness/lib/fcc_vision_server.py", "run", "--port", "18082"],
        "env": common_env,
        "envFrom": [{"secretRef": {"name": config["proxy_credentials_secret"]}}],
        "volumeMounts": shared + [{"name": "workspace", "subPath": "proxy-home", "mountPath": "/home/alvit"},
                                  {"name": "workspace", "subPath": "proxy-tmp", "mountPath": "/tmp"}],
        "startupProbe": {"exec": {"command": ["/opt/runtime/bin/python", "-c",
            "import urllib.request; urllib.request.urlopen('http://127.0.0.1:18082/_harness/status',timeout=2).read(65536)"]},
                         "periodSeconds": 2, "failureThreshold": 30,
                         "timeoutSeconds": 3, "successThreshold": 1},
        "resources": {"requests": {"cpu": "50m", "memory": "128Mi"},
                      "limits": {"cpu": "500m", "memory": "512Mi"}}}
    initialize = {"name": "initialize-owned-directories", "image": image, "securityContext": security,
        "command": ["/opt/runtime/bin/python", "-c",
            "from pathlib import Path; [Path('/prepare',p).mkdir(mode=0o700) for p in "
            "('runs','state','runtime','worker-home','proxy-home','scratch','proxy-tmp')]"],
        "volumeMounts": [{"name": "workspace", "mountPath": "/prepare"}],
        "resources": {"requests": {"cpu": "10m", "memory": "32Mi"},
                      "limits": {"cpu": "100m", "memory": "64Mi"}}}
    return {"apiVersion": "batch/v1", "kind": "Job",
        "metadata": {"name": "pr-repair-" + task_id, "namespace": config["namespace"], "labels": labels,
                     "annotations": {"harness/task-sha256": hashlib.sha256(canonical(task)).hexdigest()}},
        "spec": {"backoffLimit": 0, "activeDeadlineSeconds": queue_timeout + task["timeout_seconds"] + 120,
            "ttlSecondsAfterFinished": 86400,
            "template": {"metadata": {"labels": labels}, "spec": {
                "automountServiceAccountToken": False, "restartPolicy": "Never",
                "activeDeadlineSeconds": task["timeout_seconds"] + 120,
                "serviceAccountName": "default", "hostNetwork": False, "hostPID": False,
                "hostIPC": False, "shareProcessNamespace": False,
                **({"runtimeClassName": config["worker_runtime_class"]} if config.get("worker_runtime_class") else {}),
                **({"imagePullSecrets": [{"name": name} for name in pull_secrets]} if pull_secrets else {}),
                "securityContext": {"runAsNonRoot": True, "runAsUser": 1000, "runAsGroup": 1000,
                                    "fsGroup": 1000, "seccompProfile": {"type": "RuntimeDefault"}},
                "nodeSelector": config.get("worker_node_selector", {"harness-pr-repair-enabled": "true"}),
                **({"affinity": {"podAntiAffinity": {"requiredDuringSchedulingIgnoredDuringExecution": [
                    {"labelSelector": {"matchLabels": {"private-runners.github.io/serial-domain": serial_domain}},
                     "namespaceSelector": {}, "topologyKey": "kubernetes.io/hostname"}]}}} if serial_domain else {}),
                "initContainers": [initialize, proxy], "containers": [worker], "volumes": volumes}}}}


class KubernetesDispatch:
    def __init__(self, state_dir, config, *, kube=None, downloader=download_source):
        validate_worker_queue_timeout(config)
        self.root = Path(state_dir) / "tasks"
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.config, self.kube, self.downloader = config, kube or KubernetesClient(), downloader
        self.lock = threading.RLock()

    def directory(self, task_id):
        if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id):
            raise ValueError("Invalid task identity")
        path = self.root / task_id
        if path.is_symlink():
            raise ValueError("Unsafe task state directory")
        return path

    def endpoint(self, task_id=None):
        base = "/apis/batch/v1/namespaces/" + urllib.parse.quote(self.config["namespace"], safe="") + "/jobs"
        return base + ("/pr-repair-" + task_id if task_id else "")

    def submit(self, task):
        queue_timeout = validate_worker_queue_timeout(self.config)
        task_id = task["task_id"]
        path = self.directory(task_id)
        with self.lock:
            path.mkdir(exist_ok=True, mode=0o700)
            spec_path = path / "task.json"
            if spec_path.exists():
                saved = read_json(spec_path)
                original = {key: value for key, value in saved.items() if key != "source_archive_sha256"}
                if original != task:
                    raise ValueError("Task identity reused with different inputs")
            else:
                archive = path / "source.tar.gz"
                if archive.exists():
                    raise ValueError("Partial source acquisition requires reconciliation")
                retained = sum(p.stat().st_size for p in self.root.glob("*/source.tar.gz") if not p.is_symlink())
                if retained + MAX_ARCHIVE > 1024 * 1024 * 1024:
                    raise ValueError("Retained source archive budget exhausted")
                if shutil.disk_usage(self.root).free < MAX_ARCHIVE + 64 * 1024 * 1024:
                    raise ValueError("Insufficient bounded source download capacity")
                source = self.downloader(task["repository"], task["base_sha"], archive)
                saved = dict(task, source_archive_sha256=source["sha256"])
                atomic_json(spec_path, saved)
                atomic_json(path / "authorization.json", {"token": secrets.token_hex(32),
                    "worker_queue_timeout_seconds": queue_timeout,
                    "expires_at": time.time() + queue_timeout + task["timeout_seconds"] + 300})
            authorization = read_json(path / "authorization.json")
            # A restart between preparation and POST must not adopt new limits.
            # Records created before this option existed had no queue allowance.
            saved_queue = authorization.get("worker_queue_timeout_seconds", 0)
            if type(saved_queue) is not int or saved_queue != queue_timeout:
                raise ValueError("Prepared worker queue timeout changed")
            plan = job_manifest(saved, authorization["token"], self.config)
            marker = path / "submission.json"
            if marker.exists():
                # Even a lost response cannot cause a second create or worker.
                current = self.kube.request(self.endpoint(task_id))
                self._check_job(current, plan)
                previous = read_json(marker)
                if previous.get("uid") and previous["uid"] != current["metadata"].get("uid"):
                    raise ValueError("Kubernetes job UID changed")
                atomic_json(marker, dict(previous, state="submitted", uid=current["metadata"]["uid"]))
                return task_id
            atomic_json(marker, {"state": "intent", "plan_sha256": hashlib.sha256(canonical(plan)).hexdigest()})
            try:
                current = self.kube.request(self.endpoint(), method="POST", body=plan)
                self._check_job(current, plan)
            except Exception:
                atomic_json(marker, {"state": "uncertain", "plan_sha256": hashlib.sha256(canonical(plan)).hexdigest()})
                raise
            atomic_json(marker, {"state": "submitted", "uid": current["metadata"]["uid"],
                                "plan_sha256": hashlib.sha256(canonical(plan)).hexdigest()})
            return task_id

    @staticmethod
    def _check_job(current, plan):
        meta, expected = current["metadata"], plan["metadata"]
        if (meta["name"] != expected["name"] or meta["namespace"] != expected["namespace"]
                or meta.get("annotations", {}).get("harness/task-sha256") != expected["annotations"]["harness/task-sha256"]):
            raise ValueError("Kubernetes task identity mismatch")
        actual_spec = current["spec"]["template"]["spec"]
        expected_spec = plan["spec"]["template"]["spec"]
        serial_key = "private-runners.github.io/serial-domain"
        if (meta.get("labels", {}).get(serial_key) != expected.get("labels", {}).get(serial_key)
                or current["spec"]["template"]["metadata"].get("labels", {}).get(serial_key)
                != plan["spec"]["template"]["metadata"].get("labels", {}).get(serial_key)
                or actual_spec.get("affinity") != expected_spec.get("affinity")):
            raise ValueError("Kubernetes worker serialization changed")
        if actual_spec.get("imagePullSecrets", []) != expected_spec.get("imagePullSecrets", []):
            raise ValueError("Kubernetes image pull secrets changed")
        for key in ("backoffLimit", "activeDeadlineSeconds", "ttlSecondsAfterFinished"):
            if current["spec"].get(key) != plan["spec"][key]:
                raise ValueError("Kubernetes job limits changed")
        for key in ("automountServiceAccountToken", "securityContext", "volumes", "nodeSelector",
                    "restartPolicy", "serviceAccountName", "hostNetwork", "hostPID", "hostIPC", "shareProcessNamespace", "runtimeClassName", "activeDeadlineSeconds"):
            default = False if key in {"hostNetwork", "hostPID", "hostIPC"} else None
            if actual_spec.get(key, default) != expected_spec.get(key):
                raise ValueError("Kubernetes worker boundary changed")
        for key in ("containers", "initContainers"):
            actual_rows, expected_rows = actual_spec[key], expected_spec[key]
            if len(actual_rows) != len(expected_rows):
                raise ValueError("Unexpected Kubernetes worker container")
            for actual, expected in zip(actual_rows, expected_rows):
                if any(actual.get(field) != value for field, value in expected.items()):
                    raise ValueError("Kubernetes worker configuration changed")
                for field in ("envFrom", "volumeDevices", "lifecycle"):
                    if actual.get(field) and field not in expected:
                        raise ValueError("Unexpected Kubernetes worker access")

    def _check_uid(self, path, current):
        marker = path / "submission.json"
        if marker.exists():
            expected = read_json(marker).get("uid")
            if expected and expected != current["metadata"].get("uid"):
                raise ValueError("Kubernetes job UID changed")

    def status(self, task_id):
        path = self.directory(task_id)
        task, auth = read_json(path / "task.json"), read_json(path / "authorization.json")
        try:
            current = self.kube.request(self.endpoint(task_id))
        except KubernetesError as error:
            if error.status == 404 and (path / "cancel-intent.json").is_file():
                intent = read_json(path / "cancel-intent.json")
                if isinstance(intent.get("uid"), str) and intent["uid"]:
                    # The exact UID was validated before our cancellation intent.
                    # Absence reconciles a lost DELETE acknowledgement as well.
                    return {"status": "cancelled", "diagnostic": "Owned cancelled job is absent"}
            raise
        self._check_job(current, job_manifest(task, auth["token"], self.config))
        self._check_uid(path, current)
        conditions = {row["type"] for row in current.get("status", {}).get("conditions", []) if row["status"] == "True"}
        if "Failed" in conditions:
            result = read_json(path / "result.json") if (path / "result.json").exists() else None
            return {"status": "failed", "result": result, "source_archive_sha256": task.get("source_archive_sha256"),
                    "diagnostic": "Isolated worker job failed"}
        if "Complete" not in conditions:
            return {"status": "pending"}
        if not (path / "result.json").is_file():
            return {"status": "failed", "diagnostic": "Completed worker has no result"}
        return {"status": "completed", "result": read_json(path / "result.json"),
                "source_archive_sha256": task.get("source_archive_sha256")}

    def cancel(self, task_id):
        """Cancel only the exact recorded job; a lost acknowledgement stays unknown."""
        path = self.directory(task_id)
        task, auth = read_json(path / "task.json"), read_json(path / "authorization.json")
        current = self.kube.request(self.endpoint(task_id))
        self._check_job(current, job_manifest(task, auth["token"], self.config))
        self._check_uid(path, current)
        atomic_json(path / "cancel-intent.json", {"uid": current["metadata"]["uid"], "at": time.time()})
        result = self.kube.request(self.endpoint(task_id), method="DELETE", body={
            "apiVersion": "v1", "kind": "DeleteOptions", "propagationPolicy": "Foreground",
            "preconditions": {"uid": current["metadata"]["uid"]}})
        atomic_json(path / "cancel-result.json", {"acknowledged": True, "at": time.time()})
        return result

    def retire(self, task_id):
        """Retain compact result evidence; discard source only after terminal proof."""
        state = self.status(task_id)
        if state["status"] == "pending":
            raise ValueError("Cannot retire an active worker")
        path = self.directory(task_id)
        with self.lock:
            authorization = read_json(path / "authorization.json")
            atomic_json(path / "authorization.json", dict(authorization, expires_at=0, retired=True))
            (path / "source.tar.gz").unlink(missing_ok=True)
            atomic_json(path / "retired.json", {"at": time.time(), "status": state["status"]})

    def handler(self):
        dispatch = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def setup(self):
                self.request.settimeout(30)
                super().setup()
                # An idle timeout alone lets a trickling client hold a slot.
                owned_socket = self.request
                def expire():
                    try:
                        owned_socket.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                self.deadline = threading.Timer(30, expire)
                self.deadline.daemon = True
                self.deadline.start()

            def finish(self):
                self.deadline.cancel()
                try:
                    super().finish()
                except OSError:
                    pass

            def log_message(self, *_):
                pass  # URLs and task credentials must not enter shared logs.

            def respond(self, code, payload=b"", content_type="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def authorize(self):
                match = re.fullmatch(r"/tasks/([0-9a-f]{32})/(input|source|result)", self.path)
                if not match:
                    raise ValueError("Invalid broker request")
                task_id, resource = match.groups()
                path = dispatch.directory(task_id)
                authorization = read_json(path / "authorization.json")
                if authorization.get("retired") or time.time() >= authorization.get("expires_at", 0):
                    raise ValueError("Expired task authorization")
                expected = "Bearer " + authorization["token"]
                if not hmac.compare_digest(self.headers.get("Authorization", ""), expected):
                    raise ValueError("Invalid broker authorization")
                return path, task_id, resource

            def do_GET(self):
                self.connection.settimeout(30)
                if self.path == "/healthz":
                    return self.respond(200, b'{"status":"ready"}')
                try:
                    path, _, resource = self.authorize()
                    if resource == "input":
                        return self.respond(200, canonical(read_json(path / "task.json")))
                    if resource != "source":
                        return self.respond(405)
                    source = path / "source.tar.gz"
                    if source.is_symlink() or source.stat().st_size > MAX_ARCHIVE:
                        raise ValueError("Invalid source archive")
                    self.send_response(200)
                    self.send_header("Content-Length", str(source.stat().st_size))
                    self.send_header("Content-Type", "application/gzip")
                    self.end_headers()
                    with source.open("rb") as stream:
                        while chunk := stream.read(1024 * 1024):
                            self.wfile.write(chunk)
                except (OSError, ValueError, KeyError):
                    self.respond(403)

            def do_observe_issue(self):
                self.connection.settimeout(30)
                try:
                    match = re.fullmatch(r"/observe-issue/(.+)/([0-9]+)", self.path)
                    if not match:
                        raise ValueError("Invalid observe-issue path")
                    repository, number = match.groups()
                    _repo_match = GH_REPO(repository)
                    number = int(number)
                    length = int(self.headers.get("Content-Length", "-1"))
                    if not 0 < length <= 65536:
                        raise ValueError("Invalid observe-issue body")
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise ValueError("Incomplete observe-issue body")
                    value = json.loads(raw)
                    if not isinstance(value, dict):
                        raise ValueError("Invalid observe-issue payload")
                    # Best-effort: write a pending-issue marker that reconcile()
                    # will pick up on its next tick. Never blocks the webhook.
                    pending_dir = dispatch.root / "pending-issues"
                    pending_dir.mkdir(exist_ok=True, mode=0o700)
                    marker = pending_dir / (repository.replace("/", "_") + "#" + str(number) + ".json")
                    atomic_json(marker, value)
                    return self.respond(200, b'{"accepted":true}')
                except (OSError, ValueError, KeyError) as error:
                    return self.respond(403, b'{"error":"' + str(error)[:200].encode() + b'"}')

            def do_POST(self):
                self.connection.settimeout(30)
                if self.path.startswith("/observe-issue/"):
                    return self.do_observe_issue()
                try:
                    path, task_id, resource = self.authorize()
                    length = int(self.headers.get("Content-Length", "-1"))
                    if resource != "result" or not 0 < length <= MAX_RESULT or self.headers.get("Transfer-Encoding"):
                        raise ValueError("Invalid result framing")
                    raw = self.rfile.read(length)
                    if len(raw) != length:
                        raise ValueError("Incomplete result")
                    value = json.loads(raw)
                    task = read_json(path / "task.json")
                    if (not isinstance(value, dict) or value.get("task_id") != task_id
                            or value.get("repository") != task["repository"] or value.get("base_sha") != task["base_sha"]):
                        raise ValueError("Result identity mismatch")
                    with dispatch.lock:
                        result = path / "result.json"
                        if result.exists() and read_json(result) != value:
                            return self.respond(409)
                        if not result.exists():
                            atomic_json(result, value)
                    return self.respond(200, b'{"stored":true}')
                except (OSError, ValueError, KeyError):
                    return self.respond(403)

        return Handler
