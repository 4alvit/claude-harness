"""Readiness must validate the loaded extension, not just its connection."""
import json
import os
import tempfile
from unittest import mock
from pathlib import Path
import runpy
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bin'))
DOCTOR = runpy.run_path(str(ROOT / 'bin/doctor'))


class BrowserReadinessTests(unittest.TestCase):
    def test_public_research_runtime_does_not_require_fcc_or_claim_live_health(self):
        checks = {'backend': 'claude-native', 'native_runtime': {'compatible': True},
                  'claude_cli': {'compatible': True}, 'native_auth': {'ready': True},
                  'reporting_available': True, 'profile_configs': {'research-public': {'valid': True}},
                  'reach_available': True}
        selected = ['mcp__reach__web_search']
        self.assertTrue(DOCTOR['profile_readiness'](checks)['research-public_ready'])
        self.assertTrue(DOCTOR['selected_readiness'](checks, 'research-public', selected))
        checks['reach_available'] = False
        self.assertFalse(DOCTOR['selected_readiness'](checks, 'research-public', selected))

    def test_old_connected_extension_needs_reload(self):
        result = DOCTOR['browser_runtime_check'](
            {'connected': True, 'extensionVersion': '1.0.0'}, '1.1.0', ['browser_submit'])
        self.assertFalse(result['compatible'])
        self.assertEqual(result['missing_tools'], ['browser_submit'])
        self.assertIn('Reload', result['next_step'])

    def test_version_alone_does_not_prove_available_tools(self):
        result = DOCTOR['browser_runtime_check'](
            {'connected': True, 'extensionVersion': '1.1.0', 'availableTools': 'browser_submit'},
            '1.1.0', ['browser_submit'])
        self.assertFalse(result['compatible'])

    def test_current_connected_catalog_is_ready(self):
        result = DOCTOR['browser_runtime_check'](
            {'connected': True, 'extensionVersion': '1.1.0', 'availableTools': ['browser_submit']},
            '1.1.0', ['browser_submit'])
        self.assertTrue(result['compatible'])
        self.assertIsNone(result['next_step'])


