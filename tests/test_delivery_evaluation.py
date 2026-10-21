"""Evaluation receipts include failed/incomplete runs without grading by a model."""
import importlib.util
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

MODULE_PATH = Path(__file__).resolve().parents[1] / "evals/delivery/evaluate.py"
spec = importlib.util.spec_from_file_location("harness_delivery_evaluation", MODULE_PATH)
evaluation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluation)


class DeliveryEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / "bin").mkdir()
        self.patch = mock.patch.object(evaluation, "ROOT", self.root)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_frozen_corpus_rejects_bad_answers_without_model_calls(self):
        value = evaluation.offline_check()
        self.assertEqual(value["cases"], 12)
        self.assertEqual(value["model_attempts"], 0)

    def test_missing_report_attempt_keeps_intent_logs_and_fails(self):
        script = '''import argparse,json,pathlib
p=argparse.ArgumentParser();p.add_argument('run')
for flag in ['profile','only-tools','backend','auth','model','workdir','task-file','timeout','max-turns','run-id']:p.add_argument('--'+flag)
a=p.parse_args();root=pathlib.Path(__file__).resolve().parents[1]
r=root/'.runs'/a.run_id;r.mkdir(parents=True)
(r/'result.json').write_text(json.dumps({'status':'completed','worker_report':None}))
'''
        (self.root / "bin/harness").write_text(script)
        result = evaluation.run_case("billing-day", "north", timeout=1)
        self.assertFalse(result["passed"])
        self.assertFalse(result["report_present"])
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["evaluator_version"], 3)
        self.assertEqual(result["requested_backend"], "fcc")
        self.assertIsNone(result["requested_auth"])
        self.assertEqual(result["prompt_version"], 2)
        self.assertEqual(result["evaluator_sha256"], evaluation.EVALUATOR_SHA256)
        self.assertEqual(result["prompt_template_sha256"], evaluation.facts.REPORT_PROMPT_SHA256)
        directory = Path(result["evidence_directory"])
        self.assertTrue((directory / "intent.json").exists())
        self.assertEqual(json.loads((directory / "result.json").read_text())["attempt_id"], result["attempt_id"])
        self.assertNotIn('"value":"17"', (directory / "task.md").read_text())
        self.assertIn("STRING containing serialized JSON", (directory / "task.md").read_text())
        self.assertIn("value MUST equal quote character for character", (directory / "task.md").read_text())
        self.assertIn("shortest complete sentence", (directory / "task.md").read_text())
        self.assertEqual(result["prompt_sha256"], evaluation.hashlib.sha256((directory / "task.md").read_bytes()).hexdigest())
        self.assertEqual(sorted(p.name for p in (directory / "workspace").iterdir()), ["billing.txt"])

    def test_launch_failure_is_retained_and_unknown_case_launches_nothing(self):
        result = evaluation.run_case("billing-day", "north", timeout=1)
        self.assertFalse(result["passed"])
        self.assertTrue((Path(result["evidence_directory"]) / "result.json").exists())
        with mock.patch.object(evaluation.subprocess, "Popen") as process:
            with self.assertRaises(ValueError): evaluation.run_case("foreign-task", "north")
            process.assert_not_called()

    def test_malformed_result_shapes_retain_failed_receipt(self):
        frozen, _ = evaluation.corpus()
        case = next(case for case in frozen if case["id"] == "billing-day")
        report = {"outcome": "succeeded", "summary": evaluation.facts.canonical({
            "facts": [{key: claim[key] for key in ("id", "source", "quote", "value")}
                      for claim in case["contract"]["claims"]]}),
            "evidence": ["Fixture"], "changes": [], "blockers": []}
        self.assertTrue(evaluation.facts.evaluate(report, case["contract"], case["sources"])["contract_passed"])
        invalid = [[], None, "text", 7,
                   {"status": "completed", "worker_report": report, "claude_result": [1]}]
        for payload in invalid:
            with self.subTest(payload=payload):
                script = f'''import json,pathlib,sys
root=pathlib.Path(__file__).resolve().parents[1]
run_id=sys.argv[sys.argv.index('--run-id')+1]
r=root/'.runs'/run_id;r.mkdir(parents=True)
(r/'result.json').write_text({json.dumps(payload)!r})
'''
                (self.root / "bin/harness").write_text(script)
                result = evaluation.run_case("billing-day", "north", timeout=1)
                self.assertEqual(result["exit_code"], 0)
                self.assertEqual(result["error"], "ValueError")
                self.assertFalse(result["passed"])
                saved = Path(result["evidence_directory"]) / "result.json"
                self.assertEqual(json.loads(saved.read_text())["error"], "ValueError")

    def test_excessively_nested_result_retains_failed_receipt(self):
        raw = "[" * 2000 + "0" + "]" * 2000
        script = f'''import pathlib,sys
root=pathlib.Path(__file__).resolve().parents[1]
run_id=sys.argv[sys.argv.index('--run-id')+1]
r=root/'.runs'/run_id;r.mkdir(parents=True)
(r/'result.json').write_text({raw!r})
'''
        (self.root / "bin/harness").write_text(script)
        result = evaluation.run_case("billing-day", "north", timeout=1)
        # Python versions differ in whether the parser accepts deep arrays;
        # either parse failure or the outer-object check must retain a failure.
        self.assertIn(result["error"], {"RecursionError", "ValueError"})
        self.assertFalse(result["passed"])
        self.assertTrue((Path(result["evidence_directory"]) / "result.json").exists())

    def invoke(self, *arguments):
        output = io.StringIO()
        with mock.patch.object(sys, "argv", [str(MODULE_PATH), *arguments]), mock.patch("sys.stdout", output):
            result = evaluation.main()
        return result, output.getvalue()

    def test_plan_validates_native_without_credentials_processes_or_files(self):
        before = sorted(self.root.rglob("*"))
        with mock.patch.object(evaluation.subprocess, "Popen") as launch, mock.patch.object(os, "umask") as umask:
            code, output = self.invoke("--plan", "--backend", "claude-native", "--auth", "api",
                                       "--models", "haiku", "claude-sonnet-4-5", "--repeat", "2",
                                       "--case", "billing-day", "--output", str(self.root / "absent"))
        value = json.loads(output)
        self.assertEqual(code, 0)
        self.assertEqual(value["attempts"], 4)
        self.assertEqual(value["model_attempts"], 0)
        self.assertEqual(value["requested_auth"], "api")
        launch.assert_not_called()
        umask.assert_not_called()
        self.assertEqual(sorted(self.root.rglob("*")), before)

    def test_default_matrices_preserve_fcc_and_use_native_alias(self):
        fcc = evaluation.plan()
        native = evaluation.plan(backend="claude-native")
        self.assertEqual(fcc["models"], ["north", "nemotron"])
        self.assertEqual(fcc["attempts"], 72)
        self.assertEqual(native["models"], ["sonnet"])
        self.assertEqual(native["requested_auth"], "subscription")
        self.assertEqual(fcc["cases"], native["cases"])
        self.assertEqual(fcc["corpus_sha256"], native["corpus_sha256"])
        self.assertEqual(fcc["prompt_template_sha256"], native["prompt_template_sha256"])

    def test_invalid_matrix_is_rejected_before_first_launch(self):
        for arguments in (("--models", "north", "not-a-route"),
                          ("--case", "billing-day", "--case", "foreign-case"),
                          ("--backend", "claude-native", "--models", "haiku", "north"),
                          ("--auth", "api"), ("--timeout", "nan")):
            with self.subTest(arguments=arguments), mock.patch.object(evaluation, "run_case") as run:
                with mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit) as error:
                    self.invoke(*arguments)
                self.assertEqual(error.exception.code, 2)
                run.assert_not_called()
        self.assertFalse((self.root / ".state").exists())

    def test_programmatic_plan_rejects_invalid_types_duplicates_and_bounds(self):
        cases = [{"repeat": value} for value in (True, 0, 11, 1.5)]
        cases += [{"timeout": value} for value in (True, 0, 601, float("nan"), float("inf"))]
        cases += [{"models": value} for value in ([], ["north", "north"], ["north", None], "north", [str(n) for n in range(17)])]
        cases += [{"cases": value} for value in ([], ["billing-day", "billing-day"], [None], "billing-day")]
        cases += [{"backend": "unknown"}, {"backend": "claude-native", "auth": "unknown"}]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                evaluation.plan(**kwargs)

    def test_native_and_fcc_commands_pin_selection_and_use_identical_prompt(self):
        # A fixture echoes received flags; no real model or authentication used.
        script = '''import argparse,json,pathlib
p=argparse.ArgumentParser();p.add_argument('run')
for flag in ['profile','only-tools','backend','auth','model','workdir','task-file','timeout','max-turns','run-id']:p.add_argument('--'+flag)
a=p.parse_args();root=pathlib.Path(__file__).resolve().parents[1]
r=root/'.runs'/a.run_id;r.mkdir(parents=True)
(r/'result.json').write_text(json.dumps({'status':'completed','worker_report':None}))
print(json.dumps(vars(a)))
'''
        (self.root / "bin/harness").write_text(script)
        state = self.root / ".state"
        state.mkdir()
        (state / "installation.json").write_text(json.dumps({"schema_version": 1, "backend": "claude-native", "auth": "api"}))
        results = [evaluation.run_case("billing-day", "north", timeout=1),
                   evaluation.run_case("billing-day", "haiku", backend="claude-native", timeout=1),
                   evaluation.run_case("billing-day", "opus", backend="claude-native", auth="api", timeout=1)]
        tasks = []
        for result, expected in zip(results, (("fcc", None), ("claude-native", "subscription"), ("claude-native", "api"))):
            directory = Path(result["evidence_directory"])
            received = json.loads((directory / "stdout.log").read_text())
            self.assertEqual((received["backend"], received["auth"]), expected)
            for record in (result, json.loads((directory / "intent.json").read_text())):
                self.assertEqual((record["requested_backend"], record["requested_auth"]), expected)
            tasks.append((directory / "task.md").read_text())
        self.assertEqual(tasks[0], tasks[1])
        self.assertEqual(tasks[1], tasks[2])

    def test_invalid_direct_run_creates_no_evidence(self):
        for kwargs in ({"backend": "claude-native"}, {"auth": "subscription"}, {"timeout": float("nan")}):
            with self.subTest(kwargs=kwargs), mock.patch.object(evaluation.subprocess, "Popen") as launch:
                with self.assertRaises(ValueError):
                    evaluation.run_case("billing-day", "north", **kwargs)
                launch.assert_not_called()
        self.assertFalse((self.root / ".state").exists())

    def test_cleanup_is_bounded_and_preserves_unreaped_identity(self):
        process = mock.Mock(pid=12345, args=["fixture"], returncode=None, _harness_cleanup_receipt=None)
        def reap(*, timeout):
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 8)
            process.returncode = 0
            return 0
        process.wait.side_effect = reap
        # Resolve trusted cleanup before mocking child creation.
        evaluation.workflow_checks._cleanup()
        with mock.patch.object(evaluation.subprocess, "Popen", return_value=process), \
                mock.patch.object(os, "waitid", return_value=object()) as observe, \
                mock.patch.object(os, "killpg") as kill:
            result = evaluation.run_case("billing-day", "north", timeout=1)
        process.poll.assert_not_called()
        process.wait.assert_called_once()
        self.assertTrue(all(call.args[2] & os.WNOWAIT for call in observe.call_args_list))
        self.assertEqual(kill.call_args_list, [mock.call(12345, signal.SIGTERM), mock.call(12345, signal.SIGKILL)])
        self.assertEqual(result["exit_code"], 0)

    def test_cleanup_timeout_is_a_retained_failure_without_unbounded_wait(self):
        process = mock.Mock(pid=12345, args=["fixture"], returncode=None, _harness_cleanup_receipt=None)
        process.wait.side_effect = subprocess.TimeoutExpired(process.args, 3)
        evaluation.workflow_checks._cleanup()
        with mock.patch.object(evaluation.subprocess, "Popen", return_value=process), \
                mock.patch.object(os, "waitid", return_value=object()), mock.patch.object(os, "killpg"):
            result = evaluation.run_case("billing-day", "north", timeout=1)
        process.wait.assert_called_once()
        self.assertGreater(process.wait.call_args.kwargs["timeout"], 0)
        self.assertLessEqual(process.wait.call_args.kwargs["timeout"], 8)
        self.assertEqual(result["error"], "ValueError")
        self.assertFalse(result["passed"])
        self.assertTrue((Path(result["evidence_directory"]) / "result.json").exists())

    def test_unsignalable_live_child_records_failure_without_unbounded_wait(self):
        process = mock.Mock(pid=12345, args=["fixture"], returncode=None, _harness_cleanup_receipt=None)
        process.wait.side_effect = subprocess.TimeoutExpired(process.args, 8)
        checks = evaluation.workflow_checks
        namespace = checks.runpy.run_path(str(MODULE_PATH.parents[2] / "bin/harness"))
        inspect = mock.Mock(return_value="12345 12345 S\n")
        checks._cleanup.cache_clear()
        self.addCleanup(checks._cleanup.cache_clear)
        with mock.patch.object(checks.runpy, "run_path", return_value=namespace), \
                mock.patch.dict(namespace["terminate_group"].__globals__, inspect_processes=inspect), \
                mock.patch.object(evaluation.subprocess, "Popen", return_value=process), \
                mock.patch.object(os, "waitid", return_value=object()), \
                mock.patch.object(os, "killpg", side_effect=PermissionError):
            result = evaluation.run_case("billing-day", "north", timeout=1)
        process.wait.assert_called_once()
        self.assertGreater(process.wait.call_args.kwargs["timeout"], 0)
        self.assertLessEqual(process.wait.call_args.kwargs["timeout"], 8)
        self.assertGreater(inspect.call_args.kwargs["timeout"], 0)
        self.assertLessEqual(inspect.call_args.kwargs["timeout"], 2)
        self.assertEqual(result["error"], "ValueError")
        self.assertFalse(result["passed"])

    def test_cleanup_adapter_rejects_missing_or_unverified_receipts(self):
        checks = evaluation.workflow_checks
        self.addCleanup(checks._cleanup.cache_clear)
        for receipt in (None, {}, {"cleanup_complete": True},
                        {"cleanup_complete": False, "leader_reaped": True},
                        {"cleanup_complete": True, "leader_reaped": False},
                        {"cleanup_complete": "true", "leader_reaped": True},
                        {"cleanup_complete": True, "leader_reaped": 1}):
            with self.subTest(receipt=receipt):
                checks._cleanup.cache_clear()
                terminate = mock.Mock(return_value=receipt)
                with mock.patch.object(checks.runpy, "run_path", return_value={"terminate_group": terminate}):
                    cleanup = checks._cleanup()
                with self.assertRaisesRegex(ValueError, "^owned_process_cleanup_unverified$"):
                    cleanup(object())
                terminate.assert_called_once()

    @contextmanager
    def cleanup_with_unverified_receipt(self):
        """Actually reap each real child, then inject an unverified receipt."""
        checks = evaluation.workflow_checks
        terminate = checks.runpy.run_path(str(MODULE_PATH.parents[2] / "bin/harness"))["terminate_group"]
        processes = []
        def unverified(process):
            receipt = terminate(process)
            processes.append(process)
            self.assertTrue(receipt["cleanup_complete"])
            self.assertTrue(receipt["leader_reaped"])
            return {**receipt, "cleanup_complete": False}
        checks._cleanup.cache_clear()
        try:
            with mock.patch.object(checks.runpy, "run_path", return_value={"terminate_group": unverified}):
                yield processes
        finally:
            checks._cleanup.cache_clear()

    def test_real_evaluator_rejects_success_when_cleanup_is_unverified(self):
        frozen, _ = evaluation.corpus()
        case = next(item for item in frozen if item["id"] == "billing-day")
        report = {"outcome": "succeeded", "summary": evaluation.facts.canonical({
            "facts": [{key: claim[key] for key in ("id", "source", "quote", "value")}
                      for claim in case["contract"]["claims"]]}),
            "evidence": ["Fixture"], "changes": [], "blockers": []}
        self.assertTrue(evaluation.facts.evaluate(report, case["contract"], case["sources"])["contract_passed"])
        payload = json.dumps({"status": "completed", "worker_report": report})
        (self.root / "bin/harness").write_text(f'''import pathlib,sys
root=pathlib.Path(__file__).resolve().parents[1]
run=root/'.runs'/sys.argv[sys.argv.index('--run-id')+1];run.mkdir(parents=True)
(run/'result.json').write_text({payload!r})
''')
        with self.cleanup_with_unverified_receipt() as processes:
            result = evaluation.run_case("billing-day", "north", timeout=1)
        self.assertEqual(len(processes), 1)
        self.assertEqual(processes[0].returncode, 0)
        self.assertFalse(result["passed"])
        self.assertEqual(result["error"], "ValueError")
        saved = json.loads((Path(result["evidence_directory"]) / "result.json").read_text())
        self.assertFalse(saved["passed"])

    def test_real_workflow_check_rejects_success_when_cleanup_is_unverified(self):
        checks = evaluation.workflow_checks
        with (self.root / "lease").open("wb") as lease, self.cleanup_with_unverified_receipt() as processes:
            with self.assertRaisesRegex(ValueError, "^owned_process_cleanup_unverified$"):
                checks._execute({"argv": [sys.executable, "-c", "print('verified')"]}, self.root,
                                self.root / "workflow.log", 5, 1024, None, lease.fileno())
        self.assertEqual(len(processes), 1)
        self.assertEqual(processes[0].returncode, 0)
        self.assertTrue(processes[0].stdout.closed)

    def test_already_reaped_child_is_never_signalled(self):
        process = mock.Mock(pid=12345, args=["fixture"], returncode=0)
        with mock.patch.object(evaluation.subprocess, "Popen", return_value=process), \
                mock.patch.object(os, "waitid", side_effect=ChildProcessError), mock.patch.object(os, "killpg") as kill:
            result = evaluation.run_case("billing-day", "north", timeout=1)
        kill.assert_not_called()
        process.wait.assert_not_called()
        self.assertEqual(result["error"], "ChildProcessError")
        self.assertFalse(result["passed"])

    def test_wait_deadline_preserves_child_for_cleanup(self):
        process = mock.Mock(pid=12345, args=["fixture"], returncode=None)
        with mock.patch.object(os, "waitid", return_value=None), \
                mock.patch.object(evaluation.time, "monotonic", side_effect=[0, 2]):
            with self.assertRaises(subprocess.TimeoutExpired):
                evaluation.wait_for_exit(process, 1)
        process.wait.assert_not_called()
        process.poll.assert_not_called()

    def test_controller_has_time_to_clean_its_separate_worker_group(self):
        ready, done = self.root / "ready", self.root / "done"
        code = '''import pathlib,signal,subprocess,sys,time
worker=subprocess.Popen([sys.executable,'-c','import time; time.sleep(8)'],start_new_session=True)
def stop(*_):
    time.sleep(3.2)
    worker.kill();worker.wait(timeout=1)
    pathlib.Path(sys.argv[2]).write_text('cleaned')
    raise SystemExit(0)
signal.signal(signal.SIGTERM,stop)
pathlib.Path(sys.argv[1]).write_text('ready')
while True: time.sleep(.05)
'''
        process = subprocess.Popen([sys.executable, "-c", code, str(ready), str(done)], start_new_session=True)
        try:
            deadline = time.monotonic() + 3
            while not ready.exists() and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue(ready.exists())
            evaluation.stop_controller(process)
            self.assertEqual(process.returncode, 0)
            self.assertEqual(done.read_text(), "cleaned")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)

    def test_controller_grace_is_bounded_before_final_owned_cleanup(self):
        process = mock.Mock(pid=12345, args=["fixture"], returncode=None)
        final = mock.Mock()
        with mock.patch.object(os, "waitid", return_value=None), mock.patch.object(os, "kill") as signal_child, \
                mock.patch.object(evaluation, "wait_for_exit", side_effect=subprocess.TimeoutExpired("fixture", 10)) as wait, \
                mock.patch.object(evaluation.workflow_checks, "_cleanup", return_value=final):
            evaluation.stop_controller(process)
        signal_child.assert_called_once_with(process.pid, signal.SIGTERM)
        wait.assert_called_once_with(process, 10)
        final.assert_called_once_with(process)

    def test_interruption_cleans_up_and_retains_receipt(self):
        process = mock.Mock(pid=12345, args=["fixture"], returncode=0)
        cleanup = mock.Mock()
        with mock.patch.object(evaluation.subprocess, "Popen", return_value=process), \
                mock.patch.object(evaluation, "wait_for_exit", side_effect=KeyboardInterrupt), \
                mock.patch.object(evaluation, "stop_controller", cleanup):
            with self.assertRaises(KeyboardInterrupt):
                evaluation.run_case("billing-day", "north", timeout=1)
        cleanup.assert_called_once_with(process)
        receipts = list((self.root / ".state").glob("delivery-evaluations-v3/*/result.json"))
        self.assertEqual(len(receipts), 1)
        self.assertEqual(json.loads(receipts[0].read_text())["error"], "KeyboardInterrupt")

    def test_sigterm_handler_restored_after_attempt_and_validation_error(self):
        previous = signal.signal(signal.SIGTERM, lambda *_: None)
        expected = signal.getsignal(signal.SIGTERM)
        try:
            result = evaluation.run_case("billing-day", "north", timeout=1)
            self.assertEqual(result["sigterm_handling"], "scoped_main_thread")
            self.assertIs(signal.getsignal(signal.SIGTERM), expected)
            with self.assertRaises(ValueError):
                evaluation.run_case("unknown", "north")
            self.assertIs(signal.getsignal(signal.SIGTERM), expected)
        finally:
            signal.signal(signal.SIGTERM, previous)

    def test_non_main_thread_keeps_library_compatibility_and_labels_signal_owner(self):
        results, errors = [], []
        def run():
            try:
                results.append(evaluation.run_case("billing-day", "north", timeout=1))
            except BaseException as error:
                errors.append(error)
        previous = signal.getsignal(signal.SIGTERM)
        thread = threading.Thread(target=run)
        thread.start()
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(results[0]["sigterm_handling"], "caller_owned_non_main_thread")
        self.assertIs(signal.getsignal(signal.SIGTERM), previous)

    def test_sigterm_during_popen_does_not_lose_owned_process(self):
        process = mock.Mock(pid=12345, args=["fixture"], returncode=0)
        def launch(*_args, **_kwargs):
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
            return process
        previous = signal.getsignal(signal.SIGTERM)
        with mock.patch.object(evaluation.subprocess, "Popen", side_effect=launch), \
                mock.patch.object(evaluation, "stop_controller") as cleanup:
            with self.assertRaises(evaluation.EvaluationTerminated):
                evaluation.run_case("billing-day", "north", timeout=1)
        cleanup.assert_called_once_with(process)
        receipt = next((self.root / ".state").glob("delivery-evaluations-v3/*/result.json"))
        saved = json.loads(receipt.read_text())
        self.assertEqual(saved["error"], "SIGTERM")
        self.assertEqual(saved["termination_signal"], signal.SIGTERM)
        self.assertFalse(saved["passed"])
        self.assertIs(signal.getsignal(signal.SIGTERM), previous)

    def test_sigterm_before_launch_retains_intent_without_starting_child(self):
        original = evaluation.write
        def write_and_stop(path, value):
            original(path, value)
            if path.name == "intent.json":
                signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        with mock.patch.object(evaluation, "write", side_effect=write_and_stop), \
                mock.patch.object(evaluation.subprocess, "Popen") as launch:
            with self.assertRaises(evaluation.EvaluationTerminated):
                evaluation.run_case("billing-day", "north", timeout=1)
        launch.assert_not_called()
        receipt = next((self.root / ".state").glob("delivery-evaluations-v3/*/result.json"))
        self.assertEqual(json.loads(receipt.read_text())["error"], "SIGTERM")

    def test_repeated_real_sigterm_cleans_controller_records_attempt_and_stops_matrix(self):
        # No model is used: this fixture marks cooperative cleanup and exits.
        # Its independent safety deadline prevents a leaked fixture on old code.
        fixture = '''import pathlib,signal,sys,time
root=pathlib.Path(__file__).resolve().parents[1]
def stop(*_):
    (root/'stopping').write_text('yes')
    time.sleep(.4)
    (root/'cleaned').write_text('yes')
    raise SystemExit(0)
signal.signal(signal.SIGTERM,stop)
(root/'ready').write_text('yes')
deadline=time.monotonic()+6
while time.monotonic()<deadline: time.sleep(.02)
'''
        (self.root / "bin/harness").write_text(fixture)
        wrapper = '''import importlib.util,pathlib,signal,sys
spec=importlib.util.spec_from_file_location('fixture_evaluator',sys.argv[1])
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
m.ROOT=pathlib.Path(sys.argv[2])
previous=signal.getsignal(signal.SIGTERM)
sys.argv=['evaluate.py','--models','north','nemotron','--repeat','2','--case','billing-day']
code=0
try:
    code=m.main()
except KeyboardInterrupt:
    code=143
finally:
    (m.ROOT/'handler-restored').write_text(str(signal.getsignal(signal.SIGTERM)==previous))
raise SystemExit(code)
'''
        process = subprocess.Popen([sys.executable, "-c", wrapper, str(MODULE_PATH), str(self.root)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        def await_marker(name):
            deadline = time.monotonic() + 4
            while not (self.root / name).exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertTrue((self.root / name).exists(), name)
        try:
            await_marker("ready")
            process.send_signal(signal.SIGTERM)
            await_marker("stopping")
            process.send_signal(signal.SIGTERM)
            self.assertEqual(process.wait(timeout=5), 143)
            self.assertEqual((self.root / "cleaned").read_text(), "yes")
            self.assertEqual((self.root / "handler-restored").read_text(), "True")
            attempts = list((self.root / ".state/delivery-evaluations-v3").iterdir())
            self.assertEqual(len(attempts), 1)
            receipt = json.loads((attempts[0] / "result.json").read_text())
            self.assertEqual(receipt["error"], "SIGTERM")
            self.assertEqual(receipt["termination_signal"], signal.SIGTERM)
            self.assertFalse(receipt["passed"])
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)
