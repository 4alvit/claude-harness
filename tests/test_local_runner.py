"""Local launcher isolation and the runner's proxy identity boundary."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import sys
import threading
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
import fcc_harness_client as client
from local_model_runtime import MODEL

RUNNER = runpy.run_path(str(ROOT / 'bin/harness'))
LOCAL = 'ollama/' + MODEL


class LocalClientTests(unittest.TestCase):
    def test_local_launcher_pins_limits_and_removes_inherited_network_proxy(self):
        source = {'CLAUDE_HARNESS_MODEL': LOCAL, 'CLAUDE_HARNESS_CURRENT_RUN_ID': 'local-test',
                  'HTTP_PROXY': 'http://invalid.example', 'https_proxy': 'http://invalid.example',
                  'ALL_PROXY': 'socks://invalid.example', 'CLAUDE_CODE_MAX_OUTPUT_TOKENS': '999999',
                  'CLAUDE_CODE_MAX_CONTEXT_TOKENS': '999999', 'MAX_THINKING_TOKENS': '999999'}
        actual = client.build_harness_env(proxy_root_url='http://127.0.0.1:18083',
                                          auth_token='freecc', base_env=source)
        self.assertEqual(actual['CLAUDE_CODE_MAX_OUTPUT_TOKENS'], '4096')
        self.assertEqual(actual['CLAUDE_CODE_MAX_CONTEXT_TOKENS'], '65536')
        self.assertEqual(actual['CLAUDE_CODE_AUTO_COMPACT_WINDOW'], '65536')
        self.assertEqual(actual['MAX_THINKING_TOKENS'], '0')
        self.assertEqual(actual['ANTHROPIC_BASE_URL'], 'http://127.0.0.1:18083')
        self.assertTrue(all(key.upper() not in {'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY'} for key in actual))
        self.assertEqual(source['CLAUDE_CODE_MAX_OUTPUT_TOKENS'], '999999')

    def test_local_settings_never_read_cloud_credentials(self):
        with patch.dict(os.environ, {'CLAUDE_HARNESS_MODEL': LOCAL, 'PORT': '18123',
                        'ANTHROPIC_AUTH_TOKEN': 'secret', 'OPENROUTER_API_KEY': 'secret'}, clear=True), \
                patch.object(client, 'managed_env_path', side_effect=AssertionError('No saved credential read')):
            settings = client.read_settings()
        self.assertEqual(settings.port, 18123)
        self.assertEqual(settings.proxy_auth_token, 'freecc')
        self.assertIsNone(settings.model_fallbacks)


class LocalProxyPreflightTests(unittest.TestCase):
    def setUp(self):
        self.marker = {'harness': 'victron-claude', 'vision_adapter': True,
            'context_admission_policy': 1, 'model_routing_protocol': 1,
            'routing_headers': ['X-Harness-Model', 'X-Harness-Run-ID'], 'configured_fallbacks': [],
            'local_only': True, 'local_model_protocol': 1, 'local_config_sha256': 'a' * 64}
        self.selection = {'fcc_model': LOCAL, 'local_config_sha256': 'a' * 64}
        self.redirect = False
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                if owner.redirect:
                    self.send_response(302)
                    self.send_header('Location', 'https://invalid.example')
                    self.end_headers()
                    return
                raw = json.dumps(owner.marker).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_exact_local_configuration_required_before_worker_launch(self):
        with patch.dict(os.environ, {'HTTP_PROXY': 'http://127.0.0.1:1', 'NO_PROXY': ''}):
            self.assertTrue(RUNNER['proxy_preflight'](self.port, self.selection)['local_only'])
        for key, value in [('local_only', False), ('local_model_protocol', 2), ('local_config_sha256', 'b' * 64)]:
            with self.subTest(key=key), patch.dict(self.marker, {key: value}):
                with self.assertRaisesRegex(ValueError, 'matching offline-only'):
                    RUNNER['proxy_preflight'](self.port, self.selection)

    def test_local_proxy_rejects_cloud_selection(self):
        with self.assertRaisesRegex(ValueError, 'Cloud model'):
            RUNNER['proxy_preflight'](self.port, {'fcc_model': 'open_router/cohere/north-mini-code:free'})

    def test_health_redirect_is_not_followed(self):
        self.redirect = True
        with self.assertRaisesRegex(ValueError, 'redirects'):
            RUNNER['proxy_preflight'](self.port, self.selection)


@unittest.skipUnless(os.environ.get('HARNESS_TEST_CLAUDE_CLI'), 'set HARNESS_TEST_CLAUDE_CLI for installed local CLI admission checks')
class InstalledLocalContextTests(unittest.TestCase):
    def test_actual_read_write_report_catalog_fits_conservative_local_window(self):
        # Capture the real CLI body after the real local environment adapter and
        # runner-generated instructions; no real model or saved config is used.
        from claude_catalog_fixture import check_catalog
        from context_budget import ContextBudgetError, admit_request
        from fcc_vision_server import preview_fcc_request
        from test_local_model_policy import selection
        chosen = selection()
        with tempfile.TemporaryDirectory(prefix='local-context-runner-') as temporary:
            root = Path(temporary).resolve()
            shutil.copy2(ROOT / 'WORKER_CONTRACT.md', root / 'WORKER_CONTRACT.md')
            shutil.copytree(ROOT / 'instructions', root / 'instructions')
            (root / 'mcp.workspace.json').write_text('{"mcpServers":{}}')
            arguments = RUNNER['parser']().parse_args(['run', '--backend', 'fcc', '--model', 'local',
                '--profile', 'workspace', '--only-tools', 'Read,Write', '--workdir', str(root),
                '--executable', os.environ['HARNESS_TEST_CLAUDE_CLI'], '--prompt', 'Synthetic local context test', '--dry-run'])
            execute = RUNNER['run_task']
            with patch.dict(execute.__globals__, {'ROOT': root}), \
                    patch.object(execute.__globals__['model_policy'], 'select_model', return_value=chosen), \
                    redirect_stdout(io.StringIO()):
                self.assertEqual(execute(arguments), 0)
            paths = list(root.glob('.runs/*/system-prompt.md'))
            self.assertEqual(len(paths), 1)
            instructions = paths[0].read_text()
            def observe(body):
                projection = preview_fcc_request(body, local=True)
                try:
                    return {'admitted': True, **admit_request(body, chosen, converted_payload=projection)}
                except ContextBudgetError as error:
                    return {'admitted': False, **error.details}
            value = check_catalog(os.environ['HARNESS_TEST_CLAUDE_CLI'], ['Read', 'Write'],
                bare=False, isolated_context=True, nested_read=True, local_model=LOCAL,
                reporting_evidence=False, append_system_prompt=instructions, request_observer=observe)
        self.assertEqual(value['returncode'], 0, value)
        self.assertEqual(value['final_result'], 'success', value)
        self.assertEqual(set(value['init_tools']), {'Read', 'Write', 'mcp__reporting__report_result'})
        self.assertTrue(value['write_created'], value)
        self.assertFalse(value['hook_executed'])
        self.assertFalse(value['unexpected_mcp_started'])
        self.assertTrue(value['provider_calls'])
        metrics = [call['request_observation'] for call in value['provider_calls']]
        for call, observed in zip(value['provider_calls'], metrics):
            self.assertTrue(observed['admitted'], observed)
            self.assertEqual(observed['context_length'], 65536)
            self.assertEqual(observed['output_token_reserve'], 4096)
            self.assertTrue(call['appended_system_prompt_present'])
            self.assertFalse(any(call['instruction_canaries'].values()))
        self.assertEqual(metrics[0]['stage'], 'initial')
        self.assertEqual(metrics[0]['input_token_allowance'], 32768)
        print(json.dumps({'fixture': 'local_read_write_report_context', 'cli_version': value['cli_version'],
                          'request_count': len(metrics), 'initial_context': metrics[0]}, sort_keys=True))


if __name__ == '__main__':
    unittest.main()