class OptionalProbeEnvironmentTests(unittest.TestCase):
    def test_executable_named_mcp_is_not_removed_as_a_mode_argument(self):
        configuration = {'mcpServers': {'artifacts': {'command': 'mcp', 'args': []}}}
        with mock.patch.object(DOCTOR['subprocess'], 'run') as launch:
            DOCTOR['probe_optional_backend'](['/unused', 'check'], configuration, 'artifacts')
        self.assertEqual(launch.call_args.args[0], ['mcp', 'check'])

    def test_artifact_check_and_protocol_use_selected_command_and_environment(self):
        tools = ['artifact_create', 'artifact_diagram', 'artifact_inspect',
                 'artifact_office_convert', 'artifact_render_pdf', 'artifact_sheet_read']
        source = '''import json,os,sys
marker=os.environ['ARTIFACT_RUNTIME_TEST_MARKER']
if sys.argv[-1:] == ['check']:
    print(json.dumps({'compatible': False, 'stdlib_diagram_available': True, 'marker': marker}))
    raise SystemExit(2)
for line in sys.stdin:
    request=json.loads(line)
    if 'id' not in request: continue
    result=({'serverInfo': {'name': 'selected-artifact-fixture', 'version': marker}}
            if request['method']=='initialize' else {'tools': [{'name': n} for n in TOOLS]})
    print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': result}),flush=True)
'''.replace('TOOLS', repr(tools))
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'selected artifact fixture.py'
            script.write_text(source)
            configuration = {'mcpServers': {'artifacts': {'command': sys.executable,
                'args': [str(script), 'mcp'], 'env': {'ARTIFACT_RUNTIME_TEST_MARKER': 'selected'}}}}
            with mock.patch.dict(os.environ, {'ARTIFACT_RUNTIME_TEST_MARKER': 'parent'}):
                result = DOCTOR['artifact_checks'](configuration)
                self.assertEqual(os.environ['ARTIFACT_RUNTIME_TEST_MARKER'], 'parent')
        self.assertEqual(result['artifacts_adapter']['marker'], 'selected')
        self.assertEqual(result['artifacts_mcp']['version'], 'selected')
        self.assertFalse(result['artifacts_available'])
        self.assertTrue(result['artifacts_protocol_ready'])

    def test_mobile_probe_preserves_target_and_observe_scope(self):
        configuration = {'mcpServers': {'artemis': {'command': '/harness/bin/artemis-mcp',
            'args': ['--config', '/private/target.json', '--observe', 'mcp']}}}
        with mock.patch.object(DOCTOR['subprocess'], 'run') as launch:
            DOCTOR['probe_optional_backend'](['/unused', 'check'], configuration, 'artemis')
        self.assertEqual(launch.call_args.args[0], ['/harness/bin/artemis-mcp', '--config',
                                                 '/private/target.json', '--observe', 'check'])
    def test_probe_uses_configured_interpreter_and_script(self):
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / 'configured evidence.py'
            script.write_text('import json,sys; print(json.dumps({"mode": sys.argv[1]}))')
            configuration = {'mcpServers': {'evidence': {
                'command': sys.executable, 'args': [str(script), 'mcp']}}}
            result = DOCTOR['probe_optional_backend'](
                ['/missing/host-python', '/missing/evidence.py', 'check'], configuration, 'evidence')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {'mode': 'check'})

    def test_probe_does_not_mask_broken_configured_runtime(self):
        configuration = {'mcpServers': {'evidence': {'command': '/missing/configured-python', 'args': []}}}
        with self.assertRaises(FileNotFoundError):
            DOCTOR['probe_optional_backend']([sys.executable, '-V', 'check'], configuration, 'evidence')

    def test_probe_preserves_node_script_and_uses_check_flag(self):
        configuration = {'mcpServers': {'headless': {'command': '/configured/node', 'args': ['/configured/headless.mjs']}}}
        with mock.patch.object(DOCTOR['subprocess'], 'run') as launch:
            DOCTOR['probe_optional_backend'](['/host/node', '/host/headless.mjs', '--check'], configuration, 'headless')
        self.assertEqual(launch.call_args.args[0], ['/configured/node', '/configured/headless.mjs', '--check'])

    def test_probe_uses_only_selected_server_overrides_and_keeps_inheritance(self):
        configuration = {'mcpServers': {
            'semantic': {'env': {'SERENA_EXECUTABLE': '/configured/serena'}},
            'headless': {'env': {'HEADLESS_PLAYWRIGHT_ROOT': '/configured/playwright',
                                 'PLAYWRIGHT_BROWSERS_PATH': '/configured/browsers'}}}}
        inherited = {'SERENA_EXECUTABLE': '/inherited/serena',
                     'HEADLESS_PLAYWRIGHT_ROOT': '/inherited/playwright',
                     'PLAYWRIGHT_BROWSERS_PATH': '/inherited/browsers',
                     'DOCTOR_TEST_INHERITED': 'preserved'}
        keys = list(inherited)
        command = [sys.executable, '-c',
                   'import json,os; print(json.dumps({k:os.environ.get(k) for k in ' + repr(keys) + '}))']
        with mock.patch.dict(os.environ, inherited):
            for server_name in ('semantic', 'headless'):
                with self.subTest(server=server_name):
                    result = DOCTOR['probe_optional_backend'](command, configuration, server_name)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout),
                                     {**inherited, **configuration['mcpServers'][server_name]['env']})
                    self.assertEqual({key: os.environ[key] for key in keys}, inherited)

    def test_probe_without_config_preserves_host_environment(self):
        with mock.patch.dict(os.environ, {'DOCTOR_TEST_INHERITED': 'preserved'}):
            result = DOCTOR['probe_optional_backend'](
                [sys.executable, '-c', 'import os; print(os.environ["DOCTOR_TEST_INHERITED"])'],
                None, 'semantic')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'preserved')

    def test_invalid_config_environment_rejects_before_launch_without_echoing_values(self):
        for overrides in ('secret-config-value', {'SECRET': ['secret-config-value']}):
            with self.subTest(overrides_type=type(overrides).__name__):
                with mock.patch.object(DOCTOR['subprocess'], 'run') as launch:
                    with self.assertRaisesRegex(ValueError, '^Configured MCP environment must contain string names and values$'):
                        DOCTOR['probe_optional_backend']([], {'mcpServers': {'semantic': {'env': overrides}}}, 'semantic')
                    launch.assert_not_called()


