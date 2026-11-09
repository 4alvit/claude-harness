"""Exercise archive attacks, broker authorization and uncertain job creation."""
import hashlib
import copy
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import ssl
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from unittest.mock import Mock
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from pr_repair_transport import Broker, extract_source
import pr_repair_transport as transport
from pr_repair_kubernetes import KubernetesClient, KubernetesDispatch, KubernetesError, atomic_json, canonical, job_manifest


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def archive(self, entries):
        path = self.root / "input.tgz"
        with tarfile.open(path, "w:gz") as output:
            for name, content, kind in entries:
                member = tarfile.TarInfo(name)
                if kind == "link":
                    member.type, member.linkname = tarfile.SYMTYPE, content
                    output.addfile(member)
                elif kind == "hardlink":
                    member.type, member.linkname = tarfile.LNKTYPE, content
                    output.addfile(member)
                else:
                    member.size = len(content)
                    output.addfile(member, io.BytesIO(content))
        return path

    def test_nested_source_and_safe_symlink(self):
        path = self.archive([("repo/a/b.txt", b"hello", "file"), ("repo/link", "a/b.txt", "link")])
        extract_source(path, self.root / "source")
        self.assertEqual((self.root / "source/link").read_bytes(), b"hello")

    def test_traversal_absolute_duplicate_git_and_links_are_rejected(self):
        cases = [
            [("repo/../../outside", b"bad", "file")],
            [("/repo/absolute", b"bad", "file")],
            [("repo/a", b"one", "file"), ("repo/a", b"two", "file")],
            [("repo/.git/config", b"bad", "file")],
            [("repo/a", "../../escape", "link")],
            [("repo/a", "safe", "link"), ("repo/a/b", b"bad", "file")],
            [("repo/a", "repo/b", "hardlink")],
            [("repo/a", b"one", "file"), ("other/b", b"two", "file")],
        ]
        for number, entries in enumerate(cases):
            with self.subTest(number=number):
                with self.assertRaises(ValueError):
                    extract_source(self.archive(entries), self.root / ("rejected-" + str(number)))
        self.assertFalse((self.root.parent / "outside").exists())

    def test_complete_link_graph_rejects_composed_escape_and_cycles_before_writes(self):
        cases = [
            [("repo/a", ".", "link"), ("repo/b", "a/../outside", "link")],
            [("repo/a", "b", "link"), ("repo/b", "a", "link")],
            [("repo/a", "a", "link")],
        ]
        for number, entries in enumerate(cases):
            with self.subTest(number=number):
                output = self.root / ("graph-rejected-" + str(number))
                with self.assertRaisesRegex(ValueError, "graph"):
                    extract_source(self.archive([("repo/plain", b"safe", "file")] + entries), output)
                self.assertEqual(list(output.iterdir()), [])

    def test_safe_internal_chain_and_parent_reference_preserved(self):
        path = self.archive([("repo/real/value", b"hello", "file"),
                             ("repo/a", "real", "link"), ("repo/b", "a/value", "link"),
                             ("repo/real/up", "../b", "link")])
        extract_source(path, self.root / "chain")
        self.assertEqual((self.root / "chain/b").read_bytes(), b"hello")
        self.assertEqual((self.root / "chain/real/up").read_bytes(), b"hello")

    def test_size_is_rejected_before_advancing_past_offending_header(self):
        for sizes in ([transport.MAX_EXTRACTED + 1], [transport.MAX_EXTRACTED, 1]):
            with self.subTest(sizes=sizes):
                class Headers:
                    def __enter__(self):
                        return self
                    def __exit__(self, *_):
                        pass
                    def __iter__(self):
                        for index, size in enumerate(sizes):
                            member = tarfile.TarInfo("repo/file-" + str(index))
                            member.size = size
                            yield member
                        raise AssertionError("Traversal advanced past oversized header")
                with mock.patch.object(transport.tarfile, "open", return_value=Headers()):
                    with self.assertRaisesRegex(ValueError, "exceeds limit"):
                        extract_source(self.root / "inert.tgz", self.root / ("size-" + str(len(sizes))))


