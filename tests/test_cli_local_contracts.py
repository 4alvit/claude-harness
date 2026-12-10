"""Local CLI error propagation and configured executable discovery; no live probes."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'bin'))
from integrations import config


class DoctorExecutablePathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doctor = runpy.run_path(str(ROOT / 'bin/doctor'))

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.host = self.root / 'host'
        self.selected = self.root / 'selected'
        self.host.mkdir()
        self.selected.mkdir()

    def executable(self, folder):
        binary = folder / 'fixture-mcp'
        binary.write_text('#!/bin/sh\nexit 0\n')
        binary.chmod(0o700)
        return binary

    def validate(self, server):
        value = {'mcpServers': {'fixture': server}}
        runner = {'validate_config': lambda _: value}
        return self.doctor['validate_profile_config'](runner, 'workspace')

    def test_command_available_only_in_server_path_is_valid(self):
        self.executable(self.selected)
        with mock.patch.dict(os.environ, {'PATH': str(self.host)}):
            value = self.validate({'command': 'fixture-mcp', 'env': {'PATH': str(self.selected)}})
        self.assertIn('fixture', value['mcpServers'])

    def test_server_path_hides_parent_command(self):
        self.executable(self.host)
        with mock.patch.dict(os.environ, {'PATH': str(self.host)}):
            with self.assertRaisesRegex(ValueError, 'missing or not executable'):
                self.validate({'command': 'fixture-mcp', 'env': {'PATH': str(self.selected)}})

    def test_empty_server_path_does_not_fall_back_to_parent(self):
        self.executable(self.host)
        with mock.patch.dict(os.environ, {'PATH': str(self.host)}):
            with self.assertRaisesRegex(ValueError, 'missing or not executable'):
                self.validate({'command': 'fixture-mcp', 'env': {'PATH': ''}})

    def test_no_override_inherits_parent_path(self):
        self.executable(self.host)
        with mock.patch.dict(os.environ, {'PATH': str(self.host)}):
            self.validate({'command': 'fixture-mcp'})

    def test_absolute_command_does_not_depend_on_path(self):
        binary = self.executable(self.selected)
        with mock.patch.dict(os.environ, {'PATH': str(self.host)}):
            self.validate({'command': str(binary), 'env': {'PATH': ''}})


class ServiceLoginExitTests(unittest.TestCase):
    def test_provider_failure_reaches_cli_exit_status(self):
        for provider_code in (0, 1, 7, -2):
            with self.subTest(provider_code=provider_code):
                output = io.StringIO()
                previous_umask = os.umask(0o077)
                try:
                    with redirect_stdout(output), mock.patch.dict(os.environ), \
                         mock.patch.object(sys.stdin, 'isatty', return_value=True), \
                         mock.patch.object(output, 'isatty', return_value=True), \
                         mock.patch.object(config, 'load', return_value={
                             'schema_version': 1, 'services': {'github': {'host': 'fixture.example'}}}), \
                         mock.patch('shutil.which', return_value='/synthetic/gh'), \
                         mock.patch.object(subprocess, 'run', return_value=subprocess.CompletedProcess([], provider_code)) as launch, \
                         mock.patch.object(sys, 'argv', ['services', 'login', 'github']):
                        try:
                            runpy.run_path(str(ROOT / 'bin/services'), run_name='__main__')
                            exit_code = 0
                        except SystemExit as error:
                            exit_code = error.code
                finally:
                    os.umask(previous_umask)
                launch.assert_called_once_with(['gh', 'auth', 'login', '--hostname', 'fixture.example'])
                self.assertEqual(json.loads(output.getvalue())['login_exit_code'], provider_code)
                self.assertIsNone(json.loads(output.getvalue())['authenticated'])
                self.assertEqual(exit_code, 0 if provider_code == 0 else 1)


if __name__ == '__main__':
    unittest.main()
