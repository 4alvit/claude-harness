"""Controller policy and conserved-attempt tests; no provider or project runs."""
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import harness_retry as retry
import liveness_store


class RetryTests(unittest.TestCase):
    def selection(self):
        # Match the actual policy shape: capacity lives in the verified lease,
        # never in the immutable reference returned as temporary_runtime.
        return {"fcc_model": "custom_fixture/model", "temporary_runtime": {
            "lease_id": "a" * 32, "config_path": "/synthetic/leases.json",
            "lease_sha256": "b" * 64, "provider": "ollama_cloud", "model_id": "model",
            "expires_at": "2099-10-22T23:59:00Z", "effective_cutoff": "2099-10-22T23:58:00Z"}}

    def result(self):
        return {"status": "timeout", "worker_report": None,
                "liveness": {"timeout_reason": "output_idle_timeout"},
                "cleanup": {"owned_group_stopped": True}}

    def test_only_verified_local_closure_and_readonly_timeout_are_eligible(self):
        result = self.result()
        status = {"status": "timeout"}
        activity = {"sealed": True, "all_closed": True}
        self.assertTrue(retry.eligible(result, status, activity, tool_names=retry.EVIDENCE)[0])
        for changed in (
                {"worker_report": {}}, {"status": "failed"}, {"cleanup": {}},
                {"liveness": {"timeout_reason": "wall_clock"}}):
            with self.subTest(changed=changed):
                self.assertFalse(retry.eligible({**result, **changed}, status, activity)[0])
        for activity in ({"sealed": False, "all_closed": True},
                         {"sealed": True, "all_closed": False}):
            self.assertFalse(retry.eligible(result, status, activity)[0])
        self.assertFalse(retry.eligible(result, status, {"sealed": True, "all_closed": True},
                                       tool_names=("Bash",))[0])
        self.assertFalse(retry.eligible(result, status, {"sealed": True, "all_closed": True},
                                       report_exists=True)[0])

    def test_invalid_report_or_evidence_never_allows_retry(self):
        result = self.result()
        activity = {"sealed": True, "all_closed": True}
        for field, value in (("report_error", "INVALID_RECORD"), ("report_error", ""),
                             ("evidence_verification", {"status": "invalid"}),
                             ("evidence_verification", {"status": "verified"}),
                             ("evidence_verification", []), ("evidence_verification", "verified")):
            for target in ("result", "status"):
                with self.subTest(field=field, value=value, target=target):
                    candidate, status = result.copy(), {"status": "timeout"}
                    (candidate if target == "result" else status)[field] = value
                    self.assertEqual(retry.eligible(candidate, status, activity),
                                     (False, "invalid_report_or_evidence"))
        # Use the exact inspection invoked by runner.finish for a timeout with
        # no worker report, preserving its actual invalid-receipt schema.
        import run_reports
        with tempfile.TemporaryDirectory() as temporary:
            run = Path(temporary).resolve()
            artifacts = run / "artifacts"
            artifacts.mkdir()
            # Establish that the canonical run is readable before corrupting
            # receipt storage; .evidence is the separate source snapshot store.
            self.assertEqual(run_reports.verify_evidence_report(run, None, required=True)["status"],
                             "unavailable")
            (artifacts / run_reports.evidence_receipts.RECEIPT_DIRECTORY).write_text("not a receipt directory")
            verification = run_reports.verify_evidence_report(run, None, required=True)
            self.assertEqual(verification["status"], "invalid")
            self.assertEqual(retry.eligible({**result, "evidence_verification": verification},
                                           {"status": "timeout"}, activity),
                             (False, "invalid_report_or_evidence"))

    def test_source_pin_detects_content_changes_and_rejects_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            (root / "x").write_text("before")
            before = retry.source_snapshot(root)
            (root / "x").write_text("after")
            self.assertNotEqual(before, retry.source_snapshot(root))
            (root / "alias").symlink_to(root / "x")
            with self.assertRaises(OSError):
                retry.source_snapshot(root)

    def test_completion_preserves_drain_reserve_and_finalizes_nested_state(self):
        for mode in ("deadline_closed", "deadline_open", "record_missing", "cancel_closed", "clock_rollback",
                     "nonterminal_receipt", "missing_status", "list_status", "dict_status",
                     "cleanup_incomplete", "cleanup_null", "cleanup_string", "legacy_cleanup"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                source = root / "source"
                source.mkdir()
                (source / "sample").write_text("synthetic source")
                task = root / "task.md"
                task.write_text("Review the synthetic source")
                selection = self.selection()
                clock, processes, commands, waits, originals = [0.0], [], [], [], {}

                def prepare(_root, _run, _nonce, destination, **_):
                    destination.mkdir()
                    (destination / "task.md").write_text("Summarize retained synthetic evidence")
                    return {"synthetic": True}

                def launch(command, **_):
                    commands.append(command)
                    run_id = command[command.index("--run-id") + 1]
                    binding = retry.read(Path(command[command.index("--liveness-binding-file") + 1]))
                    run = root / ".runs" / run_id
                    run.mkdir(parents=True)
                    liveness_store.prepare_run(run, run_id, binding["nonce"],
                        binding["controller_binding"], model=selection["fcc_model"], root=root)
                    liveness_store.seal_run(run_id, binding["nonce"], root=root)
                    completion = "--report-only" in command
                    status = {"run_id": run_id, "model": selection["fcc_model"],
                              "status": "running" if completion else "timeout"}
                    retry.write(run / "status.json", status)
                    (run / "stdout.jsonl").write_text("")
                    if not completion:
                        retry.write(run / "result.json", {**self.result(), **status})
                        originals.update({run / name: (run / name).read_bytes()
                                          for name in ("status.json", "result.json", "stdout.jsonl")})
                    process = mock.Mock(pid=12345 + len(commands), returncode=None if completion else 124)
                    process.poll.side_effect = lambda: process.returncode
                    calls = [0]

                    def wait(timeout):
                        calls[0] += 1
                        waits.append((completion, calls[0], clock[0], timeout))
                        if not completion:
                            clock[0] = 55.0  # 100 total - 15 cleanup - 30 reporting.
                            return process.returncode
                        if calls[0] == 1:
                            if mode == "record_missing":
                                clock[0] += 1
                                process.returncode = 0
                                return 0
                            if mode == "cancel_closed":
                                clock[0] += 1
                                raise KeyboardInterrupt
                            clock[0] += timeout
                            raise retry.subprocess.TimeoutExpired(command, timeout)
                        if mode == "deadline_open":
                            clock[0] += timeout
                            raise retry.subprocess.TimeoutExpired(command, timeout)
                        # A real runner's owned cleanup is covered separately;
                        # model its bounded final receipt, not model success.
                        clock[0] += min(8, timeout)
                        process.returncode = 1
                        result = {**status, "status": "failed", "worker_report": None,
                                  "cleanup": {"owned_group_stopped": True, "cleanup_complete": True}}
                        if mode == "nonterminal_receipt":
                            result["status"] = "running"
                        elif mode == "missing_status":
                            result.pop("status")
                        elif mode == "list_status":
                            result["status"] = ["failed"]
                        elif mode == "dict_status":
                            result["status"] = {"state": "failed"}
                        elif mode == "cleanup_incomplete":
                            result["cleanup"]["cleanup_complete"] = False
                        elif mode == "cleanup_null":
                            result["cleanup"]["cleanup_complete"] = None
                        elif mode == "cleanup_string":
                            result["cleanup"]["cleanup_complete"] = "true"
                        elif mode == "legacy_cleanup":
                            result["cleanup"].pop("cleanup_complete")
                        retry.write(run / "result.json", result)
                        retry.write(run / "status.json", result)
                        return 1

                    process.wait.side_effect = wait
                    processes.append(process)
                    return process

                argv = ["--task-file", str(task), "--workdir", str(source), "--model", "temporary:fixture",
                        "--first-output-timeout", "10", "--idle-output-timeout", "10",
                        "--timeout", "100", "--attempt-timeout", "60", "--report-reserve-timeout", "30",
                        "--max-retries", "0", "--retry-id", "completion-drain"]
                wall = lambda: 1000 + (0 if mode == "clock_rollback" and len(commands) > 1 else clock[0])
                with mock.patch.object(retry, "runtime_snapshot", return_value={"fixture": "hash"}), \
                     mock.patch.object(retry.model_policy, "select_model", return_value=selection), \
                     mock.patch.object(retry.model_policy.temporary, "verify_binding",
                                       return_value={"context_length": 1000, "max_completion_tokens": 100}), \
                     mock.patch.object(retry.report_completion, "prepare", side_effect=prepare), \
                     mock.patch.object(retry.report_completion, "recheck"), \
                     mock.patch.object(retry.report_completion, "record", side_effect=FileNotFoundError("synthetic missing result")), \
                     mock.patch.object(retry.subprocess, "Popen", side_effect=launch), \
                     mock.patch.object(retry.time, "time", side_effect=wall), \
                     mock.patch.object(retry.time, "monotonic", side_effect=lambda: clock[0]), \
                     redirect_stdout(io.StringIO()):
                    if mode == "cancel_closed":
                        self.assertEqual(retry.main(argv, root=root), 130)
                    else:
                        with self.assertRaises((ValueError, FileNotFoundError)):
                            retry.main(argv, root=root)
                state = retry.read(root / ".state/retries/completion-drain/controller.json")
                self.assertEqual(len(commands), 2)
                closed = mode in {"deadline_closed", "cancel_closed", "clock_rollback", "legacy_cleanup"}
                self.assertEqual(state["completion"]["state"], "finished" if closed else "uncertain")
                self.assertEqual(state["attempts"][-1]["state"], "finished" if closed else "uncertain")
                self.assertEqual(state["completion"]["local_closure_verified"], closed)
                self.assertFalse(state["independently_accepted"])
                self.assertLessEqual(clock[0], 100)
                self.assertEqual(originals, {path: path.read_bytes() for path in originals})
                if mode == "record_missing":
                    self.assertEqual(state["stop_reason"], "completion_finalization_unverified")
                    processes[-1].terminate.assert_not_called()
                else:
                    processes[-1].terminate.assert_called_once()
                    if mode != "cancel_closed":
                        self.assertEqual(state["stop_reason"], "completion_runner_closure_deadline")
                        completion_wait = next(item for item in waits if item[0])
                        self.assertGreaterEqual(100 - completion_wait[2] - completion_wait[3],
                                                retry.RUNNER_CLEANUP_SECONDS)

    def test_failed_runner_cleanup_reports_ownership_uncertainty_without_retry(self):
        for complete in (False, None, "true", 1):
            for stopped in (False, True):
                with self.subTest(cleanup_complete=complete, owned_group_stopped=stopped):
                    result = {**self.result(), "status": "failed",
                              "cleanup": {"cleanup_complete": complete, "owned_group_stopped": stopped}}
                    self.assertEqual(retry.eligible(result, {"status": "failed"}, {"sealed": True, "all_closed": True}),
                                     (False, "worker_group_closure_unverified"))

    def test_two_fresh_attempts_share_deadline_and_finite_budget(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            source = root / "source"
            source.mkdir()
            (source / "readme").write_text("sample")
            task = root / "task.txt"
            task.write_text("Read the sample.")
            commands = []
            selection = self.selection()

            def launch(command, **options):
                commands.append(command)
                run_id = command[command.index("--run-id") + 1]
                binding = json.loads(Path(command[command.index("--liveness-binding-file") + 1]).read_text())
                directory = root / ".runs" / run_id
                directory.mkdir(parents=True)
                liveness_store.prepare_run(directory, run_id, binding["nonce"],
                    binding["controller_binding"], model=selection["fcc_model"], root=root)
                liveness_store.seal_run(run_id, binding["nonce"], root=root)
                first = len(commands) == 1
                result = self.result() if first else {"status": "completed", "worker_report": {"outcome": "succeeded"}}
                result.update(run_id=run_id, model=selection["fcc_model"])
                retry.write(directory / "result.json", result)
                retry.write(directory / "status.json", {"run_id": run_id, "status": result["status"],
                                                        "model": selection["fcc_model"]})
                (directory / "stdout.jsonl").write_text("")
                process = mock.Mock()
                process.pid = 12345
                process.returncode = 124 if first else 0
                process.wait.return_value = process.returncode
                return process

            args = ["--task-file", str(task), "--workdir", str(source), "--model", "temporary:fixture",
                    "--first-output-timeout", "10", "--idle-output-timeout", "10",
                    "--max-retries", "1", "--max-turns", "20", "--retry-id", "fixture"]
            with mock.patch.object(retry, "runtime_snapshot", return_value={"fixture": "hash"}), \
                 mock.patch.object(retry.model_policy, "select_model", return_value=selection), \
                 mock.patch.object(retry.model_policy.temporary, "verify_binding",
                                   return_value={"context_length": 1000, "max_completion_tokens": 100}), \
                 mock.patch.object(retry.subprocess, "Popen", side_effect=launch), \
                 mock.patch.object(retry.time, "sleep"), redirect_stdout(io.StringIO()):
                self.assertEqual(retry.main(args, root=root), 0)
                with self.assertRaises(FileExistsError):
                    retry.main(args, root=root)
            self.assertEqual(len(commands), 2)
            self.assertNotEqual(commands[0][commands[0].index("--run-id") + 1],
                                commands[1][commands[1].index("--run-id") + 1])
            self.assertAlmostEqual(float(commands[0][commands[0].index("--deadline") + 1]),
                                   float(commands[1][commands[1].index("--deadline") + 1]), places=2)
            for command in commands:
                self.assertEqual(command[command.index("--max-turns") + 1], "10")
            state = retry.read(root / ".state/retries/fixture/controller.json")
            self.assertEqual(state["attempts"][1]["parent_run_id"], state["attempts"][0]["run_id"])
            self.assertEqual(state["budget"]["limits"]["dispatches"], 20)

    def test_mutating_tool_is_rejected_before_state_creation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(ValueError, "exact rooted evidence"):
                retry.main(["--task-file", str(root / "missing"), "--workdir", str(root),
                    "--model", "x", "--only-tools", "Read",
                    "--first-output-timeout", "1", "--idle-output-timeout", "1"], root=root)

    def test_transcript_rejects_oversized_lines_and_scalar_events(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "stdout.jsonl"
            for raw in (b'"' + b"x" * (2 * 1024 * 1024) + b'"\n', b"null\n"):
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    retry.transcript_tools(path)

    def test_delegated_worker_cannot_spawn_controller(self):
        with mock.patch.dict(os.environ, {"HARNESS_RUN_DIR": "/fixture"}):
            with self.assertRaisesRegex(ValueError, "Delegated workers"):
                retry.main(["--task-file", "unused", "--workdir", "unused", "--model", "unused",
                            "--first-output-timeout", "1", "--idle-output-timeout", "1"])

    def test_source_limit_is_separate_from_large_runtime_binary(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "binary"
            with path.open("wb") as stream:
                stream.truncate(retry.MAX_SOURCE_BYTES + 1)
            with self.assertRaises(ValueError):
                retry.digest_file(path)
            self.assertEqual(retry.digest_file(path, limit=512 * 1024 * 1024)[1],
                             retry.MAX_SOURCE_BYTES + 1)

    def test_real_policy_binding_prepares_capacity_without_launching(self):
        policy = retry.model_policy.temporary
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            source = root / "source"
            source.mkdir()
            (source / "sample.py").write_text("value = 1\n")
            task = root / "task.txt"
            task.write_text("Read sample.py.")
            config = root / "private/leases.json"
            with mock.patch.dict(os.environ, {policy.CONFIG_ENV: str(config)}), \
                 mock.patch.object(policy.time, "time", return_value=1792454400), \
                 mock.patch.object(policy, "ollama_catalog", return_value={
                     "source": policy.OLLAMA_CATALOG, "fresh": True, "pricing_verified": False}), \
                 mock.patch.object(retry, "runtime_snapshot", return_value={"fixture": "hash"}), \
                 mock.patch.object(retry.subprocess, "Popen", side_effect=OSError("synthetic launch stop")) as launch:
                registration = policy.enable_ollama(["evidence"], capacity_preset="reasoning")
                selection = retry.model_policy.select_model(registration["selector"], "evidence")
                self.assertNotIn("context_length", selection["temporary_runtime"])
                self.assertNotIn("max_completion_tokens", selection["temporary_runtime"])
                with self.assertRaisesRegex(OSError, "synthetic launch stop"):
                    retry.main(["--task-file", str(task), "--workdir", str(source),
                                "--model", registration["selector"], "--retry-id", "actual-binding",
                                "--first-output-timeout", "300", "--idle-output-timeout", "300"], root=root)
                launch.assert_called_once()
                state = retry.read(root / ".state/retries/actual-binding/controller.json")
                self.assertEqual(state["lease"], selection["temporary_runtime"])
                self.assertEqual(state["capacity"], {"context_length": 131072, "max_completion_tokens": 8192})
                binding = retry.read(root / ".state/retries/actual-binding/binding.json")["controller_binding"]
                budget = liveness_store.budget_snapshot(binding, root=root)
                self.assertEqual(budget["limits"]["input_tokens_per_dispatch"], 131072)
                self.assertEqual(budget["limits"]["output_tokens_per_dispatch"], 8192)
                self.assertEqual(state["state"], "uncertain")
                self.assertEqual(len(state["attempts"]), 1)

    def test_late_report_wrong_identity_and_sigterm_never_start_second_child(self):
        for mode in ("late_report", "wrong_identity", "sigterm", "clock_rollback"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                source = root / "source"
                source.mkdir()
                (source / "readme").write_text("sample")
                task = root / "task.txt"
                task.write_text("Read the sample.")
                commands, processes = [], []
                selection = self.selection()

                def launch(command, **options):
                    commands.append(command)
                    run_id = command[command.index("--run-id") + 1]
                    binding = retry.read(Path(command[command.index("--liveness-binding-file") + 1]))
                    directory = root / ".runs" / run_id
                    directory.mkdir(parents=True)
                    liveness_store.prepare_run(directory, run_id, binding["nonce"],
                        binding["controller_binding"], model=selection["fcc_model"], root=root)
                    liveness_store.seal_run(run_id, binding["nonce"], root=root)
                    result = {**self.result(), "run_id": run_id, "model": selection["fcc_model"]}
                    if mode == "wrong_identity":
                        result["run_id"] = "wrong"
                    retry.write(directory / "result.json", result)
                    retry.write(directory / "status.json",
                                {"run_id": run_id, "status": "timeout", "model": selection["fcc_model"]})
                    (directory / "stdout.jsonl").write_text("")
                    process = mock.Mock(pid=12345, returncode=124)
                    process.poll.return_value = None
                    process.wait.return_value = 124
                    if mode == "sigterm":
                        def interrupt(**_):
                            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
                        calls = [0]
                        def wait(**_):
                            calls[0] += 1
                            if calls[0] == 1:
                                interrupt()
                            return 124
                        process.wait.side_effect = wait
                    processes.append(process)
                    if mode == "clock_rollback":
                        retry.time.time.return_value = 0
                        process.wait.side_effect = lambda timeout: (
                            self.assertLessEqual(timeout, 1200) or 124)
                    self.assertEqual(options["env"]["HARNESS_REPORTING_PYTHON"], options["env"]["FCC_PYTHON"])
                    self.assertNotIn("PYTHONPATH", options["env"])
                    return process

                def cooldown(_):
                    if mode == "late_report":
                        directory = next((root / ".runs").iterdir())
                        retry.write(directory / "worker-report.json", {"late": True})

                args = ["--task-file", str(task), "--workdir", str(source), "--model", "temporary:fixture",
                        "--first-output-timeout", "10", "--idle-output-timeout", "10",
                        "--max-retries", "1", "--retry-id", "fixture"]
                with mock.patch.object(retry, "runtime_snapshot", return_value={"fixture": "hash"}), \
                     mock.patch.object(retry.model_policy, "select_model", return_value=selection), \
                     mock.patch.object(retry.model_policy.temporary, "verify_binding",
                                       return_value={"context_length": 1000, "max_completion_tokens": 100}), \
                     mock.patch.object(retry.subprocess, "Popen", side_effect=launch), \
                     mock.patch.object(retry.time, "sleep", side_effect=cooldown), \
                     mock.patch.object(retry.time, "time", return_value=1_000_000), redirect_stdout(io.StringIO()):
                    if mode in {"late_report", "clock_rollback", "sigterm"}:
                        self.assertEqual(retry.main(args, root=root), 2)
                    else:
                        with self.assertRaises((ValueError, KeyboardInterrupt)):
                            retry.main(args, root=root)
                self.assertEqual(len(commands), 2 if mode == "clock_rollback" else 1)
                state = retry.read(root / ".state/retries/fixture/controller.json")
                self.assertEqual(state["state"], "stopped" if mode in {"late_report", "clock_rollback"} else "uncertain")
                if mode == "sigterm":
                    processes[0].terminate.assert_called_once()
                self.assertLessEqual(float(commands[0][commands[0].index("--deadline") + 1]),
                                     state["deadline"] - retry.CLEANUP_RESERVE_SECONDS)

    def test_attempt_timeout_requires_exact_runner_receipt_and_measured_elapsed(self):
        record = {"deadline_kind": "attempt", "returncode": 124, "timeout_seconds": 60,
                  "deadline": 1060, "elapsed_seconds": 60.2}
        status = {"exit_code": 124, "timeout_seconds": 60, "worker_timeout_seconds": 58,
                  "dispatch_deadline": 1060, "liveness": {"timeout_reason": "wall_clock"}}
        self.assertTrue(retry.observed_attempt_timeout(status, record, remaining=100))
        self.assertFalse(retry.observed_attempt_timeout(status, record, remaining=0))
        for changed in ({"deadline_kind": "total"}, {"elapsed_seconds": 59}, {"returncode": 0},
                        {"deadline": 1100}, {"timeout_seconds": 50}):
            with self.subTest(changed=changed):
                self.assertFalse(retry.observed_attempt_timeout(status, {**record, **changed}, remaining=100))
        for changed in ({"exit_code": 0}, {"worker_timeout_seconds": None}, {"worker_timeout_seconds": float("nan")},
                        {"worker_timeout_seconds": True}, {"worker_timeout_seconds": 61},
                        {"liveness": None}, {"liveness": {"timeout_reason": "output_idle_timeout"}}):
            with self.subTest(changed=changed):
                self.assertFalse(retry.observed_attempt_timeout({**status, **changed}, record, remaining=100))
        activity = {"sealed": True, "all_closed": True}
        wall = {**self.result(), "liveness": {"timeout_reason": "wall_clock"}}
        self.assertFalse(retry.eligible(wall, status, activity)[0])
        self.assertTrue(retry.eligible(wall, {**status, "status": "timeout"}, activity, allow_wall_clock=True)[0])
        for kwargs in ({"report_exists": True}, {"tool_names": ("Write",)}):
            self.assertFalse(retry.eligible(wall, {**status, "status": "timeout"}, activity,
                                           allow_wall_clock=True, **kwargs)[0])

    def exercise_real_children(self, root, *, mode="complete_fourth", extra=(), cooldown=None):
        """Run real local child processes and durable ledgers, never an API call.

        The fixture acts as the runner; real worker-group teardown is separately
        covered by test_runner_liveness. Its streaming receipt records thinking
        without claiming semantic task progress.
        """
        source = root / "source"
        source.mkdir()
        (source / "readme").write_text("sample")
        task = root / "task.txt"
        task.write_text("Read the sample.")
        (root / "bin").mkdir()
        script = textwrap.dedent('''\
            import json, pathlib, signal, sys, time
            sys.path.insert(0, LIBRARY)
            import harness_retry as retry
            import liveness_store as ledger
            root = pathlib.Path(__file__).resolve().parent.parent
            def option(name): return sys.argv[sys.argv.index(name) + 1]
            run_id = option('--run-id')
            run = root / '.runs' / run_id
            run.mkdir(parents=True)
            binding = retry.read(pathlib.Path(option('--liveness-binding-file')))
            ledger.prepare_run(run, run_id, binding['nonce'], binding['controller_binding'],
                               model=option('--model'), root=root)
            activity = ledger.open_request_activity(run_id, binding['nonce'], 'fixture-request', root=root)
            stamp = time.monotonic()
            activity.write({'stage': 'streaming', 'first_output_monotonic': stamp,
                            'last_output_monotonic': stamp, 'thinking_events': 1})
            limit = float(option('--timeout'))
            deadline = float(option('--deadline'))
            count = len(list((root / '.runs').iterdir()))
            wall = MODE not in ('complete_fourth', 'delayed_stream') or count < 4
            cancelled = False
            def stop(*_): raise KeyboardInterrupt()
            if MODE == 'cancel':
                signal.signal(signal.SIGTERM, stop)
            try:
                if MODE == 'cancel':
                    (root / 'cancel-ready').write_text('ready')
                if wall: time.sleep(limit)
            except KeyboardInterrupt:
                cancelled = True
            stamp = time.monotonic()
            pending = MODE == 'delayed_stream' and wall
            activity.write({'stage': 'streaming' if pending else 'closed', 'last_output_monotonic': stamp,
                            'thinking_events': 2, 'terminal': not pending,
                            'local_stream_closed': not pending and MODE != 'open_stream'})
            ledger.seal_run(run_id, binding['nonce'], root=root)
            status = {'run_id': run_id, 'model': option('--model'),
                      'status': 'timeout' if wall else 'completed', 'exit_code': 124 if wall else 0,
                      'timeout_seconds': limit, 'dispatch_deadline': deadline,
                      'worker_timeout_seconds': limit,
                      'cleanup': {'owned_group_stopped': MODE != 'open_group'},
                      'liveness': {'timeout_reason': 'wall_clock'} if wall else {}}
            result = dict(status, worker_report=None if wall else {'outcome': 'succeeded'})
            if cancelled:
                status.update(status='cancelled', exit_code=130)
                result.update(status='cancelled', exit_code=130)
            if MODE == 'bad_receipt': status['timeout_seconds'] += 1
            retry.write(run / 'status.json', status)
            retry.write(run / 'result.json', result)
            tool = {'type': 'assistant', 'message': {'content': [{'type': 'tool_use', 'name': 'Write'}]}}
            (run / 'stdout.jsonl').write_text(json.dumps(tool) + '\\n' if MODE == 'unknown_tool' else '')
            sys.exit(status['exit_code'])
            ''').replace('LIBRARY', repr(str(Path(retry.__file__).parent))).replace('MODE', repr(mode))
        (root / "bin/harness").write_text(script)
        args = ["--task-file", str(task), "--workdir", str(source), "--model", "temporary:fixture",
                "--first-output-timeout", "10", "--idle-output-timeout", "10",
                "--timeout", "30", "--attempt-timeout", "0.12", "--max-retries", "3",
                "--max-turns", "20", "--retry-id", "fixture", *extra]
        if mode == "cancel":
            return self.exercise_active_child_cancellation(root, args)
        sleeps = []
        real_sleep = retry.time.sleep
        def backoff(delay):
            state = retry.read(root / ".state/retries/fixture/controller.json")
            if state["state"] != "backoff":
                if mode == "delayed_stream" and state["state"] == "closing":
                    run_id = state["attempts"][-1]["run_id"]
                    binding = retry.read(root / ".state/retries/fixture/binding.json")
                    snapshot = liveness_store.snapshot(run_id, binding["nonce"], root=root)
                    activity = liveness_store.RequestActivity(run_id, binding["nonce"], "fixture-request", root,
                                                              snapshot["requests"][0]["admitted_monotonic"])
                    activity.write({"stage": "closed", "terminal": True, "local_stream_closed": True})
                return real_sleep(delay)
            sleeps.append((delay, state))
            if cooldown:
                cooldown(root)
        with mock.patch.object(retry, "runtime_snapshot", return_value={"fixture": "hash"}), \
             mock.patch.object(retry.model_policy, "select_model", return_value=self.selection()), \
             mock.patch.object(retry.model_policy.temporary, "verify_binding",
                               return_value={"context_length": 1000, "max_completion_tokens": 100}), \
             mock.patch.object(retry.time, "sleep", side_effect=backoff), redirect_stdout(io.StringIO()):
            code = retry.main(args, root=root)
        state = retry.read(root / ".state/retries/fixture/controller.json")
        commands = [retry.read(path)["argv"] for path in sorted((root / ".state/retries/fixture").glob("*-command.json"))]
        return code, state, commands, sleeps

    def exercise_active_child_cancellation(self, root, args):
        """Signal an isolated controller only after it owns a ready child."""
        controller_script = textwrap.dedent('''\
            import json, pathlib, sys
            sys.path.insert(0, LIBRARY)
            import harness_retry as retry
            selection = json.loads(SELECTION)
            retry.runtime_snapshot = lambda *args, **kwargs: {"fixture": "hash"}
            retry.model_policy.select_model = lambda *args, **kwargs: selection
            retry.model_policy.temporary.verify_binding = lambda *args, **kwargs: {
                "context_length": 1000, "max_completion_tokens": 100}
            code = retry.main(json.loads(sys.argv[1]), root=pathlib.Path(sys.argv[2]))
            sys.exit(code)
            ''').replace("LIBRARY", repr(str(Path(retry.__file__).parent))).replace(
                "SELECTION", repr(json.dumps(self.selection())))
        controller_path = root / "controller-fixture.py"
        controller_path.write_text(controller_script)
        process = subprocess.Popen([sys.executable, str(controller_path), json.dumps(args), str(root)],
                                   cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        sent = False
        deadline = time.monotonic() + 12
        try:
            while time.monotonic() < deadline and process.poll() is None:
                if (root / "cancel-ready").exists():
                    try:
                        state = retry.read(root / ".state/retries/fixture/controller.json")
                    except (OSError, ValueError):
                        state = {}
                    attempts = state.get("attempts", [])
                    if (state.get("state") == "running" and attempts
                            and attempts[-1].get("state") == "started"
                            and isinstance(attempts[-1].get("launcher_pid"), int)):
                        os.kill(process.pid, signal.SIGTERM)
                        sent = True
                        break
                time.sleep(0.01)
            output, _ = process.communicate(timeout=20)
            if not sent:
                raise AssertionError("controller never published a started child after readiness: " + output[-2000:])
        finally:
            if process.poll() is None:
                try:
                    state = retry.read(root / ".state/retries/fixture/controller.json")
                    pid = state.get("attempts", [{}])[-1].get("launcher_pid")
                    if isinstance(pid, int) and pid > 0 and os.getpgid(pid) == pid:
                        os.killpg(pid, signal.SIGTERM)
                except (OSError, ValueError, IndexError, AttributeError):
                    pass
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        state = retry.read(root / ".state/retries/fixture/controller.json")
        commands = [retry.read(path)["argv"] for path in sorted((root / ".state/retries/fixture").glob("*-command.json"))]
        return process.returncode, state, commands, []

    def test_four_real_child_attempts_preserve_deadline_budget_and_route(self):
        with tempfile.TemporaryDirectory() as temporary:
            code, state, commands, sleeps = self.exercise_real_children(Path(temporary).resolve())
        self.assertEqual(code, 0)
        self.assertEqual(state["state"], "completed")
        self.assertEqual(len(commands), 4)
        self.assertEqual(len(sleeps), 3)
        self.assertEqual(state["budget"]["used"]["dispatches"], 4)
        self.assertEqual(state["budget"]["limits"]["dispatches"], 20)
        self.assertEqual(state["budget"]["used"]["reserved_tokens"], 4400)
        self.assertEqual(state["last_timeout_reason"], "wall_clock")
        self.assertFalse(state["independently_accepted"])
        self.assertIsNone(state["next_retry_at"])
        for number, (command, attempt) in enumerate(zip(commands, state["attempts"]), 1):
            self.assertEqual(attempt["attempt_number"], number)
            self.assertEqual(attempt["deadline_kind"], "attempt")
            self.assertEqual(command[command.index("--timeout") + 1], "0.12")
            self.assertEqual(command[command.index("--max-turns") + 1], "5")
            self.assertEqual(command[command.index("--model") + 1], "custom_fixture/model")
            self.assertLess(attempt["deadline"], state["worker_deadline"])
            if number < 4:
                self.assertTrue(attempt["attempt_timeout_verified"])
                self.assertTrue(attempt["retry_eligible"])
        for delay, waiting in sleeps:
            self.assertEqual(waiting["phase"], "backoff")
            self.assertEqual(waiting["backoff_seconds"], delay)
            self.assertGreater(waiting["next_retry_at"], waiting["updated_at"])

    def test_failed_closure_receipt_scope_or_budget_never_replays_real_child(self):
        cases = (("open_stream", (), "local_stream_closure_unverified"),
                 ("open_group", (), "worker_group_closure_unverified"),
                 ("unknown_tool", (), "unexpected_tool"),
                 ("bad_receipt", (), "attempt_timeout_unverified"),
                 ("timeout", ("--max-dispatches", "1"), "shared_budget_exhausted:dispatches"),
                 ("timeout", ("--timeout", "15.4", "--attempt-timeout", "1"), "total_deadline"))
        for mode, extra, reason in cases:
            with self.subTest(mode=mode, extra=extra), tempfile.TemporaryDirectory() as temporary:
                code, state, commands, _ = self.exercise_real_children(Path(temporary).resolve(), mode=mode, extra=extra)
                self.assertEqual(code, 2)
                self.assertEqual(len(commands), 1)
                self.assertEqual(state["stop_reason"], reason)

    def test_backoff_cancellation_has_verified_local_closure(self):
        def cancel(_):
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
        with tempfile.TemporaryDirectory() as temporary:
            code, state, commands, _ = self.exercise_real_children(Path(temporary).resolve(), cooldown=cancel)
        self.assertEqual(code, 130)
        self.assertEqual(len(commands), 1)
        self.assertEqual(state["state"], "cancelled")
        self.assertTrue(state["local_closure_verified"])

    def test_active_child_signal_cancellation_has_verified_closure(self):
        with tempfile.TemporaryDirectory() as temporary:
            code, state, commands, _ = self.exercise_real_children(Path(temporary).resolve(), mode="cancel",
                                                                  extra=("--attempt-timeout", "10"))
        self.assertEqual(code, 130)
        self.assertEqual(len(commands), 1)
        self.assertEqual(state["state"], "cancelled")
        self.assertEqual(state["attempts"][0]["status"], "cancelled")
        self.assertTrue(state["local_closure_verified"])
        self.assertGreaterEqual(state["finished_at"], state["started_at"])

    def test_mutated_source_or_receipt_during_backoff_never_replays(self):
        for kind in ("source", "receipt"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                def mutate(root):
                    target = root / "source/readme" if kind == "source" else next((root / ".runs").glob("*/stdout.jsonl"))
                    target.write_text("changed\n")
                if kind == "source":
                    with self.assertRaisesRegex(ValueError, "Frozen retry inputs changed"):
                        self.exercise_real_children(root, cooldown=mutate)
                    state = retry.read(root / ".state/retries/fixture/controller.json")
                    self.assertEqual(state["stop_reason"], "frozen_inputs_changed")
                else:
                    code, state, _, _ = self.exercise_real_children(root, cooldown=mutate)
                    self.assertEqual(code, 2)
                    self.assertEqual(state["stop_reason"], "prior_attempt_changed_during_backoff")
                self.assertEqual(len(state["attempts"]), 1)

    def test_late_proxy_ack_allows_real_retry_without_rewriting_runner_receipts(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            code, state, commands, _ = self.exercise_real_children(root, mode="delayed_stream")
            self.assertEqual(code, 0)
            self.assertEqual(len(commands), 4)
            for attempt in state["attempts"][:3]:
                receipt = attempt["closure_reconciliation"]
                self.assertTrue(receipt["all_closed"])
                self.assertGreater(receipt["final_sequence"], receipt["initial_sequence"])
                self.assertGreater(receipt["waited_seconds"], 0)
                self.assertLess(receipt["waited_seconds"], retry.STREAM_RECONCILIATION_SECONDS)
                self.assertTrue(attempt["retry_eligible"])
                run = root / ".runs" / attempt["run_id"]
                for name, sha256 in attempt["receipt_hashes"].items():
                    self.assertEqual(retry.digest_file(run / name)[0], sha256)
                self.assertEqual(retry.read(run / "result.json")["status"], "timeout")

    def test_closure_reconciliation_wait_is_bounded_by_shared_deadline(self):
        for budget in (0.04, 0.12, 10):
            with self.subTest(budget=budget), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                clock = [0.0]
                activity = {"sealed": True, "all_closed": False, "sequence": 1,
                            "requests": [{"terminal": False, "close_error": False,
                                          "local_stream_closed": False}]}
                def advance(seconds):
                    clock[0] += seconds
                with mock.patch.object(retry.time, "monotonic", side_effect=lambda: clock[0]), \
                     mock.patch.object(retry.time, "sleep", side_effect=advance), \
                     mock.patch.object(retry.liveness_store, "snapshot", return_value=activity) as snapshot:
                    observed, receipt = retry.reconcile_stream_closure("fixture", "nonce", self.result(),
                        {"status": "timeout"}, activity, remaining=lambda: budget - clock[0], root=root)
                self.assertFalse(observed["all_closed"])
                self.assertAlmostEqual(receipt["waited_seconds"], min(budget, 3))
                self.assertLessEqual(snapshot.call_count, 61)
                if budget < 0.05:
                    snapshot.assert_not_called()
                for call in snapshot.call_args_list:
                    self.assertGreater(call.kwargs["lock_timeout"], 0)
                    self.assertLessEqual(call.kwargs["lock_timeout"], min(1, budget))

    def test_failed_reconciliation_read_stops_uncertain_without_replay(self):
        for error in (liveness_store.LivenessError("held lock"), FileNotFoundError("missing receipt")):
            with self.subTest(error=type(error).__name__), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                original_snapshot = liveness_store.snapshot
                def failed_read(*args, **kwargs):
                    if "lock_timeout" in kwargs:
                        raise error
                    return original_snapshot(*args, **kwargs)
                with mock.patch.object(liveness_store, "snapshot", side_effect=failed_read), \
                     self.assertRaises(type(error)):
                    self.exercise_real_children(root, mode="delayed_stream")
                state = retry.read(root / ".state/retries/fixture/controller.json")
                self.assertEqual(state["state"], "uncertain")
                self.assertEqual(len(state["attempts"]), 1)

    def test_closure_reconciliation_never_polls_unsafe_or_terminal_failure(self):
        base = {"sealed": True, "all_closed": False, "sequence": 1,
                "requests": [{"terminal": False, "close_error": False, "local_stream_closed": False}]}
        cases = [({**base, "sealed": False}, self.result(), {}),
                 (base, {**self.result(), "cleanup": {}}, {}),
                 (base, {**self.result(), "worker_report": {}}, {}),
                 (base, self.result(), {"tool_names": ("Write",)}),
                 (base, self.result(), {"report_exists": True}),
                 ({**base, "requests": [{"terminal": True, "close_error": True,
                                         "local_stream_closed": False}]}, self.result(), {}),
                 ({**base, "requests": [{"terminal": True, "close_error": False,
                                         "local_stream_closed": False}]}, self.result(), {})]
        for activity, result, options in cases:
            with self.subTest(activity=activity, options=options), \
                 mock.patch.object(retry.time, "sleep") as sleep, \
                 mock.patch.object(retry.liveness_store, "snapshot") as snapshot:
                observed, _ = retry.reconcile_stream_closure("fixture", "nonce", result,
                    {"status": "timeout"}, activity, remaining=lambda: 30, **options)
                self.assertIs(observed, activity)
                sleep.assert_not_called()
                snapshot.assert_not_called()


if __name__ == "__main__":
    unittest.main()
