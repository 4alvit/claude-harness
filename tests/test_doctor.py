"""Readiness must validate the loaded extension, not just its connection."""
from pathlib import Path
import runpy
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bin'))
DOCTOR = runpy.run_path(str(ROOT / 'bin/doctor'))


class BrowserReadinessTests(unittest.TestCase):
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


class ProfileReadinessTests(unittest.TestCase):
    def setUp(self):
        self.checks = {
            'fcc_executable': True, 'fcc_launcher': {'compatible': True}, 'vision_adapter': {'compatible': True},
            'proxy_running': True, 'free_model_routing': True, 'context_admission': True, 'mcp': {},
            'permissions': {'required_permissions_granted': True, 'event_synthesizing': True, 'screen_recording': True},
            'chrome_connected': True, 'chrome_runtime': {'compatible': True},
            'web_available': True, 'artifacts_available': True,
            'services_available': True, 'reporting_available': True,
            'model_profiles': {name: {'verified': True} for name in
                               ['observe', 'desktop', 'workspace', 'browser', 'research', 'artifacts', 'services', 'services-write', 'full']},
            'profile_configs': {name: {'valid': True} for name in
                                ['observe', 'desktop', 'workspace', 'browser', 'research', 'artifacts', 'services', 'services-write', 'full']},
        }

    def test_missing_artifact_runtime_does_not_block_other_profiles(self):
        self.checks['artifacts_available'] = False
        ready = DOCTOR['profile_readiness'](self.checks)
        self.assertFalse(ready['artifacts_ready'])
        self.assertFalse(ready['full_ready'])
        for name in ['screen_only', 'desktop', 'workspace', 'browser', 'research']:
            self.assertTrue(ready[name + '_ready'])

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
