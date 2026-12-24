"""Operator configuration projection and private CI evidence boundaries."""
import importlib.machinery
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
loader = importlib.machinery.SourceFileLoader("pr_repair_cli", str(ROOT / "bin/github-pr-repair"))
spec = importlib.util.spec_from_loader(loader.name, loader)
cli = importlib.util.module_from_spec(spec)
loader.exec_module(cli)


class ConfigurationTests(unittest.TestCase):
    def test_actual_configmap_projection_is_readable(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            revision = root / "..2026_revision"
            revision.mkdir()
            (revision / "config.json").write_bytes((ROOT / "deployments/pr-repair/config.example.json").read_bytes())
            (root / "..data").symlink_to(revision.name)
            (root / "config.json").symlink_to("..data/config.json")
            policy, _ = cli.configuration(root / "config.json")
            self.assertFalse(policy["apply"])

    def test_large_configuration_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config.json"
            path.write_bytes(b" " * (2 * 1024 * 1024 + 1))
            with self.assertRaises(ValueError):
                cli.configuration(path)

    def test_private_image_credentials_are_explicit_names_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "config.json"
            config = json.loads((ROOT / "deployments/pr-repair/config.example.json").read_bytes())
            for names in (["registry-pull"], [], ["bad/name"], ["same", "same"], "registry-pull"):
                config["runtime"]["worker_image_pull_secrets"] = names
                path.write_text(json.dumps(config))
                with self.subTest(names=names):
                    if names in (["registry-pull"], []):
                        self.assertEqual(cli.configuration(path)[1]["worker_image_pull_secrets"], names)
                    else:
                        with self.assertRaises(ValueError):
                            cli.configuration(path)

    def test_secondary_secret_redaction_preserves_failure_evidence(self):
        fake = "ghp_" + "X" * 36
        text = f"AssertionError: 2 != 3\nAuthorization: Bearer {fake}\nhttps://user:password@example.invalid/log\n{fake}"
        safe = cli.redact_log(text)
        self.assertIn("AssertionError: 2 != 3", safe)
        self.assertNotIn(fake, safe)
        self.assertNotIn("password", safe)
        self.assertIn("[REDACTED]", safe)


class TerminalLogTests(unittest.TestCase):
    def test_csi_single_escape_and_character_set_controls(self):
        self.assertEqual(cli.strip_terminal_controls("\x1b[31mFAIL\x1b[0m\x1b7\x1b(B"), "FAIL")

    def test_osc_hyperlink_clipboard_and_all_string_families(self):
        text = "\x1b]8;;https://hidden.invalid\aVisible\x1b]8;;\x1b\\"
        for introducer in "]PX^_":
            text += "\x1b" + introducer + "hidden\n\x1b[31m\x1b\\"
        self.assertEqual(cli.strip_terminal_controls(text), "Visible")

    def test_c1_controls_and_unicode_remain_distinct(self):
        text = "\x9b31mОшибка λ 😀\x9b0m"
        for introducer in "\x90\x98\x9d\x9e\x9f":
            text += introducer + "hidden" + "\x9c"
        self.assertEqual(cli.strip_terminal_controls(text), "Ошибка λ 😀")

    def test_unterminated_control_payloads_are_discarded(self):
        for suffix in ("\x1b", "\x1b[31;", "\x1b]52;c;hidden", "\x1bPhidden\x1b", "\x9fhidden"):
            with self.subTest(suffix=repr(suffix)):
                self.assertEqual(cli.strip_terminal_controls("before" + suffix), "before")

    def test_new_string_introducer_interrupts_malformed_csi(self):
        for introducer in ("\x1b]", "\x9d"):
            with self.subTest(introducer=repr(introducer)):
                self.assertEqual(cli.strip_terminal_controls("before\x1b[31;" + introducer + "hidden\aafter"), "beforeafter")

    def test_control_bytes_removed_line_structure_retained(self):
        self.assertEqual(cli.strip_terminal_controls("a\0\a\b\x0b\x0c\x7f\x85b\r\nc\rd\n\te"), "ab\nc\nd\n\te")

    def capture(self, expression, *, exit_code=0, clock=None):
        original_popen = subprocess.Popen
        children = []
        def fixture(argv, **kwargs):
            self.assertEqual(argv, ["gh", "api", "--hostname", "github.com", "--allow-escape-sequences",
                                    "repos/owner/repo/actions/jobs/123/logs"])
            self.assertEqual(kwargs, {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE,
                                     "stderr": subprocess.DEVNULL, "start_new_session": True})
            child = original_popen([sys.executable, "-c", "import sys; sys.stdout.buffer.write(" + expression +
                                    "); sys.stdout.flush(); sys.exit(" + str(exit_code) + ")"], **kwargs)
            children.append(child)
            return child
        client = cli.RepairGitHubClient(max_requests=1)
        try:
            with mock.patch.object(cli.subprocess, "Popen", side_effect=fixture) as launch:
                if clock is None:
                    result = client.job_log("owner/repo", 123)
                else:
                    with mock.patch.object(cli.time, "monotonic", side_effect=clock):
                        result = client.job_log("owner/repo", 123)
                self.assertEqual(launch.call_count, 1)
                return result
        finally:
            self.assertEqual(client.requests, 1)
            self.assertEqual(len(children), 1)
            self.assertIsNotNone(children[0].returncode)
            self.assertTrue(children[0].stdout.closed)

    def test_actual_capture_strips_before_secret_redaction(self):
        token = "ghp_" + "X" * 36
        text = "FAIL\n" + token[:12] + "\x1b[31m" + token[12:] + "\x1b[0m\n"
        text += "Authori\x1b[0mzation: Bearer example-secret\nhttps://user:pass\x1b[31mword@example.invalid"
        result = self.capture(repr(text.encode()))
        self.assertIn("FAIL\n[REDACTED_GITHUB_TOKEN]", result)
        self.assertNotIn(token, result)
        self.assertNotIn("example-secret", result)
        self.assertNotIn("password", result)
        self.assertNotIn("\x1b", result)

    def test_control_string_begins_before_raw_tail_boundary(self):
        result = self.capture("b'prefix\\x1b]52;c;' + b'HIDDEN' * 20000 + b'\\x1b\\\\visible failure'")
        self.assertIn("prefixvisible failure", result)
        self.assertNotIn("HIDDEN", result)
        self.assertIn("input_sha256=", result)

    def test_raw_c1_payload_is_removed_without_corrupting_utf8(self):
        result = self.capture("b'\\x9dhidden\\x9c\\x90also hidden\\x9c\\xff' + 'Ошибка 😀'.encode()")
        self.assertTrue(result.endswith("\ufffdОшибка 😀"))
        self.assertIn("input_sha256=", result)

    def test_redaction_precedes_tail_even_for_cross_boundary_token(self):
        result = self.capture("b'ghp_' + b'X' * 100000 + b'\\nlast failure'")
        self.assertIn("[REDACTED_GITHUB_TOKEN]\nlast failure", result)
        self.assertNotIn("X" * 30, result)

    def test_visible_tail_is_bounded_and_unicode_valid(self):
        result = self.capture("('😀' * 30000).encode()")
        self.assertTrue(result.startswith("[UNTRUSTED_LOG input_sha256="))
        self.assertLessEqual(len(result.encode()), 96000)
        self.assertIn("omitted input bytes", result)
        self.assertNotIn("\ufffd", result)

    def test_capture_accepts_exact_eight_mib(self):
        result = self.capture("b'x' * (8 * 1024 * 1024)")
        self.assertLessEqual(len(result.encode()), 96000)
        self.assertIn("input_bytes=8388608", result)
        self.assertIn("omitted input bytes", result)

    def test_actual_transport_keeps_failure_before_large_vm_cleanup(self):
        token = "ghp_" + "X" * 36
        text = "setup\n" * 20000 + "::error::AssertionError: genuine_failure " + token + "\n" + "VM cleanup\n" * 20000
        # Generate the stream in the child: Linux CI rejected the expanded
        # fixture argument with E2BIG, independently of the 8 MiB output cap.
        expression = ("b'setup\\n' * 20000 + "
                      + repr(("::error::AssertionError: genuine_failure " + token + "\n").encode())
                      + " + b'VM cleanup\\n' * 20000")
        result = self.capture(expression)
        self.assertIn("genuine_failure", result)
        self.assertNotIn(token, result)
        safe = cli.redact_log(cli.strip_terminal_controls(text))
        import hashlib
        self.assertIn(hashlib.sha256(safe.encode()).hexdigest(), result)
        self.assertLessEqual(len(result.encode()), 96000)

    def test_capture_rejects_over_eight_mib_without_retry(self):
        with self.assertRaisesRegex(cli.GitHubError, "evidence limit"):
            self.capture("b'x' * (8 * 1024 * 1024 + 1)")

    def test_nonzero_cli_exit_never_becomes_log_evidence(self):
        with self.assertRaisesRegex(cli.GitHubError, "unavailable"):
            self.capture("b'\\x1b[31mpartial output'", exit_code=1)

    def test_original_deadline_stops_capture_without_retry(self):
        ticks = iter([0, 31])
        with self.assertRaisesRegex(cli.GitHubError, "deadline"):
            self.capture("b''", clock=lambda: next(ticks, 31))

    def test_sanitizing_cannot_accept_after_original_deadline(self):
        original = cli.strip_terminal_controls
        elapsed = [0]
        def late(text):
            result = original(text)
            elapsed[0] = 31
            return result
        with mock.patch.object(cli, "strip_terminal_controls", side_effect=late), \
                self.assertRaisesRegex(cli.GitHubError, "deadline"):
            self.capture("b'finished'", clock=lambda: elapsed[0])


class TelegramPublicationTests(unittest.TestCase):
    def test_deliver_publications_enqueues_verified_commit_and_flushes(self):
        commit = "d" * 40
        enqueued = []

        class FakeOutbox:
            def __init__(self, root, config):
                self.root = root

            def enqueue(self, key, text):
                enqueued.append((key, text))

            def flush(self, limit=5):
                return [{"key": key, "state": "sent"} for key, _ in enqueued]

        class Store:
            def get(self, repository, number):
                return {"publication": {"commit": commit, "files": 1}}

        result = {
            "actions": [{"kind": "published", "repository": "owner/repo", "pull_request": 7, "commit": commit}],
            "observations": [{"repository": "owner/repo", "pull_request": 7, "title": "Fix tests",
                              "checks": [{"name": "unit", "conclusion": "failure"}]}],
        }
        with mock.patch.object(cli, "TelegramOutbox", FakeOutbox):
            receipts = cli.deliver_publications(result, Store(), Path("/state"), Path("/telegram.json"))
        self.assertEqual(len(enqueued), 1)
        key, text = enqueued[0]
        self.assertEqual(key, f"pr-repair:owner/repo/7:{commit}")
        self.assertIn("Fix tests", text)
        self.assertIn("https://github.com/owner/repo/pull/7", text)
        self.assertIn(f"https://github.com/owner/repo/commit/{commit}", text)
        self.assertEqual(receipts[0]["state"], "sent")

    def test_deliver_publications_skips_unverified_commit_but_still_flushes(self):
        enqueued = []

        class FakeOutbox:
            def __init__(self, root, config):
                pass

            def enqueue(self, key, text):
                enqueued.append((key, text))

            def flush(self, limit=5):
                return []

        class Store:
            def get(self, repository, number):
                return {"publication": {"commit": "e" * 40, "files": 1}}

        result = {
            "actions": [{"kind": "publication_reconciled", "repository": "owner/repo", "pull_request": 7, "commit": "d" * 40}],
            "observations": [{"repository": "owner/repo", "pull_request": 7, "title": "Fix tests", "checks": []}],
        }
        with mock.patch.object(cli, "TelegramOutbox", FakeOutbox):
            self.assertEqual(cli.deliver_publications(result, Store(), Path("/state"), Path("/telegram.json")), [])
        self.assertEqual(enqueued, [])

    def test_deliver_branch_update_enqueues_on_matching_head(self):
        head = "a" * 40
        enqueued = []

        class FakeOutbox:
            def __init__(self, root, config):
                pass

            def enqueue(self, key, text):
                enqueued.append((key, text))

            def flush(self, limit=5):
                return [{"key": key, "state": "sent"} for key, _ in enqueued]

        class Store:
            def get(self, repository, number):
                return None

        result = {
            "actions": [{"kind": "branch_updated", "repository": "owner/repo", "pull_request": 7,
                         "head_sha": head, "new_head_sha": "c" * 40}],
            "observations": [{"repository": "owner/repo", "pull_request": 7, "title": "Fix tests",
                              "head_sha": head, "head_ref": "feat/x"}],
        }
        with mock.patch.object(cli, "TelegramOutbox", FakeOutbox):
            receipts = cli.deliver_publications(result, Store(), Path("/state"), Path("/telegram.json"))
        self.assertEqual(len(enqueued), 1)
        key, text = enqueued[0]
        self.assertEqual(key, f"pr-branch-update:owner/repo/7:{head}")
        self.assertIn("Fix tests", text)
        self.assertIn("https://github.com/owner/repo/pull/7", text)
        self.assertIn("feat/x", text)
        self.assertIn("New head: " + "c" * 40, text)
        self.assertEqual(receipts[0]["state"], "sent")

    def test_deliver_branch_update_conflict_enqueues_once_when_episode_held(self):
        head = "a" * 40
        enqueued = []
        class FakeOutbox:
            def __init__(self, root, config):
                pass
            def enqueue(self, key, text):
                enqueued.append((key, text))
            def flush(self, limit=5):
                return [{"key": key, "state": "sent"} for key, _ in enqueued]
        episode = {"status": "held", "reason": "branch_update_conflict"}
        result = {
            "actions": [{"kind": "branch_update_conflict", "repository": "owner/repo",
                         "pull_request": 7, "head_sha": head, "reason": "branch_update_conflict"}],
            "observations": [{"repository": "owner/repo", "pull_request": 7, "title": "Fix tests",
                              "head_sha": head, "head_ref": "feat/x"}],
        }
        with mock.patch.object(cli, "TelegramOutbox", FakeOutbox):
            receipts = cli.deliver_publications(result, type("Store", (), {
                "get": lambda self, repository, number: episode})(), Path("/state"), Path("/telegram.json"))
        self.assertEqual(len(enqueued), 1)
        key, text = enqueued[0]
        self.assertEqual(key, f"pr-branch-update-conflict:owner/repo/7:{head}")
        self.assertIn("PR Branch Update Blocked", text)
        self.assertEqual(receipts[0]["state"], "sent")

    def test_deliver_branch_update_conflict_skips_not_held_episode(self):
        head = "a" * 40
        enqueued = []
        class FakeOutbox:
            def __init__(self, root, config):
                pass
            def enqueue(self, key, text):
                enqueued.append((key, text))
            def flush(self, limit=5):
                return []
        result = {
            "actions": [{"kind": "branch_update_conflict", "repository": "owner/repo",
                         "pull_request": 7, "head_sha": head, "reason": "branch_update_conflict"}],
            "observations": [{"repository": "owner/repo", "pull_request": 7, "title": "Fix tests",
                              "head_sha": head, "head_ref": "feat/x"}],
        }
        with mock.patch.object(cli, "TelegramOutbox", FakeOutbox):
            self.assertEqual(cli.deliver_publications(result, type("Store", (), {
                "get": lambda self, repository, number: {"status": "observed"}})(),
                Path("/state"), Path("/telegram.json")), [])
        self.assertEqual(enqueued, [])

    def test_deliver_branch_update_skips_mismatched_head(self):
        enqueued = []

        class FakeOutbox:
            def __init__(self, root, config):
                pass

            def enqueue(self, key, text):
                enqueued.append((key, text))

            def flush(self, limit=5):
                return []

        class Store:
            def get(self, repository, number):
                return None

        result = {
            "actions": [{"kind": "branch_updated", "repository": "owner/repo", "pull_request": 7, "head_sha": "a" * 40}],
            "observations": [{"repository": "owner/repo", "pull_request": 7, "title": "Fix tests",
                              "head_sha": "b" * 40, "head_ref": "feat/x"}],
        }
        with mock.patch.object(cli, "TelegramOutbox", FakeOutbox):
            self.assertEqual(cli.deliver_publications(result, Store(), Path("/state"), Path("/telegram.json")), [])
        self.assertEqual(enqueued, [])


    def _deliver(self, result, episode):
        enqueued = []

        class FakeOutbox:
            def __init__(self, root, config):
                pass

            def enqueue(self, key, text):
                enqueued.append((key, text))

            def flush(self, limit=5):
                return [{"key": key, "state": "sent"} for key, _ in enqueued]

        class Store:
            def get(self, repository, number):
                return episode

        with mock.patch.object(cli, "TelegramOutbox", FakeOutbox):
            cli.deliver_publications(result, Store(), Path("/state"), Path("/telegram.json"))
        return enqueued

    def test_deliver_dispatched_enqueues_attempt_notice(self):
        head = "a" * 40
        result = {
            "actions": [{"kind": "dispatched", "repository": "owner/repo", "pull_request": 7,
                         "round": 2, "head_sha": head, "task_id": "t1"}],
            "observations": [{"repository": "owner/repo", "pull_request": 7, "title": "Fix tests",
                              "head_sha": head, "checks": [{"name": "unit", "conclusion": "failure"}]}],
        }
        enqueued = self._deliver(result, None)
        self.assertEqual(len(enqueued), 1)
        key, text = enqueued[0]
        self.assertEqual(key, f"pr-repair-start:owner/repo/7:{head}:2")
        self.assertIn("Attempt 2 dispatched", text)
        self.assertIn("unit", text)

    def test_deliver_repair_stopped_enqueues_terminal_notice(self):
        head = "a" * 40
        result = {
            "actions": [{"kind": "repair_stopped", "repository": "owner/repo", "pull_request": 7,
                         "round": 1, "head_sha": head, "status": "held",
                         "reason": "worker_result_not_accepted"}],
            "observations": [{"repository": "owner/repo", "pull_request": 7, "title": "Fix tests",
                              "head_sha": head, "checks": []}],
        }
        enqueued = self._deliver(result, {"status": "held", "round": 1})
        self.assertEqual(len(enqueued), 1)
        key, text = enqueued[0]
        self.assertEqual(key, f"pr-repair-stopped:owner/repo/7:{head}:1:held")
        self.assertIn("worker_result_not_accepted", text)
        # A non-terminal stored episode must not produce the stopped notice.
        self.assertEqual(self._deliver(result, {"status": "running", "round": 1}), [])

    def test_deliver_red_detected_enqueues_notice(self):
        head = "a" * 40
        result = {
            "actions": [{"kind": "repair_red_detected", "repository": "owner/repo", "pull_request": 7,
                         "head_sha": head, "checks": ["unit"]}],
            "observations": [{"repository": "owner/repo", "pull_request": 7, "title": "Fix tests",
                              "head_sha": head, "checks": [{"name": "unit", "conclusion": "failure"}]}],
        }
        enqueued = self._deliver(result, None)
        self.assertEqual(len(enqueued), 1)
        key, text = enqueued[0]
        self.assertEqual(key, f"pr-repair-red:owner/repo/7:{head}")
        self.assertIn("PR Repair: Required checks failing", text)
        self.assertIn("Fix the failing required checks", text)
        self.assertIn("https://github.com/owner/repo/pull/7", text)
        self.assertIn("unit", text)


if __name__ == "__main__":
    unittest.main()
