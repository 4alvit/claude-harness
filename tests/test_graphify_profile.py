"""Graphify transport isolation, least privilege and secret-free readiness reporting."""
import json
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import graphify_status
import worker_config
import worker_instructions
import execution_backend
import coordinator_jobs
import tool_capabilities


class GraphifyProfileTests(unittest.TestCase):
    def test_strict_profile_and_setup_agree_for_both_backends(self):
        harness = runpy.run_path(str(ROOT / 'bin/harness'))
        setup = runpy.run_path(str(ROOT / 'bin/setup'))
        self.assertIn('graphify', execution_backend.NATIVE_PROFILES)
        tools = harness['permitted_tools']('graphify')
        self.assertTrue(tools)
        self.assertTrue(all(t.startswith('mcp__graphify__') for t in tools))
        self.assertIn('mcp__graphify__graphify_node', tools)
        self.assertNotIn('mcp__graphify__set_workspace', tools)
        self.assertNotIn('mcp__graphify__search', tools)
        self.assertNotIn('mcp__graphify__query_graph', tools)
        self.assertNotIn('Bash', tools)
        self.assertEqual(worker_instructions.required_sections('graphify', tools), ('graphify',))
        context, metadata = worker_instructions.load(ROOT, 'graphify', tools)
        self.assertIn('graphify', metadata['sections'])
        for backend in execution_backend.BACKENDS:
            value = setup['configurations'](backend)['mcp.graphify.json']
            self.assertEqual(value, {'graphify': worker_config.GRAPHIFY_SERVER})
        self.assertNotIn('graphify', setup['DEFAULT_PROFILES'])

    def test_workspace_graphify_profile_combines_source_tools_with_read_only_graph(self):
        harness = runpy.run_path(str(ROOT / 'bin/harness'))
        setup = runpy.run_path(str(ROOT / 'bin/setup'))
        self.assertIn('workspace-graphify', execution_backend.NATIVE_PROFILES)
        self.assertIn('workspace-graphify', setup['PROFILE_CONFIGS'])
        self.assertNotIn('workspace-graphify', setup['DEFAULT_PROFILES'])
        tools = harness['permitted_tools']('workspace-graphify')
        self.assertIn('mcp__graphify__graphify_find', tools)
        self.assertNotIn('mcp__graphify__set_workspace', tools)
        for name in ('Read', 'Edit', 'Write', 'Glob', 'Grep', 'Bash'):
            self.assertIn(name, tools)
        self.assertEqual(worker_instructions.required_sections('workspace-graphify', tools),
                         ('workspace', 'graphify'))
        self.assertEqual(tool_capabilities.allowed_modes('workspace-graphify', tools), ['edit'])
        self.assertIn('read', tool_capabilities.allowed_modes(
            'workspace-graphify', ['Read', 'Glob', 'Grep', 'mcp__graphify__graphify_find']))
        args = SimpleNamespace(profile='workspace-graphify', only_tools=None, executable=sys.executable,
                               backend='fcc', command='interactive')
        command = harness['build_command'](args, 'fixture')
        self.assertIn('mcp.graphify.json', command[command.index('--mcp-config') + 1])
        self.assertIn('mcp__graphify__graphify_find', command[command.index('--allowedTools') + 1])
        self.assertIn('Read', command[command.index('--tools') + 1])
        self.assertIn('--tools', command)

    def test_coordinator_read_route_and_oauth_capability_requirements(self):
        coordinator_jobs._catalog.cache_clear()
        tools = coordinator_jobs._catalog()['graphify']
        self.assertEqual(coordinator_jobs._read_tools('graphify'), set(tools))
        self.assertEqual(tool_capabilities.allowed_modes('graphify', tools), ['read', 'act'])
        requirements = tool_capabilities.requirements('graphify', tools)
        self.assertEqual(requirements['mcp_servers'], ['graphify'])
        self.assertFalse(requirements['desktop_lock'])
        self.assertEqual(requirements['native_cli_mode'], 'standard')
        self.assertEqual(tool_capabilities.filter_config(
            {'mcpServers': {'graphify': worker_config.GRAPHIFY_SERVER, 'unrelated': {}}}, 'graphify', tools),
            {'mcpServers': {'graphify': worker_config.GRAPHIFY_SERVER}})
        self.assertFalse(tool_capabilities.describe('mcp__graphify__set_workspace', 'graphify')['read_only'])

    def test_actual_fcc_command_preserves_oauth_and_strict_isolation(self):
        harness = runpy.run_path(str(ROOT / 'bin/harness'))
        args = SimpleNamespace(profile='graphify', only_tools=None, executable=sys.executable,
                               backend='fcc', command='interactive')
        command = harness['build_command'](args, 'fixture')
        self.assertNotIn('--bare', command)
        self.assertIn('--strict-mcp-config', command)
        self.assertEqual(command[command.index('--setting-sources') + 1], '')
        self.assertEqual(json.loads(command[command.index('--settings') + 1]), {'disableAllHooks': True})
        self.assertEqual(command[command.index('--tools') + 1], '')
        self.assertIn('mcp.graphify.json', command[command.index('--mcp-config') + 1])

    def test_diagnostics_never_publish_raw_auth_or_server_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(graphify_status.inspect(root)['status'], 'configuration_missing_or_invalid')
            (root/'mcp.graphify.json').write_text(json.dumps({'mcpServers': {'graphify': worker_config.GRAPHIFY_SERVER}}))
            def reply(text, code=0):
                return lambda *args, **kwargs: SimpleNamespace(stdout=text, stderr='private-secret', returncode=code)
            with patch('graphify_status.shutil.which', return_value='/fixture/claude'):
                result = graphify_status.inspect(root, live=True, runner=reply('Needs authentication private-secret'))
                self.assertEqual(result['status'], 'authentication_required')
                self.assertNotIn('private-secret', json.dumps(result))
                result = graphify_status.inspect(root, live=True, runner=reply(worker_config.GRAPHIFY_ENDPOINT+' Connected'))
                self.assertEqual(result['status'], 'connected')
                self.assertFalse(result['query_verified'])
                result = graphify_status.inspect(root, live=True, runner=reply('https://other.invalid Connected'))
                self.assertEqual(result['status'], 'unavailable_or_unrecognized')
                self.assertNotIn('private-secret', json.dumps(result))
            self.assertIsNone(graphify_status.inspect(root)['authenticated'])
