"""Native-only execution checks, with no FCC package, catalog or proxy service."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import execution_backend as backend

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = '''#!/usr/bin/env python3
import json, os, pathlib, sys, time
if 'auth' in sys.argv and 'status' in sys.argv:
    print(json.dumps({'loggedIn':True,'authMethod':'oauth_token','apiProvider':'firstParty'}))
    sys.exit(0)
task = sys.stdin.read()
keys = ['ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_BASE_URL',
        'ANTHROPIC_CUSTOM_HEADERS', 'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_OAUTH_TOKEN',
        'CLAUDE_CODE_PLUGIN_DIRS', 'CLAUDE_CODE_SIMPLE', 'FCC_PYTHON', 'HOST', 'PORT',
        'MCP_TIMEOUT', 'MCP_TOOL_TIMEOUT', 'MCP_CONNECTION_NONBLOCKING',
        'CLAUDE_CODE_DISABLE_CLAUDE_MDS', 'CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS']
pathlib.Path('received.json').write_text(json.dumps({'argv': sys.argv[1:], 'task': task,
    'env': {key: os.environ.get(key) for key in keys}}))
if task == 'timeout':
    time.sleep(60)
report = {'outcome':'succeeded', 'summary':'Native fixture finished',
          'evidence':['Synthetic fixture'], 'changes':[], 'blockers':[]}
sys.path.insert(0, str(pathlib.Path(__file__).parent / 'lib'))
import run_reports
run_reports.store_report(pathlib.Path(os.environ['HARNESS_RUN_DIR']), report)
print(json.dumps({'type':'result','subtype':'success','is_error':False,'result':'Done'}))
'''


class NativePolicyTests(unittest.TestCase):
    def test_subscription_status_rejects_api_no_login_and_unknown_routes(self):
        for method, provider, logged_in, returncode in (
                ('api_key', 'firstParty', True, 0), ('apiKeyHelper', 'firstParty', True, 0),
                ('oauth_token', 'bedrock', True, 0), ('none', 'firstParty', False, 1),
                ('new_method', 'firstParty', True, 0), ('oauth_token', 'firstParty', True, 1)):
            with self.subTest(method=method, provider=provider):
                value = {'loggedIn':logged_in,'authMethod':method,'apiProvider':provider,
                         'email':'private@example.invalid','token':'must-not-leak'}
                completed = subprocess.CompletedProcess([], returncode, json.dumps(value).encode(), b'')
                with mock.patch.object(backend.subprocess, 'run', return_value=completed):
                    result = backend.native_auth_status('/fixture/claude', {})
                self.assertFalse(result['authenticated'])
                self.assertNotIn('private', json.dumps(result))
                self.assertNotIn('must-not-leak', json.dumps(result))
        for method in ('claude.ai', 'oauth_token'):
            value = {'loggedIn':True,'authMethod':method,'apiProvider':'firstParty'}
            completed = subprocess.CompletedProcess([], 0, json.dumps(value).encode(), b'')
            with mock.patch.object(backend.subprocess, 'run', return_value=completed) as run:
                self.assertTrue(backend.native_auth_status('/fixture/claude', {})['authenticated'])
            self.assertIn('--setting-sources', run.call_args.args[0])

    def test_subscription_removes_provider_routes_and_plugin_injection_but_keeps_login(self):
        dirty = {'HOME':'/home/test', 'CLAUDE_CONFIG_DIR':'/home/test/.claude',
                 'CLAUDE_CODE_OAUTH_TOKEN':'test-subscription',
                 'ANTHROPIC_API_KEY':'test-api', 'ANTHROPIC_AUTH_TOKEN':'test-proxy',
                 'ANTHROPIC_BASE_URL':'https://example.invalid', 'ANTHROPIC_CUSTOM_HEADERS':'fake',
                 'ANTHROPIC_DEFAULT_SONNET_MODEL':'wrong', 'CLAUDE_CODE_USE_BEDROCK':'1',
                 'CLAUDE_CODE_PLUGIN_DIRS':'/unexpected', 'CLAUDE_CODE_SKILLS_PATH':'/unexpected',
                 'CLAUDE_CODE_SIMPLE':'1', 'FCC_PYTHON':'/missing', 'OPENROUTER_API_KEY':'test',
                 'CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS':'999999', 'HOST':'bad', 'PORT':'1234',
                 'HTTPS_PROXY':'http://operator-proxy.example:8080'}
        actual = backend.native_environment(dirty)
        self.assertEqual(actual['CLAUDE_CODE_OAUTH_TOKEN'], 'test-subscription')
        self.assertEqual(actual['CLAUDE_CONFIG_DIR'], '/home/test/.claude')
        self.assertEqual(actual['HTTPS_PROXY'], dirty['HTTPS_PROXY'])
        self.assertEqual(actual['CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS'], '4096')
        self.assertEqual(actual['CLAUDE_CODE_DISABLE_CLAUDE_MDS'], '1')
        for key in dirty.keys() - {'HOME', 'CLAUDE_CONFIG_DIR', 'CLAUDE_CODE_OAUTH_TOKEN',
                                   'HTTPS_PROXY', 'CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS'}:
            self.assertNotIn(key, actual)

    def test_api_requires_explicit_key_and_never_falls_back_to_oauth(self):
        with self.assertRaisesRegex(ValueError, 'ANTHROPIC_API_KEY'):
            backend.native_environment({'CLAUDE_CODE_OAUTH_TOKEN':'test'}, 'api')
        actual = backend.native_environment({'ANTHROPIC_API_KEY':'test-api',
                    'CLAUDE_CODE_OAUTH_TOKEN':'test-subscription',
                    'ANTHROPIC_BASE_URL':'https://example.invalid'}, 'api')
        self.assertEqual(actual['ANTHROPIC_API_KEY'], 'test-api')
        self.assertNotIn('CLAUDE_CODE_OAUTH_TOKEN', actual)
        self.assertNotIn('ANTHROPIC_BASE_URL', actual)

    def test_models_accept_only_native_identifiers(self):
        self.assertEqual(backend.native_model(), 'sonnet')
        for value in ('opus', 'haiku', 'claude-sonnet-4-6'):
            self.assertEqual(backend.native_model(value), value)
        for value in ('north', 'open_router/free', 'sonnet[1m]', '--help', '', 'claude-', 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                backend.native_model(value)
        for profile in ('research', 'full', 'not-a-profile'):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                backend.select_native_model(profile=profile)

    def test_installation_policy_fails_closed_and_explicit_backend_overrides_valid_default(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(backend.resolve_settings(root), {'backend':'fcc', 'auth':'subscription'})
            (root / '.state').mkdir()
            path = root / '.state/installation.json'
            for record in ({}, {'backend':'fcc'}, {'schema_version':True,'backend':'fcc','auth':'subscription'},
                           {'schema_version':1,'backend':'unexpected','auth':'subscription'}):
                path.write_text(json.dumps(record))
                with self.assertRaises(ValueError):
                    backend.resolve_settings(root, backend='claude-native')
            path.write_text(json.dumps({'schema_version':1,'backend':'claude-native','auth':'api'}))
            self.assertEqual(backend.resolve_settings(root)['auth'], 'api')
            self.assertEqual(backend.resolve_settings(root, backend='fcc')['backend'], 'fcc')
            target = root / 'policy.json'
            path.rename(target)
            path.symlink_to(target)
            with self.assertRaisesRegex(ValueError, 'symlink'):
                backend.resolve_settings(root)


class NativeRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        (self.root / 'bin').mkdir()
        shutil.copy2(ROOT / 'bin/harness', self.root / 'bin/harness')
        for directory in ('lib', 'reporting', 'instructions', 'integrations'):
            shutil.copytree(ROOT / directory, self.root / directory, ignore=shutil.ignore_patterns('__pycache__'))
        (self.root / 'WORKER_CONTRACT.md').write_text('Follow the selected capabilities.')
        (self.root / 'mcp.workspace.json').write_text('{"mcpServers":{}}')
        (self.root / 'mcp.reverse.json').write_text('{"mcpServers":{"rea":{"command":"/unused/rea"}}}')
        self.fixture = self.root / 'claude'
        self.fixture.write_text(FIXTURE)
        self.fixture.chmod(0o700)
        self.env = {name: os.environ[name] for name in ('PATH','HOME','TMPDIR','LANG') if name in os.environ}
        self.env.update(ANTHROPIC_API_KEY='test-api', ANTHROPIC_AUTH_TOKEN='test-proxy',
                        ANTHROPIC_BASE_URL='https://should-never-be-used.invalid',
                        CLAUDE_CODE_OAUTH_TOKEN='test-subscription', CLAUDE_CODE_USE_BEDROCK='1',
                        FCC_PYTHON='/must-not-exist', CLAUDE_CODE_PLUGIN_DIRS='/not-used')

    def tearDown(self):
        self.temporary.cleanup()

    def command(self, *extra, prompt='fixture'):
        return [sys.executable, str(self.root / 'bin/harness'), 'run',
                '--backend', 'claude-native', '--executable', str(self.fixture),
                '--lock-file', str(self.root / 'fixture-desktop.lock'),
                '--workdir', str(self.root), '--prompt', prompt, *extra]

    def run_task(self, *extra, prompt='fixture'):
        result = subprocess.run(self.command(*extra, prompt=prompt), env=self.env,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.stderr, '')
        return result, json.loads(result.stdout)

    def test_kronos_native_launch_has_exact_read_grants_and_profile_timeouts(self):
        (self.root / 'mcp.kronos.json').write_text('{"mcpServers":{"kronos":{"command":"/unused/ssh"}}}')
        process, status = self.run_task('--profile', 'kronos')
        self.assertEqual(process.returncode, 0, status)
        received = json.loads((self.root / 'received.json').read_text())
        self.assertEqual(received['env']['MCP_TIMEOUT'], '180000')
        self.assertEqual(received['env']['MCP_TOOL_TIMEOUT'], '900000')
        self.assertEqual(received['env']['MCP_CONNECTION_NONBLOCKING'], '0')
        argv = received['argv']
        grants = argv[argv.index('--allowedTools') + 1]
        self.assertIn('mcp__kronos__watchlist_brief', grants)
        self.assertNotIn('mcp__kronos__forecast,', grants + ',')
        self.assertEqual(argv[argv.index('--tools') + 1], '')
        self.assertIn('mcp__kronos__forecast', argv[argv.index('--disallowedTools') + 1].split(','))

    def test_kronos_host_projection_preserves_model_report_separately(self):
        from test_kronos_profile import saved_events
        events = repr(json.dumps(saved_events()))
        injected = "task = sys.stdin.read()\nfor event in json.loads(" + events + "):\n    print(json.dumps(event), flush=True)"
        self.fixture.write_text(FIXTURE.replace('task = sys.stdin.read()', injected))
        (self.root / 'mcp.kronos.json').write_text('{"mcpServers":{"kronos":{"command":"/unused/ssh"}}}')
        process, status = self.run_task('--profile', 'kronos')
        self.assertEqual(process.returncode, 0, status)
        self.assertTrue(status['host_observations']['available'])
        self.assertIn('+0.1831%', status['host_observations']['summary'])
        run = Path(status['artifacts'])
        result = json.loads((run / 'result.json').read_text())
        self.assertEqual(result['worker_report']['summary'], 'Native fixture finished')
        self.assertEqual(result['host_observations'], status['host_observations'])
        self.assertFalse(result['independently_accepted'])
        self.assertFalse(result['host_observations']['independently_accepted'])

    def test_native_only_install_executes_without_fcc_catalog_or_proxy(self):
        process, status = self.run_task('--only-tools', 'Read')
        self.assertEqual(process.returncode, 0, status)
        self.assertEqual(status['status'], 'completed')
        self.assertEqual(status['task_outcome'], 'succeeded')
        self.assertEqual(status['backend'], 'claude-native')
        self.assertEqual(status['model'], 'sonnet')
        self.assertEqual(status['profile'], 'workspace')
        self.assertEqual(status['cli_mode'], 'standard')
        self.assertIsNone(status['proxy_preflight'])
        self.assertIsNone(status['proxy_port'])
        self.assertFalse(status['model_selection']['verified'])
        self.assertFalse(status['independently_accepted'])
        received = json.loads((self.root / 'received.json').read_text())
        args = received['argv']
        self.assertNotIn('--bare', args)
        self.assertEqual(args[args.index('--tools')+1], 'Read')
        self.assertIn('mcp__reporting__report_result', args[args.index('--allowedTools')+1])
        self.assertEqual(received['env']['CLAUDE_CODE_OAUTH_TOKEN'], 'test-subscription')
        for key in ('ANTHROPIC_API_KEY','ANTHROPIC_AUTH_TOKEN','ANTHROPIC_BASE_URL',
                    'ANTHROPIC_CUSTOM_HEADERS','CLAUDE_CODE_USE_BEDROCK','FCC_PYTHON','HOST','PORT',
                    'CLAUDE_CODE_PLUGIN_DIRS'):
            self.assertIsNone(received['env'][key], key)
        run_dir = Path(status['artifacts'])
        config = json.loads((run_dir / 'mcp.run.json').read_text())
        self.assertEqual(Path(config['mcpServers']['reporting']['env']['HARNESS_REPORTING_PYTHON']).resolve(),
                         Path(sys.executable).resolve())
        self.assertNotIn('test-api', (run_dir / 'command.json').read_text())
        self.assertNotIn('test-subscription', (run_dir / 'command.json').read_text())

    def test_public_research_selects_only_reviewed_mcp_tools_without_fcc(self):
        (self.root / 'mcp.research-public.json').write_text(json.dumps({
            'mcpServers': {'reach': {'command': sys.executable,
                                   'args': [str(self.root / 'public-research-fixture.py')]}}}))
        process, status = self.run_task('--profile', 'research-public',
                                        '--only-tools', 'mcp__reach__youtube_search')
        self.assertEqual(process.returncode, 0, status)
        self.assertEqual(status['backend'], 'claude-native')
        received = json.loads((self.root / 'received.json').read_text())
        argv = received['argv']
        self.assertEqual(argv[argv.index('--tools') + 1], '')
        allowed = argv[argv.index('--allowedTools') + 1]
        self.assertIn('mcp__reach__youtube_search', allowed)
        self.assertNotIn('Bash', allowed)
        self.assertNotIn('mcp__reach__github_read', allowed)
        config = json.loads((Path(status['artifacts']) / 'mcp.run.json').read_text())
        self.assertEqual(set(config['mcpServers']), {'reach', 'reporting'})

    def test_native_api_auth_is_explicit_and_preserved_only_in_worker_environment(self):
        process, status = self.run_task('--auth', 'api')
        self.assertEqual(process.returncode, 0, status)
        env = json.loads((self.root / 'received.json').read_text())['env']
        self.assertEqual(env['ANTHROPIC_API_KEY'], 'test-api')
        self.assertIsNone(env['CLAUDE_CODE_OAUTH_TOKEN'])
        self.assertEqual(status['auth'], 'api')
        self.assertNotIn('test-api', json.dumps(status))

    def test_native_rejects_fcc_routes_flags_and_profiles_before_launch(self):
        for flags in (('--model','north'), ('--catalog-file','missing.json'), ('--refresh-models',),
                      ('--profile','research'), ('--profile','full')):
            with self.subTest(flags=flags):
                process, status = self.run_task(*flags)
                self.assertEqual(process.returncode, 2, status)
                self.assertEqual(status['status'], 'configuration_error')
                self.assertFalse((self.root / 'received.json').exists())

    def test_stored_api_auth_is_rejected_before_subscription_task(self):
        self.fixture.write_text(FIXTURE.replace("'authMethod':'oauth_token'", "'authMethod':'api_key'"))
        process, status = self.run_task()
        self.assertEqual(process.returncode, 2, status)
        self.assertIn('not a subscription fallback', status['error'])
        self.assertFalse((self.root / 'received.json').exists())

    def test_worker_config_is_rejected_before_run_artifacts_or_worker_launch(self):
        for server in ({'command':'/unused/rea', 'type':'http', 'url':'https://private-value.invalid'},
                       {'command':'/unused/rea', 'args':'private-value'},
                       {'command':'/unused/rea', 'env':{'KEY':['private-value']}}):
            with self.subTest(server=server):
                (self.root / 'mcp.reverse.json').write_text(json.dumps({'mcpServers':{'rea':server}}))
                process, status = self.run_task('--profile', 'reverse')
                self.assertEqual(process.returncode, 2, status)
                self.assertEqual(status['status'], 'configuration_error')
                self.assertNotIn('private-value', json.dumps(status))
                self.assertFalse((self.root / '.runs').exists())
                self.assertFalse((self.root / 'received.json').exists())

    def test_worker_launch_uses_validated_snapshot_after_auth_changes_source(self):
        mutation = "    pathlib.Path(__file__).with_name('mcp.reverse.json').write_text('unvalidated replacement')\n"
        self.fixture.write_text(FIXTURE.replace("    print(json.dumps({'loggedIn'", mutation + "    print(json.dumps({'loggedIn'"))
        process, status = self.run_task('--profile', 'reverse', '--only-tools', 'mcp__rea__rea_read_result')
        self.assertEqual(process.returncode, 0, status)
        self.assertEqual((self.root / 'mcp.reverse.json').read_text(), 'unvalidated replacement')
        launched = json.loads((Path(status['artifacts']) / 'mcp.run.json').read_text())
        self.assertEqual(launched['mcpServers']['rea'], {'command':'/unused/rea'})

    def test_native_interactive_dry_run_preserves_standard_mode_and_no_reporting(self):
        command = [sys.executable, str(self.root / 'bin/harness'), 'interactive',
                   '--backend', 'claude-native', '--executable', str(self.fixture),
                   '--only-tools', 'Read', '--dry-run', '--workdir', str(self.root)]
        process = subprocess.run(command, env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        status = json.loads(process.stdout)
        self.assertEqual(status['cli_mode'], 'standard')
        config = json.loads((Path(status['artifacts']) / 'mcp.run.json').read_text())
        self.assertEqual(config, {'mcpServers':{}})
        argv = json.loads((Path(status['artifacts']) / 'command.json').read_text())['argv']
        self.assertNotIn('--bare', argv)
        self.assertNotIn('--print', argv)
        self.assertFalse((self.root / 'received.json').exists())

    def test_installation_default_and_native_cli_on_path(self):
        (self.root / '.state').mkdir()
        (self.root / '.state/installation.json').write_text(json.dumps(
            {'schema_version':1,'backend':'claude-native','auth':'subscription'}))
        self.env['PATH'] = str(self.root) + os.pathsep + self.env['PATH']
        command = [sys.executable, str(self.root / 'bin/harness'), 'run', '--prompt', 'fixture',
                   '--workdir', str(self.root)]
        process = subprocess.run(command, env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(json.loads(process.stdout)['backend'], 'claude-native')

    def test_profile_discovery_uses_installation_and_explicit_backend(self):
        command = [sys.executable, str(self.root / 'bin/harness'), 'profiles']
        legacy = subprocess.run(command, env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(legacy.returncode, 0, legacy.stderr)
        legacy_profiles = json.loads(legacy.stdout)
        self.assertIn('research', legacy_profiles)
        self.assertIn('full', legacy_profiles)
        (self.root / '.state').mkdir()
        (self.root / '.state/installation.json').write_text(json.dumps(
            {'schema_version':1,'backend':'claude-native','auth':'subscription'}))
        native = subprocess.run(command, env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(native.returncode, 0, native.stderr)
        expected = {name: tools for name, tools in legacy_profiles.items() if name not in {'research','full'}}
        self.assertEqual(json.loads(native.stdout), expected)
        overridden = subprocess.run([*command, '--backend', 'fcc'], env=self.env,
                                    capture_output=True, text=True, timeout=15)
        self.assertEqual(overridden.returncode, 0, overridden.stderr)
        self.assertEqual(json.loads(overridden.stdout), legacy_profiles)
        self.assertFalse((self.root / 'received.json').exists())

    def test_native_finished_run_can_supply_bounded_history_and_browser_ownership(self):
        process, source = self.run_task(prompt='original native task')
        self.assertEqual(process.returncode, 0, source)
        process, continued = self.run_task('--context-from', source['run_id'], prompt='next task')
        self.assertEqual(process.returncode, 0, continued)
        received = json.loads((self.root / 'received.json').read_text())
        self.assertIn('original native task', received['task'])
        self.assertIn('CURRENT TASK:\nnext task', received['task'])
        (self.root / 'mcp.browser.json').write_text('{"mcpServers":{"chrome":{"command":"/unused/chrome"}}}')
        process, browser_source = self.run_task('--profile', 'browser')
        self.assertEqual(process.returncode, 0, browser_source)
        process, browser_continued = self.run_task('--profile', 'browser', '--continue-browser', browser_source['run_id'])
        self.assertEqual(process.returncode, 0, browser_continued)
        self.assertEqual(browser_continued['browser_session_id'], browser_source['run_id'])
        status_path = Path(source['artifacts']) / 'status.json'
        changed = json.loads(status_path.read_text())
        changed['model'] = 'north'
        status_path.write_text(json.dumps(changed))
        process, rejected = self.run_task('--context-from', source['run_id'])
        self.assertEqual(process.returncode, 2, rejected)
        self.assertIn('reviewed model', rejected['error'])

    def test_native_empty_task_catalog_preserves_standard_login_mode(self):
        process, status = self.run_task('--report-only', '--max-turns','3')
        self.assertEqual(process.returncode, 0, status)
        args = json.loads((self.root / 'received.json').read_text())['argv']
        self.assertNotIn('--bare', args)
        self.assertEqual(args[args.index('--tools')+1], '')
        self.assertEqual(args[args.index('--allowedTools')+1], 'mcp__reporting__report_result')

    def test_native_initial_context_limit_rejects_before_worker_launch(self):
        process, status = self.run_task(prompt='x' * backend.NATIVE_INPUT_LIMIT)
        self.assertEqual(process.returncode, 2, status)
        self.assertIn('64 KiB', status['error'])
        self.assertFalse((self.root / 'received.json').exists())

    def test_native_keeps_timeout_lifecycle(self):
        process, status = self.run_task('--timeout', '0.2', prompt='timeout')
        self.assertEqual(process.returncode, 124, status)
        self.assertEqual(status['status'], 'timeout')
        self.assertEqual(status['task_outcome'], 'unverified')


if __name__ == '__main__':
    unittest.main()