class ProfileReadinessTests(unittest.TestCase):
    def setUp(self):
        self.checks = {
            'fcc_executable': True, 'fcc_launcher': {'compatible': True}, 'vision_adapter': {'compatible': True},
            'proxy_running': True, 'free_model_routing': True, 'context_admission': True, 'mcp': {},
            'permissions': {'required_permissions_granted': True, 'event_synthesizing': True, 'screen_recording': True},
            'chrome_connected': True, 'chrome_runtime': {'compatible': True},
            'web_available': True, 'artifacts_available': True,
            'services_available': True, 'reporting_available': True, 'semantic_available': True, 'headless_available': True, 'evidence_available': True,
            'office_converter_available': True, 'headless_scope_valid': True,
            'model_profiles': {name: {'verified': True} for name in
                               ['observe', 'desktop', 'workspace', 'browser', 'research', 'artifacts', 'services', 'services-write', 'semantic', 'headless', 'evidence', 'full']},
            'profile_configs': {name: {'valid': True} for name in
                                ['observe', 'desktop', 'workspace', 'browser', 'research', 'artifacts', 'services', 'services-write', 'semantic', 'headless', 'evidence', 'full']},
        }

    def test_missing_artifact_runtime_does_not_block_other_profiles(self):
        self.checks['artifacts_available'] = False
        ready = DOCTOR['profile_readiness'](self.checks)
        self.assertFalse(ready['artifacts_ready'])
        self.assertFalse(ready['full_ready'])
        for name in ['screen_only', 'desktop', 'workspace', 'browser', 'research']:
            self.assertTrue(ready[name + '_ready'])

    def test_stdlib_diagram_subset_does_not_claim_full_artifact_readiness(self):
        self.checks['artifacts_available'] = False
        self.checks['artifacts_protocol_ready'] = True
        self.checks['artifacts_adapter'] = {'stdlib_diagram_available': True, 'compatible': False}
        self.assertTrue(DOCTOR['selected_readiness'](
            self.checks, 'artifacts', ['mcp__artifacts__artifact_diagram']))
        self.assertFalse(DOCTOR['selected_readiness'](
            self.checks, 'artifacts', ['mcp__artifacts__artifact_diagram', 'mcp__artifacts__artifact_inspect']))
        self.assertFalse(DOCTOR['profile_readiness'](self.checks)['artifacts_ready'])
        self.checks['artifacts_protocol_ready'] = False
        self.assertFalse(DOCTOR['selected_readiness'](
            self.checks, 'artifacts', ['mcp__artifacts__artifact_diagram']))

    def test_full_uses_own_config_and_actual_prerequisites(self):
        self.checks['profile_configs']['artifacts']['valid'] = False
        ready = DOCTOR['profile_readiness'](self.checks)
        self.assertFalse(ready['artifacts_ready'])
        self.assertTrue(ready['full_ready'])
        self.checks['profile_configs']['full']['valid'] = False
        self.assertFalse(DOCTOR['profile_readiness'](self.checks)['full_ready'])

    def test_artifacts_need_no_chrome_or_desktop_permissions(self):
        self.checks.pop('mcp')
        self.checks['chrome_connected'] = False
        self.checks['web_available'] = False
        ready = DOCTOR['profile_readiness'](self.checks)
        self.assertTrue(ready['artifacts_ready'])
        self.assertFalse(ready['full_ready'])
        self.checks['free_model_routing'] = False
        self.assertFalse(DOCTOR['profile_readiness'](self.checks)['artifacts_ready'])

    def test_model_unavailable_blocks_only_its_profile(self):
        self.checks['model_profiles']['workspace'] = {'verified': False}
        ready = DOCTOR['profile_readiness'](self.checks)
        self.assertFalse(ready['workspace_ready'])
        self.assertTrue(ready['services_ready'])
        self.assertTrue(ready['full_ready'])

    def test_old_proxy_without_context_admission_is_not_ready(self):
        self.checks.pop('context_admission')
        ready = DOCTOR['profile_readiness'](self.checks)
        self.assertTrue(all(not value for value in ready.values()))

    def test_reporting_required_and_services_adapter_scoped(self):
        self.checks['services_available'] = False
        ready = DOCTOR['profile_readiness'](self.checks)
        self.assertFalse(ready['services_ready'])
        self.assertFalse(ready['services-write_ready'])
        self.assertFalse(ready['full_ready'])
        self.assertTrue(ready['desktop_ready'])
        self.checks['reporting_available'] = False
        self.assertFalse(any(DOCTOR['profile_readiness'](self.checks).values()))


