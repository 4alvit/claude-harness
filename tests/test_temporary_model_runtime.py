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
    async def exercise(self, *, status=200, provider='ollama_cloud', request_fields=None, return_reasoning=False,
                       capacity_preset='conservative', streaming_transport=False):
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
            created = policy.enable_ollama(['workspace'], capacity_preset=capacity_preset)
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
            chunks = [chunk, end]
            if return_reasoning:
                chunks.insert(0, {**chunk, 'choices': [{'index': 0, 'delta': {
                    'role': 'assistant', 'reasoning': 'synthetic reasoning marker'}, 'finish_reason': None}]})
            body = ''.join('data: ' + json.dumps(value) + '\n\n' for value in chunks) + 'data: [DONE]\n\n'
            if streaming_transport:
                class Stream(httpx2.AsyncByteStream):
                    async def __aiter__(self):
                        yield body.encode()
                    async def aclose(self):
                        pass
                return httpx2.Response(200, headers={'content-type': 'text/event-stream'}, stream=Stream())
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
                        'model': 'haiku', 'max_tokens': 128, 'messages': [{'role': 'user', 'content': 'Reply READY'}],
                        **(request_fields or {})}), timeout=5)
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
            self.assertEqual(sent['reasoning_effort'], 'low')
        self.last_sent = sent
        record = json.loads((self.path.parent / 'health.jsonl').read_text().splitlines()[-1])
        self.assertEqual(record['temporary_attempt_count'], 1)
        self.assertTrue(record['temporary_dispatch_observed'])
        self.assertEqual(record['temporary_http_status'], status)
        if provider == 'ollama_cloud':
            self.assertEqual(record['temporary_requested_reasoning_effort'], 'low')
            self.assertEqual(record['temporary_wire_reasoning_effort'], 'low')
            self.assertEqual(record['temporary_reasoning_policy_version'], 1)
        return response

    async def test_actual_fcc_success_uses_guarded_transport(self):
        response = await self.exercise()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('READY', response.text)

    async def test_actual_openrouter_fcc_sends_zero_price_no_fallback_constraints(self):
        response = await self.exercise(provider='open_router')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('READY', response.text)
        self.assertNotIn('reasoning_effort', self.last_sent)

    async def test_actual_fcc_low_overrides_client_disabled_and_preserves_reasoning(self):
        response = await self.exercise(request_fields={'thinking': {'type': 'disabled'}}, return_reasoning=True)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('synthetic reasoning marker', response.text)
        self.assertEqual(self.last_sent['reasoning_effort'], 'low')

    async def test_actual_fcc_low_overrides_client_max_effort(self):
        response = await self.exercise(request_fields={'output_config': {'effort': 'max'}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.last_sent['reasoning_effort'], 'low')

    async def test_reasoning_preset_sends_8192_output_through_actual_fcc(self):
        response = await self.exercise(capacity_preset='reasoning', request_fields={'max_tokens': 8192})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.last_sent['max_tokens'], 8192)
        self.assertEqual(self.last_sent['reasoning_effort'], 'low')

    def test_reasoning_context_admission_remains_bounded(self):
        from context_budget import ContextBudgetError, admit_request
        created = policy.enable_ollama(['workspace'], capacity_preset='reasoning')
        selected = model_policy.select_model(created['selector'], 'workspace')
        payload = {'max_tokens': 8192, 'messages': [{'role': 'user', 'content': 'x' * 60000}]}
        metrics = admit_request(payload, selected)
        self.assertEqual(metrics['input_token_allowance'], 65536)
        self.assertEqual(metrics['output_token_reserve'], 8192)
        self.assertFalse(metrics['exact_tokens'])
        continued = {'max_tokens': 8192, 'messages': [
            {'role': 'assistant', 'content': 'prior turn'}, {'role': 'user', 'content': 'x' * 80000}]}
        self.assertEqual(admit_request(continued, selected)['input_token_allowance'], 103219)
        for invalid in (
            {**payload, 'max_tokens': 8193},
            {'max_tokens': 8192, 'messages': [{'role': 'user', 'content': 'x' * 66000}]},
            {'max_tokens': 8192, 'messages': [
                {'role': 'assistant', 'content': 'prior turn'}, {'role': 'user', 'content': 'x' * 104000}]},
        ):
            with self.assertRaises(ContextBudgetError):
                admit_request(invalid, selected)

    async def test_header_wait_is_preset_bound_and_clipped_to_lease_deadline(self):
        from contextlib import asynccontextmanager
        for preset, expected in (('conservative', 30), ('reasoning', 90)):
            created = policy.enable_ollama(['workspace'], capacity_preset=preset)
            lease = policy.find(created['selector'])
            binding = policy.binding(lease)
            waits, seen = [], []
            @asynccontextmanager
            async def timeout(seconds):
                waits.append(seconds)
                yield
            async def upstream(request):
                seen.append(request)
                return httpx2.Response(200, content=b'{}')
            transport = runtime.TemporaryTransport(lease, transport=httpx2.MockTransport(upstream))
            try:
                for remaining, wait in ((1000, expected), (7, 7)):
                    with self.subTest(preset=preset, remaining=remaining):
                        self.clock.return_value = policy._timestamp(binding['effective_cutoff']) - remaining
                        with runtime.request_scope({'temporary_runtime': binding}), patch.object(runtime.asyncio, 'timeout', timeout):
                            response = await transport.handle_async_request(httpx2.Request(
                                'POST', runtime.BASE_URLS['ollama_cloud'] + '/chat/completions',
                                json={'model': lease['model_id'], 'max_tokens': lease['max_completion_tokens']}))
                            self.assertEqual(response.status_code, 200)
                            await response.aclose()
                        self.assertEqual(waits[-2:], [wait, runtime.CLOSE_TIMEOUT_SECONDS])
                self.clock.return_value = policy._timestamp(binding['effective_cutoff'])
                with runtime.request_scope({'temporary_runtime': binding}):
                    response = await transport.handle_async_request(httpx2.Request(
                        'POST', runtime.BASE_URLS['ollama_cloud'] + '/chat/completions',
                        json={'model': lease['model_id'], 'max_tokens': lease['max_completion_tokens']}))
                    self.assertEqual(response.status_code, 400)
                self.assertEqual(len(seen), 2)
            finally:
                await transport.aclose()
                self.clock.return_value = self.now

    async def test_reasoning_header_timeout_does_not_retry(self):
        created = policy.enable_ollama(['workspace'], capacity_preset='reasoning')
        lease = policy.find(created['selector'])
        waits, seen = [], []
        actual_timeout = asyncio.timeout
        def timeout(seconds):
            waits.append(seconds)
            return actual_timeout(0.001)
        async def upstream(request):
            seen.append(request)
            await asyncio.sleep(1)
            return httpx2.Response(200, content=b'{}')
        transport = runtime.TemporaryTransport(lease, transport=httpx2.MockTransport(upstream))
        try:
            with runtime.request_scope({'temporary_runtime': policy.binding(lease)}) as metrics, patch.object(runtime.asyncio, 'timeout', timeout):
                for _ in range(2):
                    response = await transport.handle_async_request(httpx2.Request(
                        'POST', runtime.BASE_URLS['ollama_cloud'] + '/chat/completions',
                        json={'model': lease['model_id'], 'max_tokens': 8192}))
                    self.assertEqual(response.status_code, 400)
                self.assertEqual(metrics['temporary_transport_status'], 'retry_blocked')
            self.assertEqual(waits, [90])
            self.assertEqual(len(seen), 1)
        finally:
            await transport.aclose()

    async def test_reasoning_output_cap_rejects_excess_before_dispatch(self):
        created = policy.enable_ollama(['workspace'], capacity_preset='reasoning')
        lease = policy.find(created['selector'])
        seen = []
        async def upstream(request):
            seen.append(request)
            return httpx2.Response(200, content=b'{}')
        transport = runtime.TemporaryTransport(lease, transport=httpx2.MockTransport(upstream))
        try:
            with runtime.request_scope({'temporary_runtime': policy.binding(lease)}):
                response = await transport.handle_async_request(httpx2.Request(
                    'POST', runtime.BASE_URLS['ollama_cloud'] + '/chat/completions',
                    json={'model': lease['model_id'], 'max_tokens': 8193}))
                self.assertEqual(response.status_code, 400)
            self.assertEqual(seen, [])
        finally:
            await transport.aclose()

    async def test_final_transport_rejects_alternate_controls_and_enforces_low(self):
        created = policy.enable_ollama(['workspace'])
        lease = policy.find(created['selector'])
        selection = {'temporary_runtime': policy.binding(lease)}
        seen = []
        async def upstream(request):
            seen.append(json.loads(request.content))
            return httpx2.Response(200, content=b'{}')
        transport = runtime.TemporaryTransport(lease, transport=httpx2.MockTransport(upstream))
        body = {'model': lease['model_id'], 'max_tokens': 128, 'reasoning_effort': 'max',
                'messages': [{'role': 'user', 'content': '{"thinking":"user data must remain unchanged"}'}]}
        try:
            for alternative in ('reasoning', 'thinking', 'think'):
                with self.subTest(alternative=alternative), runtime.request_scope(selection) as metrics:
                    response = await transport.handle_async_request(httpx2.Request(
                        'POST', runtime.BASE_URLS['ollama_cloud'] + '/chat/completions',
                        json={**body, alternative: {'effort': 'max'}}))
                    self.assertEqual(response.status_code, 400)
                    self.assertEqual(metrics['temporary_attempt_count'], 0)
                    self.assertIsNone(metrics['temporary_wire_reasoning_effort'])
            self.assertEqual(seen, [])
            with runtime.request_scope(selection) as metrics:
                response = await transport.handle_async_request(httpx2.Request(
                    'POST', runtime.BASE_URLS['ollama_cloud'] + '/chat/completions', json=body))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(seen[0]['reasoning_effort'], 'low')
                self.assertEqual(seen[0]['messages'], body['messages'])
                self.assertEqual(metrics['temporary_wire_reasoning_effort'], 'low')
                await response.aclose()
        finally:
            await transport.aclose()

    def test_preview_uses_low_and_preserves_tool_turn_reasoning(self):
        from fcc_vision_server import preview_fcc_request
        selection = {'temporary_runtime': {'provider': 'ollama_cloud', 'model_id': policy.OLLAMA_MODEL}}
        payload = {'model': 'haiku', 'max_tokens': 4096, 'thinking': {'type': 'disabled'},
                   'messages': [{'role': 'user', 'content': 'Synthetic task'},
                     {'role': 'assistant', 'content': [
                         {'type': 'thinking', 'thinking': 'synthetic retained reasoning', 'signature': 'test'},
                         {'type': 'tool_use', 'id': 'call_1', 'name': 'read_file', 'input': {'path': 'a.txt'}}]},
                     {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'call_1', 'content': 'synthetic bytes'}]}]}
        projected = preview_fcc_request(payload, temporary_selection=selection)
        self.assertEqual(projected['reasoning_effort'], 'low')
        self.assertEqual(projected['max_tokens'], 4096)
        self.assertIn('synthetic retained reasoning', json.dumps(projected['messages']))

    def test_reasoning_override_applies_only_to_exact_ollama_offer(self):
        body = {'reasoning_effort': 'max', 'thinking': {'type': 'disabled'}}
        for route in ({'provider': 'open_router', 'model_id': policy.OLLAMA_MODEL},
                      {'provider': 'ollama_cloud', 'model_id': 'other-model'}):
            self.assertIs(runtime.enforce_reasoning_policy(body, route), body)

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
        for preset in ('conservative', 'reasoning'):
            with self.subTest(preset=preset):
                await self.check_installed_cli_capacity(preset)

    async def check_installed_cli_capacity(self, preset):
        from claude_catalog_fixture import check_catalog
        from context_budget import admit_request
        from fcc_vision_server import preview_fcc_request
        created = policy.enable_ollama(['workspace'], capacity_preset=preset)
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
            self.assertLessEqual(observation['max_tokens'], created['max_completion_tokens'])
            self.assertEqual(observation['output_token_reserve'], created['max_completion_tokens'])
            self.assertEqual(observation['context_length'], created['context_length'])
            self.assertIn(observation['thinking'], (None, {'type': 'disabled'}))
        print(json.dumps({'fixture': 'temporary_model_cli_limits', 'capacity_preset': preset, 'cli_version': result['cli_version'],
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
