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

    def test_ci_jobs_install_the_generator_their_pin_declares(self):
        pinning = {job: body for job, body in job_bodies((ROOT / CALLER).read_text()).items()
                   if "fetch-toolkit-pin" in body}
        self.assertEqual(set(pinning), {"native-core", "fixtures"},
                         "both suite jobs fetch the pin, so both must run the generator")
        for job, body in pinning.items():
            self.assertIn("install-pinned-generator.sh", body,
                          f"{job} must install the ruamel.yaml version the pin declares")
            self.assertIn("CI_TOOLKIT_GENERATOR_PYTHON=", body,
                          f"{job} must point the generator check at that interpreter")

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
