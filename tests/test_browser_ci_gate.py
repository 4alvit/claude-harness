"""Execute the actual CI gate against incomplete and unsuccessful job results."""
import json
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


ROOT = Path(__file__).resolve().parents[1]

HEADLESS_INSTALL_STEP = "      - name: Install the pinned headless fixture runtime\n"
_INSTALL_BOUND = re.compile(r"^timeout --kill-after=\S+ (\d+[smh]) ")
_INSTALL_SHELL_BUILTIN = ("set ", "unset ", "export ")


def _install_seconds(spec):
    return int(spec[:-1]) * {"s": 1, "m": 60, "h": 3600}[spec[-1]]


def headless_install_step(workflow):
    """Return (step budget in seconds, install script) for the fixtures install step."""
    fixtures = workflow.split("  fixtures:\n", 1)[1]
    fixtures = fixtures[:re.search(r"(?m)^  [a-z0-9_-]+:\s*$", fixtures).start()]
    if HEADLESS_INSTALL_STEP not in fixtures:
        raise AssertionError("the fixtures job no longer installs the headless runtime")
    step = fixtures.split(HEADLESS_INSTALL_STEP, 1)[1].split("\n      - ", 1)[0]
    budget = re.search(r"(?m)^        timeout-minutes: (\d+)$", step)
    if budget is None:
        raise AssertionError("the headless install step needs its own timeout-minutes")
    if "        run: |\n" not in step:
        raise AssertionError("the headless install step has no script to inspect")
    return int(budget.group(1)) * 60, textwrap.dedent(step.split("        run: |\n", 1)[1])


def install_worst_case_seconds(script):
    """Wall time the step may spend in its own bounds: sums sequences, maxes branches.

    Every command must carry its own `timeout --kill-after=...` bound; an unbounded
    command raises instead of counting as free, so dropping a bound fails the test.
    """
    lines = [(len(raw) - len(raw.lstrip()), raw.strip()) for raw in script.splitlines()
             if raw.strip() and not raw.strip().startswith("#")]

    def command_seconds(text):
        match = _INSTALL_BOUND.match(text)
        if match is None:
            raise AssertionError(f"headless install command is unbounded: {text}")
        return _install_seconds(match.group(1))

    def parse_block(index, indent):
        total = 0
        while index < len(lines):
            line_indent, text = lines[index]
            if line_indent < indent or text in ("fi", "else") or text.startswith("elif "):
                break
            if text.startswith("if "):
                seconds, index = parse_if(index, line_indent)
                total += seconds
            elif text.startswith(_INSTALL_SHELL_BUILTIN):
                index += 1
            else:
                total += command_seconds(text)
                index += 1
        return total, index

    def parse_if(index, indent):
        head = lines[index][1]
        condition = head[3:].split("; then", 1)[0].strip()
        if condition.startswith(("[", "test ")):
            seconds = 0
        elif "timeout " in condition:
            seconds = command_seconds(condition.lstrip("! ").strip())
        else:
            raise AssertionError(f"headless install condition is unbounded: {head}")
        index += 1
        worst = 0
        while True:
            body, index = parse_block(index, indent + 2)
            worst = max(worst, body)
            if index >= len(lines):
                raise AssertionError("headless install step has an unterminated if block")
            line_indent, word = lines[index]
            if line_indent != indent:
                raise AssertionError(f"unexpected indentation in the install step: {word}")
            index += 1
            if word == "fi":
                return seconds + worst, index
            if word != "else" and not word.startswith("elif "):
                raise AssertionError(f"unexpected block keyword in the install step: {word}")

    total, index = parse_block(0, 0)
    if index != len(lines):
        raise AssertionError(f"unparsed install step lines remain: {lines[index][1]}")
    return total


class BrowserCIGateTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is required for browser reporter fixtures")
    def test_browser_reporter_requires_a_complete_dynamic_runner_plan(self):
        result = subprocess.run(
            [shutil.which("node"), "--test", str(ROOT / "workbench/ui/tests/compatibility-reporter.test.mjs")],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @classmethod
    def setUpClass(cls):
        workflow = (ROOT / ".github/workflows/tests.yml").read_text()
        gate = workflow.split("  ci-gate:\n", 1)[1]
        cls.needs = re.search(r"needs: \[([^\]]+)\]", gate).group(1).split(", ")
        cls.job_condition = re.search(r"(?m)^    if: (.+)$", gate).group(1)
        cls.script = textwrap.dedent(gate.split("python3 - <<'PYTHON'\n", 1)[1].split("          PYTHON", 1)[0])

    def execute(self, results):
        return subprocess.run(
            [sys.executable, "-c", self.script], capture_output=True, text=True,
            env={**os.environ, "CHECK_RESULTS": json.dumps(results), "CI_HOSTED_RUNNERS_ENABLED": "false"}, timeout=5,
        )

    def passing_results(self):
        results = {job: {"result": "success"} for job in self.needs}
        results["scope"]["outputs"] = {"run": "true", "reason": "non-documentation-change"}
        for name in ("browser-compatibility", "workbench-browser"):
            results[name]["outputs"] = {"browser-coverage": json.dumps({
                "schema": 1, "status": "selected-targets-passed", "hostedRunnersEnabled": False,
                "platformScope": "linux", "selectedTargetIds": ["chromium-linux"],
                "skippedTargets": [{"id": "webkit-macos", "os": "macos-15", "reason": "hosted-runners-disabled"}],
            })}
        return results

    def test_both_browser_jobs_are_required_and_success_passes(self):
        self.assertIn("browser-compatibility", self.needs)
        self.assertIn("workbench-browser", self.needs)
        result = self.execute(self.passing_results())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Skipped: webkit-macos", result.stdout)

    def test_every_failed_skipped_cancelled_or_missing_job_blocks(self):
        for job in self.needs:
            for state in ("failure", "skipped", "cancelled", None):
                with self.subTest(job=job, state=state):
                    results = self.passing_results()
                    if state is None:
                        del results[job]
                    else:
                        results[job]["result"] = state
                    self.assertNotEqual(self.execute(results).returncode, 0)

    def test_missing_or_mismatched_coverage_cannot_pass_as_reduced_acceptance(self):
        for name in ("browser-compatibility", "workbench-browser"):
            for replacement in ("", "{}", '{"schema":1,"status":"documentation-only"}'):
                results = self.passing_results()
                results[name]["outputs"]["browser-coverage"] = replacement
                self.assertNotEqual(self.execute(results).returncode, 0)
            for changes in ({"selectedTargetIds": []}, {"hostedRunnersEnabled": True}, {"platformScope": "all"}):
                results = self.passing_results()
                receipt = json.loads(results[name]["outputs"]["browser-coverage"])
                results[name]["outputs"]["browser-coverage"] = json.dumps(receipt | changes)
                self.assertNotEqual(self.execute(results).returncode, 0)

    def test_full_validation_rejects_a_documentation_only_browser_receipt(self):
        results = self.passing_results()
        receipt = {"schema": 1, "status": "documentation-only", "selectedTargetIds": [], "skippedTargets": []}
        for name in ("browser-compatibility", "workbench-browser"):
            results[name]["outputs"]["browser-coverage"] = json.dumps(receipt)
            self.assertNotEqual(self.execute(results).returncode, 0)

    def test_documentation_only_requires_exact_skip_vector_and_real_docs_check(self):
        results = {job: {"result": "skipped"} for job in self.needs}
        results["scope"] = {"result": "success", "outputs": {"run": "false", "reason": "documentation-only"}}
        results["docs-check"] = {"result": "success"}
        passed = self.execute(results)
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertIn("Documentation checks passed", passed.stdout)
        for job in self.needs:
            for state in ("failure", "cancelled"):
                bad = json.loads(json.dumps(results))
                bad[job]["result"] = state
                self.assertNotEqual(self.execute(bad).returncode, 0)
        for outputs in ({}, {"run": "false", "reason": ""}, {"run": "true"}):
            bad = json.loads(json.dumps(results))
            bad["scope"]["outputs"] = outputs
            self.assertNotEqual(self.execute(bad).returncode, 0)

    def test_docs_result_cannot_hide_unvalidated_docs_or_partly_executed_matrices(self):
        results = {job: {"result": "skipped"} for job in self.needs}
        results["scope"] = {"result": "success", "outputs": {"run": "false", "reason": "documentation-only"}}
        results["docs-check"] = {"result": "success"}
        for name in self.needs:
            bad = json.loads(json.dumps(results))
            bad[name]["result"] = "skipped" if name in {"scope", "docs-check"} else "success"
            self.assertNotEqual(self.execute(bad).returncode, 0)

    def gate_admitted(self, cancelled):
        # Model only the two explicit GitHub status functions relevant to this
        # regression; this is not an Actions scheduler or runner-capacity model.
        conditions = {"${{ !cancelled() }}": not cancelled, "${{ always() }}": True}
        return conditions[self.job_condition]

    def test_docs_skipped_dependencies_still_admit_the_uncancelled_gate(self):
        self.assertEqual(self.job_condition, "${{ !cancelled() }}")
        self.assertTrue(self.gate_admitted(cancelled=False))
        results = {job: {"result": "skipped"} for job in self.needs}
        results["scope"] = {"result": "success", "outputs": {"run": "false", "reason": "documentation-only"}}
        results["docs-check"] = {"result": "success"}
        result = self.execute(results)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Documentation checks passed", result.stdout)

    def test_cancelled_workflow_does_not_admit_an_automation_gate(self):
        self.assertFalse(self.gate_admitted(cancelled=True))

    def test_documentation_validator_stays_unconditional_and_browser_qualification_full(self):
        workflow = (ROOT / ".github/workflows/tests.yml").read_text()
        scope = workflow.split("  scope:\n", 1)[1].split("  native-core:\n", 1)[0]
        self.assertIn("run: python3 scripts/docs.py check", scope)
        self.assertNotIn("    if:", scope)
        self.assertIn("required-paths: '[\"docs/PROJECT_ONBOARDING.md\"]'", scope)
        self.assertEqual(workflow.count("      force-full: true"), 2)
        self.assertIn("uses: ./.github/workflows/toolkit-change-scope-028cbd550296562c1d3ff94aba9d435d984b0849.yml", scope)
        self.assertIn("egress-policy: audit", scope)
        self.assertFalse((ROOT / "scripts/change_scope.py").exists())
        for name in ("native-core", "fixtures", "browser-compatibility", "workbench-browser"):
            section = workflow.split(f"  {name}:\n", 1)[1].split("\n\n", 1)[0]
            self.assertIn("needs: [scope, docs-check]", section)

    def test_documentation_only_cannot_mix_in_browser_results_or_missing_fields(self):
        receipt = {"schema": 1, "status": "documentation-only", "selectedTargetIds": [], "skippedTargets": []}
        variants = [receipt | {"selectedTargetIds": ["chromium-linux"]},
                    receipt | {"skippedTargets": [{"id": "webkit-macos"}]},
                    receipt | {"hostedRunnersEnabled": False},
                    {key: value for key, value in receipt.items() if key != "skippedTargets"}]
        for name in ("browser-compatibility", "workbench-browser"):
            for malformed in variants:
                results = self.passing_results()
                results[name]["outputs"]["browser-coverage"] = json.dumps(malformed)
                self.assertNotEqual(self.execute(results).returncode, 0)

    def test_local_browser_workflows_match_their_source_lock(self):
        lock = json.loads((ROOT / ".github/ci-toolkit-workflows.lock.json").read_text())
        self.assertEqual(lock["schema"], 1)
        callers = lock["calls"][".github/workflows/tests.yml"]
        self.assertEqual(set(callers), {"scope", "browser-compatibility", "workbench-browser"})
        workflow = (ROOT / ".github/workflows/tests.yml").read_text()
        for source in callers.values():
            match = re.fullmatch(
                r"victron-venus/venus-os-ci-toolkit/\.github/workflows/([\w-]+)\.yml@([0-9a-f]{40})", source,
            )
            self.assertIsNotNone(match, "Browser workflow source must be immutable")
            name, revision = match.groups()
            relative = f".github/workflows/toolkit-{name}-{revision}.yml"
            self.assertIn(relative, lock["files"])
            self.assertIn(f"uses: ./{relative}", workflow)
        for relative, metadata in lock["files"].items():
            self.assertEqual(
                hashlib.sha256((ROOT / relative).read_bytes()).hexdigest(), metadata["sha256"],
                f"Regenerate the edited workflow instead of changing it manually: {relative}",
            )

    def test_browser_scope_gate_allows_private_runner_cold_node_setup(self):
        lock = json.loads((ROOT / ".github/ci-toolkit-workflows.lock.json").read_text())
        relative = next(
            path for path, metadata in lock["files"].items()
            if metadata["source_path"] == ".github/workflows/typescript-ci.yml"
        )
        workflow = (ROOT / relative).read_text()
        gate = workflow.split("  browser-gate:\n", 1)[1].split("\n  browser-verdict:", 1)[0]
        timeout = re.search(r"(?m)^    timeout-minutes: (\d+)$", gate)
        self.assertIsNotNone(timeout)
        self.assertGreaterEqual(int(timeout.group(1)), 10)

    def test_browser_prepare_commands_use_the_caller_owned_direct_npm_helper(self):
        workflow = (ROOT / ".github/workflows/tests.yml").read_text()
        for name in ("browser-compatibility", "workbench-browser"):
            start = workflow.index(f"  {name}:\n") + len(f"  {name}:\n")
            rest = workflow[start:]
            following_job = re.search(r"(?m)^  [a-z0-9_-]+:\s*$", rest)
            section = rest[:following_job.start()] if following_job else rest
            self.assertIn("browser-prepare-command: >-", section)
            self.assertIn("scripts/ci/with-direct-npm-env.sh", section)

    def test_direct_npm_helper_clears_proxy_env_and_persists_without_logging_values(self):
        helper = ROOT / "scripts/ci/with-direct-npm-env.sh"
        secret = "proxy-secret-must-not-appear"
        proxy = f"http://{secret}.invalid:8080"
        expected = [
            "EXISTING=keep", "HTTP_PROXY=", "HTTPS_PROXY=", "ALL_PROXY=",
            "http_proxy=", "https_proxy=", "all_proxy=", "NO_PROXY=*", "no_proxy=*",
            "NPM_CONFIG_PROXY=null", "NPM_CONFIG_HTTPS_PROXY=null", "NPM_CONFIG_NOPROXY=*",
            "NPM_CONFIG_REGISTRY=https://registry.npmjs.org",
            "npm_config_proxy=null", "npm_config_https_proxy=null", "npm_config_noproxy=*",
            "npm_config_registry=https://registry.npmjs.org",
        ]
        probe = (
            "import os,sys; "
            "proxy_keys=('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy'); "
            "npm_keys=('npm_config_proxy','npm_config_https_proxy','NPM_CONFIG_PROXY','NPM_CONFIG_HTTPS_PROXY'); "
            "ok=(all(os.environ.get(k,'') == '' for k in proxy_keys) "
            "and os.environ.get('NO_PROXY') == '*' and os.environ.get('no_proxy') == '*' "
            "and all(os.environ.get(k) == 'null' for k in npm_keys) "
            "and os.environ.get('npm_config_noproxy') == '*' "
            "and os.environ.get('NPM_CONFIG_NOPROXY') == '*' "
            "and os.environ.get('npm_config_registry') == 'https://registry.npmjs.org'); "
            "sys.exit(0 if ok else 9)"
        )
        with tempfile.TemporaryDirectory() as directory:
            github_env = Path(directory) / "github-env"
            github_env.write_text("EXISTING=keep\n")
            environment = {
                **os.environ,
                "GITHUB_ENV": str(github_env),
                **{key: proxy for key in (
                    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy",
                    "npm_config_proxy", "npm_config_https_proxy", "NPM_CONFIG_PROXY",
                    "NPM_CONFIG_HTTPS_PROXY", "NPM_CONFIG_NOPROXY", "NPM_CONFIG_REGISTRY",
                )},
            }
            result = subprocess.run(
                [str(helper), sys.executable, "-c", probe],
                capture_output=True, text=True, env=environment, timeout=5,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(github_env.read_text().splitlines(), expected)
            self.assertIn("egress audit remains active", result.stdout)
            self.assertNotIn(secret, result.stdout + result.stderr + github_env.read_text())

    @unittest.skipUnless(shutil.which("npm"), "npm is required for the direct-route regression")
    def test_direct_npm_route_ignores_uppercase_proxy_for_current_and_next_step(self):
        hits = {"registry": 0, "proxy": 0}

        def handler_for(name, status):
            class Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    hits[name] += 1
                    body = b"{}"
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def log_message(self, *_args):
                    pass

            return Handler

        registry = ThreadingHTTPServer(("127.0.0.1", 0), handler_for("registry", 200))
        proxy = ThreadingHTTPServer(("127.0.0.1", 0), handler_for("proxy", 502))
        servers = (registry, proxy)
        threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in servers]
        for thread in threads:
            thread.start()

        try:
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                github_env = root / "github-env"
                github_env.touch()
                config_file = root / "npmrc"
                config_file.write_text("")
                cache = root / "npm-cache"
                proxy_url = f"http://127.0.0.1:{proxy.server_port}"
                registry_url = f"http://127.0.0.1:{registry.server_port}"

                def environment_for_step():
                    environment = os.environ.copy()
                    for key in (
                        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy",
                        "NO_PROXY", "no_proxy",
                        "NPM_CONFIG_PROXY", "NPM_CONFIG_HTTPS_PROXY", "NPM_CONFIG_NOPROXY",
                        "NPM_CONFIG_REGISTRY", "npm_config_proxy", "npm_config_https_proxy",
                        "npm_config_noproxy", "npm_config_registry",
                    ):
                        environment.pop(key, None)
                    return environment | {
                        "GITHUB_ENV": str(github_env),
                        "NPM_CONFIG_PROXY": proxy_url,
                        "NPM_CONFIG_HTTPS_PROXY": proxy_url,
                        "HTTP_PROXY": proxy_url,
                        "HTTPS_PROXY": proxy_url,
                        "http_proxy": proxy_url,
                        "https_proxy": proxy_url,
                        "npm_config_proxy": proxy_url,
                        "npm_config_https_proxy": proxy_url,
                        "NO_PROXY": "",
                        "no_proxy": "",
                        "npm_config_userconfig": str(config_file),
                        "npm_config_cache": str(cache),
                        "npm_config_update_notifier": "false",
                    }

                npm_args = [
                    shutil.which("npm"), "ping", f"--registry={registry_url}",
                    "--fetch-retries=0", "--fetch-timeout=3000", "--no-audit", "--no-fund",
                ]
                helper = ROOT / "scripts/ci/with-direct-npm-env.sh"
                direct = subprocess.run(
                    [
                        str(helper), "bash", "-euo", "pipefail", "-c",
                        'test "$(npm config get proxy)" = null && '
                        'test "$(npm config get https-proxy)" = null && "$@"',
                        "direct-npm-test", *npm_args,
                    ], capture_output=True, text=True,
                    env=environment_for_step(), timeout=15,
                )
                self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
                self.assertNotIn("invalid config", (direct.stdout + direct.stderr).lower())
                self.assertGreater(hits["registry"], 0)
                self.assertEqual(hits["proxy"], 0)

                next_step_env = os.environ.copy()
                for key in (
                    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy",
                    "NO_PROXY", "no_proxy",
                    "NPM_CONFIG_PROXY", "NPM_CONFIG_HTTPS_PROXY", "NPM_CONFIG_NOPROXY",
                    "NPM_CONFIG_REGISTRY", "npm_config_proxy", "npm_config_https_proxy",
                    "npm_config_noproxy", "npm_config_registry",
                ):
                    next_step_env.pop(key, None)
                for line in github_env.read_text().splitlines():
                    key, value = line.split("=", 1)
                    next_step_env[key] = value
                next_step_env.update({
                    "npm_config_userconfig": str(config_file),
                    "npm_config_cache": str(cache),
                    "npm_config_update_notifier": "false",
                })
                before = hits["registry"]
                next_step = subprocess.run(
                    [
                        "bash", "-euo", "pipefail", "-c",
                        'test "$(npm config get proxy)" = null && '
                        'test "$(npm config get https-proxy)" = null && "$@"',
                        "next-step-npm-test", *npm_args,
                    ], capture_output=True, text=True, env=next_step_env, timeout=15,
                )
                self.assertEqual(next_step.returncode, 0, next_step.stdout + next_step.stderr)
                self.assertNotIn("invalid config", (next_step.stdout + next_step.stderr).lower())
                self.assertGreater(hits["registry"], before)
                self.assertEqual(hits["proxy"], 0)
        finally:
            for server in servers:
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join(timeout=2)

    def test_headless_runtime_install_bounds_every_command_within_the_step_budget(self):
        workflow = (ROOT / ".github/workflows/tests.yml").read_text()
        budget_seconds, script = headless_install_step(workflow)
        self.assertLessEqual(budget_seconds, 20 * 60, "the install step must leave room in the 45-minute job")
        worst_case = install_worst_case_seconds(script)
        self.assertGreaterEqual(worst_case, 60, "the install step must bound its commands")
        self.assertLessEqual(worst_case, budget_seconds,
                             "install commands may outlive the step budget they are bounded by")
        for command in ("npm ci", "playwright install", "install-deps", "--check"):
            self.assertIn(command, script)

    def test_headless_runtime_install_guard_rejects_dropped_bounds(self):
        workflow = (ROOT / ".github/workflows/tests.yml").read_text()
        _, script = headless_install_step(workflow)
        with self.assertRaises(AssertionError):
            headless_install_step(workflow.replace("        timeout-minutes: 18\n", "", 1))
        with self.assertRaises(AssertionError):
            install_worst_case_seconds(script.replace("timeout --kill-after=30s 4m npm ci", "npm ci", 1))
        with self.assertRaises(AssertionError):
            install_worst_case_seconds(script.replace("timeout --kill-after=60s 4m npx", "npx", 1))

    def test_direct_npm_helper_requires_a_writable_github_env_file(self):
        helper = ROOT / "scripts/ci/with-direct-npm-env.sh"
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [str(helper), sys.executable, "-c", "raise SystemExit(99)"],
                capture_output=True, text=True,
                env={**os.environ, "GITHUB_ENV": directory}, timeout=5,
            )
        self.assertEqual(result.returncode, 2)
        self.assertIn("GITHUB_ENV must point to a writable file", result.stderr)
        self.assertNotIn("99", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
