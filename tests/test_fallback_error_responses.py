"""Bounded offline classification of post-200 fallback parser/retry behavior."""
import asyncio
import functools
import json
import unittest
from unittest.mock import patch

import test_fallback_conversation_regression as base

runtime = base.runtime
policy = base.policy
httpx = base.httpx
httpx2 = base.httpx2


class OneShotStream(httpx2.AsyncByteStream):
    """Keep one transport cursor when the SDK drains a partially read response."""
    def __init__(self, chunks):
        self.chunks = iter(chunks)

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self):
        pass


class FallbackErrorResponseProbe(unittest.IsolatedAsyncioTestCase):
    setUp = base.FallbackConversationTests.setUp
    arrange = base.FallbackConversationTests.arrange

    async def exercise_case(self, case):
        lease, selected, row, tools = self.arrange()
        payloads = {
            'valid_sse': base.sse(row['id']),
            'sse_error_event': b'event: error\ndata: {"error":{"message":"synthetic provider error","type":"server_error","code":"server_error"}}\n\n',
            'sse_error_json_chunk': b'data: {"error":{"message":"synthetic provider error","type":"server_error","code":"server_error"}}\n\n',
            'empty_stream': b'',
        }
        seen, entries, instances = [], [], []
        async def upstream(request):
            seen.append(str(request.url))
            if str(request.url) == runtime.BASE_URLS['zenmux'] + '/chat/completions':
                return httpx2.Response(403, content=b'synthetic primary unavailable')
            self.assertEqual(str(request.url), runtime.BASE_URLS['open_router'] + '/chat/completions')
            chunks = [payloads[case]] if payloads[case] else []
            return httpx2.Response(200, headers={'content-type': 'text/event-stream'},
                                   stream=OneShotStream(chunks))
        original = runtime.TemporaryTransport
        class ObservedTransport(original):
            async def handle_async_request(self, request):
                current = runtime._CURRENT.get()
                entries.append({'already_attempted': current['temporary_primary_attempted'],
                                'same_scope_object': id(current)})
                return await super().handle_async_request(request)
        def transport(current, **options):
            instance = ObservedTransport(current, transport_factory=lambda: httpx2.MockTransport(upstream),
                                         fallback_api_key=options.get('fallback_api_key'))
            instances.append(instance)
            return instance
        settings = base.harness_settings(base.Settings.model_validate({
            'ZENMUX_API_KEY': ['synthetic-zenmux-key'], 'OPENROUTER_API_KEY': ['synthetic-router-key'],
            'PROXY_AUTH_ENABLED': True, 'ANTHROPIC_AUTH_TOKEN': 'freecc', 'MESSAGING_PLATFORM': 'none'}))
        settings = runtime.augment_settings(settings, [lease])
        health = self.path.parent / (case + '-health.jsonl')
        response_status, response_body, raised = None, None, None
        with patch.object(runtime, 'TemporaryTransport', side_effect=transport):
            app = base.build_inference_app(settings, runtime_factory=functools.partial(runtime.runtime_factory, leases=[lease]))
            wrapped = base.ModelRoutingMiddleware(app, selector=lambda *_a, **_kw: selected,
                        temporary_lease_ids=[lease['lease_id']], health_path=health)
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=wrapped), base_url='http://test') as client:
                    try:
                        response = await asyncio.wait_for(client.post('/v1/messages', headers={
                            'authorization': 'Bearer freecc', 'x-harness-model': selected['fcc_model'],
                            'x-harness-run-id': 'fallback-error-' + case},
                            json={'model': 'haiku', 'max_tokens': 128,
                                  'messages': [{'role': 'user', 'content': 'Reply READY.'}], 'tools': tools}), 15)
                        response_status = response.status_code
                        response_body = response.json()
                    except Exception as error:
                        raised = type(error).__name__
        events = [json.loads(line) for line in health.read_text().splitlines()]
        completed = [event for event in events if event.get('temporary_attempt_count') is not None]
        self.assertEqual(len(completed), 1)
        event = completed[0]
        self.assertEqual(len(instances), 1)
        self.assertEqual(base.NETWORK_ATTEMPTS, [])
        self.assertIsNone(runtime._CURRENT.get())
        self.assertEqual(len(seen), 2, 'no case may replay upstream after response headers')
        observed_bytes = event.get('temporary_fallback_stream_bytes_yielded')
        self.assertIsInstance(observed_bytes, int)
        self.assertLessEqual(observed_bytes, len(payloads[case]))
        if case == 'empty_stream':
            self.assertEqual(observed_bytes, 0)
            self.assertEqual(event.get('temporary_fallback_stream_end'), 'eof')
        else:
            self.assertGreater(observed_bytes, 0)
            self.assertIn(event.get('temporary_fallback_stream_end'), {'eof', 'consumer_closed_early'})
        if case == 'valid_sse':
            self.assertEqual(response_status, 200)
            self.assertEqual(len(entries), 1)
            self.assertEqual(event['temporary_transport_status'], 'fallback_response_headers')
            self.assertIn('READY', json.dumps(response_body))
        elif case in {'sse_error_event', 'sse_error_json_chunk'}:
            self.assertEqual(response_status, 500)
            self.assertEqual(len(entries), 1)
            self.assertNotEqual(event['temporary_transport_status'], 'retry_blocked')
        else:
            self.assertEqual(case, 'empty_stream')
            self.assertEqual(response_status, 400)
            self.assertEqual([entry['already_attempted'] for entry in entries], [False, True])
            self.assertEqual(event['temporary_transport_status'], 'retry_blocked')
            self.assertEqual(event['temporary_fallback_stream_bytes_yielded'], 0)

    async def test_transport_fixture_drain_continues_without_replaying_bytes(self):
        stream = OneShotStream([b'first', b'remaining'])
        initial = stream.__aiter__()
        self.assertEqual(await anext(initial), b'first')
        self.assertEqual([chunk async for chunk in stream], [b'remaining'])
        self.assertEqual([chunk async for chunk in initial], [])
        self.assertEqual([chunk async for chunk in stream], [])
        await stream.aclose()

    async def test_valid_sse_control(self):
        await self.exercise_case('valid_sse')

    async def test_explicit_sse_error_event(self):
        await self.exercise_case('sse_error_event')

    async def test_sse_error_json_chunk(self):
        await self.exercise_case('sse_error_json_chunk')

    async def test_premature_empty_stream(self):
        await self.exercise_case('empty_stream')
