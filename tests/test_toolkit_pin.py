"""Hold the pinned toolkit commit to everything the workflow lock declares.

The lock and the generated bundles are committed together, but the generator that
reads them lives at the pinned commit, so a pin chosen before a lock feature only
failed later, during regeneration. These checks run with the rest of the offline
fixtures: a caller may only pass inputs the pinned workflow declares, every
locally patched bundle must be declared and referenced, and the evidence upload
must bound its retention with the caller's input in every status. The pinned
commit itself is read from the toolkit checkout that CI fetches, and its own
generator must reproduce the bundles this repository commits.
"""
import fnmatch
import json
import os
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / ".github/ci-toolkit-workflows.lock.json"
CALLER = ".github/workflows/tests.yml"
BROWSER_INPUT = "browser-success-report-retention-days"
PINNED_SOURCE = ".github/workflows/typescript-ci.yml"
# Failure messages the vendoring script must contain to honour a lock that declares
# locally patched bundles. They name the refusals, not an exact generator version.
LOCAL_MARKERS = (
    "Invalid locally patched bundle map in lock",
    "A generated bundle cannot also be locally patched",
    "Missing locally patched bundle",
)
NO_CHECKOUT = ("no pinned toolkit checkout: CI fetches it with ./.github/actions/fetch-toolkit-pin; "
               "locally set CI_TOOLKIT_REPOSITORY or keep the toolkit next to this repository")
GENERATOR_PYTHON_VARIABLES = ("CI_TOOLKIT_GENERATOR_PYTHON", "HARNESS_GENERATOR_PYTHON")
NO_GENERATOR = ("set CI_TOOLKIT_GENERATOR_PYTHON to an interpreter with ruamel.yaml; "
                "scripts/check-toolkit-pin.sh installs the version the pin declares and sets it")
GENERATOR_STEP = "Install the pinned generator dependency"
REQUIREMENT = ("ruamel.yaml==0.19.1 \\\n"
               "    --hash=sha256:27592957fedf6e0b62f281e96effd28043345e0e66001f97683aa9a40c667c93\n")
# Stand-in for the job interpreter: records the pinned requirement pip was handed.
SHIM = """#!/usr/bin/env bash
set -euo pipefail
args=("$@")
requirement=""
for ((i = 0; i < ${#args[@]}; i++)); do
  [[ "${args[i]}" != "--requirement" ]] || requirement="${args[i + 1]:-}"
done
case " ${args[*]} " in
  *" --require-hashes "*) ;;
  *) echo "pip was not asked to verify hashes" >&2; exit 3 ;;
esac
[[ -s "$requirement" ]] || { echo "pip got no requirement file" >&2; exit 4; }
grep -q '^ruamel\\.yaml==' "$requirement" || { echo "no pinned ruamel.yaml" >&2; exit 5; }
grep -q -- '--hash=sha256:' "$requirement" || { echo "unhashed requirement" >&2; exit 6; }
cp "$requirement" "$SHIM_COPY"
exit "${PIP_EXIT:-0}"
"""


def caller_jobs(text):
    """{job: (its `uses` target, the inputs its job-level `with:` passes)}."""
    jobs = {}
    for match in re.finditer(r"(?m)^  ([a-z0-9_-]+):\s*$\n((?:(?!^  \S).*\n?)*)", text):
        body = match.group(2)
        uses = re.search(r"(?m)^    uses: (\S+)", body)
        if uses is None:
            continue
        with_block = re.split(r"(?m)^    with:\s*$\n", body, maxsplit=1)
        passed = re.findall(r"(?m)^      ([a-z0-9-]+):", with_block[1]) if len(with_block) > 1 else []
        jobs[match.group(1)] = (uses.group(1), set(passed))
    return jobs


def job_bodies(text):
    """{job: its whole body} for every job in a workflow."""
    return {match.group(1): match.group(2) for match in
            re.finditer(r"(?m)^  ([a-z0-9_-]+):\s*$\n((?:(?!^  \S).*\n?)*)", text)}


def declared_inputs(text):
    """Input names a generated reusable workflow declares for its callers."""
    head, _, _ = text.partition("\njobs:\n")
    return set(re.findall(r"(?m)^      ([a-z0-9-]+):\s*$", head))