class SelectedReadinessTests(unittest.TestCase):
    setUp = ProfileReadinessTests.setUp
    def test_missing_optional_backends_do_not_block_full_read(self):
        for name in ('semantic_available', 'headless_available', 'artifacts_available', 'office_converter_available'):
            self.checks[name] = False
        self.checks.pop('mcp')
        self.checks['chrome_connected'] = False
        self.assertTrue(DOCTOR['selected_readiness'](self.checks, 'full', ['Read']))
        self.assertFalse(DOCTOR['selected_readiness'](self.checks, 'full', ['mcp__semantic__semantic_outline']))

    def test_selected_converter_requires_backend_but_sheet_read_does_not(self):
        self.checks['office_converter_available'] = False
        self.assertTrue(DOCTOR['selected_readiness'](self.checks, 'artifacts', ['mcp__artifacts__artifact_sheet_read']))
        self.assertFalse(DOCTOR['selected_readiness'](self.checks, 'artifacts', ['mcp__artifacts__artifact_office_convert']))
        self.assertFalse(DOCTOR['profile_readiness'](self.checks)['artifacts_ready'])
        self.assertFalse(DOCTOR['profile_readiness'](self.checks)['full_ready'])

    def test_headless_runtime_without_an_origin_scope_is_not_ready(self):
        self.checks['headless_scope_valid'] = False
        self.assertFalse(DOCTOR['selected_readiness'](self.checks, 'headless', ['mcp__headless__headless_open']))
        self.assertFalse(DOCTOR['profile_readiness'](self.checks)['headless_ready'])

    def test_only_selected_server_executables_gate_subset_config(self):
        config = {'mcpServers': {'semantic': {'command': '/missing/semantic'},
                                 'headless': {'command': '/missing/node'}}}
        runner = {'validate_config': mock.Mock(return_value=config)}
        with mock.patch.object(DOCTOR['shutil'], 'which', return_value=None) as lookup:
            self.assertEqual(DOCTOR['validate_profile_config'](runner, 'full', ['Read']), {'mcpServers': {}})
            lookup.assert_not_called()
            with self.assertRaisesRegex(ValueError, 'missing'):
                DOCTOR['validate_profile_config'](runner, 'full', ['mcp__semantic__semantic_outline'])

    def test_doctor_uses_validated_snapshot_after_source_changes(self):
        import worker_config
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'mcp.evidence.json'
            config = {'mcpServers': {'evidence': {'command': sys.executable}}}
            path.write_text(json.dumps(config))

            def validate(profile):
                snapshot = worker_config.load(path, {'evidence'})
                path.write_text('unvalidated replacement')
                return snapshot

            runner = {'validate_config': validate, 'config_path': lambda profile: path}
            actual = DOCTOR['validate_profile_config'](runner, 'evidence')
            self.assertEqual(actual, config)
            self.assertEqual(path.read_text(), 'unvalidated replacement')
