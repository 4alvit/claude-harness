"""Upgrade exclusions require recoverable content, never names or file size alone."""
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import backup_plan as backup


# Fixed stock Git template, independent of the Git version installed on the host.
# https://github.com/git/git/blob/v2.43.0/templates/hooks--post-update.sample
STOCK_POST_UPDATE = b"""#!/bin/sh
#
# An example hook script to prepare a packed repository for use over
# dumb transports.
#
# To enable this hook, rename this file to "post-update".

exec git update-server-info
"""


class BackupPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.git_template = self.base / "empty-git-template"
        self.git_template.mkdir()
        self.root = self.base / "repo"
        self.root.mkdir()
        self.git(self.root, "init", "-q", "--template", str(self.git_template))
        self.git(self.root, "config", "user.name", "Fixture")
        self.git(self.root, "config", "user.email", "fixture@example.invalid")
        (self.root / ".gitignore").write_text(".state/\n.runs/\n")
        (self.root / "tracked.txt").write_text("source\n")
        self.git(self.root, "add", ".")
        self.git(self.root, "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")

    def git(self, root, *args):
        return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.DEVNULL).decode().strip()

    def write(self, relative, value=b"retained"):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)
        return path

    def model(self):
        content = b"GGUF" + b"model fixture" * 3
        digest = hashlib.sha256(content).hexdigest()
        blob = self.write(".state/local-model/models/blobs/sha256-" + digest, content)
        source = self.base / "retained-model.gguf"
        source.write_bytes(content)
        return digest, blob, source

    def gateway(self):
        path = self.root / ".state/gateway-pilot/source"
        path.mkdir(parents=True)
        # Older stock templates may intentionally be unknown to the production
        # allowlist. Build a known disposable checkout without inheriting them.
        self.git(path, "init", "-q", "--template", str(self.git_template))
        (path / ".git/hooks").mkdir(exist_ok=True)
        (path / ".git/info").mkdir(exist_ok=True)
        (path / ".git/hooks/post-update.sample").write_bytes(STOCK_POST_UPDATE)
        (path / ".git/description").write_bytes(backup.GIT_DESCRIPTION)
        (path / ".git/info/exclude").write_bytes(backup.GIT_EXCLUDE)
        self.git(path, "config", "user.name", "Fixture")
        self.git(path, "config", "user.email", "fixture@example.invalid")
        (path / "code.js").write_text("fixture\n")
        (path / ".gitignore").write_text("cache/\n")
        self.git(path, "add", ".")
        self.git(path, "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")
        branch = self.git(path, "branch", "--show-current")
        revision = self.git(path, "rev-parse", "HEAD")
        self.git(path, "checkout", "-q", "--detach")
        self.git(path, "branch", "-D", branch)
        self.git(path, "remote", "add", "origin", backup.REPOSITORY)
        self.git(path, "config", "--local", "--unset", "user.name")
        self.git(path, "config", "--local", "--unset", "user.email")
        # The deployed cache is a clone; a locally authored message is not disposable.
        (path / ".git/COMMIT_EDITMSG").unlink()
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(backup, "REVISION", revision).start()
        return path

    def test_unknown_data_and_unprovided_models_are_retained(self):
        self.model()
        self.write(".state/tokenizers/custom.json")
        self.write(".state/coordinator/jobs.sqlite3")
        self.write(".runs/receipt.json")
        plan = backup.create_plan(self.root)
        self.assertEqual(plan["excluded"], [])
        self.assertIn(".state", plan["archive_roots"])
        self.assertIn(".runs", plan["archive_roots"])
        self.assertFalse(plan["complete_installation_backup"])
        self.assertFalse(plan["quiescence_verified"])
        with self.assertRaises(backup.BackupPlanError):
            backup.verify_plan(plan)
        explicit = backup.create_plan(self.root, include_model_weights=True)
        self.assertEqual(backup.verify_plan(explicit), [])

    def test_verified_model_requires_external_identical_gguf(self):
        digest, blob, source = self.model()
        plan = backup.create_plan(self.root, model_copies={digest: source})
        self.assertEqual(backup.verify_plan(plan), [str(blob.relative_to(self.root))])
        self.assertEqual(plan["excluded"][0]["restore"]["path"], str(source))
        with self.assertRaises(backup.BackupPlanError):
            backup.create_plan(self.root, model_copies={digest: blob})
        source.write_bytes(b"changed")
        with self.assertRaises(backup.BackupPlanError):
            backup.verify_plan(plan)

    def test_wrong_hash_and_non_model_do_not_become_exclusions(self):
        digest = hashlib.sha256(b"not a model").hexdigest()
        self.write(".state/local-model/models/blobs/sha256-" + digest, b"not a model")
        source = self.base / "not-model"
        source.write_bytes(b"not a model")
        with self.assertRaises(backup.BackupPlanError):
            backup.create_plan(self.root, model_copies={digest: source})

    def test_symlink_restore_path_is_rejected(self):
        digest, _, source = self.model()
        link = self.base / "link"
        link.symlink_to(source)
        with self.assertRaises(backup.BackupPlanError):
            backup.create_plan(self.root, model_copies={digest: link})

    def test_tokenizer_hash_validation_keeps_unknown_and_corrupt_files(self):
        content = b'{"fixture":true}'
        digest = hashlib.sha256(content).hexdigest()
        registry = {"fixture": {"sha256": digest, "bytes": len(content), "repo": "fixture/model", "revision": "pinned"}}
        path = self.write(".state/tokenizers/" + digest + ".json", content)
        self.write(".state/tokenizers/notes.json", b"unique")
        with mock.patch.object(backup, "REGISTRY", registry):
            plan = backup.create_plan(self.root)
            self.assertEqual(backup.verify_plan(plan), [str(path.relative_to(self.root))])
            path.write_bytes(b"changed")
            with self.assertRaises(backup.BackupPlanError):
                backup.verify_plan(plan)
            self.assertFalse(backup.create_plan(self.root)["excluded"])

    def test_gateway_clean_pinned_checkout_only(self):
        path = self.gateway()
        plan = backup.create_plan(self.root)
        self.assertEqual(backup.verify_plan(plan), [".state/gateway-pilot/source"])
        (path / "code.js").write_text("modified\n")
        with self.assertRaises(backup.BackupPlanError):
            backup.verify_plan(plan)
        self.assertFalse(backup.create_plan(self.root)["excluded"])

    def test_gateway_ignored_data_and_stashes_must_be_preserved(self):
        path = self.gateway()
        (path / "cache").mkdir()
        (path / "cache/user-data").write_text("not disposable just because ignored")
        self.assertFalse(backup.create_plan(self.root)["excluded"])
        (path / "cache/user-data").unlink()
        (path / "cache").rmdir()
        (path / "code.js").write_text("local change")
        self.git(path, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                 "stash", "push", "-m", "preserve")
        self.assertFalse(backup.create_plan(self.root)["excluded"])

    def test_hidden_index_modification_is_not_reproducible(self):
        path = self.gateway()
        self.git(path, "update-index", "--assume-unchanged", "code.js")
        (path / "code.js").write_text("hidden data")
        self.assertFalse(backup.create_plan(self.root)["excluded"])

    def test_custom_git_refs_hooks_and_config_are_retained(self):
        path = self.gateway()
        self.git(path, "update-ref", "refs/notes/local", "HEAD")
        self.assertFalse(backup.create_plan(self.root)["excluded"])
        self.git(path, "update-ref", "-d", "refs/notes/local")
        hook = path / ".git/hooks/post-checkout"
        hook.write_text("local hook")
        self.assertFalse(backup.create_plan(self.root)["excluded"])
        hook.unlink()
        self.git(path, "config", "--local", "user.name", "Local identity")
        self.assertFalse(backup.create_plan(self.root)["excluded"])

    def test_symlinked_gateway_git_is_retained(self):
        path = self.gateway()
        metadata = self.base / "gateway-metadata"
        (path / ".git").rename(metadata)
        (path / ".git").symlink_to(metadata, target_is_directory=True)
        self.assertFalse(backup.create_plan(self.root)["excluded"])

    def test_gateway_custom_metadata_is_retained_and_invalidates_old_plan(self):
        path = self.gateway()
        plan = backup.create_plan(self.root)
        self.assertEqual(backup.verify_plan(plan), [".state/gateway-pilot/source"])
        for name in ("info/attributes", "info/exclude", "description", "local-notes",
                     "hooks/post-update.sample", "hooks/pre-commit.sample", "hooks/custom.sample",
                     "objects/info/local-notes",
                     "objects/local-notes", "logs/local-notes", "refs/local-notes"):
            with self.subTest(name=name):
                target = path / ".git" / name
                original = target.read_bytes() if target.exists() else None
                content = b"Unique local metadata that must be backed up.\n"
                target.write_bytes(content)
                self.assertFalse(backup.create_plan(self.root)["excluded"])
                with self.assertRaises(backup.BackupPlanError):
                    backup.verify_plan(plan)
                self.assertEqual(target.read_bytes(), content)
                if original is None:
                    target.unlink()
                else:
                    target.write_bytes(original)
        self.assertEqual(backup.verify_plan(plan), [".state/gateway-pilot/source"])

    def test_gateway_nested_symlink_and_fifo_metadata_are_retained(self):
        path = self.gateway()
        external = self.base / "unique-local-metadata"
        external.write_text("must not be lost")
        link = path / ".git/info/attributes"
        link.symlink_to(external)
        self.assertFalse(backup.create_plan(self.root)["excluded"])
        link.unlink()
        os.mkfifo(link)
        self.assertFalse(backup.create_plan(self.root)["excluded"])
        self.assertEqual(external.read_text(), "must not be lost")

    def test_git_environment_does_not_redirect_checks_to_another_repository(self):
        with mock.patch.dict(os.environ, {"GIT_DIR": "/missing/git", "GIT_WORK_TREE": "/missing/tree"}):
            self.assertEqual(backup.create_plan(self.root)["root"], str(self.root))

    def test_edited_manifest_cannot_exclude_coordinator_or_run_evidence(self):
        plan = backup.create_plan(self.root)
        for relative in [".state/coordinator", ".runs", "../outside"]:
            changed = copy.deepcopy(plan)
            changed["excluded"].append({"path": relative, "kind": "pinned_git_checkout", "restore": {}})
            with self.assertRaises(backup.BackupPlanError):
                backup.verify_plan(changed)

    def test_dirty_primary_and_changed_head_fail_verification(self):
        plan = backup.create_plan(self.root)
        (self.root / "tracked.txt").write_text("changed")
        with self.assertRaises(backup.BackupPlanError):
            backup.verify_plan(plan)
        self.git(self.root, "add", "tracked.txt")
        self.git(self.root, "-c", "commit.gpgsign=false", "commit", "-qm", "changed")
        with self.assertRaises(backup.BackupPlanError):
            backup.verify_plan(plan)

    def test_missing_external_state_is_explicit_and_blocks_archive_verification(self):
        plan = backup.create_plan(self.root, external_states={"schedules": self.base / "missing"})
        self.assertFalse(plan["external_state"]["schedules"]["directory_exists"])
        with self.assertRaises(backup.BackupPlanError):
            backup.verify_plan(plan)

    def test_archive_output_must_not_be_inside_an_input_directory(self):
        external = self.base / "state"
        external.mkdir()
        plan = backup.create_plan(self.root, external_states={"state": external})
        for output in [self.root, self.root / "backups", external / "backups"]:
            with self.assertRaises(backup.BackupPlanError):
                backup.verify_plan(plan, output_dir=output)
        self.assertEqual(backup.verify_plan(plan, output_dir=self.base / "backups"), [])

    def test_manifest_reader_rejects_fifo_symlink_and_oversize_input(self):
        fifo = self.base / "fifo"
        os.mkfifo(fifo)
        with self.assertRaises(backup.BackupPlanError):
            backup._read_manifest(fifo)
        large = self.base / "large"
        large.write_bytes(b" " * (1024 * 1024 + 1))
        with self.assertRaises(backup.BackupPlanError):
            backup._read_manifest(large)
        link = self.base / "link"
        link.symlink_to(large)
        with self.assertRaises(backup.BackupPlanError):
            backup._read_manifest(link)
        regular = self.base / "manifest.json"
        regular.write_text('{"fixture":true}')
        self.assertEqual(backup._read_manifest(regular), {"fixture": True})

    def test_real_tar_consumes_verified_exclusions_and_keeps_provenance(self):
        digest, blob, source = self.model()
        coordinator = self.write(".state/coordinator/jobs.sqlite3", b"state fixture")
        receipt = self.write(".runs/old-run/receipt.json", b"evidence fixture")
        config = self.write(".state/local-model/config.json", b"config fixture")
        plan = backup.create_plan(self.root, model_copies={digest: source})
        manifest = self.base / "manifest.json"
        manifest.write_text(json.dumps(plan))
        tool = Path(__file__).resolve().parents[1] / "bin/harness-backup-plan"
        output = subprocess.check_output([sys.executable, str(tool), "verify", str(manifest)])
        excludes = self.base / "exclusions.txt"
        excludes.write_bytes(output)
        archive = self.base / "private-state.tar.gz"
        subprocess.run(["tar", "--exclude-from=" + str(excludes), "-czf", str(archive),
                        *plan["archive_roots"]], cwd=self.root, check=True)
        with tarfile.open(archive) as stored:
            names = stored.getnames()
            self.assertNotIn(str(blob.relative_to(self.root)), names)
            for path in (coordinator, receipt, config):
                self.assertEqual(stored.extractfile(str(path.relative_to(self.root))).read(), path.read_bytes())
        self.assertTrue(blob.exists())
        self.assertTrue(source.exists())


if __name__ == "__main__":
    unittest.main()
