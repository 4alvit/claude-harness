"""Offline executable fixtures for one-attempt media dispatch and recovery."""
import copy
from contextlib import nullcontext
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from higgsfield_jobs import JobStore, parse, pointer, request_spec, run_cli
import higgsfield_jobs as media_jobs

ROOT = Path(__file__).resolve().parents[1]
REQUEST = {"model": "z_image", "prompt": "Synthetic illustration — тест", "parameters": {"aspect_ratio": "1:1"}}
POINTERS = {"credits": "/credits", "job": "/job_id", "status_job": "/job_id", "status": "/status"}
STUB = r'''
import json, os, pathlib, subprocess, sys, time
root = pathlib.Path(__file__).parent
config = json.loads((root / "fixture.json").read_text())
args = sys.argv[1:]
with (root / "calls.jsonl").open("a") as output:
    output.write(json.dumps(args) + "\n")
if args == ["version"]:
    print("higgsfield v1.1.26 fixture")
elif args[:2] == ["account", "status"]:
    print(json.dumps(config.get("account", {"id":"synthetic", "workspace":"one", "credits":100})))
elif args[:2] == ["generate", "cost"]:
    if config.get("bad_quote"):
        print("not-json"); sys.exit(0)
    print(json.dumps({"credits": config.get("credits", 2)}))
elif args[:2] == ["generate", "create"]:
    retained = json.loads((root / ".state/higgsfield-jobs/demo.json").read_text())
    if retained["status"] != "submission_unknown":
        sys.exit(73)
    if config.get("create_sleep"):
        time.sleep(config["create_sleep"])
    if config.get("bad_create"):
        print("bad-json"); sys.exit(0)
    print(json.dumps(config.get("created", {"job_id":"job-1"})))
elif args[:2] == ["generate", "get"]:
    if config.get("get_sleep"):
        time.sleep(config["get_sleep"])
    print(json.dumps(config.get("observed", {"job_id":"job-1", "status":"completed"})))
else:
    sys.exit(42)
'''


class MediaJobsTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        self.cli = self.root / "higgsfield"
        self.cli.write_text("#!" + sys.executable + "\n" + STUB)
        self.cli.chmod(0o700)
        self.config()
        # Allow bounded Python startup on a busy host; deadline tests set their
        # own short timeout explicitly.
        self.store = JobStore(self.root, "demo", timeout=10)

    def tearDown(self):
        self.temporary.cleanup()

    def config(self, **values):
        (self.root / "fixture.json").write_text(json.dumps(values))

    def prepare(self, pointers=None):
        return self.store.prepare(self.cli, copy.deepcopy(REQUEST), pointers or POINTERS)

    def approved(self):
        self.prepare()
        result = self.store.quote()
        return self.store.approve(result["request_sha256"], result["quote_sha256"], 3)

    def calls(self, operation):
        path = self.root / "calls.jsonl"
        return [args for args in map(json.loads, path.read_text().splitlines())
                if args[:2] == ["generate", operation]] if path.exists() else []

    def edit(self, change):
        path = self.root / ".state/higgsfield-jobs/demo.json"
        value = json.loads(path.read_text())
        change(value)
        path.write_text(json.dumps(value))

    def run_command(self, *args):
        return subprocess.run([sys.executable, str(ROOT / "bin/higgsfield-jobs"), "--root", str(self.root),
                               "--name", "demo", *args], capture_output=True, text=True, timeout=5)

    def test_lifecycle_is_one_create_and_completion_is_not_acceptance(self):
        self.approved()
        self.assertEqual(self.store.submit()["status"], "submitted")
        result = self.store.poll()
        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["artifact_verified"])
        self.assertFalse(result["live_contract_verified"])
        self.assertNotIn("prompt", json.dumps(result))
        self.assertEqual(len(self.calls("create")), 1)
        with self.assertRaisesRegex(ValueError, "never-attempted"):
            self.store.submit()
        self.store.poll()
        self.assertEqual(len(self.calls("get")), 1)
        self.assertEqual(self.calls("cost")[0][2:], self.calls("create")[0][2:])

    def test_zero_credit_estimate_is_valid_and_free_is_not_assumed(self):
        self.config(credits=0)
        self.prepare()
        quote = self.store.quote()
        self.store.approve(quote["request_sha256"], quote["quote_sha256"], 0)
        self.assertEqual(self.store.submit()["status"], "submitted")

    def test_invalid_credit_values_fail_closed(self):
        self.prepare()
        for value in (-1, float("nan"), float("inf"), True, "2", None):
            with self.subTest(value=value):
                self.config(credits=value)
                with self.assertRaises(ValueError):
                    self.store.quote()
                self.assertNotEqual(self.store.status()["status"], "approved")
        self.assertEqual(len(self.calls("create")), 0)

    def test_approval_requires_both_current_hashes_and_budget(self):
        self.prepare()
        quote = self.store.quote()
        for request, quoted, cap in (("wrong", quote["quote_sha256"], 3),
                                     (quote["request_sha256"], "wrong", 3),
                                     (quote["request_sha256"], quote["quote_sha256"], 1)):
            with self.assertRaises(ValueError):
                self.store.approve(request, quoted, cap)
        self.assertEqual(len(self.calls("create")), 0)

    def test_expired_approval_never_dispatches(self):
        result = self.approved()
        with mock.patch("higgsfield_jobs.time.time", return_value=result["approval"]["expires_at"] + 1):
            with self.assertRaisesRegex(ValueError, "expired"):
                self.store.submit()
        self.assertEqual(len(self.calls("create")), 0)

    def assert_expiry_during_account_check(self, expiry):
        self.prepare()
        quoted = self.store.quote()
        approved = self.store.approve(quoted["request_sha256"], quoted["quote_sha256"], 3,
                                      expires_in=1800 if expiry == "quote" else 1)
        clock = [quoted["quote"]["at"]]
        account = self.store.account

        def delayed_account(record):
            value = account(record)
            clock[0] = (quoted["quote"]["at"] + 601 if expiry == "quote"
                        else approved["approval"]["expires_at"])
            return value

        with mock.patch("higgsfield_jobs.time.time", side_effect=lambda: clock[0]), \
                mock.patch.object(self.store, "account", side_effect=delayed_account):
            with self.assertRaisesRegex(ValueError, "expired"):
                self.store.submit()
        self.assertEqual(self.store.status()["status"], "approved")
        self.assertEqual(len(self.calls("create")), 0)

    def test_approval_expiring_during_account_check_never_dispatches(self):
        self.assert_expiry_during_account_check("approval")

    def test_quote_expiring_during_account_check_never_dispatches(self):
        self.assert_expiry_during_account_check("quote")

    def test_expiry_during_final_binary_check_preserves_attempt_without_dispatch(self):
        approved = self.approved()
        clock = [approved["quote"]["at"]]
        checks = []

        def delayed_identity(path):
            checks.append(path)
            if len(checks) == 2:
                clock[0] = approved["approval"]["expires_at"]
            return approved["cli_sha256"]

        with mock.patch("higgsfield_jobs.time.time", side_effect=lambda: clock[0]), \
                mock.patch("higgsfield_jobs.cli_identity", side_effect=delayed_identity):
            with self.assertRaisesRegex(ValueError, "expired"):
                self.store.submit()
        self.assertEqual(len(checks), 2)
        self.assertEqual(self.store.status()["status"], "submission_unknown")
        self.assertEqual(len(self.calls("create")), 0)
        with self.assertRaisesRegex(ValueError, "never-attempted"):
            self.store.submit()

    def test_failed_requote_revokes_previous_approval(self):
        self.approved()
        self.config(bad_quote=True)
        with self.assertRaises(ValueError):
            self.store.quote()
        with self.assertRaisesRegex(ValueError, "never-attempted"):
            self.store.submit()
        self.assertNotIn("approval", self.store.status())

    def test_account_or_workspace_change_requires_new_quote(self):
        self.approved()
        self.config(account={"id": "synthetic", "workspace": "two", "credits": 100})
        with self.assertRaisesRegex(ValueError, "billing context changed"):
            self.store.submit()
        self.assertEqual(len(self.calls("create")), 0)

    def test_binary_change_blocks_without_spending(self):
        self.approved()
        with self.cli.open("a") as output:
            output.write("\n# changed\n")
        with self.assertRaisesRegex(ValueError, "binary changed"):
            self.store.submit()
        self.assertEqual(len(self.calls("create")), 0)

    def test_changed_request_and_pointer_invalidate_intent(self):
        self.approved()
        path = self.root / ".state/higgsfield-jobs/demo.json"
        original = path.read_text()
        for change in (lambda value: value["pointers"].update(credits="/wrong"),
                       lambda value: value["request"].update(prompt="Changed prompt"),
                       lambda value: value["request"].update(model="other_model")):
            path.write_text(original)
            self.edit(change)
            with self.assertRaisesRegex(ValueError, "was changed"):
                self.store.submit()

    def test_timeout_is_durable_and_reconciliation_never_creates(self):
        approved = self.approved()
        self.config(create_sleep=1)
        self.store.timeout = .2
        with self.assertRaisesRegex(ValueError, "deadline"):
            self.store.submit()
        self.assertEqual(self.store.status()["status"], "submission_unknown")
        with self.assertRaises(ValueError):
            self.store.submit()
        with self.assertRaises(ValueError):
            self.store.quote()
        self.store.reconcile("job-1", approved["request_sha256"])
        self.config()
        self.assertEqual(self.store.poll()["status"], "completed")
        self.assertEqual(len(self.calls("create")), 1)

    def test_malformed_response_is_uncertain_not_replayable(self):
        self.approved()
        self.config(bad_create=True)
        with self.assertRaises(ValueError):
            self.store.submit()
        self.assertEqual(self.store.status()["status"], "submission_unknown")
        with self.assertRaises(ValueError):
            self.store.submit()
        self.assertEqual(len(self.calls("create")), 1)

    def test_create_array_and_different_status_shape(self):
        self.prepare({**POINTERS, "job": "/0"})
        quote = self.store.quote()
        self.store.approve(quote["request_sha256"], quote["quote_sha256"], 3)
        self.config(created=["job-1"])
        self.store.submit()
        self.assertEqual(self.store.poll()["status"], "completed")

    def test_multiple_nested_jobs_are_uncertain(self):
        self.prepare({**POINTERS, "job": "/jobs/0/id"})
        quote = self.store.quote()
        self.store.approve(quote["request_sha256"], quote["quote_sha256"], 3)
        self.config(created={"jobs": [{"id": "one"}, {"id": "two"}]})
        with self.assertRaises(ValueError):
            self.store.submit()
        self.assertEqual(self.store.status()["status"], "submission_unknown")

    def test_wrong_job_and_unknown_status_do_not_overwrite_known_job(self):
        self.approved()
        self.store.submit()
        for observed in ({"job_id": "wrong", "status": "completed"},
                         {"job_id": "job-1", "status": "some_new_status"}):
            self.config(observed=observed)
            with self.assertRaises(ValueError):
                self.store.poll()
            self.assertEqual(self.store.status()["job_id"], "job-1")
            self.assertEqual(self.store.status()["status"], "submitted")

    def test_concurrent_submitter_cannot_enter_locked_state(self):
        self.approved()
        with self.store.locked():
            with self.assertRaisesRegex(ValueError, "Another media operation"):
                JobStore(self.root, "demo").submit()
        self.assertEqual(len(self.calls("create")), 0)

    def test_two_processes_submit_only_one_paid_job(self):
        self.approved()
        self.config(create_sleep=.6)
        command = [sys.executable, str(ROOT / "bin/higgsfield-jobs"), "--root", str(self.root),
                   "--name", "demo", "submit"]
        first = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 3
            while not self.calls("create") and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertEqual(len(self.calls("create")), 1)
            second = subprocess.run(command, capture_output=True, text=True, timeout=3)
            self.assertEqual(second.returncode, 2)
            output, error = first.communicate(timeout=3)
            self.assertEqual(first.returncode, 0, error)
            self.assertEqual(json.loads(output)["status"], "submitted")
            self.assertEqual(len(self.calls("create")), 1)
        finally:
            if first.poll() is None:
                first.kill()
                first.communicate()

    def test_exclusive_names_and_private_receipts(self):
        self.prepare()
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.prepare()
        directory = self.root / ".state/higgsfield-jobs"
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual((directory / "demo.json").stat().st_mode & 0o777, 0o600)

    def test_symlink_paths_are_rejected(self):
        alternate = self.root / "alternate"
        alternate.symlink_to(self.cli)
        with self.assertRaises(OSError):
            self.store.prepare(alternate, copy.deepcopy(REQUEST), POINTERS)
        (self.root / ".state").symlink_to(self.root)
        with self.assertRaises(OSError):
            self.prepare()

    def test_request_has_no_uploads_or_arbitrary_flags(self):
        for patch in ({"parameters": {"image": "/private.png"}}, {"model": "image_auto"},
                      {"parameters": {"batch_size": 2}}, {"prompt": "@private.txt"},
                      {"parameters": {"quality": "--other"}}):
            with self.assertRaises(ValueError):
                request_spec({**REQUEST, **patch})

    def test_cli_filters_endpoint_environment_and_bounds_output(self):
        self.cli.write_text("#!" + sys.executable + "\nimport os,sys\nprint(os.environ.get('HIGGSFIELD_API_URL','unset'))\n")
        with mock.patch.dict(os.environ, {"HIGGSFIELD_API_URL": "https://secret.invalid", "TOKEN": "SECRET"}):
            self.assertEqual(run_cli(str(self.cli), [], 1).strip(), b"unset")
        self.cli.write_text("#!" + sys.executable + "\nprint('x'*70000)\n")
        with self.assertRaisesRegex(ValueError, "64 KiB"):
            run_cli(str(self.cli), [], 1)

    def test_orphaned_descendant_is_killed_after_leader_exits(self):
        pidfile = self.root / "child.pid"
        self.cli.write_text("#!" + sys.executable + "\nimport subprocess,sys,pathlib\n"
                            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])\n"
                            f"pathlib.Path({str(pidfile)!r}).write_text(str(child.pid))\n")
        with self.assertRaisesRegex(ValueError, "deadline"):
            run_cli(str(self.cli), [], 1)
        pid = int(pidfile.read_text())
        result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
        self.assertTrue(not result.stdout.strip() or result.stdout.strip().startswith("Z"), result.stdout)

    def test_normal_exit_keeps_leader_owned_until_verified_group_cleanup(self):
        pidfile = self.root / "closed-pipes-child.pid"
        self.cli.write_text("#!" + sys.executable + "\nimport subprocess,sys,pathlib\n"
                            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'],"
                            "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)\n"
                            f"pathlib.Path({str(pidfile)!r}).write_text(str(child.pid))\nprint('done')\n")
        terminate = runpy.run_path(str(ROOT / "bin/harness"), run_name="media_test_cleanup")["terminate_group"]
        observed = []

        def verified_cleanup(process, *, verify):
            self.assertTrue(verify)
            self.assertIsNone(process.returncode)
            self.assertIsNotNone(os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT))
            receipt = terminate(process, verify=verify)
            observed.append((process, receipt))
            return receipt

        with mock.patch.object(media_jobs, "_process_cleanup", return_value=verified_cleanup, create=True):
            self.assertEqual(run_cli(str(self.cli), [], 3), b"done\n")
        self.assertEqual(len(observed), 1)
        process, receipt = observed[0]
        self.assertTrue(all(receipt[k] for k in ("cleanup_complete", "owned_group_stopped", "leader_reaped")))
        self.assertEqual(process.returncode, 0)
        self.assertTrue(process.stdout.closed and process.stderr.closed)
        pid = int(pidfile.read_text())
        result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, timeout=2)
        self.assertTrue(not result.stdout.strip() or result.stdout.strip().startswith("Z"), result.stdout)

    def test_unverified_cleanup_blocks_success_and_closes_both_pipes(self):
        self.cli.write_text("#!" + sys.executable + "\nprint('must not be accepted')\n")
        terminate = runpy.run_path(str(ROOT / "bin/harness"), run_name="media_test_cleanup_failure")["terminate_group"]
        observed = []

        def unverified_cleanup(process, *, verify):
            observed.append(process)
            receipt = terminate(process, verify=verify)
            return dict(receipt, cleanup_complete=False, owned_group_stopped=False)

        with mock.patch.object(media_jobs, "_process_cleanup", return_value=unverified_cleanup, create=True):
            with self.assertRaisesRegex(ValueError, "cleanup could not be verified"):
                run_cli(str(self.cli), [], 3)
        self.assertEqual(len(observed), 1)
        self.assertTrue(observed[0].stdout.closed and observed[0].stderr.closed)
        self.assertIsNotNone(observed[0].returncode)

    def test_missing_waitid_is_rejected_before_cli_is_spawned(self):
        with mock.patch.object(media_jobs.os, "waitid", None, create=True), mock.patch.object(media_jobs.subprocess, "Popen") as spawn:
            with self.assertRaisesRegex(ValueError, "waitid/WNOWAIT"):
                run_cli(str(self.cli), [], 1)
        spawn.assert_not_called()

    def test_cleanup_loader_failure_is_rejected_before_cli_is_spawned(self):
        with mock.patch.object(media_jobs, "_process_cleanup", side_effect=OSError("unavailable"), create=True):
            with mock.patch.object(media_jobs.subprocess, "Popen") as spawn:
                with self.assertRaises(OSError):
                    run_cli(str(self.cli), [], 1)
        spawn.assert_not_called()

    def test_nonzero_cli_exit_is_preserved_after_verified_cleanup(self):
        self.cli.write_text("#!" + sys.executable + "\nimport sys; sys.exit(7)\n")
        with self.assertRaisesRegex(ValueError, "exit status 7"):
            run_cli(str(self.cli), [], 3)

    def test_shared_cleanup_waits_for_group_stop_and_bounds_failure(self):
        # Model delayed SIGKILL delivery deterministically; no real PID is
        # signalled and no test sleep hides the old immediate-return race.
        for stops in (True, False):
            with self.subTest(stops=stops):
                terminate = runpy.run_path(str(ROOT / "bin/harness"), run_name="media_test_group_stop")["terminate_group"]
                clock, signals, inspections = [0.0], [], []
                process = SimpleNamespace(pid=31337, returncode=None)

                def wait(timeout):
                    self.assertIn(9, signals)
                    process.returncode = 0
                    return 0

                def inspect(argv, *, timeout):
                    inspections.append(clock[0])
                    state = "Z" if stops and len(inspections) > 1 else "S"
                    return f"31337 31337 Z\n31338 31337 {state}\n"

                process.wait = wait
                fake_os = SimpleNamespace(P_PID=os.P_PID, WEXITED=os.WEXITED, WNOHANG=os.WNOHANG,
                    WNOWAIT=os.WNOWAIT, waitid=lambda *args: object(), killpg=lambda pid, sig: signals.append(sig))
                fake_time = SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda delay: clock.__setitem__(0, clock[0] + delay))
                with mock.patch.dict(terminate.__globals__, {"os": fake_os, "time": fake_time,
                        "inspect_processes": inspect, "cleanup_signals": nullcontext}):
                    receipt = terminate(process, verify=True)
                self.assertEqual(receipt["cleanup_complete"], stops)
                self.assertEqual(receipt["owned_group_stopped"], stops)
                self.assertTrue(receipt["leader_reaped"])
                self.assertGreater(len(inspections), 1)
                self.assertLessEqual(clock[0], 8)
                if not stops:
                    self.assertEqual(receipt["reason"], "worker_cleanup_deadline")

    def test_wait_failure_and_pending_have_nonzero_exit(self):
        self.approved()
        self.store.submit()
        self.config(observed={"job_id": "job-1", "status": "pending"})
        pending = self.run_command("wait", "--wait-seconds", ".15")
        self.assertEqual(pending.returncode, 3, pending.stderr)
        self.assertTrue(json.loads(pending.stdout)["wait_timed_out"])
        self.config(observed={"job_id": "job-1", "status": "failed"})
        failed = self.run_command("wait")
        self.assertEqual(failed.returncode, 2, failed.stderr)

    def test_duplicate_json_and_invalid_pointer_are_rejected(self):
        with self.assertRaises(ValueError):
            parse('{"credits":1,"credits":2}')
        with self.assertRaises(ValueError):
            pointer({}, "/bad~x")


if __name__ == "__main__":
    unittest.main()