class TransferTests(unittest.TestCase):
    def server(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        def stop():
            server.shutdown()
            server.server_close()
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.addCleanup(stop)
        return "http://127.0.0.1:" + str(server.server_port)

    def test_absolute_deadline_interrupts_body_that_keeps_making_progress(self):
        finished = threading.Event()
        class Drip(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "100")
                self.end_headers()
                try:
                    for _ in range(100):
                        self.wfile.write(b"x")
                        self.wfile.flush()
                        time.sleep(.02)
                except (OSError, BrokenPipeError):
                    pass
                finally:
                    finished.set()
        client = Broker(self.server(Drip), "a" * 32, "token")
        started = time.monotonic()
        with mock.patch.object(transport, "TRANSFER_SECONDS", .15):
            with self.assertRaises((TimeoutError, OSError)):
                client.transfer("source", output=io.BytesIO())
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertTrue(finished.wait(1))

    def test_redirect_is_not_followed_and_truncated_length_is_rejected(self):
        requests = []
        class Responses(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                requests.append(self.path)
                if self.path.endswith("/input"):
                    self.send_response(302)
                    self.send_header("Location", "/credential-sink")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.send_header("Content-Length", "10")
                    self.end_headers()
                    self.wfile.write(b"short")
        client = Broker(self.server(Responses), "a" * 32, "token")
        with self.assertRaises(urllib.error.HTTPError) as error:
            client.transfer("input")
        self.assertEqual(error.exception.code, 302)
        error.exception.close()
        self.assertEqual(len(requests), 1)
        with self.assertRaisesRegex(ValueError, "Truncated"):
            client.transfer("source", output=io.BytesIO())

    def test_kubernetes_bearer_is_not_forwarded_on_redirect(self):
        requests = []
        class Redirect(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization")))
                self.send_response(302)
                self.send_header("Location", "/credential-sink")
                self.send_header("Content-Length", "0")
                self.end_headers()
        with tempfile.TemporaryDirectory() as temporary:
            client = object.__new__(KubernetesClient)
            client.server = self.server(Redirect)
            client.context = ssl.create_default_context()
            client.token_file = Path(temporary) / "fixture-token"
            client.token_file.write_text("synthetic-service-account-token")
            with self.assertRaises(KubernetesError) as error:
                client.request("/apis/batch/v1/namespaces/pr-repair/jobs")
            self.assertEqual(error.exception.status, 302)
            self.assertEqual(requests, [("/apis/batch/v1/namespaces/pr-repair/jobs",
                                        "Bearer synthetic-service-account-token")])


class JobReadbackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.task = {"schema_version": 1, "task_id": "a" * 32, "repository": "owner/repo",
                     "base_sha": "b" * 40, "timeout_seconds": 600}
        self.config = {"namespace": "pr-repair", "broker_url": "http://broker:8080",
                       "worker_image": "registry/worker@sha256:" + "c" * 64,
                       "proxy_credentials_secret": "provider-only"}
        self.plan = job_manifest(self.task, "d" * 64, self.config)
        self.kube = Mock()
        self.dispatch = KubernetesDispatch(self.root, self.config, kube=self.kube)
        self.path = self.dispatch.directory(self.task["task_id"])
        self.path.mkdir()
        atomic_json(self.path / "task.json", self.task)
        atomic_json(self.path / "authorization.json", {"token": "d" * 64, "expires_at": time.time() + 600})
        atomic_json(self.path / "submission.json", {"state": "submitted", "uid": "owned-uid"})

    def defaulted(self):
        value = copy.deepcopy(self.plan)
        value["metadata"]["uid"] = "owned-uid"
        pod = value["spec"]["template"]["spec"]
        # Go value-bool fields with omitempty disappear on API serialization;
        # pointer booleans such as automount and shareProcessNamespace remain.
        for key in ("hostNetwork", "hostPID", "hostIPC"):
            pod.pop(key)
        pod.update(dnsPolicy="ClusterFirst", schedulerName="default-scheduler", terminationGracePeriodSeconds=30)
        for container in pod["containers"] + pod["initContainers"]:
            container.update(imagePullPolicy="IfNotPresent", terminationMessagePath="/dev/termination-log",
                             terminationMessagePolicy="File")
            if "startupProbe" in container:
                container["startupProbe"].setdefault("timeoutSeconds", 1)
                container["startupProbe"].setdefault("successThreshold", 1)
        return value

    def test_realistic_defaulted_job_is_accepted_with_fixed_probe_and_private_boundary(self):
        value = self.defaulted()
        proxy = value["spec"]["template"]["spec"]["initContainers"][1]
        self.assertEqual(proxy["startupProbe"]["timeoutSeconds"], 3)
        self.assertEqual(proxy["startupProbe"]["successThreshold"], 1)
        self.dispatch._check_job(value, self.plan)
        self.kube.request.return_value = value
        self.assertEqual(self.dispatch.status(self.task["task_id"]), {"status": "pending"})

    def test_changed_job_limits_or_host_access_or_extra_credentials_rejected(self):
        changes = [
            lambda job: job["spec"].update(activeDeadlineSeconds=9999),
            lambda job: job["spec"].update(backoffLimit=1),
            lambda job: job["spec"]["template"]["spec"].update(hostNetwork=True),
            lambda job: job["spec"]["template"]["spec"].update(restartPolicy="Always"),
            lambda job: job["spec"]["template"]["spec"]["containers"][0].update(envFrom=[{"secretRef": {"name": "foreign"}}]),
        ]
        for mutate in changes:
            with self.subTest(mutation=changes.index(mutate)):
                value = self.defaulted()
                mutate(value)
                with self.assertRaises(ValueError):
                    self.dispatch._check_job(value, self.plan)

    def test_recorded_uid_rejects_replacement_before_status_or_delete(self):
        value = self.defaulted()
        value["metadata"]["uid"] = "replacement-uid"
        self.kube.request.return_value = value
        for operation in (self.dispatch.status, self.dispatch.cancel):
            self.kube.reset_mock()
            with self.assertRaisesRegex(ValueError, "UID"):
                operation(self.task["task_id"])
            self.kube.request.assert_called_once_with(self.dispatch.endpoint(self.task["task_id"]))
        self.assertFalse((self.path / "cancel-intent.json").exists())

    def test_cancel_404_requires_owned_intent_and_can_retire_without_redelete(self):
        self.kube.request.side_effect = KubernetesError("absent", 404)
        with self.assertRaises(KubernetesError):
            self.dispatch.status(self.task["task_id"])
        atomic_json(self.path / "cancel-intent.json", {"uid": "owned-uid"})
        self.assertEqual(self.dispatch.status(self.task["task_id"])["status"], "cancelled")
        (self.path / "source.tar.gz").write_bytes(b"retained-until-closure")
        self.dispatch.retire(self.task["task_id"])
        self.assertFalse((self.path / "source.tar.gz").exists())
        authorization = json.loads((self.path / "authorization.json").read_text())
        self.assertTrue(authorization["retired"])
        self.assertEqual(authorization["expires_at"], 0)
        self.assertTrue(all(not call.kwargs for call in self.kube.request.call_args_list))

    def test_runtime_class_binding_cannot_change_after_admission(self):
        plan = job_manifest(self.task, "token", dict(self.config, worker_runtime_class="reviewed-sandbox"))
        self.assertEqual(plan["spec"]["template"]["spec"]["runtimeClassName"], "reviewed-sandbox")
        value = copy.deepcopy(plan)
        value["spec"]["template"]["spec"]["runtimeClassName"] = "other-runtime"
        with self.assertRaisesRegex(ValueError, "boundary"):
            self.dispatch._check_job(value, plan)


class BrokerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.task = {"schema_version": 1, "task_id": "a" * 32, "repository": "owner/repo",
                     "base_sha": "b" * 40, "timeout_seconds": 600}
        self.config = {"namespace": "pr-repair", "broker_url": "http://broker:8080",
                       "worker_image": "registry/worker@sha256:" + "c" * 64,
                       "proxy_credentials_secret": "provider-only"}
        self.kube = Mock()
        self.dispatch = KubernetesDispatch(self.root, self.config, kube=self.kube)
        path = self.dispatch.directory(self.task["task_id"])
        path.mkdir()
        atomic_json(path / "task.json", self.task)
        atomic_json(path / "authorization.json", {"token": "d" * 64, "expires_at": time.time() + 600})
        (path / "source.tar.gz").write_bytes(b"archive")
        self.path = path
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self.dispatch.handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.shutdown)
        self.url = "http://127.0.0.1:" + str(self.server.server_port)

    def shutdown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())

    def test_input_is_authenticated_and_task_scoped(self):
        client = Broker(self.url, self.task["task_id"], "d" * 64)
        self.assertEqual(json.loads(client.transfer("input")), self.task)
        for identity, token in [("a" * 32, "wrong"), ("e" * 32, "d" * 64)]:
            with self.assertRaises(urllib.error.HTTPError) as error:
                Broker(self.url, identity, token).transfer("input")
            error.exception.close()

    def test_expired_token_cannot_fetch_source(self):
        atomic_json(self.path / "authorization.json", {"token": "d" * 64, "expires_at": 1})
        with self.assertRaises(urllib.error.HTTPError) as error:
            Broker(self.url, self.task["task_id"], "d" * 64).transfer("input")
        error.exception.close()

    def test_result_is_idempotent_but_not_replaceable(self):
        client = Broker(self.url, self.task["task_id"], "d" * 64)
        result = dict(self.task, status="completed")
        self.assertTrue(json.loads(client.transfer("result", payload=canonical(result)))["stored"])
        client.transfer("result", payload=canonical(result))
        with self.assertRaises(urllib.error.HTTPError) as error:
            client.transfer("result", payload=canonical(dict(result, status="changed")))
        self.assertEqual(error.exception.code, 409)
        error.exception.close()

    def test_result_wrong_head_rejected(self):
        client = Broker(self.url, self.task["task_id"], "d" * 64)
        with self.assertRaises(urllib.error.HTTPError) as error:
            client.transfer("result", payload=canonical(dict(self.task, base_sha="e" * 40)))
        error.exception.close()
        self.assertFalse((self.path / "result.json").exists())

    def test_job_has_no_worker_credentials_or_api_token(self):
        plan = job_manifest(self.task, "scoped-token", self.config)
        pod = plan["spec"]["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertEqual(plan["spec"]["backoffLimit"], 0)
        worker = pod["containers"][0]
        self.assertNotIn("envFrom", worker)
        self.assertFalse(any("secret" in row for row in pod["volumes"]))
        self.assertEqual(pod["initContainers"][1]["envFrom"], [{"secretRef": {"name": "provider-only"}}])
        self.assertEqual(pod["securityContext"]["runAsUser"], 1000)
        self.assertFalse(pod.get("shareProcessNamespace", False))

    def test_mutable_worker_image_rejected(self):
        with self.assertRaises(ValueError):
            job_manifest(self.task, "token", dict(self.config, worker_image="image:latest"))

    def test_unknown_submission_only_reads_existing_identity(self):
        atomic_json(self.path / "submission.json", {"state": "uncertain"})
        plan = job_manifest(self.task, "d" * 64, self.config)
        plan["metadata"]["uid"] = "owned-job-uid"
        self.kube.request.return_value = plan
        self.assertEqual(self.dispatch.submit(self.task), self.task["task_id"])
        self.kube.request.assert_called_once_with(self.dispatch.endpoint(self.task["task_id"]))

    def test_completed_job_requires_result(self):
        plan = job_manifest(self.task, "d" * 64, self.config)
        plan["status"] = {"conditions": [{"type": "Complete", "status": "True"}]}
        self.kube.request.return_value = plan
        self.assertEqual(self.dispatch.status(self.task["task_id"])["status"], "failed")

    def test_worker_report_alone_does_not_complete_job(self):
        atomic_json(self.path / "result.json", dict(self.task, status="completed"))
        self.kube.request.return_value = job_manifest(self.task, "d" * 64, self.config)
        self.assertEqual(self.dispatch.status(self.task["task_id"]), {"status": "pending"})


class QueueSubmissionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.task = {"schema_version": 1, "task_id": "a" * 32, "repository": "owner/repo",
                     "base_sha": "b" * 40, "timeout_seconds": 600}
        self.config = {"namespace": "pr-repair", "broker_url": "http://broker:8080",
                       "worker_image": "registry/worker@sha256:" + "c" * 64,
                       "proxy_credentials_secret": "provider-only", "worker_queue_timeout_seconds": 1800}
        self.posts = 0
        self.current = None
        self.lose_response = False
        def request(endpoint, **kwargs):
            if kwargs.get("method") == "POST":
                self.posts += 1
                self.current = copy.deepcopy(kwargs["body"])
                self.current["metadata"]["uid"] = "owned-uid"
                self.current["status"] = {"startTime": "2026-01-01T00:00:00Z"}
                if self.lose_response:
                    raise TimeoutError("response lost after create")
            self.assertIsNotNone(self.current)
            return copy.deepcopy(self.current)
        self.kube = Mock()
        self.kube.request.side_effect = request
        def download(repository, sha, path):
            path.write_bytes(b"fixture-archive")
            return {"sha256": hashlib.sha256(b"fixture-archive").hexdigest()}
        self.downloader = Mock(side_effect=download)
        self.dispatch = self.restart()

    def restart(self, **config_changes):
        return KubernetesDispatch(self.root, dict(self.config, **config_changes),
                                  kube=self.kube, downloader=self.downloader)

    def test_pending_resubmit_and_restart_keep_one_job_and_original_absolute_expiry(self):
        with mock.patch("pr_repair_kubernetes.time.time", return_value=1000):
            self.dispatch.submit(self.task)
        path = self.dispatch.directory(self.task["task_id"])
        original_auth = (path / "authorization.json").read_bytes()
        original_job = copy.deepcopy(self.current)
        self.assertEqual(json.loads(original_auth)["expires_at"], 3700)
        self.assertEqual(original_job["spec"]["activeDeadlineSeconds"], 2520)
        self.assertEqual(original_job["spec"]["template"]["spec"]["activeDeadlineSeconds"], 720)
        for now in (1500, 2800, 3700):
            with mock.patch("pr_repair_kubernetes.time.time", return_value=now):
                dispatch = self.restart()
                self.assertEqual(dispatch.status(self.task["task_id"]), {"status": "pending"})
                dispatch.submit(self.task)
            self.assertEqual((path / "authorization.json").read_bytes(), original_auth)
            self.assertEqual(self.current, original_job)
        self.assertEqual(self.posts, 1)
        self.downloader.assert_called_once()
        handler = object.__new__(dispatch.handler())
        handler.path = "/tasks/" + self.task["task_id"] + "/input"
        handler.headers = {"Authorization": "Bearer " + json.loads(original_auth)["token"]}
        with mock.patch("pr_repair_kubernetes.time.time", return_value=3699):
            self.assertEqual(handler.authorize()[1], self.task["task_id"])
        with mock.patch("pr_repair_kubernetes.time.time", return_value=3700):
            with self.assertRaisesRegex(ValueError, "Expired"):
                handler.authorize()

    def test_lost_create_acknowledgement_does_not_renew_queue_or_authorization(self):
        self.lose_response = True
        with mock.patch("pr_repair_kubernetes.time.time", return_value=1000):
            with self.assertRaises(TimeoutError):
                self.dispatch.submit(self.task)
        path = self.dispatch.directory(self.task["task_id"])
        original_auth = (path / "authorization.json").read_bytes()
        original_job = copy.deepcopy(self.current)
        self.assertEqual(json.loads((path / "submission.json").read_text())["state"], "uncertain")
        with mock.patch("pr_repair_kubernetes.time.time", return_value=2800):
            self.restart().submit(self.task)
        self.assertEqual(self.posts, 1)
        self.assertEqual(self.current, original_job)
        self.assertEqual((path / "authorization.json").read_bytes(), original_auth)
        self.assertEqual(json.loads((path / "submission.json").read_text())["uid"], "owned-uid")

    def test_runtime_queue_change_cannot_extend_an_existing_job(self):
        with mock.patch("pr_repair_kubernetes.time.time", return_value=1000):
            self.dispatch.submit(self.task)
        path = self.dispatch.directory(self.task["task_id"])
        original_auth = (path / "authorization.json").read_bytes()
        original_job = copy.deepcopy(self.current)
        for queue in (0, 3600):
            with self.subTest(queue=queue), mock.patch("pr_repair_kubernetes.time.time", return_value=2800):
                dispatch = self.restart(worker_queue_timeout_seconds=queue)
                with self.assertRaisesRegex(ValueError, "queue timeout changed"):
                    dispatch.submit(self.task)
                with self.assertRaisesRegex(ValueError, "job limits"):
                    dispatch.status(self.task["task_id"])
        self.assertEqual(self.posts, 1)
        self.assertEqual(self.current, original_job)
        self.assertEqual((path / "authorization.json").read_bytes(), original_auth)

    def test_crash_before_submission_marker_cannot_adopt_new_queue_or_reset_expiry(self):
        def stop_before_intent(path, value):
            if path.name == "submission.json":
                raise OSError("fixture crash before POST intent")
            atomic_json(path, value)
        with mock.patch("pr_repair_kubernetes.atomic_json", side_effect=stop_before_intent), \
                mock.patch("pr_repair_kubernetes.time.time", return_value=1000):
            with self.assertRaises(OSError):
                self.dispatch.submit(self.task)
        path = self.dispatch.directory(self.task["task_id"])
        original_auth = (path / "authorization.json").read_bytes()
        self.assertFalse((path / "submission.json").exists())
        self.assertEqual(json.loads(original_auth)["worker_queue_timeout_seconds"], 1800)
        self.assertEqual(self.posts, 0)
        with mock.patch("pr_repair_kubernetes.time.time", return_value=1500):
            for queue in (0, 3600):
                with self.assertRaisesRegex(ValueError, "queue timeout changed"):
                    self.restart(worker_queue_timeout_seconds=queue).submit(self.task)
            self.assertEqual(self.posts, 0)
            self.restart().submit(self.task)
        self.assertEqual(self.posts, 1)
        self.assertEqual((path / "authorization.json").read_bytes(), original_auth)
        self.downloader.assert_called_once()

    def test_legacy_authorization_admits_only_zero_queue_without_rewriting_expiry(self):
        path = self.dispatch.directory(self.task["task_id"])
        path.mkdir()
        atomic_json(path / "task.json", self.task)
        atomic_json(path / "authorization.json", {"token": "legacy-token", "expires_at": 1900})
        original_auth = (path / "authorization.json").read_bytes()
        with mock.patch("pr_repair_kubernetes.time.time", return_value=1500):
            with self.assertRaisesRegex(ValueError, "queue timeout changed"):
                self.dispatch.submit(self.task)
            self.assertEqual(self.posts, 0)
            self.restart(worker_queue_timeout_seconds=0).submit(self.task)
        self.assertEqual(self.posts, 1)
        self.assertEqual(self.current["spec"]["activeDeadlineSeconds"], 720)
        self.assertEqual((path / "authorization.json").read_bytes(), original_auth)
        self.downloader.assert_not_called()


if __name__ == "__main__":
    unittest.main()
