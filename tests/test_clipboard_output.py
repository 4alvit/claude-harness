"""Clipboard fixtures never read or modify the real macOS clipboard."""
import copy
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bin'))
try:
    PROXY = runpy.run_path(str(ROOT / 'bin/desktop-mcp'))
finally:
    sys.path.pop(0)

NATIVE = r'''#!/usr/bin/env python3
import json, pathlib, sys
requests = []
for line in sys.stdin:
    request = json.loads(line)
    requests.append(request)
    with pathlib.Path('dispatched.jsonl').open('a') as log:
        log.write(line)
fixtures = json.loads(pathlib.Path('responses.json').read_text())
for request in reversed(requests):
    params = request.get('params', {})
    key = params.get('name', '') + ':' + params.get('arguments', {}).get('action', '')
    response = fixtures.get(key, {'result': {'content': [{'type': 'text', 'text': 'accepted'}]}})
    print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], **response}), flush=True)
'''


def call(identifier, name, **arguments):
    return {'jsonrpc': '2.0', 'id': identifier, 'method': 'tools/call',
            'params': {'name': name, 'arguments': arguments}}


class ClipboardOutputTests(unittest.TestCase):
    def test_text_limit_strips_alternate_payloads_and_keeps_receipt(self):
        original = {'isError': True, 'content': [
            {'type': 'text', 'text': 'a' * 22000, '_meta': {'private': 'HIDDEN_PAYLOAD'}},
            {'type': 'image', 'mimeType': 'image/png', 'data': 'BINARY_PAYLOAD'},
            {'type': 'resource', 'resource': {'uri': 'file:///private', 'text': 'HIDDEN_PAYLOAD'}},
            {'type': 'text', 'text': '😀' * 22000, 'annotations': {'hidden': 'HIDDEN_PAYLOAD'}},
            {'type': 'text', 'text': None}, 'HIDDEN_PAYLOAD'],
            'structuredContent': {'raw': 'HIDDEN_PAYLOAD'}, 'extra': 'HIDDEN_PAYLOAD',
            '_meta': {'mutation_dispatched': False, 'retry_safe': True, 'state': 'not_dispatched',
                      'effect': 'HIDDEN_PAYLOAD', 'payload': 'HIDDEN_PAYLOAD'}}
        before = copy.deepcopy(original)
        output = PROXY['clipboard_text_result'](original)
        text = ''.join(item['text'] for item in output['content'])
        self.assertLessEqual(len(text), PROXY['CLIPBOARD_TEXT_LIMIT'])
        self.assertTrue(output['isError'])
        self.assertNotIn('HIDDEN_PAYLOAD', json.dumps(output))
        self.assertNotIn('BINARY_PAYLOAD', json.dumps(output))
        self.assertTrue(all(set(item) == {'type', 'text'} for item in output['content']))
        self.assertIn('HARNESS_ACTION_RECEIPT', text)
        self.assertIn('HARNESS_CLIPBOARD_OUTPUT', text)
        self.assertEqual(output['_meta']['effect'], 'unknown')
        stats = output['_meta']['harness_clipboard']
        self.assertTrue(stats['text_truncated'])
        self.assertTrue(stats['structured_content_omitted'])
        self.assertEqual(stats['original_text_chars'], 44000)
        self.assertEqual(stats['omitted_non_text_blocks'], 4)
        self.assertEqual(original, before)

    def test_short_text_is_complete_and_native_error_flag_is_preserved(self):
        for is_error in (False, True):
            output = PROXY['clipboard_text_result']({'isError': is_error, 'content': [
                {'type': 'text', 'text': 'literal base64-looking text: YWJj'}]})
            self.assertEqual(output['content'][0]['text'], 'literal base64-looking text: YWJj')
            self.assertEqual(output['isError'], is_error)
            self.assertFalse(output['_meta']['harness_clipboard']['text_truncated'])

    def test_malformed_native_content_is_not_forwarded(self):
        for result in (None, [], {'content': 'HIDDEN_PAYLOAD'}, {'structuredContent': 'HIDDEN_PAYLOAD'}):
            output = PROXY['clipboard_text_result'](result)
            self.assertTrue(output['isError'])
            self.assertNotIn('HIDDEN_PAYLOAD', json.dumps(output))

    def exchange(self, requests, responses):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'bin').mkdir()
            (root / '.state').mkdir()
            for filename in ('desktop-mcp', 'desktop_policy.py'):
                shutil.copy2(ROOT / 'bin' / filename, root / 'bin' / filename)
            native = root / 'native'
            native.write_text(NATIVE)
            native.chmod(0o700)
            (root / '.state/peekaboo.json').write_text(json.dumps({'binary': str(native)}))
            (root / 'responses.json').write_text(json.dumps(responses))
            process = subprocess.run([sys.executable, str(root / 'bin/desktop-mcp'), '--profile', 'desktop'],
                                     input=''.join(json.dumps(item) + '\n' for item in requests),
                                     text=True, capture_output=True, cwd=root, timeout=8)
            self.assertEqual(process.returncode, 0, process.stderr)
            output = [json.loads(line) for line in process.stdout.splitlines()]
            dispatched = [json.loads(line) for line in (root / 'dispatched.jsonl').read_text().splitlines()]
            return output, dispatched

    def test_out_of_order_responses_filter_only_clipboard_get(self):
        payload = {'isError': False, 'content': [{'type': 'text', 'text': 'x' * 40000},
                   {'type': 'image', 'mimeType': 'image/png', 'data': 'BINARY_PAYLOAD'}],
                   'structuredContent': {'text': 'HIDDEN_PAYLOAD'}}
        output, dispatched = self.exchange([
            call(1, 'clipboard', action='get', prefer='public.plain-text'),
            call(2, 'clipboard', action='set', text='fixture'), call(3, 'see')],
            {key: {'result': payload} for key in ('clipboard:get', 'clipboard:set', 'see:')})
        self.assertEqual([item['id'] for item in output], [3, 2, 1])
        self.assertEqual(len(dispatched), 3)
        replies = {item['id']: item['result'] for item in output}
        self.assertNotIn('BINARY_PAYLOAD', json.dumps(replies[1]))
        self.assertNotIn('structuredContent', replies[1])
        self.assertEqual(replies[2], payload)
        self.assertEqual(replies[3], payload)

    def test_duplicate_id_cannot_replace_clipboard_response_policy(self):
        output, dispatched = self.exchange([
            call(1, 'clipboard', action='get', prefer='public.plain-text'), call(1, 'see')],
            {'clipboard:get': {'result': {'content': [{'type': 'image', 'data': 'BINARY_PAYLOAD'}]}}})
        self.assertEqual(len(dispatched), 1)
        self.assertEqual(len(output), 2)
        self.assertEqual(output[0]['error']['code'], -32600)
        self.assertNotIn('BINARY_PAYLOAD', json.dumps(output))

    def test_initialize_and_ping_ids_cannot_be_reused_for_clipboard_reads(self):
        for method in ('initialize', 'ping'):
            with self.subTest(method=method):
                output, dispatched = self.exchange([
                    {'jsonrpc': '2.0', 'id': 1, 'method': method},
                    call(1, 'clipboard', action='get', prefer='public.plain-text')], {})
                self.assertEqual([item['method'] for item in dispatched], [method])
                self.assertEqual(output[0]['error']['code'], -32600)

    def test_native_clipboard_rpc_errors_omit_data_and_bound_message(self):
        output, _ = self.exchange([call(1, 'clipboard', action='get', prefer='public.plain-text')],
                                 {'clipboard:get': {'error': {'code': -32603, 'message': 'x' * 1000,
                                                              'data': 'HIDDEN_PAYLOAD'}}})
        self.assertEqual(output[0]['error'], {'code': -32603, 'message': 'x' * 512})


if __name__ == '__main__':
    unittest.main()
