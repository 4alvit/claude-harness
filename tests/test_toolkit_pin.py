"""Prove the pinned toolkit commit provides everything the workflow lock declares.

The lock and the generated bundles are committed together, but the generator that
must read them lives in the toolkit at the pinned commit. A pin chosen before the
lock grew a feature only fails later, when someone vends again, so the pin's own
contract is checked here instead: the callers may only pass inputs the pinned
workflow declares, every locally patched bundle must be declared and referenced,
and the pinned commit's generator must understand the declarations it is asked to
honour. Everything except the last check reads committed files; that one needs a
toolkit checkout and is skipped when none is available.
"""
import json
import os
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / ".github/ci-toolkit-workflows.lock.json"
BROWSER_INPUT = "browser-success-report-retention-days"
QUALIFICATION_STEP = "Preserve verified release qualification"
EVIDENCE_STEP = "Preserve browser versions and synthetic failure diagnostics"
# Generated-source markers the vendoring script must contain to honour a lock that
# declares locally patched bundles. They name the failure modes, not an exact file.
LOCAL_SUPPORT_MARKERS = (
    "Invalid locally patched bundle map in lock",
    "A generated bundle cannot also be locally patched",
    "Missing locally patched bundle",
)
LOCAL = "local"


def read_lock():
    return json.loads(LOCK.read_text())


def remote_pin(reference):
    """The full source commit recorded in a lock's caller source reference."""
    source, _, pin = reference.partition("@")
    if not source.endswith(".yml") or not re.fullmatch(r"[0-9a-f]{40}", pin):
        raise AssertionError(f"lock source needs a full immutable commit: {reference}")
    return pin


def workflow_call_inputs(text):
    """Input names declared by a reusable workflow built either header or local."""
    lines = text.splitlines()
    start = next((index for index, line in enumerate(lines) if re.fullmatch(r"\s*workflow_call:\s*", line)), None)
    if start is None:
        return set()
    for index in range(start + 1, len(lines)):
        if not re.fullmatch(r"\s*inputs:\s*", lines[index]):
            continue
        indent = len(lines[index]) - len(lines[index].lstrip())
        names = set()
        for follower in lines[index + 1:]:
            if not follower.strip():
                continue
            current = len(follower) - len(follower.lstrip())
            if current <= indent:
                break
            name = re.fullmatch(r"\s*([A-Za-z0-9_-]+):\s*", follower)
            if name and current == indent + 2:
                names.add(name.group(1))
        return names
    return set()


def caller_jobs(text):
    """Map each caller job to its local bundle reference and the inputs it passes."""
    jobs, current, in_with = {}, None, False
    for line in text.splitlines():
        job = re.fullmatch(r"  ([A-Za-z0-9_-]+):\s*", line)
        if job:
            current, in_with = job.group(1), False
            jobs[current] = [None, set()]
            continue
        if current is None:
            continue
        uses = re.fullmatch(r"    uses: (\S+)(?:\s+#.*)?\s*", line)
        if uses:
            jobs[current][0], in_with = uses.group(1), False
            continue
        if re.fullmatch(r"    with:\s*", line):
            in_with = True
            continue
        if in_with:
            key = re.fullmatch(r"      ([A-Za-z0-9_-]+):.*", line)
            if key:
                jobs[current][1].add(key.group(1))
            elif line.strip() and not line.startswith("      "):
                in_with = False
    return jobs


def workflow_steps(text):
    """Split a workflow into step blocks so a step can be matched by name."""
    blocks, current = [], None
    for line in text.splitlines():
        step = re.fullmatch(r"\s*- name: (.+)", line)
        if step and (len(line) - len(line.lstrip())) <= 8:
            current = [step.group(1).strip("'\""), []]
            blocks.append(current)
            continue
        if current is not None:
            current[1].append(line)
    return {name: "\n".join(lines) for name, lines in blocks}


def toolkit_checkout():
    """A toolkit checkout that can resolve the pin, from the environment or a sibling."""
    candidates = []
    override = os.environ.get("CI_TOOLKIT_REPOSITORY")
    if override:
        candidates.append(Path(override))
    candidates.append(ROOT.parent / "venus-os-ci-toolkit")
    for candidate in candidates:
        if (candidate / ".git").exists():
            return candidate
    return None


