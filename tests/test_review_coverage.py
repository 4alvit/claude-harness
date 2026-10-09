"""Actual Git diff bundles bind coverage and findings to changed lines."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import review_coverage as coverage


class ReviewCoverageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        (self.repo / "app.py").write_text("first = 1\nsecond = 2\nthird = 3\n")
        (self.repo / "old.txt").write_text("removed\n")
        self.commit()
        self.base = self.git("rev-parse", "HEAD")
        (self.repo / "app.py").write_text("first = 1\nsecond = 9\nthird = 3\n")
        (self.repo / "old.txt").unlink()
        (self.repo / "image.bin").write_bytes(b"\0binary\0")
        self.commit()
        self.candidate = {"candidate_id": "candidate-fixture", "repository": str(self.repo),
                          "base_commit": self.base, "commit": self.git("rev-parse", "HEAD")}
        self.bundle = coverage.build(self.candidate, self.root / "bundles")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], stderr=subprocess.DEVNULL).decode().strip()

    def commit(self):
        self.git("add", "-A")
        self.git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")

    def review(self):
        return {"coverage": {"manifest_sha256": self.bundle["sha256"], "reviewed_file_ids": [0, 1, 2]},
                "findings": [{"location": {"path": "app.py", "side": "new", "line": 2}}]}

    def test_bundles_are_deterministic_include_deletion_and_binary(self):
        self.assertEqual(self.bundle, coverage.build(self.candidate, self.root / "bundles"))
        self.assertEqual([f["path"] for f in self.bundle["manifest"]["files"]], ["app.py", "image.bin", "old.txt"])
        review = self.review()
        coverage.validate(review, self.bundle)
        review["findings"] = [{"location": {"path": "old.txt", "side": "old", "line": 1}},
                              {"location": {"path": "image.bin", "side": "file", "line": 0}}]
        coverage.validate(review, self.bundle)

    def test_missing_duplicate_boolean_coverage_or_wrong_digest_rejected(self):
        for ids in ([0, 1], [0, 1, 1, 2], [False, 1, 2]):
            review = self.review()
            review["coverage"]["reviewed_file_ids"] = ids
            with self.assertRaises(ValueError): coverage.validate(review, self.bundle)
        review = self.review()
        review["coverage"]["manifest_sha256"] = "wrong"
        with self.assertRaises(ValueError): coverage.validate(review, self.bundle)

    def test_unchanged_lines_unknown_paths_and_binary_text_anchors_rejected(self):
        for location in ({"path": "app.py", "side": "new", "line": 1},
                         {"path": "unknown", "side": "new", "line": 1},
                         {"path": "image.bin", "side": "new", "line": 1},
                         {"path": "app.py", "side": "file", "line": 0}):
            review = self.review()
            review["findings"][0]["location"] = location
            with self.assertRaises(ValueError): coverage.validate(review, self.bundle)

    def test_bundle_tamper_and_overwide_candidate_fail_closed(self):
        (self.root / "bundles" / "file-000.diff").write_text("substituted")
        with self.assertRaises(ValueError): coverage.build(self.candidate, self.root / "bundles")
        for index in range(coverage.MAX_FILES):
            (self.repo / f"extra-{index}.txt").write_text("extra\n")
        self.commit()
        self.candidate["commit"] = self.git("rev-parse", "HEAD")
        with self.assertRaises(ValueError): coverage.build(self.candidate, self.root / "wide")


    def test_literal_glob_filename_cannot_capture_a_sibling_diff(self):
        (self.repo / "star*.txt").write_text("literal-file-change\n")
        (self.repo / "star-other.txt").write_text("unrelated-file-change\n")
        self.commit()
        candidate = dict(self.candidate, commit=self.git("rev-parse", "HEAD"))
        directory = self.root / "literal-bundles"
        bundle = coverage.build(candidate, directory)
        entry = next(item for item in bundle["manifest"]["files"] if item["path"] == "star*.txt")
        text = (directory / entry["bundle"]).read_text()
        self.assertIn("literal-file-change", text)
        self.assertNotIn("unrelated-file-change", text)
        self.assertEqual(len(entry["hunks"]), 1)

    def test_repo_interhunk_config_cannot_admit_unchanged_lines(self):
        (self.repo / "app.py").write_text("first = 7\nsecond = 2\nthird = 8\n")
        self.commit()
        self.git("config", "diff.interHunkContext", "100")
        candidate = dict(self.candidate, commit=self.git("rev-parse", "HEAD"))
        bundle = coverage.build(candidate, self.root / "disjoint-bundles")
        entry = next(item for item in bundle["manifest"]["files"] if item["path"] == "app.py")
        self.assertEqual(len(entry["hunks"]), 2)
        review = {"coverage": {"manifest_sha256": bundle["sha256"], "reviewed_file_ids": list(range(len(bundle["manifest"]["files"])))},
                  "findings": [{"location": {"path": "app.py", "side": "new", "line": 2}}]}
        with self.assertRaisesRegex(ValueError, "changed hunk"):
            coverage.validate(review, bundle)
