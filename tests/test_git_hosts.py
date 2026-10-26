"""Offline contracts: never access accounts, repositories or external write APIs."""
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

SPEC = importlib.util.spec_from_file_location("git_hosts", Path(__file__).resolve().parents[1] / "integrations/git_hosts.py")
hosts = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(hosts)


class GitHostTests(unittest.TestCase):
    def setUp(self):
        self.config = {"github": {"host": "github.com", "account": "fixture", "repositories": ["fixture/repo"]},
                       "gitlab": {"host": "gitlab.example.com", "account": "fixture", "projects": ["group/subgroup/repo", "23"]}}

    def api_identity(self, service):
        return {"id": 12, "login" if service == "github" else "username": "fixture", "token": "DO_NOT_EMIT"}

    def test_status_returns_only_verified_account_metadata(self):
        for service in ("github", "gitlab"):
            with self.subTest(service=service), mock.patch.object(hosts, "api", return_value=self.api_identity(service)) as api:
                result = hosts.call(service + "_status", {}, self.config)
                self.assertTrue(result["authenticated"])
                self.assertEqual(result["account"], "fixture")
                self.assertNotIn("DO_NOT_EMIT", json.dumps(result))
                api.assert_called_once_with(service, self.config[service]["host"], "user")

    def test_identity_is_resolved_per_request_and_account_mismatch_stops_read(self):
        with mock.patch.object(hosts, "api", side_effect=[self.api_identity("github"), {"id": 31, "full_name": "fixture/repo"}, {"id": 99, "login": "other"}]) as api:
            self.assertTrue(hosts.call("github_read", {"repo": "fixture/repo", "operation": "repo"}, self.config)["ok"])
            denied = hosts.call("github_read", {"repo": "fixture/repo", "operation": "repo"}, self.config)
            self.assertEqual(denied["code"], "ACCOUNT_MISMATCH")
            self.assertEqual([item.args[2] for item in api.call_args_list], ["user", "repos/fixture/repo", "user"])

    def test_unconfigured_or_invalid_hosts_never_spawn(self):
        bad = [None, "", "https://github.com", "github.com/token", "user:token@github.com", "github.com:443", "evil\n.example", "-option.example", "github.com?x=1"]
        with mock.patch.object(hosts, "api") as api:
            self.assertEqual(hosts.call("github_status", {}, {})["code"], "NOT_CONFIGURED")
            for value in bad:
                with self.subTest(host=value):
                    result = hosts.call("github_status", {}, {"github": {"host": value}})
                    self.assertFalse(result["ok"])
            api.assert_not_called()

    def test_arguments_cannot_escape_targets_or_select_arbitrary_endpoints(self):
        invalid = [
            {"repo": "fixture/../secret", "operation": "repo"},
            {"repo": "fixture/repo?x=secret", "operation": "repo"},
            {"repo": "fixture/%2e%2e", "operation": "repo"},
            {"repo": "https://github.com/fixture/repo", "operation": "repo"},
            {"repo": "fixture/repo", "operation": "secrets"},
            {"repo": "fixture/repo", "operation": "repo", "path": "/user"},
            {"repo": "fixture/repo", "operation": "issue", "number": True},
            {"repo": "fixture/repo", "operation": "issues", "per_page": 51},
            {"repo": "fixture/repo", "operation": "issues", "page": 101},
            {"repo": "fixture/repo", "operation": "repo", "state": "closed"},
            {"repo": "fixture/repo", "operation": "check_runs", "ref": "main/../../secrets"},
        ]
        with mock.patch.object(hosts, "api") as api:
            for arguments in invalid:
                with self.subTest(arguments=arguments):
                    self.assertFalse(hosts.call("github_read", arguments, self.config)["ok"])
            api.assert_not_called()

    def test_read_endpoint_operations_and_single_page_shape(self):
        cases = [
            ("github", {"operation": "repo", "repo": "fixture/repo"}, "repos/fixture/repo"),
            ("github", {"operation": "issue", "repo": "fixture/repo", "number": 5}, "repos/fixture/repo/issues/5"),
            ("github", {"operation": "pull", "repo": "fixture/repo", "number": 6}, "repos/fixture/repo/pulls/6"),
            ("github", {"operation": "workflow_run", "repo": "fixture/repo", "number": 7}, "repos/fixture/repo/actions/runs/7"),
            ("github", {"operation": "check_runs", "repo": "fixture/repo", "ref": "a"*40}, "repos/fixture/repo/commits/" + "a"*40 + "/check-runs?page=1&per_page=20"),
            ("gitlab", {"operation": "project", "project": "group/subgroup/repo"}, "projects/group%2Fsubgroup%2Frepo"),
            ("gitlab", {"operation": "issue", "project": "23", "iid": 4}, "projects/23/issues/4"),
            ("gitlab", {"operation": "merge_request", "project": "23", "iid": 5}, "projects/23/merge_requests/5"),
            ("gitlab", {"operation": "pipeline", "project": "23", "pipeline_id": 6}, "projects/23/pipelines/6"),
            ("gitlab", {"operation": "pipeline_jobs", "project": "23", "pipeline_id": 6, "per_page": 5}, "projects/23/pipelines/6/jobs?page=1&per_page=5"),
        ]
        for service, args, endpoint in cases:
            with self.subTest(args=args):
                self.assertEqual(hosts.read_endpoint(service, args)[0], endpoint)
        with mock.patch.object(hosts, "api", side_effect=[self.api_identity("github"), [{"id": i, "body": "safe", "token": "hidden"} for i in range(6)]]) as api:
            result = hosts.call("github_read", {"operation": "issues", "repo": "fixture/repo", "per_page": 5}, self.config)
        self.assertEqual(len(result["items"]), 5)
        self.assertTrue(result["pagination"]["may_have_more"])
        self.assertEqual(api.call_count, 2)
        self.assertNotIn("hidden", json.dumps(result))

    def test_nested_fields_logs_tokens_and_signed_query_are_filtered(self):
        fixture = {"id": 11, "name": "check", "head_sha": "a"*40, "output": {"text": "SECRET_LOG"},
                   "token": "RAW_SECRET", "details_url": "https://ci.example/run/11?token=SECRET_QUERY",
                   "user": {"login": "fixture", "id": 12, "email": "private@example.com", "token": "NESTED_SECRET"}}
        with mock.patch.object(hosts, "api", side_effect=[self.api_identity("github"), {"total_count": 1, "check_runs": [fixture]}]):
            result = hosts.call("github_read", {"operation": "check_runs", "repo": "fixture/repo", "ref": "a"*40}, self.config)
        output = json.dumps(result)
        for marker in ("SECRET_LOG", "RAW_SECRET", "SECRET_QUERY", "private@example.com", "NESTED_SECRET"):
            self.assertNotIn(marker, output)
        self.assertEqual(result["items"][0]["details_url"], "https://ci.example/run/11")

    def test_cli_argv_is_fixed_get_host_explicit_and_debug_disabled(self):
        env = {"GH_DEBUG": "api", "GLAB_DEBUG_HTTP": "true", "GITLAB_HOST": "gitlab.example.com", "GITLAB_TOKEN": "secret-current-token"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(hosts.shutil, "which", return_value="/fixture/cli"), mock.patch.object(hosts, "run_cli", return_value=(b'{"id":1}', 0, None)) as run:
            hosts.api("gitlab", "gitlab.example.com", "projects/23")
            argv, child_env, payload = run.call_args.args
            self.assertEqual(argv, ["/fixture/cli", "api", "--hostname", "gitlab.example.com", "--method", "GET", "--output", "json", "projects/23"])
            self.assertIsNone(payload)
            self.assertEqual(child_env["GITLAB_TOKEN"], "secret-current-token")
            self.assertEqual(child_env["GITLAB_API_HOST"], "gitlab.example.com")
            self.assertEqual(child_env["GLAB_API_PROTOCOL"], "https")
            self.assertNotIn("GH_DEBUG", child_env)
            self.assertNotIn("GLAB_DEBUG_HTTP", child_env)
            self.assertNotIn("secret-current-token", repr(argv))

    def test_existing_gitlab_token_host_mismatch_stops_before_network(self):
        with mock.patch.dict(os.environ, {"GITLAB_HOST": "gitlab.private.example", "GITLAB_TOKEN": "private-token"}, clear=True), mock.patch.object(hosts, "run_cli") as run, mock.patch.object(hosts.shutil, "which", return_value="/fixture/glab"):
            result = hosts.call("gitlab_status", {}, self.config)
            self.assertEqual(result["code"], "AUTH_HOST_MISMATCH")
            run.assert_not_called()

    def test_api_errors_and_invalid_output_never_echo_raw_credentials(self):
        for raw, status, code in [(b'{"token":"RAW_TOKEN"}', 1, 401), (b'Authorization: Bearer RAW_TOKEN', 0, None)]:
            with self.subTest(raw=raw), mock.patch.object(hosts.shutil, "which", return_value="/fixture/gh"), mock.patch.object(hosts, "run_cli", return_value=(raw, status, code)):
                result = hosts.call("github_status", {}, self.config)
                self.assertFalse(result["ok"])
                self.assertNotIn("RAW_TOKEN", json.dumps(result))

    def test_writes_are_separate_and_require_allowlist_account_and_strict_fields(self):
        self.assertEqual(set(hosts.TOOLS), {"github_status", "github_read", "gitlab_status", "gitlab_read"})
        self.assertEqual(set(hosts.WRITE_TOOLS), {"github_write", "gitlab_write"})
        args = {"operation": "create_issue", "repo": "fixture/repo", "title": "Fix fixture", "body": "Authorized text"}
        configs = [{"github": {"host": "github.com"}}, {"github": {"host": "github.com", "account": "fixture"}}, {"github": {"host": "github.com", "account": "fixture", "repositories": ["another/repo"]}}]
        with mock.patch.object(hosts, "api") as api:
            for config in configs:
                self.assertFalse(hosts.call("github_write", args, config)["ok"])
            for extra in ({"operation": "merge"}, {"path": "/admin"}, {"title": "line\nbreak"}):
                self.assertFalse(hosts.call("github_write", {**args, **extra}, self.config)["ok"])
            api.assert_not_called()

    def test_write_endpoints_and_body_preserve_literal_text_without_shell(self):
        cases = [
            ("github", {"operation": "create_issue", "repo": "fixture/repo", "title": "Title", "body": "$(never-execute) `literal`"}, "repos/fixture/repo/issues"),
            ("github", {"operation": "comment_issue", "repo": "fixture/repo", "number": 3, "body": "Comment"}, "repos/fixture/repo/issues/3/comments"),
            ("github", {"operation": "create_pull", "repo": "fixture/repo", "title": "Title", "body": "Body", "head": "feature/test", "base": "main"}, "repos/fixture/repo/pulls"),
            ("gitlab", {"operation": "create_issue", "project": "23", "title": "Title", "body": "Body"}, "projects/23/issues"),
            ("gitlab", {"operation": "comment_issue", "project": "23", "iid": 2, "body": "Body"}, "projects/23/issues/2/notes"),
            ("gitlab", {"operation": "create_merge_request", "project": "23", "title": "Title", "body": "Body", "head": "feature/test", "base": "main"}, "projects/23/merge_requests"),
        ]
        for service, args, endpoint in cases:
            with self.subTest(args=args), mock.patch.object(hosts, "api", side_effect=[self.api_identity(service), {"id": 44, "title": "Created"}]) as api:
                result = hosts.call(service + "_write", args, self.config)
                self.assertTrue(result["created"])
                self.assertFalse(result["retrySafe"])
                self.assertEqual(api.call_args.args[2], endpoint)
                self.assertIn(args["body"], api.call_args.args[3].values())
                self.assertEqual(api.call_count, 2)
        with mock.patch.object(hosts.shutil, "which", return_value="/fixture/gh"), mock.patch.object(hosts, "run_cli", return_value=(b'{"id":44}', 0, None)) as run:
            body = {"title": "Title", "body": "$(literal)\n`no shell`"}
            hosts.api("github", "github.com", "repos/fixture/repo/issues", body)
            argv, _, data = run.call_args.args
            self.assertEqual(argv[argv.index("--method") + 1], "POST")
            self.assertEqual(argv[argv.index("--input") + 1], "-")
            self.assertEqual(json.loads(data), body)
            self.assertNotIn(body["body"], argv)

    def test_uncertain_write_failure_is_not_retried_or_called_success(self):
        with mock.patch.object(hosts, "api", side_effect=[self.api_identity("github"), hosts.GitHostError("REQUEST_TIMEOUT", "Request timed out")]) as api:
            result = hosts.call("github_write", {"operation": "comment_issue", "repo": "fixture/repo", "number": 3, "body": "Authorized comment"}, self.config)
        self.assertFalse(result["ok"])
        self.assertFalse(result["retrySafe"])
        self.assertEqual(result["outcome"], "unknown")
        self.assertEqual(api.call_count, 2)

    def test_real_subprocess_output_timeout_and_literal_stdin_bounds(self):
        environment = {"PATH": os.environ.get("PATH", "")}
        raw, code, _ = hosts.run_cli([sys.executable, "-c", "import sys; print(sys.stdin.read())"], environment, b'{"body":"$(literal)"}')
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(raw), {"body": "$(literal)"})
        with mock.patch.object(hosts, "MAX_OUTPUT", 1024):
            with self.assertRaisesRegex(hosts.GitHostError, "bounded output"):
                hosts.run_cli([sys.executable, "-c", "print('x'*4096)"], environment)
        with mock.patch.object(hosts, "TIMEOUT", 0.1):
            with self.assertRaisesRegex(hosts.GitHostError, "timed out"):
                hosts.run_cli([sys.executable, "-c", "import time; time.sleep(20)"], environment)

    def test_cli_retries_partial_stdin_writes_without_losing_bytes(self):
        payload = bytes(range(251)) * 97
        write = os.write
        attempts = 0

        def interrupted_write(descriptor, data):
            nonlocal attempts
            attempts += 1
            if attempts in (1, 4):
                raise BlockingIOError(errno.EAGAIN, "synthetic readiness race")
            if attempts == 11:
                raise InterruptedError(errno.EINTR, "synthetic interruption")
            return write(descriptor, data[:113])

        program = "import hashlib,sys; sys.stdout.buffer.write(hashlib.sha256(sys.stdin.buffer.read()).digest())"
        with mock.patch.object(hosts.os, "write", new=interrupted_write):
            output, code, status = hosts.run_cli([sys.executable, "-c", program], {}, payload)
        self.assertEqual((output, code, status), (hashlib.sha256(payload).digest(), 0, None))
        self.assertGreater(attempts, 11)

    def test_cli_retries_transient_reads_on_both_output_streams(self):
        read = os.read
        attempts = {}

        def interrupted_read(descriptor, size):
            # Popen's startup error pipe is blocking and outside this helper's
            # selector loop; only inject errors into its two output streams.
            if not os.get_blocking(descriptor):
                attempts[descriptor] = attempts.get(descriptor, 0) + 1
                if attempts[descriptor] == 1:
                    raise BlockingIOError(errno.EAGAIN, "synthetic readiness race")
                if attempts[descriptor] == 2:
                    raise InterruptedError(errno.EINTR, "synthetic interruption")
                size = min(size, 29)
            return read(descriptor, size)

        program = "import sys; sys.stdout.write('fixture'*2000); sys.stderr.write('HTTP 429 fixture'); sys.exit(7)"
        with mock.patch.object(hosts.os, "read", new=interrupted_read):
            output, code, status = hosts.run_cli([sys.executable, "-c", program], {})
        self.assertEqual((output, code, status), (b"fixture" * 2000, 7, 429))
        self.assertEqual(len(attempts), 2)
        self.assertTrue(all(count > 2 for count in attempts.values()))

    def test_cli_repeated_backpressure_preserves_deadline(self):
        for direction in ("read", "write"):
            with self.subTest(direction=direction):
                operation = getattr(os, direction)
                attempts = 0
                elapsed = 0.0
                monotonic = time.monotonic
                started = monotonic()

                def clock():
                    # Child startup must not consume the synthetic 50ms
                    # deadline before backpressure is exercised. Keep a real
                    # watchdog so a broken fixture cannot wait indefinitely.
                    if monotonic() - started >= 2:
                        raise AssertionError("Backpressure fixture exceeded its real-time bound")
                    return elapsed

                def unavailable(descriptor, value):
                    nonlocal attempts, elapsed
                    if not os.get_blocking(descriptor):
                        attempts += 1
                        elapsed += .02
                        raise BlockingIOError(errno.EAGAIN, "synthetic readiness race")
                    return operation(descriptor, value)

                program = "import sys; sys.stdin.buffer.read()" if direction == "write" else "print('fixture')"
                with mock.patch.object(hosts, "TIMEOUT", .05), \
                     mock.patch.object(hosts.time, "monotonic", new=clock), \
                     mock.patch.object(hosts.os, direction, new=unavailable):
                    with self.assertRaises(hosts.GitHostError) as caught:
                        hosts.run_cli([sys.executable, "-c", program], {}, b"fixture" if direction == "write" else None)
                self.assertEqual(caught.exception.code, "REQUEST_TIMEOUT")
                self.assertGreater(attempts, 1)
                self.assertLessEqual(attempts, 4)  # Both output pipes can be ready in one selector turn.
                self.assertLess(monotonic() - started, 3)


if __name__ == "__main__":
    unittest.main()
