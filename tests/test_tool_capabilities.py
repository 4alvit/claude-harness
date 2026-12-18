"""Exact permission planning, compact recipes and immutable workflow context."""
import copy
import json
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import coordinator_jobs
import coordinator_mcp
import model_policy
import skills
import task_recipes
import tool_capabilities as capabilities


class CapabilityTests(unittest.TestCase):
    def test_public_research_is_explicit_native_read_only_without_desktop_authority(self):
        runner = runpy.run_path(str(ROOT / 'bin/harness'))
        setup = runpy.run_path(str(ROOT / 'bin/setup'))
        import execution_backend
        profile = 'research-public'
        self.assertIn(profile, execution_backend.NATIVE_PROFILES)
        self.assertNotIn(profile, setup['DEFAULT_PROFILES'])
        selected = runner['permitted_tools'](profile)
        self.assertEqual(len(selected), 6)
        self.assertTrue(all(name.startswith('mcp__reach__') for name in selected))
        self.assertFalse(capabilities.requirements(profile, selected)['desktop_lock'])
        self.assertFalse(capabilities.requirements(profile, selected)['requires_image'])
        self.assertIn('read', capabilities.allowed_modes(profile, selected))
        for forbidden in ('Bash', 'mcp__reach__setup', 'mcp__reach__login', 'mcp__web__web_search'):
            with self.assertRaises(ValueError):
                runner['selected_tools'](profile, forbidden)
        self.assertNotIn('reach', setup['configurations']('fcc')['mcp.full.json'])

    def test_mobile_scope_is_optional_and_hierarchy_can_use_a_text_model(self):
        runner = runpy.run_path(str(ROOT / 'bin/harness'))
        setup = runpy.run_path(str(ROOT / 'bin/setup'))
        import execution_backend
        for profile in ('mobile', 'mobile-observe'):
            self.assertIn(profile, execution_backend.NATIVE_PROFILES)
            self.assertNotIn(profile, setup['DEFAULT_PROFILES'])
            hierarchy = ['mcp__artemis__get_ui_hierarchy']
            required = capabilities.requirements(profile, hierarchy)
            self.assertFalse(required['requires_image'])
            self.assertFalse(required['desktop_lock'])
            self.assertEqual(capabilities.allowed_modes(profile, hierarchy), ['read', 'act'])
            self.assertEqual(model_policy.select_model(None, profile, offline=True,
                             require_image=False)['alias'], 'north')
        self.assertEqual(len(runner['permitted_tools']('mobile')), 13)
        self.assertEqual(set(runner['permitted_tools']('mobile-observe')),
                         {'mcp__artemis__get_ui_hierarchy', 'mcp__artemis__take_screenshot'})
        self.assertTrue(capabilities.requirements('mobile', ['mcp__artemis__take_screenshot'])['requires_image'])
        self.assertNotIn('read', capabilities.allowed_modes('mobile', ['mcp__artemis__tap']))
        self.assertNotIn('artemis', setup['configurations']('fcc')['mcp.full.json'])
        self.assertFalse(any('artemis' in tool for tool in runner['permitted_tools']('full')))
        with self.assertRaises(ValueError):
            runner['selected_tools']('mobile-observe', 'mcp__artemis__tap')

    def test_evidence_profile_is_text_only_and_does_not_expand_other_runs(self):
        selected = ['mcp__evidence__evidence_index', 'mcp__evidence__evidence_search', 'mcp__evidence__evidence_read']
        requirements = capabilities.requirements('evidence', selected)
        self.assertEqual(requirements['mcp_servers'], ['evidence'])
        self.assertFalse(requirements['requires_image'])
        self.assertFalse(requirements['desktop_lock'])
        self.assertIn('read', capabilities.allowed_modes('evidence', selected))
        config = {'mcpServers': {'evidence': {'command': '/evidence'}, 'artifacts': {'command': '/artifacts'}}}
        self.assertEqual(capabilities.filter_config(config, 'full', ['mcp__artifacts__artifact_inspect']),
                         {'mcpServers': {'artifacts': {'command': '/artifacts'}}})

    def test_exact_text_subset_does_not_inherit_full_vision_or_gui(self):
        required = capabilities.requirements('full', ['Read'])
        self.assertFalse(required['requires_image'])
        self.assertFalse(required['desktop_lock'])
        self.assertEqual(required['mcp_servers'], [])
        self.assertEqual(model_policy.select_model('north', 'full', offline=True,
                         require_image=required['requires_image'])['alias'], 'north')
        self.assertEqual(model_policy.select_model(None, 'full', offline=True,
                         require_image=False)['alias'], 'north')
        self.assertTrue(capabilities.requirements('full', ['Bash'])['desktop_lock'])

    def test_image_tools_and_narrow_server_configuration(self):
        selected = ['mcp__artifacts__artifact_render_pdf']
        self.assertTrue(capabilities.requirements('artifacts', selected)['requires_image'])
        self.assertFalse(capabilities.requirements('artifacts', ['mcp__artifacts__artifact_sheet_read'])['requires_image'])
        self.assertTrue(capabilities.requirements('headless', ['mcp__headless__headless_screenshot'])['requires_image'])
        configuration = {'mcpServers': {'artifacts': {'command': '/artifact'}, 'chrome': {'command': '/chrome'}}, 'unexpected': 1}
        original = copy.deepcopy(configuration)
        narrowed = capabilities.filter_config(configuration, 'full', selected)
        self.assertEqual(narrowed, {'mcpServers': {'artifacts': {'command': '/artifact'}}})
        narrowed['mcpServers']['artifacts']['command'] = 'changed'
        self.assertEqual(configuration, original)
        with self.assertRaises(ValueError):
            capabilities.filter_config({'mcpServers': {}}, 'full', selected)

    def test_origin_evidence_is_canonical_and_cannot_record_url_secrets(self):
        self.assertEqual(capabilities.headless_origins('["https://Example.com:443/", "http://localhost:8765"]'),
                         ["https://example.com", "http://localhost:8765"])
        self.assertIsNone(capabilities.headless_origins(None))
        for value in ('["https://user:password@example.com"]', '["https://example.com/?token=secret"]',
                      '["https://example.com/private"]', '["https://*.example.com"]', '[]'):
            with self.subTest(value=value), self.assertRaises(ValueError) as context:
                capabilities.headless_origins(value)
            self.assertNotIn('password', str(context.exception))
            self.assertNotIn('secret', str(context.exception))

    def test_discovery_restrictions_match_actual_coordinator_admission(self):
        runner = runpy.run_path(str(ROOT / 'bin/harness'))
        for profile in runner['PROFILES']:
            for name in runner['permitted_tools'](profile):
                entry = capabilities.describe(name, profile)
                self.assertEqual('read' in entry['coordinator_modes'], name in coordinator_jobs._read_tools(profile))
                self.assertEqual('edit' in entry['coordinator_modes'], profile in {'workspace', 'workspace-graphify'})
                self.assertEqual('act' in entry['coordinator_modes'], profile not in {'workspace', 'workspace-graphify', 'full'})
        self.assertEqual(capabilities.allowed_modes('full', ['Read']), ['read'])
        self.assertEqual(capabilities.allowed_modes('full', ['Bash']), [])


class PinnedContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        shutil.copytree(ROOT / 'skills', self.root / 'skills')
        self.store = coordinator_jobs.Store(self.root / 'state', harness_root=self.root, allowed_roots=[self.root])
        patch = mock.patch.object(self.store, '_dispatch_queued')
        patch.start()
        self.addCleanup(patch.stop)

    def submit(self, **extra):
        return self.store.submit(task='Read the named fixture and cite it.', workdir=self.root,
                                 idempotency_key='task-1', acceptance_criteria='Check the file.', **extra)

    def test_queue_pins_exact_bytes_and_idempotency_survives_skill_change(self):
        submitted = self.submit(skills=['code-review'], only_tools=['Read'])
        request = json.loads(self.store._job(submitted['job_id'])['request'])
        original = skills.restore(request['pinned_skills'])
        path = self.root / 'skills/code-review/SKILL.md'
        path.write_text(path.read_text().replace('actionable', 'CHANGED'))
        path.unlink()
        duplicate = self.submit(skills=['code-review'], only_tools=['Read'])
        self.assertEqual(submitted['job_id'], duplicate['job_id'])
        self.assertTrue(duplicate['deduplicated'])
        self.assertEqual(skills.restore(request['pinned_skills']), original)
        self.assertEqual(request['only_tools'], ['Read'])
        tampered = copy.deepcopy(request['pinned_skills'])
        tampered[0]['raw_utf8'] += 'injected'
        with self.assertRaisesRegex(ValueError, 'hash'):
            skills.restore(tampered)

    def test_no_selection_has_no_skill_body_or_permission_change(self):
        submitted = self.submit(only_tools=['Read'])
        request = json.loads(self.store._job(submitted['job_id'])['request'])
        self.assertNotIn('pinned_skills', request)
        self.assertEqual(request['only_tools'], ['Read'])
        self.assertEqual(skills.context([]), '')

    def test_recipe_bounds_tools_context_and_budget(self):
        submitted = self.submit(recipe='repository-diagnosis', only_tools=['Read'], timeout=90, max_turns=5)
        request = json.loads(self.store._job(submitted['job_id'])['request'])
        self.assertEqual(request['only_tools'], ['Read'])
        self.assertEqual(request['skills'], ['engineering-diagnosis'])
        self.assertEqual(request['timeout'], 90)
        self.assertEqual(request['max_turns'], 5)
        self.assertIn(request['recipe_snapshot']['acceptance'], self.store._task_text(request))
        for extra in ({'only_tools': ['Bash']}, {'timeout': 181}, {'max_turns': 9},
                      {'profile': 'full'}, {'mode': 'edit'}, {'skills': ['code-review']}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.submit(recipe='repository-diagnosis', **extra)

    def test_delivery_recipes_submit_with_pinned_skills_and_narrow_text_capabilities(self):
        for name in ('evidence-diagnosis', 'review-spec', 'native-presentation', 'structured-diagram'):
            with self.subTest(recipe=name):
                recipe = task_recipes.get(name)
                submitted = self.store.submit(task='Use only the supplied synthetic fixture.', workdir=self.root,
                                              idempotency_key='recipe-' + name, recipe=name,
                                              acceptance_criteria='Preserve the supplied data exactly.')
                request = json.loads(self.store._job(submitted['job_id'])['request'])
                self.assertEqual(request['profile'], recipe['profile'])
                self.assertEqual(request['mode'], recipe['mode'])
                self.assertEqual(request['only_tools'], sorted(recipe['only_tools']))
                self.assertEqual(request['timeout'], recipe['timeout'])
                self.assertEqual(request['max_turns'], recipe['max_turns'])
                self.assertEqual(request['selected_model'], model_policy.select_model(
                    'north', recipe['profile'], offline=True, require_image=False)['fcc_model'])
                self.assertEqual([item['name'] for item in skills.restore(request['pinned_skills'])], recipe['skills'])
                self.assertIn(recipe['acceptance'], self.store._task_text(request))
                with self.assertRaisesRegex(ValueError, 'cannot add capabilities'):
                    self.store.submit(task='Do not broaden capabilities.', workdir=self.root,
                                      idempotency_key='widen-' + name, recipe=name, only_tools=['Bash'])

    def test_acestream_study_recipe_keeps_the_rea_surface_narrow(self):
        recipe = task_recipes.get('acestream-protocol-study')
        self.assertEqual(recipe['profile'], 'acestream-study')
        self.assertEqual(recipe['mode'], 'act')
        self.assertEqual(set(recipe['only_tools']), {
            'mcp__rea_extended__rea_catalog', 'mcp__rea_extended__rea_execute',
            'mcp__rea_extended__rea_result', 'mcp__rea_extended__rea_prompt'})
        self.assertEqual(recipe['skills'], ['acestream-protocol-study'])
        submitted = self.store.submit(task='Study only the authorized local fixture and supplied offline capture.',
                                      workdir=self.root, idempotency_key='acestream-protocol-study',
                                      recipe='acestream-protocol-study')
        request = json.loads(self.store._job(submitted['job_id'])['request'])
        self.assertEqual(request['profile'], 'acestream-study')
        self.assertEqual(request['mode'], 'act')
        self.assertEqual(request['only_tools'], sorted(recipe['only_tools']))
        self.assertIn(recipe['acceptance'], self.store._task_text(request))
        self.assertIn('cannot execute or attach to targets', recipe['acceptance'])
        with self.assertRaisesRegex(ValueError, 'cannot add capabilities'):
            self.store.submit(task='Widen the protocol study.', workdir=self.root,
                              idempotency_key='acestream-widen', recipe='acestream-protocol-study',
                              only_tools=['Bash'])

    def test_recipe_retry_returns_pinned_version_after_catalog_change(self):
        first = self.submit(recipe='repository-diagnosis')
        request = json.loads(self.store._job(first['job_id'])['request'])
        with mock.patch.dict(task_recipes.RECIPES, {}, clear=True):
            duplicate = self.submit(recipe='repository-diagnosis')
        self.assertEqual(first['job_id'], duplicate['job_id'])
        self.assertEqual(request['recipe_snapshot']['name'], 'repository-diagnosis')
        self.assertEqual(json.loads(self.store._job(first['job_id'])['request']), request)

    def test_discovery_is_paginated_metadata_without_bodies(self):
        server = coordinator_mcp.Server(self.store)
        first = server.dispatch('harness_capabilities', {'topic': 'skills', 'limit': 2})
        second = server.dispatch('harness_capabilities', {'topic': 'skills', 'limit': 2, 'offset': first['next_offset']})
        self.assertEqual(len(first['skills']), 2)
        self.assertFalse({entry['name'] for entry in first['skills']} & {entry['name'] for entry in second['skills']})
        self.assertTrue(all(set(item) == {'name', 'description', 'bytes', 'sha256', 'standalone_context_utf8_bytes'}
                            for item in first['skills']))
        self.assertTrue(all(item['bytes'] > 0 and item['standalone_context_utf8_bytes'] > 0
                            for item in first['skills']))
        self.assertFalse(first['automatically_injected'])
        recipes = server.dispatch('harness_capabilities', {'topic': 'recipes', 'query': 'diagnosis'})
        self.assertEqual([item['name'] for item in recipes['recipes']], ['evidence-diagnosis', 'repository-diagnosis'])
        self.assertEqual(len(coordinator_mcp.TOOLS), 5)
        self.assertLess(len(json.dumps(coordinator_mcp.TOOLS).encode()), 6000)


if __name__ == '__main__':
    unittest.main()
