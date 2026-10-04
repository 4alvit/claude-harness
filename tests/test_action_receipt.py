"""Action receipts preserve native truth while exposing retry guidance to models."""
import copy
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
LOADER = importlib.machinery.SourceFileLoader('desktop_mcp_receipt_test', str(ROOT / 'bin/desktop-mcp'))
SPEC = importlib.util.spec_from_loader(LOADER.name, LOADER)
MCP = importlib.util.module_from_spec(SPEC)
with mock.patch.object(sys, 'path', [str(ROOT / 'bin'), *sys.path]):
    LOADER.exec_module(MCP)


class ActionReceiptTests(unittest.TestCase):
    def native_result(self, is_error=True):
        return {'isError': is_error,
                'content': [{'type': 'text', 'text': 'Native outcome was not confirmed'},
                            {'type': 'image', 'mimeType': 'image/png', 'data': 'untouched-base64'}],
                '_meta': {'mutation_dispatched': True, 'dispatch_state': 'dispatched',
                          'retry_safe': False, 'requires_fresh_observation': True,
                          'effect': 'unverifiable', 'state': 'dispatched_unverified',
                          'escalation': 'observe_before_retry',
                          'target_identity': {'pid': 12345, 'window_id': 67890},
                          'private_detail': 'secret-value'}}

    def test_dispatched_error_gets_visible_receipt_without_changing_native_result(self):
        native = self.native_result()
        before = copy.deepcopy(native)
        result = MCP.with_action_receipt(native)
        self.assertEqual(native, before)
        self.assertIs(result['isError'], True)
        self.assertIs(result['_meta'], native['_meta'])
        self.assertEqual(result['content'][:-1], native['content'])
        self.assertIs(result['content'][1], native['content'][1])
        text = result['content'][-1]['text']
        receipt = json.loads(text.splitlines()[0].removeprefix('HARNESS_ACTION_RECEIPT '))
        self.assertEqual(set(receipt), set(MCP.RECEIPT_FLAGS) | set(MCP.RECEIPT_STATES))
        self.assertIs(receipt['mutation_dispatched'], True)
        self.assertIs(receipt['retry_safe'], False)
        self.assertIn('Input may already have taken effect', text)
        self.assertIn('observe the target before any retry', text)
        self.assertIn('do not repeat the action', text)
        for private in ('12345', '67890', 'secret-value', 'target_identity', 'private_detail'):
            self.assertNotIn(private, text)

    def test_success_status_and_native_images_are_preserved(self):
        native = self.native_result(is_error=False)
        result = MCP.with_action_receipt(native)
        self.assertIs(result['isError'], False)
        self.assertIs(result['content'][1], native['content'][1])
        self.assertEqual(result['content'][1]['data'], 'untouched-base64')

    def test_unknown_values_do_not_leak_free_text_or_nested_metadata(self):
        native = {'content': [], '_meta': {'state': 'sensitive-user-data', 'effect': {'token': 'secret'},
                                         'dispatch_state': 'window_id_123', 'retry_safe': 'false'}}
        result = MCP.with_action_receipt(native)
        text = result['content'][-1]['text']
        self.assertNotIn('sensitive-user-data', text)
        self.assertNotIn('secret', text)
        self.assertNotIn('window_id_123', text)
        self.assertNotIn('retry_safe', text)
        self.assertIn('"state":"unknown"', text)

    def test_no_action_metadata_is_left_exactly_unchanged(self):
        for native in (None, {}, {'content': [], '_meta': {'target_receipt': {'pid': 1}}},
                       {'content': [], '_meta': None}, {'content': 'invalid', '_meta': {'retry_safe': False}}):
            self.assertIs(MCP.with_action_receipt(native), native)

    def test_no_dispatch_is_not_described_as_a_dispatched_mutation(self):
        result = MCP.with_action_receipt({'content': [], '_meta': {
            'mutation_dispatched': False, 'dispatch_state': 'none', 'effect': 'confirmed',
            'state': 'confirmed_no_change', 'retry_safe': False, 'requires_fresh_observation': False}})
        text = result['content'][-1]['text']
        self.assertIn('"mutation_dispatched":false', text)
        self.assertNotIn('Input may already have taken effect', text)
        self.assertIn('do not repeat', text)

    def test_transport_annotates_only_tracked_tool_call_responses(self):
        native_source = '''#!/usr/bin/env python3
import json, sys
for line in sys.stdin:
    request = json.loads(line)
    result = {"_meta": {"mutation_dispatched": True, "dispatch_state": "dispatched"}}
    if request["method"] == "tools/list":
        result["tools"] = []
    else:
        result.update(isError=True, content=[{"type": "image", "mimeType": "image/png", "data": "same-image"}])
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'bin').mkdir()
            (root / '.state').mkdir()
            for name in ('desktop-mcp', 'desktop_policy.py'):
                shutil.copy2(ROOT / 'bin' / name, root / 'bin' / name)
            native = root / 'native'
            native.write_text(native_source)
            native.chmod(0o700)
            (root / '.state/peekaboo.json').write_text(json.dumps({'binary': str(native)}))
            messages = [
                {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
                {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call',
                 'params': {'name': 'sleep', 'arguments': {'duration': 0}}},
            ]
            process = subprocess.run([sys.executable, str(root / 'bin/desktop-mcp')],
                                     input=''.join(json.dumps(message) + '\n' for message in messages),
                                     capture_output=True, text=True, timeout=6)
            self.assertEqual(process.returncode, 0, process.stderr)
            output = {message['id']: message for message in map(json.loads, process.stdout.splitlines())}
            self.assertNotIn('content', output[1]['result'])
            self.assertEqual(output[1]['result']['tools'], [])
            result = output[2]['result']
            self.assertIs(result['isError'], True)
            self.assertEqual(result['content'][0]['data'], 'same-image')
            self.assertIn('HARNESS_ACTION_RECEIPT', result['content'][1]['text'])


if __name__ == '__main__':
    unittest.main()
