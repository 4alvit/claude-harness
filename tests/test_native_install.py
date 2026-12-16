"""Native-only setup/readiness fixtures with forbidden FCC imports and network."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace
import runpy

ROOT = Path(__file__).resolve().parents[1]
FLAGS = ('--print --output-format --tools --allowedTools --strict-mcp-config '
         '--setting-sources --settings --disable-slash-commands --permission-mode '
         '--no-session-persistence --max-turns --append-system-prompt --no-chrome '
         '--disallowedTools --permission-prompts')


class NativeInstallTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='native-install-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / 'harness'
        self.root.mkdir()
        for name in ('bin', 'lib', 'integrations', 'reporting', 'browser', 'reverse'):
            shutil.copytree(ROOT / name, self.root / name, ignore=shutil.ignore_patterns('__pycache__', 'node_modules'))
        self.binaries = self.root / 'fake-bin'
        self.binaries.mkdir()
        self.log = self.root / 'calls.jsonl'
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(('FCC_', 'ANTHROPIC_', 'CLAUDE_', 'OPENROUTER_'))}
        self.env.update(PATH=str(self.binaries), HOME=str(self.root / 'home'),
                        NATIVE_FIXTURE_LOG=str(self.log), NATIVE_FIXTURE_FLAGS=FLAGS,
                        NATIVE_FIXTURE_LOGIN='1')
        Path(self.env['HOME']).mkdir()
        self.write_cli()
        (self.binaries / 'git').write_text('#!/bin/sh\nexit 0\n')
        (self.binaries / 'git').chmod(0o700)
        guard = self.root / 'guard'
        guard.mkdir()
        (guard / 'sitecustomize.py').write_text('''import builtins, socket
original_import = builtins.__import__
def checked_import(name, *args, **kwargs):
    if name.startswith('free_claude_code'):
        raise AssertionError('FCC import forbidden in native installation')
    return original_import(name, *args, **kwargs)
builtins.__import__ = checked_import
def blocked(*args, **kwargs):
    raise AssertionError('Network forbidden in native installation')
socket.socket.connect = blocked
socket.create_connection = blocked
''')
        self.env['PYTHONPATH'] = str(guard)

    def write_cli(self):
        (self.binaries / 'claude').write_text(f'#!{sys.executable}\n' + '''import json, os, sys
with open(os.environ['NATIVE_FIXTURE_LOG'], 'a') as output:
    output.write(json.dumps(sys.argv[1:]) + '\\n')
if sys.argv[1:] == ['--version']:
    print('Claude fixture secret-version-value')
elif '--version' in sys.argv[1:]:
    # Version output can bypass unknown-option handling. Only a supported
    # --max-turns flag applies its numeric parser before the early exit.
    if '--max-turns' in sys.argv and os.environ.get('NATIVE_FIXTURE_MAX_TURNS') == 'reject':
        raise SystemExit(2)
    if '--max-turns' in sys.argv and os.environ.get('NATIVE_FIXTURE_MAX_TURNS', '1') == '1':
        try:
            float(sys.argv[sys.argv.index('--max-turns') + 1])
        except ValueError:
            raise SystemExit('secret-numeric-parser-value')
    print('Claude fixture secret-version-value')
elif sys.argv[1:] == ['--help']:
    print(os.environ['NATIVE_FIXTURE_FLAGS'])
elif sys.argv[1:] == ['--setting-sources', '', '--settings', '{"disableAllHooks":true}', 'auth', 'status', '--json']:
    assert 'ANTHROPIC_API_KEY' not in os.environ
    assert 'ANTHROPIC_BASE_URL' not in os.environ
    print(json.dumps({'loggedIn': os.environ['NATIVE_FIXTURE_LOGIN'] == '1',
                      'authMethod': os.environ.get('NATIVE_FIXTURE_METHOD', 'oauth_token'), 'apiProvider': 'firstParty',
                      'email': 'secret-email-value', 'token': 'secret-token-value'}))
else:
    raise SystemExit('Unexpected invocation')
''')
        (self.binaries / 'claude').chmod(0o700)

    def run_command(self, command, *args, platform_name='Linux', missing_process_feature=''):
        # POSIX behavior is exercised even on a macOS development workstation.
        bootstrap = ('import os,platform,runpy,subprocess,sys; platform_name=sys.argv.pop(1); platform.system=lambda:platform_name; '
                     'feature=sys.argv.pop(1); delattr(os,feature) if feature and hasattr(os,feature) else None; '
                     'sys.argv=sys.argv[1:]; sys.path.insert(0,os.path.dirname(sys.argv[0])); runpy.run_path(sys.argv[0],run_name="__main__")')
        return subprocess.run([sys.executable, '-c', bootstrap, platform_name, missing_process_feature,
                               str(self.root / 'bin' / command), *args],
                              env=self.env, capture_output=True, text=True, timeout=30)

    def setup_native(self, *args):
        result = self.run_command('setup', '--backend', 'claude-native', *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_minimal_linux_install_and_doctor_need_only_claude_python_git(self):
        result = self.setup_native()
        self.assertEqual(result['configs'], ['mcp.workspace.json'])
        self.assertFalse((self.root / '.vendor').exists())
        self.assertEqual(json.loads((self.root / '.state/installation.json').read_text()),
                         {'schema_version': 1, 'backend': 'claude-native', 'auth': 'subscription'})
        self.assertEqual((self.root / '.state/installation.json').stat().st_mode & 0o777, 0o600)
        result = self.run_command('doctor')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        report = json.loads(result.stdout)
        self.assertTrue(report['profile_ready'])
        self.assertEqual(report['profile'], 'workspace')
        self.assertFalse(report['checks']['native_auth']['account_access_verified'])
        self.assertNotIn('fcc_launcher', report['checks'])
        self.assertNotIn('model_catalog_error', report['checks'])
        self.assertNotIn('secret-', result.stdout)
        self.assertEqual([json.loads(line) for line in self.log.read_text().splitlines()],
                         [['--version'], ['--help'], ['--setting-sources', '', '--settings', '{"disableAllHooks":true}', 'auth', 'status', '--json']])

    def test_missing_login_and_incompatible_cli_fail_local_readiness(self):
        self.setup_native()
        self.env['NATIVE_FIXTURE_LOGIN'] = '0'
        result = self.run_command('doctor')
        self.assertEqual(result.returncode, 2)
        self.assertFalse(json.loads(result.stdout)['profile_ready'])
        self.env['NATIVE_FIXTURE_LOGIN'] = '1'
        self.env['NATIVE_FIXTURE_FLAGS'] = '--print'
        result = self.run_command('doctor')
        self.assertEqual(result.returncode, 2)
        self.assertIn('--strict-mcp-config', json.loads(result.stdout)['checks']['claude_cli']['missing_flags'])

    def test_hidden_max_turns_requires_positive_and_negative_parser_probes(self):
        self.setup_native()
        self.env['NATIVE_FIXTURE_FLAGS'] = FLAGS.replace('--max-turns ', '')
        result = self.run_command('doctor')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        cli = json.loads(result.stdout)['checks']['claude_cli']
        self.assertTrue(cli['compatible'])
        self.assertEqual(cli['hidden_flags_verified'], ['--max-turns'])
        self.assertNotIn('--max-turns', cli['missing_flags'])
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertIn(['--max-turns', '1', '--version'], calls)
        self.assertIn(['--max-turns', 'harness-invalid-turns', '--version'], calls)
        self.assertNotIn('secret-', result.stdout + result.stderr)

        # An old/wrong executable may happily print --version for an unknown
        # option. Requiring numeric validation prevents that false acceptance.
        for behavior in ('0', 'reject'):
            with self.subTest(behavior=behavior):
                self.env['NATIVE_FIXTURE_MAX_TURNS'] = behavior
                result = self.run_command('doctor')
                self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
                cli = json.loads(result.stdout)['checks']['claude_cli']
                self.assertFalse(cli['compatible'])
                self.assertIn('--max-turns', cli['missing_flags'])

    def test_hidden_max_turns_probe_does_not_admit_other_missing_flags(self):
        self.setup_native()
        self.env['NATIVE_FIXTURE_FLAGS'] = FLAGS.replace('--max-turns ', '').replace('--strict-mcp-config ', '')
        result = self.run_command('doctor')
        self.assertEqual(result.returncode, 2, result.stderr + result.stdout)
        self.assertEqual(json.loads(result.stdout)['checks']['claude_cli']['missing_flags'], ['--strict-mcp-config'])

    def test_subscription_rejects_saved_api_auth_method(self):
        self.setup_native()
        self.env['NATIVE_FIXTURE_METHOD'] = 'api_key'
        result = self.run_command('doctor')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(json.loads(result.stdout)['checks']['native_auth']['ready'])
        self.assertNotIn('secret-', result.stdout)

    def test_api_mode_reports_presence_without_login_probe_or_secret_output(self):
        self.setup_native('--auth', 'api')
        result = self.run_command('doctor')
        self.assertEqual(result.returncode, 2)
        self.assertFalse(json.loads(result.stdout)['checks']['native_auth']['credential_present'])
        self.env['ANTHROPIC_API_KEY'] = 'secret-api-value'
        self.env['ANTHROPIC_BASE_URL'] = 'http://127.0.0.1:18082'
        result = self.run_command('doctor')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertNotIn('secret-api-value', result.stdout + result.stderr)
        self.assertTrue(all('auth' not in json.loads(line) for line in self.log.read_text().splitlines()))

    def test_native_optional_profiles_pin_current_interpreter_without_downloading(self):
        self.env['FCC_PYTHON'] = '/nonexistent/fcc-python'
        self.setup_native('--profile', 'evidence', '--profile', 'reverse', '--profile', 'artifacts')
        for profile, server in [('evidence', 'evidence'), ('reverse', 'rea'), ('artifacts', 'artifacts')]:
            config = json.loads((self.root / f'mcp.{profile}.json').read_text())
            self.assertEqual(Path(config['mcpServers'][server]['command']).resolve(), Path(sys.executable).resolve())
        self.assertFalse((self.root / '.vendor').exists())
        self.assertFalse((self.root / 'mcp.research.json').exists())
        self.assertFalse(self.log.exists())

    def test_public_research_setup_is_optional_and_does_not_install_upstream(self):
        self.setup_native('--profile', 'research-public')
        config = json.loads((self.root / 'mcp.research-public.json').read_text())
        self.assertEqual(set(config['mcpServers']), {'reach'})
        server = config['mcpServers']['reach']
        self.assertEqual(Path(server['command']).resolve(), Path(sys.executable).resolve())
        self.assertEqual(server['args'], [str(self.root.resolve() / 'web/reach_mcp.py'), 'mcp'])
        self.assertFalse((self.root / 'mcp.research.json').exists())
        self.assertFalse((self.root / '.vendor').exists())
        result = self.run_command('doctor', '--profile', 'research-public')
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertFalse(json.loads(result.stdout)['profile_ready'])


    def test_only_selected_optional_dependencies_gate_native_readiness(self):
        self.setup_native('--profile', 'reverse')
        # No Node, REA install or optional adapter source exists in this fixture.
        result = self.run_command('doctor', '--profile', 'reverse')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(json.loads(result.stdout)['profile_ready'])
        result = self.run_command('doctor', '--profile', 'workspace')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertTrue(json.loads(result.stdout)['profile_ready'])

    def test_mobile_setup_is_explicit_and_does_not_install_or_contact_device(self):
        self.setup_native()
        self.assertFalse((self.root / 'mcp.mobile.json').exists())
        self.setup_native('--profile', 'mobile-observe')
        config = json.loads((self.root / 'mcp.mobile-observe.json').read_text())
        self.assertEqual(set(config['mcpServers']), {'artemis'})
        self.assertIn('--observe', config['mcpServers']['artemis']['args'])
        self.assertEqual(config['mcpServers']['artemis']['args'][-1], 'mcp')
        self.assertFalse((self.root / '.state/artemis').exists())
        self.assertFalse((self.root / '.state/artemis-target.json').exists())
        result = self.run_command('doctor', '--profile', 'mobile-observe')
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse(json.loads(result.stdout)['profile_ready'])
        result = self.run_command('doctor', '--profile', 'workspace')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_native_mobile_ready_uses_only_offline_check_and_preserves_default(self):
        self.setup_native()
        workspace_before = (self.root / 'mcp.workspace.json').read_bytes()
        self.env['FCC_PYTHON'] = '/forbidden/fcc-python'
        self.setup_native('--profile', 'mobile', '--profile', 'mobile-observe')
        self.assertEqual((self.root / 'mcp.workspace.json').read_bytes(), workspace_before)
        adapter_log = self.root / 'mobile-checks.jsonl'
        self.env['NATIVE_MOBILE_LOG'] = str(adapter_log)
        adapter = self.root / 'bin/artemis-mcp'
        adapter.write_text(f'#!{sys.executable}\n' + '''import json, os, sys
arguments = sys.argv[1:]
assert arguments[0] == '--config' and arguments[-1] == 'check'
assert arguments[2:-1] in ([], ['--observe'])
assert 'probe' not in arguments and 'mcp' not in arguments
with open(os.environ['NATIVE_MOBILE_LOG'], 'a') as output:
    output.write(json.dumps(arguments) + '\\n')
print(json.dumps({'compatible': True, 'device_verified': False, 'config_valid': True}))
''')
        adapter.chmod(0o700)
        for profile in ('mobile', 'mobile-observe'):
            result = self.run_command('doctor', '--profile', profile,
                                      '--only-tools', 'mcp__artemis__get_ui_hierarchy')
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            report = json.loads(result.stdout)
            self.assertTrue(report['profile_ready'])
            self.assertTrue(report['checks']['artemis_available'])
            self.assertFalse(report['checks']['artemis_adapter']['device_verified'])
            self.assertFalse(report['selected_requirements']['requires_image'])
            self.assertEqual(report['selected_requirements']['mcp_servers'], ['artemis'])
            self.assertNotIn('fcc_launcher', report['checks'])
            self.assertNotIn('model_catalog_error', report['checks'])
        # Setup canonicalizes its checkout; macOS temporary roots may use /var
        # while the same location resolves to /private/var in generated config.
        target = str(self.root.resolve() / '.state/artemis-target.json')
        self.assertEqual([json.loads(line) for line in adapter_log.read_text().splitlines()],
                         [['--config', target, 'check'], ['--config', target, '--observe', 'check']])
        before = adapter_log.read_bytes()
        result = self.run_command('doctor')
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertEqual(json.loads(result.stdout)['profile'], 'workspace')
        self.assertEqual(adapter_log.read_bytes(), before)
        self.assertFalse((self.root / '.state/artemis').exists())
        self.assertFalse((self.root / '.state/artemis-target.json').exists())
        self.assertFalse((self.binaries / 'node').exists())
        self.assertFalse((self.binaries / 'fcc-claude').exists())

    def test_fcc_only_profiles_and_explicit_desktop_on_linux_fail_before_install(self):
        for profile in ('research', 'full', 'desktop'):
            with self.subTest(profile=profile):
                result = self.run_command('setup', '--backend', 'claude-native', '--profile', profile)
                self.assertEqual(result.returncode, 2)
                self.assertFalse((self.root / '.vendor').exists())
                self.assertFalse((self.root / '.state/installation.json').exists())

    def test_missing_cli_refuses_install_and_fcc_default_remains_macos_only(self):
        (self.binaries / 'claude').unlink()
        result = self.run_command('setup', '--backend', 'claude-native')
        self.assertEqual(result.returncode, 2)
        self.assertIn('requires installed Claude CLI', result.stderr)
        result = self.run_command('setup')
        self.assertEqual(result.returncode, 2)
        self.assertIn('Apple Silicon macOS', result.stderr)

    def test_native_doctor_rejects_catalog_flags_without_contacting_network(self):
        self.setup_native()
        result = self.run_command('doctor', '--refresh-models')
        self.assertEqual(result.returncode, 2)
        self.assertIn('FCC-only', result.stderr)
        self.assertFalse(self.log.exists())

    def test_corrupt_saved_backend_never_falls_back_to_fcc(self):
        self.setup_native()
        (self.root / '.state/installation.json').write_text('{"backend":"unknown"}')
        result = self.run_command('doctor')
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.log.exists())
        result = self.run_command('setup')
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.root / '.vendor').exists())

    def test_missing_process_primitive_refuses_setup_before_writes(self):
        for feature in ('waitid', 'WNOWAIT', 'P_PID', 'WEXITED', 'WNOHANG'):
            with self.subTest(feature=feature):
                result = self.run_command('setup', '--backend', 'claude-native',
                                          missing_process_feature=feature)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn('missing: ' + feature, result.stderr)
                self.assertFalse((self.root / '.state').exists())
                self.assertFalse(list(self.root.glob('mcp*.json')))
                self.assertFalse(self.log.exists())

    def test_missing_process_primitive_doctor_stops_before_cli_or_state_writes(self):
        self.setup_native()
        before = (self.root / '.state/installation.json').read_bytes()
        for feature in ('waitid', 'WNOWAIT', 'P_PID', 'WEXITED', 'WNOHANG'):
            with self.subTest(feature=feature):
                result = self.run_command('doctor', missing_process_feature=feature)
                self.assertEqual(result.returncode, 2, result.stderr)
                report = json.loads(result.stdout)
                self.assertFalse(report['profile_ready'])
                self.assertFalse(any(value for key, value in report.items() if key.endswith('_ready')))
                self.assertEqual(report['checks']['native_runtime']['missing_process_controls'], [feature])
                self.assertFalse(self.log.exists())
                self.assertFalse((self.root / '.state/doctor.json').exists())
                self.assertEqual(before, (self.root / '.state/installation.json').read_bytes())

    def test_runtime_gate_overrides_otherwise_ready_native_profiles_and_selected_tools(self):
        with mock.patch.object(sys, 'path', [str(ROOT / 'bin'), *sys.path]):
            doctor = runpy.run_path(str(ROOT / 'bin/doctor'))
        profiles = ('kronos', 'kronos-forecast', 'observe', 'desktop', 'workspace', 'browser', 'browsentic', 'research', 'research-public', 'artifacts',
                    'services', 'services-write', 'semantic', 'evidence', 'reverse', 'reverse-extended', 'acestream-study', 'headless', 'full',
                    'mobile', 'mobile-observe', 'device', 'device-observe')
        checks = {'backend': 'claude-native', 'native_runtime': {'compatible': True},
                  'claude_cli': {'compatible': True}, 'native_auth': {'ready': True},
                  'reporting_available': True, 'mcp': {},
                  'profile_configs': {name: {'valid': True} for name in profiles},
                  'permissions': {'screen_recording': True, 'required_permissions_granted': True,
                                  'event_synthesizing': True},
                  'chrome_connected': True, 'chrome_runtime': {'compatible': True},
                  'web_available': True, 'reach_available': True, 'artifacts_available': True, 'office_converter_available': True,
                  'services_available': True, 'semantic_available': True, 'evidence_available': True,
                  'rea_available': True, 'rea_extended_available': True, 'artemis_available': True,
                  'device_available': True,
                  'browsentic_available': True, 'kronos_available': True, 'kronos_read_available': True, 'kronos_forecast_available': True,
                  'acestream_engine_readiness': {'ready': True},
                  'headless_available': True, 'headless_scope_valid': True}
        selected = ['mcp__artifacts__artifact_sheet_read']
        self.assertTrue(all(doctor['profile_readiness'](checks).values()))
        self.assertTrue(doctor['selected_readiness'](checks, 'artifacts', selected))
        checks['native_runtime']['compatible'] = False
        self.assertFalse(any(doctor['profile_readiness'](checks).values()))
        self.assertFalse(doctor['selected_readiness'](checks, 'artifacts', selected))

    def test_acestream_readiness_requires_compatible_ghidra_and_engine_prerequisites(self):
        with mock.patch.object(sys, 'path', [str(ROOT / 'bin'), *sys.path]):
            doctor = runpy.run_path(str(ROOT / 'bin/doctor'))
        summarize = doctor['summarize_acestream_engine_status']
        compatible = summarize({'providers': [{'id': 'ghidra', 'available': True,
                                                'provider_version': '12.1.4', 'failed_checks': []}]})
        self.assertTrue(compatible['ready'])
        self.assertTrue(compatible['runtime_prerequisites_verified'])
        self.assertFalse(summarize({'providers': [{'id': 'ghidra', 'available': True,
                                                    'provider_version': '12.2.0', 'failed_checks': []}]})['ready'])
        self.assertFalse(summarize({'providers': [{'id': 'ghidra', 'available': False,
                                                    'provider_version': '12.1.4',
                                                    'failed_checks': ['unsupported_version']}]})['ready'])

    def test_native_runtime_minimum_versions_are_platform_specific(self):
        checker = runpy.run_path(str(ROOT / 'lib/execution_backend.py'))['native_runtime_check']
        controls = SimpleNamespace(**{name: 1 for name in ('waitid', 'WNOWAIT', 'P_PID', 'WEXITED', 'WNOHANG')})
        for system, version, compatible in [('linux', (3, 10, 0), False), ('linux', (3, 11, 0), True),
                                             ('darwin', (3, 12, 0), False), ('darwin', (3, 13, 0), True),
                                             ('win32', (3, 14, 0), False)]:
            with self.subTest(system=system, version=version):
                with mock.patch.dict(checker.__globals__, {'os': controls,
                     'sys': SimpleNamespace(platform=system, version_info=version)}):
                    self.assertEqual(checker()['compatible'], compatible)
