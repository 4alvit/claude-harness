"""Exercise actual FCC conversion and route interception without cloud calls."""
import asyncio
import functools
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))
import httpx
import httpx2
import model_policy
import temporary_model_policy as policy
import temporary_model_runtime as runtime
from fcc_vision_server import ModelRoutingMiddleware, build_inference_app, harness_settings
import test_temporary_model_policy as policy_tests
from free_claude_code.config.settings import Settings


class TemporaryRuntimeTests(unittest.IsolatedAsyncioTestCase):
    setUp = policy_tests.TemporaryPolicyTests.setUp
    async def exercise(self, *, status=200, provider='ollama_cloud'):
        if provider == 'open_router':
            row = {'id': 'test/promotional:free', 'pricing': {'prompt': '0', 'completion': '0'},
                   'architecture': {'input_modalities': ['text', 'image'], 'output_modalities': ['text']},
                   'supported_parameters': ['tools', 'tool_choice'], 'context_length': 65536,
                   'top_provider': {'context_length': 65536, 'max_completion_tokens': 4096}}
            snapshot = {'schema_version': 1, 'source': model_policy.CATALOG_URL,
                        'fetched_at': '2026-10-20T00:00:00+00:00', 'data': [row]}
            refresh = self.enterContext(patch.object(model_policy, 'load_catalog', return_value=snapshot))
            created = policy.enable_openrouter(row['id'], '2026-10-21T00:00:00Z', ['workspace'])
        else:
            created = policy.enable_ollama(['workspace'])
        lease = policy.find(created['selector'])
        selected = model_policy.select_model(created['selector'], 'workspace')
        seen = []
        async def upstream(request):
            seen.append(request)
            if status != 200:
                return httpx2.Response(status, headers={'retry-after': '86400'}, content=b'private upstream error')
            chunk = {'id': 'synthetic-completion', 'object': 'chat.completion.chunk', 'created': 1,
                     'model': lease['model_id'], 'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': 'READY'}, 'finish_reason': None}]}
            end = {**chunk, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'stop'}]}
            body = ''.join('data: ' + json.dumps(value) + '\n\n' for value in (chunk, end)) + 'data: [DONE]\n\n'
            return httpx2.Response(200, headers={'content-type': 'text/event-stream'}, content=body.encode())
        original = runtime.TemporaryTransport
        def transport(current):
            return original(current, transport=httpx2.MockTransport(upstream))
        settings = harness_settings(Settings.model_validate({'OLLAMA_API_KEY': ['synthetic-cloud-key'], 'OPENROUTER_API_KEY': ['synthetic-router-key'],
             'PROXY_AUTH_ENABLED': True, 'ANTHROPIC_AUTH_TOKEN': 'freecc', 'MESSAGING_PLATFORM': 'none'}))
        settings = runtime.augment_settings(settings, [lease])
        self.assertIsNone(settings.model_fallbacks)
        self.assertNotIn('synthetic-cloud-key', str(settings.custom_providers))
        with patch.object(runtime, 'TemporaryTransport', side_effect=transport):
            app = build_inference_app(settings, runtime_factory=functools.partial(runtime.runtime_factory, leases=[lease]))
            wrapped = ModelRoutingMiddleware(app, selector=lambda *_a, **_kw: selected,
                        temporary_lease_ids=[lease['lease_id']], health_path=self.path.parent / 'health.jsonl')
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=wrapped), base_url='http://test') as client:
                    response = await asyncio.wait_for(client.post('/v1/messages', headers={
                        'authorization': 'Bearer freecc', 'x-harness-model': selected['fcc_model'],
                        'x-harness-run-id': 'temporary-runtime-test'}, json={
                        'model': 'haiku', 'max_tokens': 128, 'messages': [{'role': 'user', 'content': 'Reply READY'}]}), timeout=5)
        self.assertEqual(len(seen), 1, response.text)
        self.assertEqual(str(seen[0].url), runtime.BASE_URLS[provider] + '/chat/completions')
        credential = 'synthetic-router-key' if provider == 'open_router' else 'synthetic-cloud-key'
        self.assertEqual(seen[0].headers['authorization'], 'Bearer ' + credential)
        sent = json.loads(seen[0].content)
        self.assertEqual(sent['model'], lease['model_id'])
        if provider == 'open_router':
            self.assertEqual(sent['provider'], runtime.OPENROUTER_ROUTING)
            self.assertGreaterEqual(refresh.call_count, 3)
            self.assertTrue(all(call.kwargs == {'refresh': True} for call in refresh.call_args_list))
        else:
            self.assertNotIn('provider', sent)
        record = json.loads((self.path.parent / 'health.jsonl').read_text().splitlines()[-1])
        self.assertEqual(record['temporary_attempt_count'], 1)
        self.assertTrue(record['temporary_dispatch_observed'])
        self.assertEqual(record['temporary_http_status'], status)
        return response

    async def test_actual_fcc_success_uses_guarded_transport(self):
        response = await self.exercise()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('READY', response.text)

    async def test_actual_openrouter_fcc_sends_zero_price_no_fallback_constraints(self):
        response = await self.exercise(provider='open_router')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('READY', response.text)

    async def test_actual_fcc_rate_limit_never_retries_or_falls_back(self):
        response = await self.exercise(status=429)
        self.assertGreaterEqual(response.status_code, 400, response.text)
        self.assertNotIn('private upstream error', response.text)

    async def test_launcher_replaces_inherited_limits_from_current_trusted_lease(self):
        from fcc_harness_client import build_harness_env
        lease = policy.enable_ollama(['workspace'])
        source = {'CLAUDE_HARNESS_MODEL': lease['fcc_model'], 'CLAUDE_HARNESS_CURRENT_RUN_ID': 'temporary-env',
                  'CLAUDE_CODE_MAX_OUTPUT_TOKENS': '999999', 'CLAUDE_CODE_MAX_CONTEXT_TOKENS': '999999',
                  'CLAUDE_CODE_AUTO_COMPACT_WINDOW': '999999', 'MAX_THINKING_TOKENS': '999999',
                  'HTTPS_PROXY': 'http://invalid.example', policy.CONFIG_ENV: str(self.path)}
        actual = build_harness_env(proxy_root_url='http://127.0.0.1:18482', auth_token='synthetic', base_env=source)
        self.assertEqual(actual['CLAUDE_CODE_MAX_OUTPUT_TOKENS'], '4096')
        self.assertEqual(actual['CLAUDE_CODE_MAX_CONTEXT_TOKENS'], '65536')
        self.assertEqual(actual['CLAUDE_CODE_AUTO_COMPACT_WINDOW'], '65536')
        self.assertEqual(actual['MAX_THINKING_TOKENS'], '0')
        self.assertEqual(actual['CLAUDE_CODE_DISABLE_THINKING'], '1')
        self.assertNotIn('HTTPS_PROXY', actual)
        self.assertEqual(source['CLAUDE_CODE_MAX_OUTPUT_TOKENS'], '999999')
        policy.disable(lease['lease_id'])
        with self.assertRaises(policy.TemporaryModelError):
            build_harness_env(proxy_root_url='http://127.0.0.1:18482', auth_token='synthetic', base_env=source)

    @unittest.skipUnless(os.environ.get('HARNESS_TEST_CLAUDE_CLI'), 'set HARNESS_TEST_CLAUDE_CLI for installed temporary-model CLI checks')
    async def test_installed_cli_sends_only_lease_bounded_output_requests(self):
        from claude_catalog_fixture import check_catalog
        from context_budget import admit_request
        from fcc_vision_server import preview_fcc_request
        created = policy.enable_ollama(['workspace'])
        selection = model_policy.select_model(created['selector'], 'workspace')
        def observe(body):
            projection = preview_fcc_request(body, temporary_selection=selection)
            return {'max_tokens': body.get('max_tokens'), 'thinking': body.get('thinking'),
                    **admit_request(body, selection, converted_payload=projection)}
        result = await asyncio.to_thread(check_catalog, os.environ['HARNESS_TEST_CLAUDE_CLI'], ['Read', 'Write'],
                     bare=False, isolated_context=True, nested_read=True,
                     temporary_model=created['fcc_model'], request_observer=observe)
        self.assertEqual(result['returncode'], 0, result)
        self.assertEqual(result['final_result'], 'success', result)
        self.assertTrue(result['write_created'], result)
        self.assertGreaterEqual(len(result['provider_calls']), 2)
        for call in result['provider_calls']:
            observation = call['request_observation']
            self.assertGreater(observation['max_tokens'], 0)
            self.assertLessEqual(observation['max_tokens'], 4096)
            self.assertEqual(observation['output_token_reserve'], 4096)
            self.assertEqual(observation['context_length'], 65536)
            self.assertIn(observation['thinking'], (None, {'type': 'disabled'}))
        print(json.dumps({'fixture': 'temporary_model_cli_limits', 'cli_version': result['cli_version'],
                          'request_count': len(result['provider_calls']), 'max_tokens': [
                              call['request_observation']['max_tokens'] for call in result['provider_calls']]}))

    async def test_unknown_reserved_custom_identity_never_delegates(self):
        from free_claude_code.providers.admission import ProviderAdmissionLimits
        from free_claude_code.providers.admission_registry import ProviderAdmissionRegistry
        settings = harness_settings(Settings.model_validate({}))
        registry = ProviderAdmissionRegistry(ProviderAdmissionLimits.from_settings(settings))
        instance = runtime.runtime_factory(settings, registry, leases=[])
        with self.assertRaises(policy.TemporaryModelError):
            await instance.resolve_provider('custom_' + '1' * 32)
        await instance.cleanup()


if __name__ == '__main__':
    unittest.main()
