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
                       capacity_preset='conservative', streaming_transport=False, zenmux_fallback=False,
                       error_body=None, provider_request_id=None):
        if provider == 'open_router':
            row = {'id': 'test/promotional:free', 'pricing': {'prompt': '0', 'completion': '0'},
                   'architecture': {'input_modalities': ['text', 'image'], 'output_modalities': ['text']},
                   'supported_parameters': ['tools', 'tool_choice'], 'context_length': 65536,
                   'top_provider': {'context_length': 65536, 'max_completion_tokens': 4096}}
            snapshot = {'schema_version': 1, 'source': model_policy.CATALOG_URL,
                        'fetched_at': '2026-10-20T00:00:00+00:00', 'data': [row]}
            refresh = self.enterContext(patch.object(model_policy, 'load_catalog', return_value=snapshot))
            created = policy.enable_openrouter(row['id'], '2026-10-21T00:00:00Z', ['workspace'])
        elif provider == 'zenmux':
            created = policy.enable_zenmux(['workspace'], '2026-10-26T00:00:00Z',
                                           provider_credit_limit_usd='0.00',
                                           confirm_provider_credit_limit=True)
            rows = ([{'id': 'test/fallback-a:free', 'pricing': {'prompt': '0', 'completion': '0', 'request': '0', 'image': '0'},
                      'architecture': {'input_modalities': ['text', 'image'], 'output_modalities': ['text']},
                      'supported_parameters': ['tools', 'tool_choice'], 'context_length': 65536,
                      'top_provider': {'context_length': 65536, 'max_completion_tokens': 4096}}]
                    if zenmux_fallback else [])
            snapshot = {'schema_version': 1, 'source': model_policy.CATALOG_URL,
                        'fetched_at': '2026-10-20T00:00:00+00:00', 'sha256': 'b' * 64, 'data': rows}
            self.enterContext(patch.object(model_policy, '_cached_catalog', return_value=snapshot))
            if zenmux_fallback:
                self.enterContext(patch.object(model_policy, 'load_catalog', return_value=snapshot))
        else:
            created = policy.enable_ollama(['workspace'], capacity_preset=capacity_preset)
        lease = policy.find(created['selector'])
        selected = model_policy.select_model(created['selector'], 'workspace')
        seen = []
        async def upstream(request):
            seen.append(request)
            is_zenmux_primary = str(request.url) == runtime.BASE_URLS['zenmux'] + '/chat/completions'
            response_status = (429 if zenmux_fallback and is_zenmux_primary else
                               200 if zenmux_fallback else status)
            if response_status != 200:
                body = json.dumps(error_body).encode() if error_body is not None else b'private upstream error'
                headers = {'retry-after': '86400'}
                if provider_request_id is not None:
                    headers['X-ZenMux-RequestId'] = provider_request_id
                return httpx2.Response(response_status, headers=headers, content=body)
            sent_model = json.loads(request.content).get('model', lease['model_id'])
            chunk = {'id': 'synthetic-completion', 'object': 'chat.completion.chunk', 'created': 1,
                     'model': sent_model, 'choices': [{'index': 0, 'delta': {'role': 'assistant', 'content': 'READY'}, 'finish_reason': None}]}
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
        self.observed_fallback_keys = []
        def transport(current, **options):
            self.observed_fallback_keys.append(options.get('fallback_api_key'))
            return original(current, transport_factory=lambda: httpx2.MockTransport(upstream),
                            fallback_api_key=options.get('fallback_api_key'))
        settings = harness_settings(Settings.model_validate({'OLLAMA_API_KEY': ['synthetic-cloud-key'], 'OPENROUTER_API_KEY': ['synthetic-router-key'],
             'ZENMUX_API_KEY': ['synthetic-zenmux-key'],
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
        health_record = json.loads((self.path.parent / 'health.jsonl').read_text().splitlines()[-1])
        self.assertEqual(len(seen), 2 if zenmux_fallback else 1,
                         response.text + "\n" + json.dumps(health_record, sort_keys=True))
        self.assertEqual(str(seen[0].url), runtime.BASE_URLS[provider] + '/chat/completions')
        credential = {'open_router': 'synthetic-router-key', 'ollama_cloud': 'synthetic-cloud-key',
                      'zenmux': 'synthetic-zenmux-key'}[provider]
        self.assertEqual(seen[0].headers['authorization'], 'Bearer ' + credential)
        sent = json.loads(seen[0].content)
        self.assertEqual(sent['model'], lease['model_id'])
        if zenmux_fallback:
            fallback = json.loads(seen[1].content)
            self.assertEqual(str(seen[1].url), runtime.BASE_URLS['open_router'] + '/chat/completions')
            self.assertEqual(fallback['model'], 'test/fallback-a:free')
            self.assertEqual(fallback['max_tokens'], 128)
            self.assertEqual(fallback['provider'], runtime.OPENROUTER_ROUTING)
            self.assertEqual(seen[1].headers['authorization'], 'Bearer synthetic-router-key')
        if provider == 'open_router':
            self.assertEqual(sent['provider'], runtime.OPENROUTER_ROUTING)
            self.assertGreaterEqual(refresh.call_count, 3)
            self.assertTrue(all(call.kwargs == {'refresh': True} for call in refresh.call_args_list))
        elif provider == 'ollama_cloud':
            self.assertNotIn('provider', sent)
            self.assertEqual(sent['reasoning_effort'], 'low')
        else:
            self.assertNotIn('provider', sent)
            self.assertNotIn('reasoning_effort', sent)
        self.last_sent = sent
        record = health_record
        self.assertEqual(record['temporary_attempt_count'], 2 if zenmux_fallback else 1)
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

    async def test_actual_fcc_uses_zenmux_model_profile_and_secret_without_persisting_it(self):
        response = await self.exercise(provider='zenmux')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('READY', response.text)
        self.assertEqual(self.last_sent['model'], policy.ZENMUX_MODEL)
        self.assertEqual(self.last_sent['max_completion_tokens'], 128)
        self.assertEqual(self.observed_fallback_keys, ['synthetic-router-key'])
        self.assertNotIn('synthetic-zenmux-key', self.path.read_text())

    async def test_actual_fcc_zenmux_fallback_reprojects_captured_messages_request(self):
        response = await self.exercise(provider='zenmux', status=429, zenmux_fallback=True)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn('READY', response.text)
        self.assertEqual(self.last_sent['max_completion_tokens'], 128)

    async def _direct_zenmux_transport(self, primary_status, free_statuses, *, primary_body=b'primary-error'):
        created = policy.enable_zenmux(['workspace'], '2026-10-26T00:00:00Z',
                                       provider_credit_limit_usd='0.00',
                                       confirm_provider_credit_limit=True)
        lease = policy.find(created['selector'])
        models = ['fallback-a/model:free', 'fallback-b/model:free']
        plan = {'enabled': True, 'reason': 'eligible_exact_free_models',
                'primary_model': policy.ZENMUX_MODEL, 'fallback_models': models,
                'attempt_limit': 3, 'catalog_sha256': 'c' * 64,
                'require_image': False, 'run_id': 'temporary-fallback-test'}
        rows = [{'id': model_id, 'pricing': {'prompt': '0', 'completion': '0', 'image': '0', 'request': '0'},
                 'architecture': {'input_modalities': ['text', 'image'], 'output_modalities': ['text']},
                 'supported_parameters': ['tools', 'tool_choice', 'reasoning'],
                 'reasoning': {'supported_efforts': ['none', 'low', 'medium', 'high', 'max']},
                 'context_length': 65536,
                 'top_provider': {'context_length': 65536, 'max_completion_tokens': 4096}}
                for model_id in models]
        snapshot = {'schema_version': 1, 'source': model_policy.CATALOG_URL,
                    'fetched_at': policy._stamp(), 'sha256': 'd' * 64, 'data': rows}
        self.enterContext(patch.object(model_policy, 'load_catalog', return_value=snapshot))
        seen = []
        statuses = [primary_status, *free_statuses]
        async def upstream(request):
            seen.append(request)
            status = statuses[len(seen) - 1]
            if status == 'connect_error':
                raise httpx2.ConnectError('synthetic connection refused')
            if status == 'header_timeout':
                raise httpx2.ReadTimeout('synthetic ambiguous response-header timeout')
            content = primary_body if len(seen) == 1 else b'free-route-response'
            return httpx2.Response(status, content=content)
        transport = runtime.TemporaryTransport(
            lease, fallback_api_key='synthetic-openrouter-key',
            transport_factory=lambda: httpx2.MockTransport(upstream))
        selection = {'temporary_runtime': policy.binding(lease)}
        from free_claude_code.core.anthropic.models import MessagesRequest
        from free_claude_code.core.reasoning import ReasoningEffort, ReasoningPolicy
        source_request = MessagesRequest.model_validate({
            'model': 'haiku', 'max_tokens': 128,
            'messages': [{'role': 'user', 'content': 'synthetic'}],
            'tools': [{'name': 'read_file', 'description': 'Read a file',
                       'input_schema': {'type': 'object', 'properties': {'path': {'type': 'string'}}}}],
            'tool_choice': {'type': 'tool', 'name': 'read_file'}})
        reasoning = ReasoningPolicy.on(effort=ReasoningEffort.MAX)
        return transport, selection, plan, seen, source_request, reasoning

    async def test_zenmux_429_falls_back_to_bounded_exact_free_openrouter_and_records_selection(self):
        transport, selection, plan, seen, source_request, reasoning = await self._direct_zenmux_transport(429, [503, 200])
        try:
            with runtime.request_scope(selection, fallback_plan=plan,
                                       fallback_source_request=source_request,
                                       fallback_reasoning=reasoning) as metrics:
                response = await transport.handle_async_request(httpx2.Request(
                    'POST', runtime.BASE_URLS['zenmux'] + '/chat/completions',
                    headers={'Authorization': 'Bearer synthetic-zenmux-key', 'Accept': 'application/json'},
                    json={'model': policy.ZENMUX_MODEL, 'max_tokens': 128,
                          'messages': [{'role': 'user', 'content': 'synthetic'}]}))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(await response.aread(), b'free-route-response')
                await response.aclose()
                self.assertEqual(metrics['temporary_attempt_count'], 3)
                self.assertEqual(metrics['temporary_fallback_attempt_count'], 2)
                self.assertEqual(metrics['temporary_fallback_attempted_models'], ','.join(plan['fallback_models']))
                self.assertEqual(metrics['temporary_fallback_selected_model'], plan['fallback_models'][1])
                self.assertEqual(metrics['temporary_fallback_last_http_status'], 200)
                self.assertEqual(metrics['temporary_fallback_outcome'], 'exact_free_route_selected')
            self.assertEqual(len(seen), 3)
            self.assertEqual(str(seen[0].url), runtime.BASE_URLS['zenmux'] + '/chat/completions')
            self.assertEqual(seen[0].headers['authorization'], 'Bearer synthetic-zenmux-key')
            for request, model_id in zip(seen[1:], plan['fallback_models']):
                self.assertEqual(str(request.url), runtime.BASE_URLS['open_router'] + '/chat/completions')
                self.assertEqual(request.headers['authorization'], 'Bearer synthetic-openrouter-key')
                body = json.loads(request.content)
                self.assertEqual(body['model'], model_id)
                self.assertEqual(body['provider'], runtime.OPENROUTER_ROUTING)
                self.assertEqual(body['max_tokens'], 128)
                self.assertNotIn('max_completion_tokens', body)
                self.assertEqual(body['reasoning'], {'effort': 'max'})
                self.assertEqual(body['tool_choice'], {'type': 'function', 'function': {'name': 'read_file'}})
                self.assertEqual(body['tools'][0]['function']['name'], 'read_file')
            self.assertEqual(len(seen), 1 + policy.MAX_ZENMUX_FREE_FALLBACKS)
        finally:
            await transport.aclose()

    async def test_zenmux_bad_request_or_started_response_never_triggers_a_fallback(self):
        for status, body in ((400, b'bad request'), (200, b'partial answer')):
            with self.subTest(status=status):
                transport, selection, plan, seen, source_request, reasoning = await self._direct_zenmux_transport(status, [200, 200], primary_body=body)
                try:
                    with runtime.request_scope(selection, fallback_plan=plan,
                                               fallback_source_request=source_request,
                                               fallback_reasoning=reasoning) as metrics:
                        response = await transport.handle_async_request(httpx2.Request(
                            'POST', runtime.BASE_URLS['zenmux'] + '/chat/completions',
                            json={'model': policy.ZENMUX_MODEL, 'max_tokens': 32,
                                  'messages': [{'role': 'user', 'content': 'synthetic'}]}))
                        if status == 400:
                            self.assertGreaterEqual(response.status_code, 400)
                        else:
                            self.assertEqual(response.status_code, 200)
                            current = runtime._CURRENT.get()
                            self.assertIsNone(current["fallback_source_request"])
                            self.assertIsNone(current["fallback_reasoning"])
                            self.assertEqual(await response.aread(), body)
                            await response.aclose()
                        self.assertEqual(metrics['temporary_fallback_attempt_count'], 0)
                        self.assertEqual(metrics['temporary_fallback_outcome'],
                                         'non_retryable_primary_http_error' if status == 400 else 'primary_response_headers')
                    self.assertEqual(len(seen), 1)
                finally:
                    await transport.aclose()

    async def test_zenmux_connect_failure_can_fall_back_but_ambiguous_header_timeout_cannot(self):
        for failure, expected_calls in (('connect_error', 2), ('header_timeout', 1)):
            with self.subTest(failure=failure):
                transport, selection, plan, seen, source_request, reasoning = await self._direct_zenmux_transport(
                    failure, [200, 200])
                try:
                    with runtime.request_scope(selection, fallback_plan=plan,
                                               fallback_source_request=source_request,
                                               fallback_reasoning=reasoning) as metrics:
                        response = await transport.handle_async_request(httpx2.Request(
                            'POST', runtime.BASE_URLS['zenmux'] + '/chat/completions',
                            json={'model': policy.ZENMUX_MODEL, 'max_tokens': 128,
                                  'messages': [{'role': 'user', 'content': 'synthetic'}]}))
                        if failure == 'connect_error':
                            self.assertEqual(response.status_code, 200)
                            self.assertEqual(await response.aread(), b'free-route-response')
                            await response.aclose()
                            self.assertEqual(metrics['temporary_fallback_outcome'], 'exact_free_route_selected')
                        else:
                            self.assertGreaterEqual(response.status_code, 400)
                            self.assertEqual(metrics['temporary_fallback_attempt_count'], 0)
                    self.assertEqual(len(seen), expected_calls)
                finally:
                    await transport.aclose()

    async def test_zenmux_fallback_requires_typed_source_and_current_zero_price(self):
        transport, selection, plan, seen, source_request, reasoning = await self._direct_zenmux_transport(429, [200, 200])
        try:
            with runtime.request_scope(selection, fallback_plan=plan) as metrics:
                response = await transport.handle_async_request(httpx2.Request(
                    'POST', runtime.BASE_URLS['zenmux'] + '/chat/completions',
                    json={'model': policy.ZENMUX_MODEL, 'max_tokens': 128,
                          'messages': [{'role': 'user', 'content': 'synthetic'}]}))
                self.assertGreaterEqual(response.status_code, 400)
                self.assertEqual(metrics['temporary_fallback_outcome'], 'typed_fcc_request_unavailable')
            self.assertEqual(len(seen), 1)
        finally:
            await transport.aclose()

    async def test_zenmux_primary_remains_available_when_openrouter_credential_is_missing(self):
        transport, selection, plan, seen, source_request, reasoning = await self._direct_zenmux_transport(429, [200, 200])
        transport.fallback_api_key = None
        try:
            with runtime.request_scope(selection, fallback_plan=plan,
                                       fallback_source_request=source_request,
                                       fallback_reasoning=reasoning) as metrics:
                response = await transport.handle_async_request(httpx2.Request(
                    'POST', runtime.BASE_URLS['zenmux'] + '/chat/completions',
                    json={'model': policy.ZENMUX_MODEL, 'max_tokens': 128,
                          'messages': [{'role': 'user', 'content': 'synthetic'}]}))
                self.assertGreaterEqual(response.status_code, 400)
                self.assertEqual(metrics['temporary_fallback_outcome'], 'openrouter_credential_unavailable')
                self.assertEqual(metrics['temporary_fallback_attempt_count'], 0)
            self.assertEqual(len(seen), 1)
        finally:
            await transport.aclose()

        # Revalidation sees the current price, not just the cached plan.
        transport, selection, plan, seen, source_request, reasoning = await self._direct_zenmux_transport(429, [200, 200])
        try:
            model_policy.load_catalog.return_value['data'][0]['pricing']['completion'] = '0.000001'
            with runtime.request_scope(selection, fallback_plan=plan,
                                       fallback_source_request=source_request,
                                       fallback_reasoning=reasoning) as metrics:
                response = await transport.handle_async_request(httpx2.Request(
                    'POST', runtime.BASE_URLS['zenmux'] + '/chat/completions',
                    json={'model': policy.ZENMUX_MODEL, 'max_tokens': 128,
                          'messages': [{'role': 'user', 'content': 'synthetic'}]}))
                self.assertGreaterEqual(response.status_code, 400)
                self.assertEqual(metrics['temporary_fallback_attempt_count'], 0)
                self.assertEqual(metrics['temporary_fallback_outcome'], 'catalog_or_lease_revalidation_failed')
            self.assertEqual(len(seen), 1)
        finally:
            await transport.aclose()

    async def test_zenmux_skips_free_model_without_reasoning_parameter(self):
        transport, selection, plan, seen, source_request, reasoning = await self._direct_zenmux_transport(429, [200, 200])
        try:
            model_policy.load_catalog.return_value['data'][0]['supported_parameters'] = ['tools', 'tool_choice']
            with runtime.request_scope(selection, fallback_plan=plan,
                                       fallback_source_request=source_request,
                                       fallback_reasoning=reasoning) as metrics:
                response = await transport.handle_async_request(httpx2.Request(
                    'POST', runtime.BASE_URLS['zenmux'] + '/chat/completions',
                    json={'model': policy.ZENMUX_MODEL, 'max_tokens': 128,
                          'messages': [{'role': 'user', 'content': 'synthetic'}]}))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(await response.aread(), b'free-route-response')
                await response.aclose()
                self.assertEqual(metrics['temporary_fallback_selected_model'], plan['fallback_models'][1])
                self.assertEqual(metrics['temporary_fallback_attempt_count'], 1)
            self.assertEqual(len(seen), 2)
        finally:
            await transport.aclose()

    async def test_openrouter_reprojection_preserves_image_and_checks_candidate_budget(self):
        transport, selection, _plan, _seen, _sample, _reasoning = await self._direct_zenmux_transport(429, [200, 200])
        try:
            from free_claude_code.core.anthropic.models import MessagesRequest
            from free_claude_code.core.reasoning import ReasoningEffort, ReasoningPolicy
            from test_context_budget import png
            image_request = MessagesRequest.model_validate({
                'model': 'haiku', 'max_tokens': 128,
                'messages': [{'role': 'user', 'content': [
                    {'type': 'text', 'text': 'Inspect this synthetic image'}, png()]}]})
            row = model_policy.load_catalog.return_value['data'][0]
            lease = policy.find('temporary:' + selection['temporary_runtime']['lease_id'])
            body = runtime._project_openrouter_fallback(
                {'fallback_source_request': image_request,
                 'fallback_reasoning': ReasoningPolicy.on(effort=ReasoningEffort.LOW)},
                row['id'], lease, row)
            self.assertEqual(body['model'], row['id'])
            self.assertEqual(body['max_tokens'], 128)
            self.assertEqual(body['reasoning'], {'effort': 'low'})
            self.assertEqual(body['messages'][0]['content'][1]['type'], 'image_url')
            self.assertTrue(body['messages'][0]['content'][1]['image_url']['url'].startswith('data:image/png;base64,'))
            too_small = {**row, 'context_length': 16,
                         'top_provider': {'context_length': 16, 'max_completion_tokens': 16}}
            with self.assertRaises(runtime._FallbackIneligible):
                runtime._project_openrouter_fallback(
                    {'fallback_source_request': image_request,
                     'fallback_reasoning': ReasoningPolicy.on(effort=ReasoningEffort.LOW)},
                    row['id'], lease, too_small)
        finally:
            await transport.aclose()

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

    async def test_actual_fcc_retains_only_closed_error_metadata_in_route_evidence(self):
        marker = 'PRIVATE_PROVIDER_MESSAGE_MUST_NOT_SURVIVE'
        response = await self.exercise(status=400, provider='zenmux', error_body={'error': {
            'code': 'unsupported_parameter', 'type': 'invalid_request_error',
            'param': 'tool_choice', 'message': marker, 'request': {'secret': marker}}})
        event = json.loads((self.path.parent / 'health.jsonl').read_text().splitlines()[-1])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(event['temporary_error_body_status'], 'parsed')
        self.assertEqual(event['temporary_error_code'], 'unsupported_parameter')
        self.assertEqual(event['temporary_error_type'], 'invalid_request_error')
        self.assertEqual(event['temporary_error_param'], 'tool_choice')
        self.assertEqual(event['temporary_attempt_count'], 1)
        self.assertEqual(event['temporary_fallback_attempt_count'], 0)
        self.assertNotIn(marker, response.text + json.dumps(event))

    async def test_actual_fcc_retains_zenmux_access_denied_type_and_request_id(self):
        marker = 'PRIVATE_ZENMUX_ACCOUNT_DIAGNOSTIC'
        request_id = '0123456789abcdef0123456789abcdef'
        response = await self.exercise(status=403, provider='zenmux', error_body={'error': {
            'code': '403', 'type': 'access_denied', 'message': marker}},
            provider_request_id=request_id)
        event = json.loads((self.path.parent / 'health.jsonl').read_text().splitlines()[-1])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(event['temporary_http_status'], 403)
        self.assertEqual(event['temporary_error_body_status'], 'parsed')
        self.assertEqual(event['temporary_error_type'], 'access_denied')
        self.assertNotIn('temporary_error_code', event)
        self.assertEqual(event['temporary_provider_request_id'], request_id)
        self.assertEqual(event['temporary_fallback_attempt_count'], 0)
        self.assertNotIn(marker, response.text + json.dumps(event))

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
