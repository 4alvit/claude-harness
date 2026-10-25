"""Offline unit checks for descriptor/path agreement, with synthetic files only."""
import ast
import base64
from contextlib import ExitStack
import errno
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'lib'))
from lib import nofollow
from lib import evidence_receipts, run_reports, skills, stage_handoff, verified_memory, worker_instructions


def module_from_path(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class DirectoryDescriptorTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.directory = self.root / 'directory'
        self.directory.mkdir()
        self.other = self.root / 'other'
        self.other.mkdir()

    def assert_closed(self, fd):
        with self.assertRaises(OSError) as error:
            os.fstat(fd)
        self.assertEqual(error.exception.errno, errno.EBADF)

    def test_valid_directory_preserves_flags_and_returns_owned_descriptor(self):
        original = os.open
        with mock.patch.object(nofollow.os, 'open', wraps=original) as opened:
            fd = nofollow.open_directory_component(self.directory)
        self.addCleanup(os.close, fd)
        flags = opened.call_args.args[1]
        self.assertTrue(flags & os.O_DIRECTORY)
        self.assertTrue(flags & os.O_NOFOLLOW)
        self.assertEqual(os.fstat(fd).st_ino, self.directory.stat().st_ino)

    def test_unrelated_child_creation_does_not_change_directory_identity(self):
        original = os.open

        def add_child(path, flags, **kwargs):
            (self.directory / 'new-child').mkdir()
            return original(path, flags, **kwargs)

        with mock.patch.object(nofollow.os, 'open', side_effect=add_child):
            fd = nofollow.open_directory_component(self.directory)
        self.addCleanup(os.close, fd)
        self.assertEqual(os.fstat(fd).st_ino, self.directory.stat().st_ino)

    def test_symlink_and_regular_file_rejected_before_open(self):
        alias = self.root / 'alias'
        alias.symlink_to(self.directory, target_is_directory=True)
        regular = self.root / 'regular'
        regular.write_text('synthetic fixture')
        for path in [alias, regular]:
            with self.subTest(path=path.name), mock.patch.object(nofollow.os, 'open') as opened:
                with self.assertRaises(OSError):
                    nofollow.open_directory_component(path)
                opened.assert_not_called()

    def test_nonfollowing_stat_must_be_supported(self):
        for exception in [NotImplementedError, TypeError]:
            with self.subTest(exception=exception), mock.patch.object(nofollow.os, 'stat', side_effect=exception):
                with self.assertRaises(OSError) as error:
                    nofollow.open_directory_component(self.directory)
                self.assertEqual(error.exception.errno, errno.ENOTSUP)

    def test_different_open_descriptor_is_rejected_and_closed(self):
        original = os.open
        fd = original(self.other, os.O_RDONLY | os.O_DIRECTORY)
        with mock.patch.object(nofollow.os, 'open', return_value=fd):
            with self.assertRaises(OSError):
                nofollow.open_directory_component(self.directory)
        self.assert_closed(fd)

    def test_replacement_with_ignored_nofollow_is_rejected_and_closed(self):
        original = os.open
        observed = []

        def replace_and_ignore(path, flags, **kwargs):
            self.directory.rename(self.root / 'original')
            self.directory.symlink_to(self.other, target_is_directory=True)
            fd = original(path, flags & ~os.O_NOFOLLOW, **kwargs)
            observed.append(fd)
            return fd

        with mock.patch.object(nofollow.os, 'open', side_effect=replace_and_ignore):
            with self.assertRaises(OSError):
                nofollow.open_directory_component(self.directory)
        self.assertEqual(len(observed), 1)
        self.assert_closed(observed[0])

    def test_path_replacement_after_open_is_rejected_and_closed(self):
        original = os.open
        observed = []

        def replace_after_open(path, flags, **kwargs):
            fd = original(path, flags, **kwargs)
            observed.append(fd)
            self.directory.rename(self.root / 'original')
            self.directory.mkdir()
            return fd

        with mock.patch.object(nofollow.os, 'open', side_effect=replace_after_open):
            with self.assertRaises(OSError):
                nofollow.open_directory_component(self.directory)
        self.assert_closed(observed[0])

    def test_failed_or_interrupted_descriptor_check_closes_descriptor(self):
        for exception in [OSError, KeyboardInterrupt]:
            fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
            with self.subTest(exception=exception), mock.patch.object(nofollow.os, 'open', return_value=fd):
                with mock.patch.object(nofollow.os, 'fstat', side_effect=exception):
                    with self.assertRaises(exception):
                        nofollow.open_directory_component(self.directory)
            self.assert_closed(fd)

    def test_standalone_guest_uses_identical_helper(self):
        def helper(path):
            tree = ast.parse(path.read_text())
            return next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                        and node.name == 'open_directory_component')
        self.assertEqual(ast.dump(helper(ROOT / 'lib/nofollow.py'), include_attributes=False),
                         ast.dump(helper(ROOT / 'workbench/guest/workspace.py'), include_attributes=False))

    def test_headless_reads_nested_file_and_writes_exclusive_output(self):
        headless = module_from_path('headless_nofollow_valid', ROOT / 'headless/scoped_files.py')
        nested = self.directory / 'nested'
        nested.mkdir()
        source = nested / 'input.txt'
        source.write_bytes(b'synthetic upload')
        result = headless.read_file(str(self.directory), 'nested/input.txt')
        self.assertEqual(result['name'], 'input.txt')
        self.assertEqual(base64.b64decode(result['data']), source.read_bytes())
        output = headless.write_file(str(nested), 'output.txt', result['data'])
        self.assertEqual(Path(output['path']).read_bytes(), source.read_bytes())
        with self.assertRaises(FileExistsError):
            headless.write_file(str(nested), 'output.txt', result['data'])

    def test_report_directory_check_failure_closes_parent_descriptor(self):
        run = self.directory / '.runs' / '20261025T000000Z-1234abcd'
        run.mkdir(parents=True, mode=0o700)
        opened = []

        def checked(path, **kwargs):
            if str(path) == run.name:
                raise OSError(errno.ESTALE, 'Synthetic directory identity mismatch')
            descriptor = nofollow.open_directory_component(path, **kwargs)
            opened.append(descriptor)
            return descriptor

        with mock.patch.object(run_reports, 'open_directory_component', side_effect=checked):
            with self.assertRaises(run_reports.ReportError):
                run_reports._open_directory(run)
        self.assertTrue(opened)
        for descriptor in opened:
            self.assert_closed(descriptor)

    def test_workbench_skips_failed_child_directory_check_and_closes_scan(self):
        from workbench import artifacts
        nested = self.directory / 'artifacts' / 'nested'
        nested.mkdir(parents=True)
        (nested / 'sample.txt').write_text('synthetic artifact')
        parent = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, parent)
        opened = []

        def checked(path, **kwargs):
            if str(path) == 'nested':
                raise OSError(errno.ESTALE, 'Synthetic directory identity mismatch')
            descriptor = nofollow.open_directory_component(path, **kwargs)
            opened.append(descriptor)
            return descriptor

        with mock.patch.object(artifacts, 'open_directory_component', side_effect=checked):
            found, truncated = artifacts._scan(parent, 'synthetic-run')
        self.assertEqual(found, [])
        self.assertTrue(truncated)
        self.assertTrue(opened)
        for descriptor in opened:
            self.assert_closed(descriptor)

    def test_readers_reject_parent_alias_when_directory_flag_is_ignored(self):
        # Deliberately emulate only ignored directory O_NOFOLLOW in-process.
        # No runner, virtual machine, external backend, or real secret is used.
        artifact = module_from_path('artifact_nofollow_unit', ROOT / 'artifacts/artifacts_mcp.py')
        evidence = module_from_path('evidence_nofollow_unit', ROOT / 'evidence/evidence_mcp.py')
        guest = module_from_path('guest_nofollow_unit', ROOT / 'workbench/guest/workspace.py')
        headless = module_from_path('headless_nofollow_unit', ROOT / 'headless/scoped_files.py')
        work = self.directory
        output = self.root / 'output'
        output.mkdir()
        self.other.chmod(0o700)
        (self.other / 'sample').mkdir()
        (self.other / 'sample/SKILL.md').write_text(
            '---\nname: sample\ndescription: Synthetic fixture\n---\nFixture instructions.\n')
        (self.other / 'file.txt').write_text('synthetic fixture')
        (self.other / 'file.pdf').write_text('synthetic PDF fixture')
        self.assertEqual(skills.load_one(self.other, 'sample')['name'], 'sample')
        root_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            accepted = evidence_receipts._private_directory(root_fd, 'other')
            os.close(accepted)
        finally:
            os.close(root_fd)
        (work / 'linked').symlink_to(self.other, target_is_directory=True)
        (work / '.runs').mkdir()
        (work / '.runs/linked').symlink_to(self.other, target_is_directory=True)
        session = evidence.Session(work, output)
        parent_fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, parent_fd)
        guest.ROOT = work
        original = os.open
        visited = []

        def ignored_flag(path, flags, *args, **kwargs):
            if flags & os.O_DIRECTORY:
                flags &= ~os.O_NOFOLLOW
            visited.append(path)
            return original(path, flags, *args, **kwargs)

        def artifact_read():
            with artifact.read_input('linked/file.pdf'):
                self.fail('Artifact reader admitted a parent alias')

        readers = {
            'artifacts': artifact_read,
            'evidence': lambda: session.input('linked/file.txt'),
            'skills': lambda: skills.load_one(work / 'linked', 'sample'),
            'worker_instructions': lambda: worker_instructions._read_source(work, parent_fd, 'linked/file.txt'),
            'verified_memory': lambda: verified_memory._open(work / 'linked/file.txt'),
            'evidence_receipts': lambda: evidence_receipts._private_directory(parent_fd, 'linked'),
            'stage_handoff': lambda: stage_handoff._snapshot(work, 'linked', work),
            'guest_workspace': lambda: guest.read_file('linked/file.txt', 1024),
            'headless_upload': lambda: headless.read_file(str(work), 'linked/file.txt'),
            'headless_output_root': lambda: headless.write_file(str(work / 'linked'), 'new.txt', 'eA=='),
        }
        with ExitStack() as stack:
            stack.enter_context(mock.patch.dict(os.environ, {'CLAUDE_HARNESS_WORKDIR': str(work),
                                                             'CLAUDE_HARNESS_ARTIFACT_DIR': str(output)}))
            stack.enter_context(mock.patch.object(os, 'open', side_effect=ignored_flag))
            stage_read = stack.enter_context(mock.patch.object(
                stage_handoff, '_read', side_effect=AssertionError('Parent alias admitted')))
            for name, read in readers.items():
                with self.subTest(reader=name):
                    with self.assertRaises((OSError, ValueError)):
                        read()
        stage_read.assert_not_called()
        self.assertNotIn('file.txt', visited)
        self.assertNotIn('file.pdf', visited)
        self.assertEqual(list(output.iterdir()), [])
        self.assertEqual((self.other / 'file.txt').read_text(), 'synthetic fixture')


if __name__ == '__main__':
    unittest.main()
