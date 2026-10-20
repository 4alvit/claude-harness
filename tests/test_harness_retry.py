"""Controller policy and conserved-attempt tests; no provider or project runs."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import signal
import unittest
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
            run = Path(temporary)
            (run / "artifacts").mkdir()
            (run / "artifacts/.evidence").write_text("not an evidence directory")
            verification = run_reports.verify_evidence_report(run, None, required=True)
            self.assertEqual(verification["status"], "invalid")
            self.assertFalse(retry.eligible({**result, "evidence_verification": verification},
                                           {"status": "timeout"}, activity)[0])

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
                    if mode in {"late_report", "clock_rollback"}:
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


if __name__ == "__main__":
    unittest.main()
