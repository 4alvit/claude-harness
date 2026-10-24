"""Independent adversarial review of GitHub approval and cleanup boundaries."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import github_maintenance as gh
from test_github_maintenance import FakeClient, HEAD, FILES, REPO


class IndependentGitHubMaintenanceReview(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.client = FakeClient()
        self.receipt = {"head_sha": HEAD, "files_sha256": gh.files_digest(FILES)}

    def test_unconfirmed_approval_never_advances_to_merge(self):
        for index, response in enumerate((None, {}, {"id": 1, "state": "COMMENTED", "commit_id": HEAD},
                                          {"id": 1, "state": "APPROVED", "commit_id": "c" * 40},
                                          {"id": True, "state": "APPROVED", "commit_id": HEAD})):
            with self.subTest(response=response):
                client = FakeClient()
                client.decision = None
                original = client.request
                def request(endpoint, **kwargs):
                    result = original(endpoint, **kwargs)
                    return response if endpoint.endswith("/reviews") else result
                client.request = request
                directory = self.root / str(index)
                directory.mkdir(mode=0o700)
                result = gh.apply_renovate(client, directory, REPO, 1, self.receipt)
                self.assertEqual(result["state"], "approval_uncertain")
                self.assertFalse(any(c[0].endswith("/merge") for c in client.calls))
                gh.apply_renovate(client, directory, REPO, 1, self.receipt)
                self.assertEqual(sum(c[0].endswith("/reviews") for c in client.calls), 1)

    def test_docker_version_bump_cannot_remove_digest_pin(self):
        old = "FROM image:1@sha256:" + "a" * 64
        new = "FROM image:2"
        files = [{"filename": "Dockerfile", "sha": "b" * 40, "status": "modified", "additions": 1,
                  "deletions": 1, "changes": 2, "patch": "@@ -1 +1 @@\n-" + old + "\n+" + new}]
        self.assertFalse(gh.pins_only(files))
        files[0]["patch"] += "@sha256:" + "c" * 64
        self.assertTrue(gh.pins_only(files))

    def test_combined_failure_outside_first_status_page_blocks_approval(self):
        original = self.client.request
        def request(endpoint, **kwargs):
            result = original(endpoint, **kwargs)
            if endpoint.endswith("/status"):
                return {"state": "failure", "total_count": 31,
                        "statuses": [{"state": "success"}] * 30}
            return result
        self.client.request = request
        plan = gh.inspect_renovate(self.client, REPO, 1, self.receipt)
        self.assertFalse(plan["eligible_for_approval"])

    def test_final_head_change_is_waiting_not_merge_attempt(self):
        original = self.client.request
        reads = 0
        def request(endpoint, **kwargs):
            nonlocal reads
            result = original(endpoint, **kwargs)
            if endpoint.endswith("/pulls/1"):
                reads += 1
                if reads >= 3:
                    result["head"]["sha"] = "c" * 40
            return result
        self.client.request = request
        result = gh.apply_renovate(self.client, self.root, REPO, 1, self.receipt)
        self.assertEqual(result["state"], "approved_waiting_gates")
        self.assertFalse(any(c[0].endswith("/merge") for c in self.client.calls))

    def test_process_death_after_approval_reservation_does_not_replay(self):
        original = self.client.request
        def request(endpoint, **kwargs):
            if endpoint.endswith("/reviews"):
                raise KeyboardInterrupt()
            return original(endpoint, **kwargs)
        self.client.request = request
        with self.assertRaises(KeyboardInterrupt):
            gh.apply_renovate(self.client, self.root, REPO, 1, self.receipt)
        self.client.request = original
        result = gh.apply_renovate(self.client, self.root, REPO, 1, self.receipt)
        self.assertEqual(result["state"], "approval_uncertain")
        self.assertFalse(any(c[0].endswith(("/reviews", "/merge")) for c in self.client.calls))

    def test_blocked_candidate_does_not_starve_later_eligible_pr(self):
        original = self.client.pages
        def pages(endpoint, **kwargs):
            if endpoint.endswith("/pulls?state=open"):
                return [{"number": number, "user": {"login": gh.BOT_LOGIN, "id": gh.BOT_ID},
                         "head": {"sha": HEAD, "ref": "renovate/dependency"},
                         "title": "Dependency update", "html_url": "https://github.com/owner/repo/pull/" + str(number)}
                        for number in (1, 2)]
            return original(endpoint, **kwargs)
        self.client.pages = pages
        seen = []
        def apply(client, directory, repository, number, *args, **kwargs):
            seen.append(number)
            return {"state": "blocked" if number == 1 else "merged", "mutation_started": number != 1}
        config = {"owners": ["owner"], "apply_renovate": True, "auto_review_pins": True, "max_merges": 1}
        with mock.patch.object(gh, "apply_renovate", side_effect=apply):
            gh.run_maintenance(config, self.root, client=self.client)
        self.assertEqual(seen, [1, 2])

    def cleanup_client(self, *, branch_sha=HEAD, protected=False, other_open=False):
        gh._save(self.root / "actions.json", {REPO + "#1@" + HEAD: {"state": "merged"}})
        client = self.client
        client.pull.update(merged=True, state="closed")
        original_request, original_pages = client.request, client.pages
        def request(endpoint, **kwargs):
            if endpoint == "repos/" + REPO:
                return {"default_branch": "main"}
            if "/branches/" in endpoint:
                return {"protected": protected, "commit": {"sha": branch_sha}}
            return original_request(endpoint, **kwargs)
        def pages(endpoint, **kwargs):
            if "/pulls?" in endpoint:
                return [{"number": 2}] if other_open else []
            return original_pages(endpoint, **kwargs)
        client.request, client.pages = request, pages
        client.delete_branch_lease = mock.Mock()
        return client

    def test_cleanup_uses_exact_old_head_lease(self):
        client = self.cleanup_client()
        result = gh.cleanup_merged_branch(client, self.root, REPO, 1, HEAD)
        self.assertEqual(result["state"], "deleted")
        client.delete_branch_lease.assert_called_once_with(REPO, "renovate/pkg", HEAD)

    def test_cleanup_blocks_reused_head_or_other_open_pull(self):
        for changes in ({"branch_sha": "c" * 40}, {"protected": True}, {"other_open": True}):
            with self.subTest(changes=changes):
                client = self.cleanup_client(**changes)
                result = gh.cleanup_merged_branch(client, self.root, REPO, 1, HEAD)
                self.assertEqual(result["state"], "cleanup_blocked")
                client.delete_branch_lease.assert_not_called()

    def test_cleanup_lost_ack_does_not_replay_delete(self):
        client = self.cleanup_client()
        client.delete_branch_lease.side_effect = gh.GitHubError("Lost acknowledgement")
        self.assertEqual(gh.cleanup_merged_branch(client, self.root, REPO, 1, HEAD)["state"], "cleanup_uncertain")
        client.delete_branch_lease.side_effect = None
        self.assertEqual(gh.cleanup_merged_branch(client, self.root, REPO, 1, HEAD)["state"], "cleanup_uncertain")
        client.delete_branch_lease.assert_called_once()


if __name__ == "__main__":
    unittest.main()
