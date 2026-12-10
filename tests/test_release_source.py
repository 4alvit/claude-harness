"""Source release integrity does not depend on network, providers or GitHub."""
from __future__ import annotations

import gzip
import importlib.util
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import tarfile
import tempfile
import unittest
from unittest import mock


SPEC = importlib.util.spec_from_file_location(
    "release_source", Path(__file__).resolve().parents[1] / "scripts" / "release-source.py")
assert SPEC and SPEC.loader
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


class SourceReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.command("init", "-q")
        self.command("config", "user.name", "Release Fixture")
        self.command("config", "user.email", "fixture@example.invalid")
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "über-説明.md").write_text("Пример français 日本語\n", encoding="utf-8")
        (self.repo / "empty.txt").touch()
        (self.repo / "run").write_text("#!/bin/sh\nprintf fixture\n", encoding="utf-8")
        (self.repo / "run").chmod(0o755)
        self.command("add", ".")
        self.command("-c", "commit.gpgsign=false", "commit", "-qm", "Synthetic release fixture")
        self.commit = self.command("rev-parse", "HEAD").strip()
        self.bundle = self.root / "bundle"

    def command(self, *args, input_data=None):
        env = dict(os.environ, GIT_AUTHOR_DATE="2026-10-20T10:00:00+0000",
                   GIT_COMMITTER_DATE="2026-10-20T10:00:00+0000",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_COUNT="0")
        with tempfile.TemporaryFile() as request:
            if input_data is not None:
                request.write(input_data)
                request.seek(0)
            return subprocess.check_output(
                ["git", "-C", str(self.repo), *args], stdin=request,
                env=env, text=True, stderr=subprocess.DEVNULL)

    def build(self):
        return release.build(self.repo, self.commit, "0.1.0-beta.3", self.bundle)

    def read_manifest(self):
        return json.loads((self.bundle / "release-manifest.json").read_text(encoding="utf-8"))

    def rewrite(self, transform=None, manifest_transform=None):
        """Re-sign hashes after structural tampering to exercise more than SHA checks."""
        manifest = self.read_manifest()
        archive_path = self.bundle / manifest["archive"]["name"]
        if transform is not None:
            with tarfile.open(fileobj=io.BytesIO(gzip.decompress(archive_path.read_bytes())), mode="r:") as source:
                entries = [(m, source.extractfile(m).read() if m.isfile() else b"") for m in source]
            entries = transform(entries)
            raw = io.BytesIO()
            with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as target:
                for entry, content in entries:
                    target.addfile(entry, io.BytesIO(content) if entry.isfile() else None)
            archive_path.write_bytes(gzip.compress(raw.getvalue(), mtime=0))
        archive_data = archive_path.read_bytes()
        manifest["archive"]["bytes"] = len(archive_data)
        manifest["archive"]["sha256"] = release.sha256(archive_data)
        if manifest_transform:
            manifest_transform(manifest)
        encoded = release.canonical_json(manifest)
        (self.bundle / "release-manifest.json").write_bytes(encoded)
        (self.bundle / "SHA256SUMS").write_bytes(
            release.checksum_text(manifest["archive"]["name"], archive_data, encoded))

    def test_reproducible_dirty_checkout_and_modes(self):
        result = self.build()
        (self.repo / "run").write_text("uncommitted sensitive value")
        (self.repo / ".env").write_text("untracked sensitive value")
        second = self.root / "again"
        release.build(self.repo, self.commit, "0.1.0-beta.3", second)
        for path in self.bundle.iterdir():
            self.assertEqual(path.read_bytes(), (second / path.name).read_bytes())
        self.assertEqual(result["artifact_kind"], "source-preview")
        self.assertIn("no signature, CI", result["verification"])
        files = {entry["path"]: entry for entry in self.read_manifest()["files"]}
        self.assertEqual(files["run"]["mode"], "0755")
        self.assertEqual(files["empty.txt"]["bytes"], 0)
        self.assertIn("docs/über-説明.md", files)
        self.assertEqual(result, release.verify(self.bundle))

    def test_release_candidate_bundle_has_qualified_kind(self):
        self.bundle = self.root / "rc-bundle"
        result = release.build(self.repo, self.commit, "0.1.0-rc.1", self.bundle)
        self.assertEqual(result["artifact_kind"], "release-candidate")
        self.assertEqual(self.read_manifest()["artifact_kind"], "release-candidate")
        self.assertEqual(result, release.verify(self.bundle))
        self.rewrite(manifest_transform=lambda manifest: manifest.__setitem__(
            "artifact_kind", "source-preview"))
        with self.assertRaisesRegex(release.ReleaseError, "does not match the release channel"):
            release.verify(self.bundle)

    def test_stable_bundle_has_stable_kind(self):
        self.bundle = self.root / "stable-bundle"
        result = release.build(self.repo, self.commit, "0.1.0", self.bundle)
        self.assertEqual(result["artifact_kind"], "stable-release")
        self.assertEqual(self.read_manifest()["artifact_kind"], "stable-release")
        self.assertEqual(result, release.verify(self.bundle))
        self.rewrite(manifest_transform=lambda manifest: manifest.__setitem__(
            "artifact_kind", "release-candidate"))
        with self.assertRaisesRegex(release.ReleaseError, "does not match the release channel"):
            release.verify(self.bundle)

    def test_requires_explicit_commit_supported_version_and_unused_directory(self):
        for revision, version in [("HEAD", "0.1.0-beta.3"),
                                  (self.commit, "../beta.3"), (self.commit, "0.1.0-beta.0"),
                                  (self.commit, "0.1.0-rc.0"), (self.commit, "0.1.0-preview.1"),
                                  (self.commit, "v0.1.0")]:
            with self.subTest(revision=revision, version=version), self.assertRaises(release.ReleaseError):
                release.build(self.repo, revision, version, self.bundle)
        self.build()
        with self.assertRaisesRegex(release.ReleaseError, "already exists"):
            self.build()

    def test_ignores_local_replace_refs_for_exact_commit_provenance(self):
        original_tree = self.command("rev-parse", "HEAD^{tree}").strip()
        (self.repo / "run").write_text("replacement content\n", encoding="utf-8")
        self.command("add", "run")
        self.command("-c", "commit.gpgsign=false", "commit", "-qm", "Replacement fixture")
        replacement = self.command("rev-parse", "HEAD").strip()
        self.command("replace", self.commit, replacement)
        self.assertNotEqual(self.command("rev-parse", self.commit + "^{tree}").strip(), original_tree)
        result = self.build()
        self.assertEqual(result["commit"], self.commit)
        self.assertEqual(result["tree"], original_tree)
        files = {entry["path"]: entry for entry in self.read_manifest()["files"]}
        self.assertEqual(files["run"]["sha256"], release.sha256(b"#!/bin/sh\nprintf fixture\n"))

    def test_missing_promisor_blobs_do_not_trigger_lazy_fetch(self):
        self.command("config", "uploadpack.allowFilter", "true")
        partial = self.root / "partial"
        subprocess.run(["git", "-c", "protocol.file.allow=always", "clone",
                        "--filter=blob:none", "--no-checkout", self.repo.as_uri(), str(partial)],
                       check=True, capture_output=True)
        def missing_objects():
            output = subprocess.check_output(
                ["git", "-C", str(partial), "rev-list", "--objects", "--missing=print", "HEAD"],
                text=True)
            return {line for line in output.splitlines() if line.startswith("?")}
        missing = missing_objects()
        self.assertTrue(missing, "Fixture must contain genuinely missing promisor objects")
        with self.assertRaises(release.ReleaseError):
            release.build(partial, self.commit, "0.1.0-beta.3", self.bundle)
        self.assertEqual(missing_objects(), missing)
        self.assertFalse(self.bundle.exists())

    def test_large_batch_completes_without_duplex_pipe_deadlock(self):
        # A real large Git tree without 1024 checkout writes or commit hooks.
        blob = self.command("hash-object", "-w", "--stdin",
                            input_data=b"synthetic source\n" * 128).strip()
        large = self.command("hash-object", "-w", "--stdin",
                             input_data=b"large source fixture\n" * 8192).strip()
        entries = "".join(f"100644 blob {blob}\tfile-{number:04}.txt\n" for number in range(1024))
        entries += f"100644 blob {large}\tlarge.txt\n"
        tree = self.command("mktree", input_data=entries.encode("ascii")).strip()
        self.commit = self.command("commit-tree", tree, "-m", "Batch exceeds pipe capacity").strip()
        with tempfile.TemporaryFile() as log:
            process = subprocess.Popen(
                [os.sys.executable, release.__file__, "build", "--repo", str(self.repo),
                 "--commit", self.commit, "--version", "0.1.0-beta.3",
                 "--output-dir", str(self.bundle)],
                stdout=log, stderr=log, start_new_session=True)
            try:
                process.wait(timeout=90)
            except subprocess.TimeoutExpired:
                self.fail("Large source build exceeded 90 seconds; possible pipe deadlock")
            finally:
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait(timeout=5)
            log.seek(0)
            self.assertEqual(process.returncode, 0, log.read().decode(errors="replace"))
        self.assertEqual(release.verify(self.bundle)["files"], 1025)

    def test_git_timeout_is_reported_as_release_error(self):
        with mock.patch.object(release.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("git", 60)):
            with self.assertRaisesRegex(release.ReleaseError, "timed out after 60 seconds"):
                release.git(self.repo, "cat-file", "--batch-check", input_data=b"fixture\n")

    def test_rejects_git_symlink(self):
        (self.repo / "link").symlink_to("run")
        self.command("add", "link")
        self.command("-c", "commit.gpgsign=false", "commit", "-qm", "Symlink fixture")
        self.commit = self.command("rev-parse", "HEAD").strip()
        with self.assertRaisesRegex(release.ReleaseError, "symlinks"):
            self.build()
        self.assertFalse(self.bundle.exists())

    def test_rejects_committed_private_path(self):
        (self.repo / ".state").mkdir()
        (self.repo / ".state" / "session.json").write_text("{}")
        self.command("add", ".state")
        self.command("-c", "commit.gpgsign=false", "commit", "-qm", "Private path fixture")
        self.commit = self.command("rev-parse", "HEAD").strip()
        with self.assertRaisesRegex(release.ReleaseError, "private"):
            self.build()

    def test_changed_archive_and_manifest_are_detected(self):
        self.build()
        manifest = self.read_manifest()
        archive = self.bundle / manifest["archive"]["name"]
        original = archive.read_bytes()
        archive.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
        with self.assertRaisesRegex(release.ReleaseError, "SHA-256"):
            release.verify(self.bundle)
        archive.write_bytes(original)
        path = self.bundle / "release-manifest.json"
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaisesRegex(release.ReleaseError, "SHA256SUMS"):
            release.verify(self.bundle)

    def test_rejects_traversal_even_with_updated_hashes(self):
        self.build()
        def change(entries):
            entries[-1][0].name = self.read_manifest()["archive"]["prefix"] + "/../outside"
            return entries
        self.rewrite(change)
        with self.assertRaisesRegex(release.ReleaseError, "Unsafe archive path"):
            release.verify(self.bundle)

    def test_rejects_links_and_special_files_even_with_updated_hashes(self):
        self.build()
        original = {p.name: p.read_bytes() for p in self.bundle.iterdir()}
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE):
            with self.subTest(kind=kind):
                for name, data in original.items():
                    (self.bundle / name).write_bytes(data)
                def change(entries):
                    entry = entries[-1][0]
                    entry.type, entry.linkname, entry.size = kind, "../outside", 0
                    return entries
                self.rewrite(change)
                with self.assertRaisesRegex(release.ReleaseError, "links and special"):
                    release.verify(self.bundle)

    def test_rejects_bad_modes_and_duplicate_or_missing_entries(self):
        self.build()
        original = {p.name: p.read_bytes() for p in self.bundle.iterdir()}
        def bad_mode(entries):
            entries[-1][0].mode = 0o4755
            return entries
        for change in (bad_mode, lambda entries: entries + [entries[-1]], lambda entries: entries[:-1]):
            with self.subTest(change=change):
                for name, data in original.items():
                    (self.bundle / name).write_bytes(data)
                self.rewrite(change)
                with self.assertRaises(release.ReleaseError):
                    release.verify(self.bundle)

    def test_rejects_payload_change_even_when_outer_hashes_match(self):
        self.build()
        def change(entries):
            entry, data = entries[-1]
            entries[-1] = (entry, b"x" * len(data))
            return entries
        self.rewrite(change)
        with self.assertRaisesRegex(release.ReleaseError, "file SHA-256"):
            release.verify(self.bundle)

    def test_rejects_duplicate_json_key(self):
        self.build()
        manifest = self.bundle / "release-manifest.json"
        manifest.write_bytes(manifest.read_bytes().replace(b'"schema_version": 1,',
                                                          b'"schema_version": 1, "schema_version": 1,'))
        with self.assertRaisesRegex(release.ReleaseError, "Duplicate JSON"):
            release.verify(self.bundle)

    def test_rejects_unlisted_data_after_tar_end(self):
        self.build()
        path = self.bundle / self.read_manifest()["archive"]["name"]
        path.write_bytes(gzip.compress(gzip.decompress(path.read_bytes()) + b"unlisted payload", mtime=0))
        self.rewrite()
        with self.assertRaisesRegex(release.ReleaseError, "after the archive"):
            release.verify(self.bundle)

    def test_rejects_invalid_manifest_types_without_traceback(self):
        self.build()
        self.rewrite(manifest_transform=lambda manifest: manifest["files"][0].update(mode={}))
        with self.assertRaisesRegex(release.ReleaseError, "permissions"):
            release.verify(self.bundle)

    def test_rejects_symlinked_bundle_files(self):
        self.build()
        sums = self.bundle / "SHA256SUMS"
        moved = self.root / "external-sums"
        sums.rename(moved)
        sums.symlink_to(moved)
        with self.assertRaisesRegex(release.ReleaseError, "symlink"):
            release.verify(self.bundle)

    def test_cli_help_and_verify_need_no_git_checkout(self):
        self.build()
        isolated = self.root / "isolated"
        isolated.mkdir()
        script = isolated / "release-source.py"
        script.write_bytes(Path(release.__file__).read_bytes())
        for args in (["--help"], ["verify", str(self.bundle)]):
            result = subprocess.run([os.sys.executable, str(script), *args],
                                    cwd=isolated, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        result = subprocess.run([os.sys.executable, str(script), "verify", str(isolated)],
                                cwd=isolated, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
