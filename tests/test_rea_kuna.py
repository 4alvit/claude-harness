"""Safety checks for the pinned, user-space Kuna installer."""
from __future__ import annotations

import importlib.util
import hashlib
import io
from importlib.machinery import SourceFileLoader
import json
from pathlib import Path
from types import SimpleNamespace
import tarfile
import tempfile
import unittest
from unittest import mock
from contextlib import redirect_stdout

ROOT = Path(__file__).resolve().parents[1]
LOADER = SourceFileLoader("rea_kuna", str(ROOT / "bin" / "rea-kuna"))
SPEC = importlib.util.spec_from_loader("rea_kuna", LOADER)
rea_kuna = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(rea_kuna)


def archive(entries: list[tuple[str, bytes | None, str]]) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as bundle:
        for name, payload, kind in entries:
            info = tarfile.TarInfo(name)
            if kind == "directory":
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                bundle.addfile(info)
            elif kind == "symlink":
                info.type = tarfile.SYMTYPE
                info.linkname = "/tmp/outside"
                bundle.addfile(info)
            else:
                assert payload is not None
                info.size = len(payload)
                info.mode = 0o755 if name.endswith("/kuna") else 0o644
                bundle.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


class ReaKunaTests(unittest.TestCase):
    def setUp(self):
        self.asset_name = "kuna-v1.833-macos-arm64.tar.gz"
        self.prefix = self.asset_name.removesuffix(".tar.gz")

    def good_archive(self) -> bytes:
        return archive([
            (f"{self.prefix}/", None, "directory"),
            (f"{self.prefix}/kuna", b"executable", "file"),
            (f"{self.prefix}/LICENSE", b"license", "file"),
            (f"{self.prefix}/NOTICE", b"notice", "file"),
        ])

    def test_supported_host_asset_hashes_are_pinned(self):
        self.assertEqual(
            rea_kuna.asset_for("Darwin", "arm64"),
            (self.asset_name,
             "https://github.com/Noelo-Lab/kuna/releases/download/v1.833/kuna-v1.833-macos-arm64.tar.gz",
             "6d5f2157bf7aef705c670b044a38f69574e184bf0ebd062f2a0d5e0545844c90"),
        )
        with self.assertRaisesRegex(ValueError, "no pinned official build"):
            rea_kuna.asset_for("Windows", "arm64")

    def test_dangling_symlink_is_not_treated_as_empty_install_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "1.833"
            target.symlink_to(Path(temporary) / "missing", target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "is a symlink"):
                rea_kuna.existing_managed_install(
                    target,
                    "6d5f2157bf7aef705c670b044a38f69574e184bf0ebd062f2a0d5e0545844c90",
                )

    def test_extracts_only_the_expected_regular_files_and_keeps_notices(self):
        files = rea_kuna.read_archive(self.good_archive(), self.asset_name)
        self.assertEqual(files, {"kuna": b"executable", "LICENSE": b"license", "NOTICE": b"notice"})

    def test_rejects_unexpected_archive_paths_and_symlinks(self):
        traversal = archive([
            (f"{self.prefix}/", None, "directory"),
            (f"{self.prefix}/kuna", b"executable", "file"),
            (f"{self.prefix}/LICENSE", b"license", "file"),
            (f"{self.prefix}/NOTICE", b"notice", "file"),
            (f"{self.prefix}/../escape", b"outside", "file"),
        ])
        with self.assertRaises(ValueError):
            rea_kuna.read_archive(traversal, self.asset_name)
        symlink = archive([
            (f"{self.prefix}/", None, "directory"),
            (f"{self.prefix}/kuna", None, "symlink"),
            (f"{self.prefix}/LICENSE", b"license", "file"),
            (f"{self.prefix}/NOTICE", b"notice", "file"),
        ])
        with self.assertRaisesRegex(ValueError, "unsafe entry"):
            rea_kuna.read_archive(symlink, self.asset_name)

    def test_managed_path_rejects_parent_traversal_and_symlink_components(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary) / "home"
            home.mkdir()
            actual = home / "real"
            actual.mkdir()
            link = home / "link"
            link.symlink_to(actual, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "parent traversal"):
                rea_kuna.safe_managed_path(home / "../escape", home=home)
            with self.assertRaisesRegex(ValueError, "symlink"):
                rea_kuna.safe_managed_path(link / "engine", home=home)

    def test_uninstall_removes_only_managed_binary_and_keeps_cache(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "managed" / rea_kuna.VERSION
            target.mkdir(parents=True)
            binary = target / "kuna"
            binary.write_bytes(b"pinned-binary")
            (target / "LICENSE").write_text("license")
            (target / "NOTICE").write_text("notice")
            digest = "6d5f2157bf7aef705c670b044a38f69574e184bf0ebd062f2a0d5e0545844c90"
            (target / rea_kuna.MANAGED_MARKER).write_text(json.dumps({
                "version": rea_kuna.VERSION,
                "archive_sha256": digest,
                "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            }))
            cache = root / "cache"
            cache.mkdir()
            configured = {"REA_KUNA_COMMAND": str(binary)}
            completed = SimpleNamespace(returncode=0)
            with (
                mock.patch.object(rea_kuna, "data_root", return_value=target.parent),
                mock.patch.object(rea_kuna, "cache_root", return_value=cache),
                mock.patch.object(rea_kuna, "asset_for", return_value=("asset", "url", digest)),
                mock.patch.object(rea_kuna, "safe_managed_path"),
                mock.patch.object(rea_kuna, "configured_env", return_value=configured),
                mock.patch.object(rea_kuna, "ROOT", root),
                mock.patch.object(rea_kuna.subprocess, "run", return_value=completed) as run,
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(rea_kuna.uninstall(), 0)
            self.assertFalse(target.exists())
            self.assertTrue(cache.is_dir())
            run.assert_called_once()


if __name__ == "__main__":
    unittest.main()
