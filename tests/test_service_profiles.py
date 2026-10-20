"""Service profile contracts and real local subprocess checks without network."""
import errno
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from integrations import common, config, git_hosts, services_mcp
from lib import service_profiles as profiles


class ServiceProfileTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.config_path = Path(self.directory.name) / 'services.json'
        self.environment = mock.patch.dict(os.environ, {'HARNESS_SERVICES_CONFIG': str(self.config_path)})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def save(self, services):
        config.save({'schema_version': 1, 'services': services})

    def test_catalog_exactly_matches_server_and_write_tools_are_separate(self):
        self.assertEqual(set(profiles.RAW_READ_TOOLS), set(services_mcp.TOOLS))
        self.assertEqual(set(profiles.RAW_WRITE_TOOLS), set(services_mcp.WRITE_TOOLS))
        self.assertFalse(set(profiles.RAW_READ_TOOLS) & set(profiles.RAW_WRITE_TOOLS))
        self.assertIn('mcp__services__services_status', profiles.tool_names())
        self.assertNotIn('mcp__services__slack_send', profiles.tool_names())
        self.assertIn('mcp__services__slack_send', profiles.tool_names('services-write'))
        self.assertNotIn('mcp__services__terraform_apply', profiles.tool_names('services-write'))
        for name in profiles.tool_names('services-write'):
            self.assertNotIn('*', name)
        with self.assertRaises(ValueError):
            profiles.tool_names('full')

    def test_mcp_config_absolute_paths_and_no_secret_environment(self):
        read = profiles.mcp_config(ROOT)['mcpServers']['services']
        self.assertEqual(read, {'command': str(ROOT / 'integrations/services-mcp'), 'args': ['--mode', 'read']})
        write = profiles.mcp_config(ROOT, 'services-write', sys.executable)['mcpServers']['services']
        self.assertEqual(write['args'], [str(ROOT / 'integrations/services-mcp'), '--mode', 'write'])
        self.assertNotIn('env', write)

    def test_offline_summary_does_not_probe_accounts_or_read_keychain(self):
        self.save({'github': {'host': 'github.com', 'account': 'fixture', 'repositories': []},
                   'slack': {'base_url': 'https://slack.com/api', 'auth_type': 'bearer',
                             'credential': {'kind': 'keychain', 'service': 'claude-harness/slack', 'account': 'fixture'}}})
        with mock.patch.object(services_mcp, 'call_bounded') as call, mock.patch.object(common, 'bounded_command') as command, mock.patch.object(git_hosts, 'api') as api:
            result = profiles.readiness()
        call.assert_not_called()
        command.assert_not_called()
        api.assert_not_called()
        self.assertTrue(result['compatible'])
        self.assertFalse(result['authentication_verified'])
        self.assertFalse(result['network_used'])
        self.assertIsNone(result['services']['slack']['credential_available'])
        self.assertFalse(result['services']['github']['write_prerequisites_present'])
        self.assertFalse(result['services']['telegram']['configured'])
        self.assertNotIn('account', result['services']['github'])

    def test_invalid_service_config_and_file_are_not_ready(self):
        self.save({'github': {}})
        result = profiles.readiness()
        self.assertTrue(result['config_valid'])
        self.assertFalse(result['services']['github']['configuration_valid'])
        self.config_path.chmod(0o644)
        result = profiles.readiness()
        self.assertFalse(result['compatible'])
        self.assertFalse(result['config_valid'])
        self.assertTrue(services_mcp.is_error(result))

    def test_one_selected_probe_is_identity_only_and_does_not_prove_access(self):
        self.save({'github': {'host': 'github.com', 'account': 'fixture'}})
        with mock.patch.object(services_mcp, 'call_bounded', return_value={'ok': True, 'authenticated': True}) as probe:
            result = profiles.check_service('github', probe=True)
        probe.assert_called_once_with('github_status', {})
        self.assertTrue(result['authentication_verified'])
        self.assertTrue(result['network_used'])
        self.assertFalse(result['read_access_verified'])
        self.assertFalse(result['write_access_verified'])
        with mock.patch.object(services_mcp, 'call_bounded') as probe:
            profiles.check_service('slack', probe=True)
        probe.assert_not_called()

    def test_configuration_is_reloaded_and_environment_secret_not_returned(self):
        self.save({})
        self.assertEqual(services_mcp.dispatch('services_status', {})['configured_count'], 0)
        self.save({'slack': {'base_url': 'https://slack.com/api', 'auth_type': 'bearer',
                             'credential': {'kind': 'env', 'name': 'HARNESS_FIXTURE_SECRET'}}})
        with mock.patch.dict(os.environ, {'HARNESS_FIXTURE_SECRET': 'private-marker-never-emit'}):
            result = services_mcp.dispatch('services_status', {})
        self.assertEqual(result['configured_count'], 1)
        self.assertTrue(result['services']['slack']['credential_available'])
        self.assertNotIn('private-marker-never-emit', json.dumps(result))

    def test_disabled_service_cannot_dispatch_and_auth_type_is_service_specific(self):
        self.save({'github': {'enabled': False, 'host': 'github.com'}})
        with mock.patch.object(git_hosts, 'api') as api:
            result = services_mcp.guarded('github_status', {}, 'read')
        self.assertEqual(result['code'], 'DISABLED')
        api.assert_not_called()
        self.assertEqual(profiles.readiness()['services']['github']['state'], 'disabled')
        with self.assertRaises(common.IntegrationError):
            self.save({'slack': {'base_url': 'https://slack.com/api', 'auth_type': 'none'}})

    def test_read_catalog_rejects_writes_before_loading_credentials(self):
        with mock.patch.object(config, 'load') as load:
            for name in profiles.RAW_WRITE_TOOLS:
                result = services_mcp.guarded(name, {}, 'read')
                self.assertEqual(result['code'], 'TOOL_DENIED')
            self.assertEqual(services_mcp.guarded('services_status', {'probe': True}, 'read')['code'], 'INVALID_ARGUMENTS')
        load.assert_not_called()

    def test_worker_import_is_independent_of_caller_directory_and_pythonpath(self):
        self.save({})
        previous = os.getcwd()
        try:
            os.chdir(self.directory.name)
            with mock.patch.dict(os.environ, {'PYTHONPATH': '/nonexistent', 'HARNESS_SERVICES_CONFIG': 'services.json'}):
                result = services_mcp.call_bounded('services_status', {})
        finally:
            os.chdir(previous)
        self.assertTrue(result['compatible'])
        self.assertEqual(result['configured_count'], 0)

    def test_cli_refuses_unscoped_probe_without_contacting_any_service(self):
        self.save({})
        result = subprocess.run([sys.executable, str(ROOT / 'bin/services'), 'status', '--probe'],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)['code'], 'SERVICE_REQUIRED')

    def test_selected_unconfigured_probe_has_nonzero_exit(self):
        self.save({})
        result = subprocess.run([sys.executable, str(ROOT / 'bin/services'), 'status', 'github', '--probe'],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)['state'], 'unconfigured')

    def test_malformed_terraform_credential_shape_is_reported_without_raw_data(self):
        cfg = {'credential': {'kind': 'terraform_cli', 'host': 'fixture.example'}}
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(common, 'read_private_json', return_value={'credentials': {'fixture.example': ['never-emit-this']}}):
            result = common.credential_status(cfg)
        self.assertFalse(result['credential_available'])
        self.assertEqual(result['code'], 'CREDENTIAL_INVALID')
        self.assertNotIn('never-emit-this', json.dumps(result))

    def test_real_stdio_catalog_and_offline_summary(self):
        self.save({})
        lines = [{'jsonrpc': '2.0', 'id': 1, 'method': 'initialize'},
                 {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
                 {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'services_status', 'arguments': {}}},
                 {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'slack_send', 'arguments': {}}}]
        result = subprocess.run([sys.executable, str(ROOT / 'integrations/services-mcp')],
                                input=''.join(json.dumps(line) + '\n' for line in lines),
                                capture_output=True, text=True, cwd=self.directory.name, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        values = [json.loads(line)['result'] for line in result.stdout.splitlines()]
        self.assertEqual(set(tool['name'] for tool in values[1]['tools']), set(profiles.RAW_READ_TOOLS))
        self.assertFalse(values[2]['isError'])
        self.assertEqual(json.loads(values[2]['content'][0]['text'])['configured_count'], 0)
        self.assertTrue(values[3]['isError'])

    def test_configured_git_target_lists_guard_reads_before_identity_network(self):
        for service, field, target in [('github', 'repo', 'other/repo'), ('gitlab', 'project', 'other/repo')]:
            configured = {service: {'host': 'git.example.com', 'repositories' if service == 'github' else 'projects': ['fixture/repo']}}
            with mock.patch.object(git_hosts, 'api') as api:
                result = git_hosts.call(service + '_read', {'operation': 'repo' if service == 'github' else 'project', field: target}, configured)
            self.assertEqual(result['code'], 'TARGET_NOT_ALLOWED')
            api.assert_not_called()

    def test_bounded_command_times_out_while_child_refuses_large_stdin(self):
        started = time.monotonic()
        with self.assertRaises(common.IntegrationError) as caught:
            common.bounded_command([sys.executable, '-c', 'import time; time.sleep(20)'],
                                   input_data=b'x' * 300000, timeout=0.15)
        self.assertEqual(caught.exception.code, 'CREDENTIAL_TIMEOUT')
        self.assertLess(time.monotonic() - started, 3)

    def test_bounded_command_drains_output_while_writing_input(self):
        program = "import sys; sys.stdout.write('x'*120000); sys.stdout.flush(); data=sys.stdin.buffer.read(); print(len(data))"
        result = common.bounded_command([sys.executable, '-c', program], input_data=b'y' * 120000,
                                        timeout=3, limit=150000)
        self.assertTrue(result.endswith(b'120000\n'))
        with self.assertRaises(common.IntegrationError):
            common.bounded_command([sys.executable, '-c', "print('x'*4096)"], timeout=3, limit=1024)

    def test_bounded_command_retries_temporary_write_without_losing_input(self):
        data = bytes(range(256)) * 1000
        program = ("import hashlib,sys; sys.stdout.write('r'*120000); sys.stdout.flush(); "
                   "data=sys.stdin.buffer.read(); print(hashlib.sha256(data).hexdigest())")
        original_write = os.write
        attempts = []

        def temporarily_unavailable(fd, pending):
            attempts.append(bytes(pending))
            if len(attempts) <= 2:
                raise BlockingIOError(errno.EAGAIN, 'Synthetic nonblocking write backpressure')
            return original_write(fd, pending)

        with mock.patch.object(common.os, 'write', side_effect=temporarily_unavailable):
            result = common.bounded_command([sys.executable, '-c', program], input_data=data,
                                            timeout=3, limit=150000)
        self.assertEqual(attempts[:3], [data[:4096]] * 3)
        self.assertEqual(result, b'r' * 120000 + hashlib.sha256(data).hexdigest().encode() + b'\n')

    def test_bounded_command_retries_stale_writability_without_losing_bytes(self):
        payload = bytes(range(251)) * 97
        write = os.write
        attempts = 0

        def partial_write_with_retries(descriptor, data):
            nonlocal attempts
            attempts += 1
            if attempts in (1, 4):
                raise BlockingIOError(errno.EAGAIN, 'synthetic readiness race')
            if attempts == 11:
                raise InterruptedError(errno.EINTR, 'synthetic interruption')
            return write(descriptor, data[:113])

        program = 'import hashlib,sys; sys.stdout.buffer.write(hashlib.sha256(sys.stdin.buffer.read()).digest())'
        with mock.patch.object(common.os, 'write', new=partial_write_with_retries):
            result = common.bounded_command([sys.executable, '-c', program], input_data=payload, timeout=3)
        self.assertGreater(attempts, 11)
        self.assertEqual(result, hashlib.sha256(payload).digest())

    def test_bounded_command_repeated_eagain_keeps_original_deadline(self):
        attempts = 0

        def temporarily_unwritable(*_):
            nonlocal attempts
            attempts += 1
            raise BlockingIOError(errno.EAGAIN, 'synthetic readiness race')

        started = time.monotonic()
        with mock.patch.object(common.os, 'write', new=temporarily_unwritable):
            with self.assertRaises(common.IntegrationError) as caught:
                common.bounded_command([sys.executable, '-c', 'import sys; sys.stdin.buffer.read()'],
                                       input_data=b'fixture', timeout=.05)
        self.assertEqual(caught.exception.code, 'CREDENTIAL_TIMEOUT')
        self.assertGreater(attempts, 1)
        self.assertLess(time.monotonic() - started, 3)


if __name__ == '__main__':
    unittest.main()
