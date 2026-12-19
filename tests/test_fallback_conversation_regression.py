"""Offline proof of request-scoped fallback ownership using the real FCC pipeline."""
import asyncio
import functools
import json
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch

# Guard before FCC imports: the test uses ASGI in process and MockTransport only.
NETWORK_ATTEMPTS = []
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex

def denied_connect(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6):
        NETWORK_ATTEMPTS.append('connect')
        raise AssertionError('Internet socket forbidden in this offline regression')
    return _real_connect(sock, address)

def denied_connect_ex(sock, address):
    if sock.family in (socket.AF_INET, socket.AF_INET6):
        NETWORK_ATTEMPTS.append('connect_ex')
        raise AssertionError('Internet socket forbidden in this offline regression')
    return _real_connect_ex(sock, address)

def denied_dns(*args, **kwargs):
    NETWORK_ATTEMPTS.append('getaddrinfo')
    raise AssertionError('getaddrinfo resolution forbidden in this offline regression')

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'lib'))

with patch.object(socket.socket, 'connect', denied_connect), \
     patch.object(socket.socket, 'connect_ex', denied_connect_ex), \
     patch.object(socket, 'getaddrinfo', denied_dns):
    import httpx
    import httpx2
    import model_policy
    import temporary_model_policy as policy
    import temporary_model_runtime as runtime
    from fcc_vision_server import ModelRoutingMiddleware, build_inference_app, harness_settings
    from free_claude_code.config.loader import settings_from_env
    from free_claude_code.core.anthropic.models import MessagesRequest
    import test_temporary_model_policy as policy_tests



def sse(model, *, tool=False):
    delta = ({'role': 'assistant', 'tool_calls': [{'index': 0, 'id': 'call_read_1',
              'type': 'function', 'function': {'name': 'read_file', 'arguments': '{"path":"a.txt"}'}}]}
             if tool else {'role': 'assistant', 'content': 'READY'})
    first = {'id': 'synthetic-completion', 'object': 'chat.completion.chunk', 'created': 1,
             'model': model, 'choices': [{'index': 0, 'delta': delta, 'finish_reason': None}]}
    end = {**first, 'choices': [{'index': 0, 'delta': {}, 'finish_reason': 'tool_calls' if tool else 'stop'}]}
    return (''.join('data: ' + json.dumps(value) + '\n\n' for value in [first, end]) + 'data: [DONE]\n\n').encode()


class FallbackConversationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(socket.socket, 'connect', denied_connect))
        self.enterContext(patch.object(socket.socket, 'connect_ex', denied_connect_ex))
        self.enterContext(patch.object(socket, 'getaddrinfo', denied_dns))
        policy_tests.TemporaryPolicyTests.setUp(self)

    def arrange(self):
        created = policy.enable_zenmux(['workspace'], '2026-10-26T00:00:00Z',
            provider_credit_limit_usd='0.00', confirm_provider_credit_limit=True)
        lease = policy.find(created['selector'])
        selected = model_policy.select_model(created['selector'], 'workspace')
        row = {'id': 'test/fallback-a:free', 'pricing': {'prompt': '0', 'completion': '0', 'request': '0', 'image': '0'},
               'architecture': {'input_modalities': ['text', 'image'], 'output_modalities': ['text']},
               'supported_parameters': ['tools', 'tool_choice'], 'context_length': 65536,
               'top_provider': {'context_length': 65536, 'max_completion_tokens': 4096}}
        snapshot = {'schema_version': 1, 'source': model_policy.CATALOG_URL,
                    'fetched_at': '2026-10-20T00:00:00+00:00', 'sha256': 'b' * 64, 'data': [row]}
        self.enterContext(patch.object(model_policy, '_cached_catalog', return_value=snapshot))
        self.enterContext(patch.object(model_policy, 'load_catalog', return_value=snapshot))
        tools = [{'name': 'read_file', 'description': 'Read synthetic fixture',
                  'input_schema': {'type': 'object', 'properties': {'path': {'type': 'string'}}, 'required': ['path']}}]
        return lease, selected, row, tools

    async def test_successful_fallback_allows_next_tool_result_post_same_client_run_and_provider(self):
        lease, selected, row, tools = self.arrange()
        seen, instances = [], []
        async def upstream(request):
            body = json.loads(request.content)
            seen.append((str(request.url), body))
            if str(request.url) == runtime.BASE_URLS['zenmux'] + '/chat/completions':
                return httpx2.Response(403, content=b'synthetic unavailable')
            self.assertEqual(str(request.url), runtime.BASE_URLS['open_router'] + '/chat/completions')
            self.assertEqual(body['model'], row['id'])
            self.assertEqual(body['provider'], runtime.OPENROUTER_ROUTING)
            fallback_index = sum(url == runtime.BASE_URLS['open_router'] + '/chat/completions' for url, _ in seen)
            return httpx2.Response(200, headers={'content-type': 'text/event-stream'},
                                   content=sse(row['id'], tool=fallback_index == 1))
        original = runtime.TemporaryTransport
        def transport(current, **options):
            instance = original(current, transport_factory=lambda: httpx2.MockTransport(upstream),
                                fallback_api_key=options.get('fallback_api_key'))
            instances.append(instance)
            return instance
        settings = harness_settings(settings_from_env({
            'ZENMUX_API_KEY': ['synthetic-zenmux-key'], 'OPENROUTER_API_KEY': ['synthetic-router-key'],
            'PROXY_AUTH_ENABLED': True, 'ANTHROPIC_AUTH_TOKEN': 'freecc', 'MESSAGING_PLATFORM': 'none'}))
        settings = runtime.augment_settings(settings, [lease])
        health = self.path.parent / 'two-post-health.jsonl'
        headers = {'authorization': 'Bearer freecc', 'x-harness-model': selected['fcc_model'],
                   'x-harness-run-id': 'same-conversation-run'}
        initial = {'role': 'user', 'content': 'Read the synthetic fixture and reply READY.'}
        with patch.object(runtime, 'TemporaryTransport', side_effect=transport):
            app = build_inference_app(settings, runtime_factory=functools.partial(runtime.runtime_factory, leases=[lease]))
            wrapped = ModelRoutingMiddleware(app, selector=lambda *_a, **_kw: selected,
                        temporary_lease_ids=[lease['lease_id']], health_path=health)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=wrapped), base_url='http://test') as client:
                    first = await asyncio.wait_for(client.post('/v1/messages', headers=headers,
                        json={'model': 'haiku', 'max_tokens': 128, 'messages': [initial], 'tools': tools}), 10)
                    self.assertEqual(first.status_code, 200, first.text)
                    first_body = first.json()
                    self.assertEqual(first_body['stop_reason'], 'tool_use')
                    calls = [part for part in first_body['content'] if part['type'] == 'tool_use']
                    self.assertEqual(len(calls), 1)
                    self.assertEqual(calls[0]['name'], 'read_file')
                    self.assertEqual(calls[0]['input'], {'path': 'a.txt'})
                    self.assertIsNone(runtime._CURRENT.get())
                    second = await asyncio.wait_for(client.post('/v1/messages', headers=headers,
                        json={'model': 'haiku', 'max_tokens': 128, 'tools': tools,
                              'messages': [initial, {'role': 'assistant', 'content': first_body['content']},
                                {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': calls[0]['id'],
                                                           'content': 'synthetic fixture bytes'}]}]}), 10)
                    self.assertEqual(second.status_code, 200, second.text)
                    self.assertIn('READY', second.text)
                    self.assertIsNone(runtime._CURRENT.get())
                    self.assertEqual(len(instances), 1, 'the same cached temporary provider handles both POSTs')
                    self.assertFalse(instances[0]._closed)
        self.assertEqual(len(seen), 4)
        self.assertEqual([url for url, _ in seen], [runtime.BASE_URLS[x] + '/chat/completions'
                                                  for x in ['zenmux', 'open_router', 'zenmux', 'open_router']])
        tool_results = [message for message in seen[3][1]['messages'] if message['role'] == 'tool']
        self.assertEqual(len(tool_results), 1)
        self.assertEqual(tool_results[0]['tool_call_id'], calls[0]['id'])
        records = [json.loads(line) for line in health.read_text().splitlines()]
        completed = [event for event in records if event.get('temporary_attempt_count') is not None]
        self.assertEqual(len(completed), 2)
        self.assertEqual(len({event['request_observation_id'] for event in completed}), 2)
        for event in completed:
            self.assertEqual(event['temporary_attempt_count'], 2)
            self.assertEqual(event['temporary_http_status'], 403)
            self.assertEqual(event['temporary_fallback_last_http_status'], 200)
            self.assertEqual(event['temporary_fallback_outcome'], 'exact_free_route_selected')
            self.assertNotEqual(event['temporary_transport_status'], 'retry_blocked')
        self.assertEqual(NETWORK_ATTEMPTS, [])

    async def test_completed_fallback_does_not_allow_second_dispatch_in_the_same_scope(self):
        lease, selected, row, tools = self.arrange()
        seen = []
        async def upstream(request):
            seen.append(str(request.url))
            if len(seen) == 1:
                return httpx2.Response(403, content=b'synthetic unavailable')
            return httpx2.Response(200, content=b'synthetic complete fallback')
        transport = runtime.TemporaryTransport(lease, fallback_api_key='synthetic-router-key',
            transport_factory=lambda: httpx2.MockTransport(upstream))
        plan = {'enabled': True, 'reason': 'eligible_exact_free_models', 'primary_model': policy.ZENMUX_MODEL,
                'fallback_models': [row['id']], 'attempt_limit': 2, 'require_image': False, 'run_id': 'same-scope-negative'}
        source = MessagesRequest.model_validate({'model': 'haiku', 'max_tokens': 128,
            'messages': [{'role': 'user', 'content': 'synthetic request'}], 'tools': tools})
        try:
            with runtime.request_scope(selected, fallback_plan=plan, fallback_source_request=source) as metrics:
                def request():
                    return httpx2.Request('POST', runtime.BASE_URLS['zenmux'] + '/chat/completions',
                        json={'model': policy.ZENMUX_MODEL, 'max_tokens': 128,
                              'messages': [{'role': 'user', 'content': 'synthetic request'}]})
                first = await transport.handle_async_request(request())
                self.assertEqual(first.status_code, 200)
                self.assertEqual(await first.aread(), b'synthetic complete fallback')
                await first.aclose()
                before = len(seen)
                second = await transport.handle_async_request(request())
                self.assertEqual(second.status_code, 400)
                await second.aclose()
                self.assertEqual(len(seen), before)
                self.assertEqual(metrics['temporary_attempt_count'], 2)
                self.assertEqual(metrics['temporary_transport_status'], 'retry_blocked')
            self.assertIsNone(runtime._CURRENT.get())
        finally:
            await transport.aclose()
        self.assertEqual(NETWORK_ATTEMPTS, [])


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(FallbackConversationTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