class ToolkitPinTests(unittest.TestCase):
    def setUp(self):
        self.lock = read_lock()
        self.calls = self.lock["calls"]

    def test_callers_only_pass_inputs_the_pinned_workflow_declares(self):
        """A pin without a caller's input fails dispatch, so catch it before CI."""
        checked = 0
        for caller, jobs in self.calls.items():
            parsed = caller_jobs((ROOT / caller).read_text())
            for job_id, source in jobs.items():
                reference, passed = parsed[job_id]
                self.assertTrue(
                    reference.startswith("./.github/workflows/toolkit-"),
                    f"{caller}:{job_id} must call the local copy, not {reference}",
                )
                bundle = (ROOT / reference[2:])
                self.assertTrue(bundle.is_file(), f"{caller}:{job_id} references missing {reference}")
                declared = workflow_call_inputs(bundle.read_text())
                unknown = sorted(passed - declared)
                self.assertEqual(
                    unknown, [],
                    f"{caller}:{job_id} passes {unknown} that {bundle.name} "
                    f"(pinned at {remote_pin(source)}) does not declare",
                )
                checked += 1
        self.assertGreater(checked, 0, "the lock records no caller jobs to verify")

    def test_generated_bundles_record_the_pin_they_were_vendored_from(self):
        for caller, jobs in self.calls.items():
            parsed = caller_jobs((ROOT / caller).read_text())
            for job_id, source in jobs.items():
                reference, _ = parsed[job_id]
                header = (ROOT / reference[2:]).read_text().splitlines()[1]
                self.assertIn("@" + remote_pin(source), header,
                              f"{reference} was not vendored from the commit the lock records")

    def test_local_bundles_are_declared_referenced_and_not_generated(self):
        local = self.lock.get(LOCAL, {})
        self.assertTrue(local, "the lock must declare the locally patched bundles it keeps")
        for caller, jobs in local.items():
            parsed = caller_jobs((ROOT / caller).read_text())
            for job_id, patched in jobs.items():
                self.assertIn(job_id, parsed, f"{caller} no longer has job {job_id}")
                reference, _ = parsed[job_id]
                self.assertEqual(reference, "./" + patched,
                                 f"{caller}:{job_id} must call its declared local bundle")
                self.assertTrue((ROOT / patched).is_file(), f"missing locally patched {patched}")
                self.assertNotIn(patched, self.lock["files"],
                                 f"{patched} cannot be both generated and locally patched")

    def test_pinned_evidence_upload_bounds_retention_for_every_status(self):
        browser = [name for name, metadata in self.lock["files"].items()
                   if metadata.get("sha256") and "typescript-ci" in name]
        self.assertTrue(browser, "the lock records no vendored browser workflow")
        for name in browser:
            steps = workflow_steps((ROOT / name).read_text())
            evidence = steps[EVIDENCE_STEP]
            self.assertIn(BROWSER_INPUT, evidence,
                          f"{name} must bound the evidence retention with the caller's input")
            self.assertNotIn("job.status", evidence,
                             f"{name} must not branch the evidence retention on job.status")
            self.assertEqual(steps[QUALIFICATION_STEP].count("retention-days: 14"), 1,
                             f"{name} must keep release qualification evidence for 14 days")

    def test_pinned_commit_provides_the_local_bundle_support_the_lock_declares(self):
        """The pin's generator must understand the declarations this lock makes."""
        checkout = toolkit_checkout()
        if checkout is None:
            if os.environ.get("CI_REQUIRE_TOOLKIT_PIN") == "1":
                self.fail("no toolkit checkout: set CI_TOOLKIT_REPOSITORY to verify the pinned commit")
            self.skipTest("no toolkit checkout: set CI_TOOLKIT_REPOSITORY to verify the pinned commit")
        caller = ".github/workflows/tests.yml"
        browser_source = self.calls[caller]["browser-compatibility"]
        pin = remote_pin(browser_source)

        def show(spec):
            result = subprocess.run(["git", "-C", str(checkout), "show", spec],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0,
                             f"the pinned commit {pin} is not in {checkout}: {result.stderr.strip()}")
            return result.stdout

        generator = show(f"{pin}:scripts/vendor_workflows.py")
        for marker in LOCAL_SUPPORT_MARKERS:
            self.assertIn(marker, generator,
                          f"the generator at the pinned commit {pin} cannot honour the lock's "
                          f"local bundles (missing: {marker}); pin a commit that declares them")
        pinned = show(f"{pin}:.github/workflows/typescript-ci.yml")
        self.assertIn(BROWSER_INPUT, workflow_call_inputs(pinned),
                      f"the workflow pinned at {pin} does not declare {BROWSER_INPUT}")
        self.assertNotIn("job.status", pinned)


if __name__ == "__main__":
    unittest.main()
