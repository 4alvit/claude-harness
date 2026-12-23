"""Optional Browsentic profile contracts without browsers, models or network."""
import copy
import importlib.util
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
sys.path.insert(0, str(ROOT / 'lib'))
sys.path.insert(0, str(ROOT / 'bin'))
import execution_backend
import model_policy
import tool_capabilities
import worker_instructions

TOOLS = ('browsentic_status', 'page_getPageInfo', 'page_extractText',
         'page_navigate', 'page_clickElement', 'page_fillInput', 'page_scrollTo')
QUALIFIED = tuple('mcp__browsentic__' + name for name in TOOLS)


class BrowsenticProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = runpy.run_path(str(ROOT / 'bin/harness'))
        cls.setup = runpy.run_path(str(ROOT / 'bin/setup'))
        cls.doctor = runpy.run_path(str(ROOT / 'bin/doctor'))

    def test_profile_is_seven_text_tools_with_no_native_authority(self):
        self.assertEqual(self.runner['permitted_tools']('browsentic'), QUALIFIED)
        self.assertEqual(self.runner['PROFILES']['browsentic']['native'], ())
        self.assertEqual(self.runner['PROFILES']['browsentic']['mcp'], {'browsentic': TOOLS})
        self.assertIn('browsentic', execution_backend.NATIVE_PROFILES)
        self.assertIn('browsentic', model_policy.PROFILES)
        execution_backend.validate_native_profile('browsentic')
        self.assertEqual(model_policy.select_model('north', 'browsentic', offline=True,
                         require_image=False)['alias'], 'north')

    def test_profile_catalog_matches_actual_adapter(self):
        spec = importlib.util.spec_from_file_location('profile_test_browsentic', ROOT / 'browsentic/adapter.py')
        adapter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter)
        self.assertEqual(tuple(adapter.TOOL_NAMES), TOOLS)
        self.assertEqual(tuple(adapter.READ_TOOLS), TOOLS[:3])

    def test_setup_is_opt_in_for_both_backends_and_not_part_of_full(self):
        self.assertNotIn('browsentic', self.setup['DEFAULT_PROFILES'])
        for backend in ('fcc', 'claude-native'):
            with self.subTest(backend=backend):
                with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(subprocess, 'run') as launch:
                    configurations = self.setup['configurations'](backend)
                launch.assert_not_called()
                expected = {'browsentic': {'command': sys.executable,
                            'args': [str(ROOT / 'bin/browsentic'), 'mcp']}}
                self.assertEqual(configurations['mcp.browsentic.json'], expected)
                self.assertNotIn('browsentic', configurations['mcp.full.json'])
                self.assertFalse(any('__browsentic__' in name for name in self.runner['permitted_tools']('full')))

    def test_shared_browser_lock_applies_to_reads_and_actions_without_vision(self):
        for name in QUALIFIED:
            with self.subTest(tool=name):
                required = tool_capabilities.requirements('browsentic', [name])
                self.assertTrue(required['desktop_lock'])
                self.assertFalse(required['requires_image'])
                self.assertEqual(required['mcp_servers'], ['browsentic'])
                self.assertEqual(required['native_cli_mode'], 'bare')
                self.assertEqual(tool_capabilities.describe(name, 'browsentic')['read_only'], name in QUALIFIED[:3])
        self.assertEqual(tool_capabilities.allowed_modes('browsentic', QUALIFIED[:3]), ['read', 'act'])
        self.assertEqual(tool_capabilities.allowed_modes('browsentic', QUALIFIED[3:]), ['act'])

    def test_exact_selection_does_not_admit_upstream_catalog_or_other_servers(self):
        self.assertEqual(self.runner['selected_tools']('browsentic', QUALIFIED[0]), QUALIFIED[:1])
        for selection in ('mcp__browsentic__*', 'mcp__browsentic__page_injectCode',
                          'mcp__browsentic__page_attachFile', 'mcp__chrome__browser_status', 'Bash'):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                self.runner['selected_tools']('browsentic', selection)
        with self.assertRaises(ValueError):
            self.runner['selected_tools']('full', QUALIFIED[0])

    def test_configuration_requires_wrapper_and_no_unreviewed_environment(self):
        validate = self.runner['validate_config']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'mcp.browsentic.json'
            valid = {'mcpServers': {'browsentic': {'command': sys.executable,
                     'args': [str(root / 'bin/browsentic'), 'mcp']}}}
            with mock.patch.dict(validate.__globals__, {'ROOT': root}):
                path.write_text(json.dumps(valid))
                self.assertEqual(validate('browsentic'), valid)
                for bad in ({'command': 'npx', 'args': ['browsentic@latest', 'mcp']},
                            {'command': sys.executable, 'args': [str(root / 'bin/browsentic'), 'mcp'], 'env': {'UNREVIEWED': '1'}},
                            {'command': sys.executable, 'args': [str(root / 'bin/browsentic'), 'check']}):
                    path.write_text(json.dumps({'mcpServers': {'browsentic': bad}}))
                    with self.assertRaisesRegex(ValueError, 'reviewed'):
                        validate('browsentic')

    def test_instructions_are_loaded_only_for_browsentic(self):
        text, metadata = worker_instructions.load(ROOT, 'browsentic', QUALIFIED)
        self.assertEqual(metadata['sections'], ['browsentic'])
        self.assertEqual([Path(item['path']).name for item in metadata['sources']], ['WORKER_CONTRACT.md', 'browsentic.md'])
        self.assertIn('Browsentic', text)
        self.assertNotIn('browsentic', worker_instructions.SECTION_ORDER)
        self.assertNotIn('browsentic', worker_instructions.required_sections('full', ('Bash',)))
        self.assertEqual(worker_instructions.required_sections('workspace', ('Read',)), ('workspace',))

    def test_offline_readiness_does_not_prove_browser_connection(self):
        checks = {'backend': 'claude-native', 'native_runtime': {'compatible': True},
                  'claude_cli': {'compatible': True}, 'native_auth': {'ready': True},
                  'reporting_available': True, 'browsentic_available': True,
                  'browsentic_adapter': {'compatible': True, 'browser_verified': False, 'network_used': False},
                  'profile_configs': {'browsentic': {'valid': True}, 'workspace': {'valid': True}}}
        original = copy.deepcopy(checks)
        self.assertTrue(self.doctor['profile_readiness'](checks)['browsentic_ready'])
        self.assertTrue(self.doctor['selected_readiness'](checks, 'browsentic', QUALIFIED[:1]))
        self.assertEqual(checks, original)
        checks['browsentic_available'] = False
        self.assertFalse(self.doctor['selected_readiness'](checks, 'browsentic', QUALIFIED[:1]))
        self.assertTrue(self.doctor['profile_readiness'](checks)['workspace_ready'])

    def test_doctor_probe_uses_reviewed_wrapper_in_check_mode(self):
        config = {'mcpServers': self.setup['configurations']('claude-native')['mcp.browsentic.json']}
        with mock.patch.object(subprocess, 'run') as launch:
            self.doctor['probe_optional_backend'](['unused', 'check'], config, 'browsentic')
        self.assertEqual(launch.call_args.args[0], [sys.executable, str(ROOT / 'bin/browsentic'), 'check'])

    def test_profiles_cli_advertises_explicit_native_option_without_launching_models(self):
        result = subprocess.run([sys.executable, str(ROOT / 'bin/harness'), 'profiles', '--backend', 'claude-native'],
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['browsentic'], list(QUALIFIED))


if __name__ == '__main__':
    unittest.main()