def pinned_commit(checkout, pin, path):
    result = subprocess.run(["git", "-C", str(checkout), "show", f"{pin}:{path}"],
                            capture_output=True, text=True)
    if result.returncode:
        raise AssertionError(f"the pinned commit {pin} is not in {checkout}: {result.stderr.strip()}")
    return result.stdout


class ToolkitPinTests(unittest.TestCase):
    def setUp(self):
        self.lock = json.loads(LOCK.read_text())
        self.jobs = {caller: caller_jobs((ROOT / caller).read_text())
                     for caller in set(self.lock["calls"]) | set(self.lock.get("local") or {})}

    def checkout(self):
        """The pinned toolkit checkout CI fetches, or the sibling copy."""
        checkout = Path(os.environ.get("CI_TOOLKIT_REPOSITORY") or ROOT.parent / "venus-os-ci-toolkit")
        if not (checkout / ".git").exists():
            # CI must always verify the pin; only a bare local run may skip.
            if os.environ.get("GITHUB_ACTIONS") == "true" or os.environ.get("CI_REQUIRE_TOOLKIT_PIN") == "1":
                self.fail(NO_CHECKOUT)
            self.skipTest(NO_CHECKOUT)
        return checkout

    def pin(self):
        return self.lock["calls"][CALLER]["browser-compatibility"].rsplit("@", 1)[1]

    def bundle(self, reference):
        """The committed copy a caller job actually uses."""
        self.assertTrue(reference.startswith("./.github/workflows/toolkit-"),
                        f"a caller must use the vendored copy, not {reference}")
        path = ROOT / reference[2:]
        self.assertTrue(path.is_file(), f"missing vendored {path.name}")
        return path

    def test_callers_only_pass_inputs_the_pinned_workflow_declares(self):
        for caller, jobs in self.lock["calls"].items():
            for job, source in jobs.items():
                reference, passed = self.jobs[caller][job]
                undeclared = sorted(passed - declared_inputs(self.bundle(reference).read_text()))
                self.assertEqual(undeclared, [],
                                 f"{caller}:{job} passes {undeclared} that this copy, pinned at "
                                 f"{source.rsplit('@', 1)[1]}, does not declare")

    def test_local_bundles_are_declared_and_referenced(self):
        local = self.lock.get("local") or {}
        self.assertTrue(local, "the lock must declare its locally patched bundles")
        for caller, jobs in local.items():
            for job, patched in jobs.items():
                reference, _ = self.jobs[caller][job]
                self.assertEqual(reference, "./" + patched, f"{caller}:{job} must call {patched}")
                self.assertTrue((ROOT / patched).is_file(), f"missing locally patched {patched}")
                self.assertNotIn(patched, self.lock["files"], f"{patched} cannot also be regenerated")

    def test_evidence_retention_honours_the_caller_in_every_status(self):
        relative = next(path for path, metadata in self.lock["files"].items()
                        if metadata["source_path"] == PINNED_SOURCE)
        retention = re.findall(r"(?m)^\s+retention-days: (.+)$", (ROOT / relative).read_text())
        self.assertTrue(any(BROWSER_INPUT in value for value in retention),
                        f"{relative} must bound the evidence retention with the caller's input")
        self.assertFalse(any("job.status" in value for value in retention),
                         f"{relative} must not branch the evidence retention on job.status")
        self.assertIn("14", retention, f"{relative} must keep release qualification evidence")

    def test_both_suite_runners_run_this_module(self):
        native = (ROOT / "scripts/test-native.sh").read_text().split()
        self.assertIn("test_toolkit_pin", native, "scripts/test-native.sh must list test_toolkit_pin")
        discovery = re.search(r"discover -s (\S+) -p '([^']+)'",
                              (ROOT / "scripts/test.sh").read_text())
        self.assertIsNotNone(discovery, "scripts/test.sh must discover the suites")
        root, pattern = discovery.groups()
        self.assertEqual(root, "tests")
        self.assertTrue(fnmatch.fnmatch(Path(__file__).name, pattern),
                        f"{Path(__file__).name} must match the fixtures discovery pattern {pattern}")

    def test_pinned_commit_provides_the_support_the_lock_declares(self):
        checkout, pin = self.checkout(), self.pin()
        generator = pinned_commit(checkout, pin, "scripts/vendor_workflows.py")
        for marker in LOCAL_MARKERS:
            self.assertIn(marker, generator,
                          f"the generator pinned at {pin} cannot honour the lock's local "
                          f"bundles; pin a commit that declares them")
        workflow = pinned_commit(checkout, pin, PINNED_SOURCE)
        self.assertIn(BROWSER_INPUT, declared_inputs(workflow),
                      f"the workflow pinned at {pin} does not declare {BROWSER_INPUT}")
        self.assertNotIn("job.status", workflow, f"the workflow pinned at {pin} branches on job.status")

    def install_steps(self):
        """{job: the dedented run block} for every job that fetches the pin."""
        pinning = {job: body for job, body in job_bodies((ROOT / CALLER).read_text()).items()
                   if "fetch-toolkit-pin" in body}
        self.assertEqual(set(pinning), {"native-core", "fixtures"},
                         "both suite jobs fetch the pin, so both must run the generator")
        scripts = {}
        for job, body in pinning.items():
            marker = f"      - name: {GENERATOR_STEP}\n"
            self.assertIn(marker, body, f"{job} must install the dependency the pin declares")
            step = body.split(marker, 1)[1].split("\n      - ", 1)[0]
            scripts[job] = textwrap.dedent(step.split("        run: |\n", 1)[1])
        return scripts

    def run_install_step(self, script, requirement=REQUIREMENT, pip_exit=0, checkout=True):
        """Execute a job's run block against a pinned declaration, offline."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "toolkit/.github").mkdir(parents=True)
            (root / "toolkit/.github/requirements-generator.txt").write_text(requirement)
            (root / "tmp").mkdir()
            shim = root / "bin/python"
            shim.parent.mkdir()
            shim.write_text(SHIM)
            shim.chmod(0o755)
            github_env = root / "github-env"
            github_env.touch()
            environment = {
                "PATH": f"{shim.parent}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "GITHUB_ENV": str(github_env),
                "TMPDIR": str(root / "tmp"),
                "SHIM_COPY": str(root / "pip-requirement.txt"),
                "PIP_EXIT": str(pip_exit),
            }
            if checkout:
                environment["CI_TOOLKIT_REPOSITORY"] = str(root / "toolkit")
            result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script],
                                    cwd=ROOT, capture_output=True, text=True, timeout=60,
                                    env=environment)
            handed = root / "pip-requirement.txt"
            return (result, github_env.read_text(),
                    handed.read_text() if handed.exists() else "",
                    str(shim), sorted(path.name for path in (root / "tmp").iterdir()))

    def test_the_generator_install_step_installs_the_declared_requirement(self):
        for job, script in self.install_steps().items():
            with self.subTest(job=job):
                result, github_env, handed, shim, leftovers = self.run_install_step(script)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("ruamel.yaml==0.19.1", handed,
                              "the step must hand pip the version the pin declares")
                self.assertIn("--hash=sha256:", handed, "the pinned requirement must stay hash-verified")
                self.assertEqual(github_env, f"CI_TOOLKIT_GENERATOR_PYTHON={shim}\n",
                                 "the step must advertise the interpreter it installed into")
                self.assertEqual(leftovers, [], "the step must not leave its requirement file behind")

    def test_the_generator_install_step_fails_when_it_cannot_install(self):
        script = self.install_steps()["native-core"]
        for reason, setup in (("pip fails", {"pip_exit": 1}),
                              ("the pin declares nothing", {"requirement": "# none\n"}),
                              ("the pin is not checked out", {"checkout": False})):
            with self.subTest(reason):
                result, github_env, _, _, leftovers = self.run_install_step(script, **setup)
                self.assertNotEqual(result.returncode, 0, f"the step passed when {reason}")
                self.assertEqual(github_env, "", f"a failed install still advertised an interpreter ({reason})")
                self.assertEqual(leftovers, [])

    def test_the_pinned_generator_reproduces_the_committed_bundles(self):
        interpreter = next((os.environ[name] for name in GENERATOR_PYTHON_VARIABLES
                            if os.environ.get(name)), None)
        if interpreter is None:
            self.skipTest(NO_GENERATOR)
        checkout, pin = self.checkout(), self.pin()
        result = subprocess.run([interpreter, str(checkout / "scripts/vendor_workflows.py"), str(ROOT),
                                 "--toolkit-repository", str(checkout), "--check"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0,
                         f"the generator pinned at {pin} does not reproduce the committed bundles; "
                         f"regenerate with it: {result.stdout}{result.stderr}")


if __name__ == "__main__":
    unittest.main()
