"""Independent path, scope and lifecycle checks for repository review jobs."""
import json
import unittest
import test_recurring_analysis as fixtures
from recurring_analysis import sync_reviews


class IndependentAnalysisReview(unittest.TestCase):
    setUp = fixtures.ReviewSyncTests.setUp
    snapshot = fixtures.ReviewSyncTests.snapshot

    def test_long_repository_name_gets_valid_bounded_job_key(self):
        self.snapshot({"fixture/" + "a" * 100: {}})
        self.assertEqual(sync_reviews(self.store, self.config)["repository_jobs"], 1)
        reviews = [row for row in self.store.list() if row["kind"] == "model-analysis"]
        self.assertEqual(len(reviews), 1)
        self.assertLessEqual(len(reviews[0]["job_key"]), 128)

    def test_source_repository_allowlist_applies_to_derived_jobs(self):
        source = self.store.create({"kind": "github-maintenance", "interval_seconds": 3600,
                                    "task": {"owners": ["fixture"], "repositories": ["fixture/allowed"]},
                                    "models": []}, "restricted-source")
        config = json.loads(self.config.read_text())
        config["github_job_id"] = source["job_id"]
        self.config.write_text(json.dumps(config))
        folder = self.store.state_dir / source["job_id"] / "github"
        folder.mkdir(parents=True)
        (folder / "snapshot.json").write_text(json.dumps({"repositories": {"fixture/outside": {}},
                                                         "observed_at": "2026-10-24T00:00:00Z"}))
        (folder / "report.json").write_text(json.dumps({"observed_at": "2026-10-24T00:00:00Z"}))
        with self.assertRaises(ValueError):
            sync_reviews(self.store, self.config)
        self.assertFalse(any(row["kind"] == "model-analysis" for row in self.store.list()))

    def test_disabling_factory_pauses_existing_owned_reviews(self):
        self.snapshot({"fixture/one": {}})
        sync_reviews(self.store, self.config)
        config = json.loads(self.config.read_text())
        config["enabled"] = False
        self.config.write_text(json.dumps(config))
        sync_reviews(self.store, self.config)
        reviews = [row for row in self.store.list() if row["kind"] == "model-analysis"]
        self.assertEqual(len(reviews), 1)
        self.assertFalse(reviews[0]["enabled"])
        self.assertTrue(self.store.status(self.job["job_id"])["enabled"])

    def test_intermediate_owner_symlink_does_not_write_outside_review_root(self):
        self.snapshot({"fixture/one": {}})
        review_root = self.store.state_dir / "project-reviews" / self.job["job_id"]
        review_root.mkdir(parents=True)
        outside = self.root / "outside"
        outside.mkdir()
        (review_root / "fixture").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(ValueError):
            sync_reviews(self.store, self.config)
        self.assertFalse((outside / "one" / "github-evidence.json").exists())


if __name__ == "__main__":
    unittest.main()
