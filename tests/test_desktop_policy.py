"""Policy/stdio tests use a fake native MCP server and never touch the desktop."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import selectors
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('desktop_policy', ROOT / 'bin/desktop_policy.py')
POLICY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(POLICY)


def tool(tool_name, **properties):
    return {'name': tool_name, 'description': 'Native ' + tool_name,
            'inputSchema': {'type': 'object', 'additionalProperties': False, 'properties': properties}}


TOOLS = [
    tool('app', action={'type': 'string', 'enum': ['list', 'launch', 'focus', 'quit', 'relaunch']},
         name={'type': 'string'}, bundleId={'type': 'string'}, wait={'type': 'number'},
         foreground={'type': 'boolean'}, all={'type': 'boolean'}, force={'type': 'boolean'},
         **{'except': {'type': 'string'}}),
    tool('window', action={'type': 'string', 'enum': ['list', 'close', 'focus']}),
    tool('menu', action={'type': 'string', 'enum': ['list', 'click']}),
    tool('dialog', action={'type': 'string', 'enum': ['list', 'input', 'click', 'dismiss']}),
    tool('see', path={'type': 'string'}, web_focus={'type': 'boolean'}),
    tool('image', path={'type': 'string'}, capture_focus={'type': 'string', 'enum': ['background', 'foreground']}),
    tool('inspect_ui', web_focus={'type': 'boolean'}),
    tool('sleep', duration={'type': 'integer'}), tool('permissions'), tool('click'), tool('shell'),
    tool('clipboard', action={'type': 'string', 'enum': ['get', 'set', 'clear', 'save', 'restore']},
         prefer={'type': 'string'}, text={'type': 'string'}, alsoText={'type': 'string'},
         data_base64={'type': 'string'}, file_path={'type': 'string'}, outputPath={'type': 'string'},
         slot={'type': 'string'}, uti={'type': 'string'}, allowLarge={'type': 'boolean'}),
    tool('verify_state'),
    tool('space', action={'type': 'string', 'enum': ['list', 'switch', 'move-window']}, foreground={'type': 'boolean'}),
    tool('dock', action={'type': 'string', 'enum': ['list', 'launch', 'right-click', 'hide', 'show']}),
    tool('paste', text={'type': 'string'}, app={'type': 'string'}, pid={'type': 'integer'},
         window_id={'type': 'integer'}, filePath={'type': 'string'}, dataBase64={'type': 'string'}),
]

NATIVE = r'''#!/usr/bin/env python3
import json, pathlib, sys
pathlib.Path("native-args.json").write_text(json.dumps(sys.argv[1:]))
if pathlib.Path("crash").exists():
    sys.exit(7)
for line in sys.stdin:
    with pathlib.Path("dispatched.jsonl").open("a") as out:
        out.write(line)
    request = json.loads(line)
    if "id" not in request:
        continue
    result = {"content": [{"type": "text", "text": "native accepted"}]}
    if request["method"] == "tools/list":
        result = {"tools": json.loads(pathlib.Path("native-tools.json").read_text())}
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
'''


class PolicyTests(unittest.TestCase):
    def test_observe_denies_mutation_dispatch_and_focus(self):
        cases = [('app', {'action': 'launch'}), ('window', {'action': 'close'}),
                 ('menu', {'action': 'click'}), ('dialog', {'action': 'input'}),
                 ('see', {'web_focus': True}), ('inspect_ui', {'web_focus': True}),
                 ('image', {'capture_focus': 'foreground'}), ('click', {}), ('action', {})]
        for name, args in cases:
            with self.subTest(name=name, args=args):
                self.assertIsNotNone(POLICY.reject('observe', name, args))
        for name in ('app', 'window', 'menu', 'dialog'):
            self.assertIsNone(POLICY.reject('observe', name, {'action': 'list'}))

    def test_desktop_still_denies_external_tools_and_unsafe_lifecycle(self):
        for name in ('shell', 'agent', 'browser', 'clipboard', 'paste', 'analyze'):
            self.assertIsNotNone(POLICY.reject('desktop', name, {}))
        for args in ({'action': 'quit'}, {'action': 'relaunch'}, {'action': 'list', 'all': True}, {'action': 'list', 'force': True}):
            self.assertIsNotNone(POLICY.reject('desktop', 'app', args))
        self.assertIsNone(POLICY.reject('desktop', 'app', {'action': 'launch'}))
        self.assertIsNone(POLICY.reject('desktop', 'click', {'on': 'fresh-element', 'foreground': True}))

    def test_extended_observation_and_bounded_paste(self):
        for profile in ('observe', 'desktop'):
            self.assertIsNone(POLICY.reject(profile, 'verify_state', {'app': 'Demo', 'predicates': []}))
            for name in ('space', 'dock'):
                self.assertIsNone(POLICY.reject(profile, name, {'action': 'list'}))
        for name, action in [('space', 'switch'), ('space', 'move-window'), ('dock', 'launch'), ('dock', 'hide')]:
            self.assertIsNotNone(POLICY.reject('observe', name, {'action': action}))
            self.assertIsNone(POLICY.reject('desktop', name, {'action': action}))
        self.assertIsNotNone(POLICY.reject('desktop', 'dock', {'action': 'right-click'}))
        valid = {'text': 'local text', 'app': 'Demo', 'window_id': 12}
        self.assertIsNone(POLICY.reject('desktop', 'paste', valid))
        self.assertIsNotNone(POLICY.reject('observe', 'paste', valid))
        for change in ({'filePath': '/private/file'}, {'text': None}, {'window_id': True},
                       {'window_id': 0}, {'pid': 100}, {'app': ''}, {'text': 'x' * 100001}):
            self.assertIsNotNone(POLICY.reject('desktop', 'paste', {**valid, **change}))
        self.assertIsNotNone(POLICY.reject('desktop', 'paste', {'app': 'Demo', 'window_id': 12}))

    def test_graceful_lifecycle_requires_exact_explicit_target(self):
        for target in ('Harness Demo', 'com.example.harness-demo', 'PID:123'):
            quit_args = {'action': 'quit', 'name': target}
            relaunch_args = {'action': 'relaunch', 'name': target, 'foreground': True, 'wait': 0.5}
            self.assertIsNone(POLICY.reject('desktop', 'app', quit_args))
            self.assertIsNone(POLICY.reject('desktop', 'app', relaunch_args))
            self.assertIsNotNone(POLICY.reject('observe', 'app', quit_args))
            self.assertIsNotNone(POLICY.reject('observe', 'app', relaunch_args))
        for target in ('', ' ', 'all', 'Any', 'frontmost', 'active', 'current', 'focused',
                       'foreground', 'latest', 'Demo*', '/Applications/Demo.app', ' Demo',
                       'Demo\nApp', 123, '123', 'PID:0', 'PID:-1', 'pid:12', 'PID:2147483648'):
            with self.subTest(target=target):
                self.assertIsNotNone(POLICY.reject('desktop', 'app', {'action': 'quit', 'name': target}))
        base = {'action': 'relaunch', 'name': 'Harness Demo', 'foreground': True}
        for changes in ({'all': False}, {'force': False}, {'except': ''}, {'to': 'Finder'},
                        {'bundleId': 'com.example.demo'}, {'openTargets': []}, {'cycle': False},
                        {'newInstance': False}, {'foreground': False}, {'foreground': 1},
                        {'wait': -1}, {'wait': 11}, {'wait': True}, {'wait': float('nan')},
                        {'wait': float('inf')}, {'wait': 10**500}):
            with self.subTest(changes=changes):
                self.assertIsNotNone(POLICY.reject('desktop', 'app', {**base, **changes}))
        self.assertIsNotNone(POLICY.reject('desktop', 'app', {'action': 'relaunch', 'name': 'Harness Demo'}))
        self.assertIsNotNone(POLICY.reject('desktop', 'app', {'action': 'quit', 'name': 'Harness Demo', 'wait': 1}))

    def test_clipboard_only_explicit_plaintext_requests(self):
        for arguments in ({'action': 'get', 'prefer': 'public.utf8-plain-text'},
                          {'action': 'get', 'prefer': 'public.plain-text'},
                          {'action': 'set', 'text': ''}, {'action': 'set', 'text': 'x' * 100000}):
            self.assertIsNone(POLICY.reject('desktop', 'clipboard', arguments))
            self.assertIsNotNone(POLICY.reject('observe', 'clipboard', arguments))
        invalid = [{}, {'action': 'get'}, {'action': 'get', 'prefer': 'public.png'},
                   {'action': 'get', 'prefer': []}, {'action': 'set'}, {'action': 'set', 'text': None},
                   {'action': 'set', 'text': 'x' * 100001}, {'action': []}]
        invalid.extend({'action': action} for action in ('save', 'restore', 'clear'))
        for field, value in [('outputPath', '/tmp/clipboard'), ('file_path', '/private/file'),
                             ('data_base64', 'ZmFrZQ=='), ('allowLarge', False), ('uti', 'public.plain-text'),
                             ('alsoText', 'extra'), ('slot', 'saved'), ('text', 'ignored')]:
            invalid.append({'action': 'get', 'prefer': 'public.plain-text', field: value})
        invalid.append({'action': 'set', 'text': 'explicit', 'prefer': 'public.plain-text'})
        for arguments in invalid:
            with self.subTest(arguments=arguments):
                self.assertIsNotNone(POLICY.reject('desktop', 'clipboard', arguments))

    def test_paths_sleep_and_malformed_arguments_fail_closed(self):
        for profile in ('observe', 'desktop'):
            for name in ('see', 'image'):
                self.assertIsNotNone(POLICY.reject(profile, name, {'path': '/tmp/custom'}))
            for duration in (-1, 10001, True, '100', 0.5, None):
                self.assertIsNotNone(POLICY.reject(profile, 'sleep', {'duration': duration}))
            self.assertIsNone(POLICY.reject(profile, 'sleep', {'duration': 10000}))
            self.assertIsNotNone(POLICY.reject(profile, 'permissions', {'action': 'grant'}))
            self.assertIsNotNone(POLICY.reject(profile, [], {}))
            self.assertIsNotNone(POLICY.reject(profile, 'permissions', None))
        self.assertIsNotNone(POLICY.reject('typo', 'click', {}))
        for action in (None, [], {}):
            for name in ('app', 'dock'):
                self.assertIsNotNone(POLICY.reject('desktop', name, {'action': action}))

    def test_catalog_is_narrowed_without_mutating_native_schemas(self):
        original = copy.deepcopy(TOOLS)
        observe = {item['name']: item for item in POLICY.catalog('observe', TOOLS)}
        desktop = {item['name']: item for item in POLICY.catalog('desktop', TOOLS)}
        self.assertEqual(TOOLS, original)
        self.assertNotIn('click', observe)
        self.assertIn('click', desktop)
        self.assertNotIn('shell', desktop)
        self.assertNotIn('clipboard', observe)
        self.assertIn('clipboard', desktop)
        for name in ('app', 'window', 'menu', 'dialog', 'space', 'dock'):
            self.assertEqual(observe[name]['inputSchema']['properties']['action']['enum'], ['list'])
        self.assertEqual(desktop['app']['inputSchema']['properties']['action']['enum'], ['list', 'launch', 'focus', 'quit', 'relaunch'])
        for field in ('all', 'force', 'except'):
            self.assertNotIn(field, desktop['app']['inputSchema']['properties'])
        self.assertEqual(desktop['app']['inputSchema']['properties']['wait']['maximum'], 10)
        clipboard = desktop['clipboard']['inputSchema']
        self.assertEqual(set(clipboard['properties']), {'action', 'prefer', 'text'})
        self.assertEqual(clipboard['properties']['action']['enum'], ['get', 'set'])
        self.assertEqual(clipboard['properties']['prefer']['enum'], list(POLICY.PLAINTEXT_UTIS))
        self.assertEqual(clipboard['properties']['text']['maxLength'], 100000)
        for schema in (observe, desktop):
            self.assertNotIn('path', schema['see']['inputSchema']['properties'])
            self.assertNotIn('path', schema['image']['inputSchema']['properties'])
            self.assertFalse(schema['see']['inputSchema']['additionalProperties'])
        self.assertEqual(observe['image']['inputSchema']['properties']['capture_focus']['enum'], ['background'])
        self.assertNotIn('paste', observe)
        self.assertNotIn('filePath', desktop['paste']['inputSchema']['properties'])
        self.assertEqual(desktop['paste']['inputSchema']['required'], ['text', 'window_id'])
        self.assertEqual(POLICY.catalog('typo', TOOLS), [])


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve()
        (self.root / 'bin').mkdir()
        (self.root / '.state').mkdir()
        for name in ('desktop-mcp', 'desktop_policy.py'):
            shutil.copy2(ROOT / 'bin' / name, self.root / 'bin' / name)
        self.native = self.root / 'native'
        self.native.write_text(NATIVE)
        self.native.chmod(0o700)
        (self.root / '.state/peekaboo.json').write_text(json.dumps({'binary': str(self.native)}))
        (self.root / 'native-tools.json').write_text(json.dumps(TOOLS))

    def tearDown(self):
        self.temporary.cleanup()

    def command(self, profile='observe'):
        return [sys.executable, str(self.root / 'bin/desktop-mcp'), '--profile', profile]

    def exchange(self, messages, profile='observe'):
        data = ''.join(json.dumps(message) + '\n' for message in messages)
        command = self.command(profile)
        deadline = time.monotonic() + 8
        received = bytearray()
        with subprocess.Popen(command, cwd=self.root, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            try:
                process.stdin.write(data.encode())
                process.stdin.flush()
                # These fixtures return one reply per input. Closing stdin
                # before replies arrive would test the separate EOF grace
                # period instead of the requested policy behavior.
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    while received.count(b'\n') < len(messages):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            raise subprocess.TimeoutExpired(command, 8)
                        chunk = os.read(process.stdout.fileno(), 65536)
                        if not chunk:
                            break
                        received.extend(chunk)
                process.stdin.close()
                process.stdin = None
                stdout, stderr = process.communicate(timeout=max(0, deadline - time.monotonic()))
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.communicate(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.communicate(timeout=1)
        self.assertEqual(process.returncode, 0, stderr.decode(errors='replace'))
        output = [json.loads(line) for line in (received + stdout).splitlines()]
        self.assertEqual(len(output), len(messages))
        path = self.root / 'dispatched.jsonl'
        dispatched = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return output, dispatched

    def test_slow_native_startup_keeps_client_open_until_reply(self):
        # Deliberately exceed the production EOF grace, within the unchanged
        # exchange deadline. Native startup must not start that grace period.
        self.native.write_text(NATIVE.replace('import json, pathlib, sys',
            'import json, pathlib, sys\nimport time\ntime.sleep(3.25)'))
        output, dispatched = self.exchange([{'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}])
        self.assertEqual([message['id'] for message in output], [1])
        self.assertEqual([message['id'] for message in dispatched], [1])

    def test_denied_calls_never_reach_native_process(self):
        messages = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'app', 'arguments': {'action': 'launch'}}},
            {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'see', 'arguments': {'web_focus': True}}},
            {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'permissions', 'arguments': {}}},
        ]
        output, dispatched = self.exchange(messages)
        by_id = {message['id']: message for message in output}
        self.assertEqual([message['id'] for message in dispatched], [1, 4])
        self.assertTrue(by_id[2]['result']['isError'])
        self.assertTrue(by_id[3]['result']['isError'])
        catalog = {tool['name']: tool for tool in by_id[1]['result']['tools']}
        self.assertNotIn('click', catalog)
        self.assertEqual(catalog['app']['inputSchema']['properties']['action']['enum'], ['list'])
        self.assertNotIn('--allow-foreground', json.loads((self.root / 'native-args.json').read_text()))

    def test_desktop_uses_foreground_native_schema_and_keeps_filter(self):
        output, dispatched = self.exchange([
            {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'click', 'arguments': {'on': 'fresh'}}},
        ], 'desktop')
        self.assertEqual(len(dispatched), 2)
        catalog = {tool['name']: tool for tool in output[0]['result']['tools']}
        self.assertIn('click', catalog)
        self.assertIn('focus', catalog['app']['inputSchema']['properties']['action']['enum'])
        self.assertNotIn('shell', catalog)
        self.assertIn('--allow-foreground', json.loads((self.root / 'native-args.json').read_text()))

    def test_malformed_requests_do_not_crash_or_dispatch(self):
        output, dispatched = self.exchange([
            [], {'jsonrpc': '2.0', 'id': [], 'method': 'tools/list'},
            {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': None},
            {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': []}},
            {'jsonrpc': '2.0', 'id': 5, 'method': 'resources/read'},
            {'jsonrpc': '2.0', 'id': 6, 'method': 'ping'},
        ])
        self.assertEqual([message['id'] for message in dispatched], [6])
        self.assertEqual(len(output), 6)

    def test_invalid_clipboard_and_lifecycle_never_dispatch(self):
        calls = [('clipboard', {'action': 'get'}), ('clipboard', {'action': 'clear'}),
                 ('clipboard', {'action': 'get', 'prefer': 'public.plain-text', 'outputPath': '/tmp/no'}),
                 ('clipboard', {'action': 'set', 'text': 'x', 'file_path': '/tmp/no'}),
                 ('app', {'action': 'quit', 'name': 'all'}),
                 ('app', {'action': 'quit', 'name': 'Harness Demo', 'force': False}),
                 ('app', {'action': 'relaunch', 'name': 'Harness Demo'}), ('app', {'action': []}),
                 ('clipboard', {'action': 'get', 'prefer': 'public.plain-text'}),
                 ('clipboard', {'action': 'set', 'text': 'test fixture'}),
                 ('app', {'action': 'quit', 'name': 'Harness Demo'}),
                 ('app', {'action': 'relaunch', 'name': 'PID:123', 'foreground': True})]
        output, dispatched = self.exchange([
            {'jsonrpc': '2.0', 'id': index, 'method': 'tools/call',
             'params': {'name': name, 'arguments': arguments}}
            for index, (name, arguments) in enumerate(calls)
        ], 'desktop')
        self.assertEqual([item['id'] for item in dispatched], [8, 9, 10, 11])
        replies = {item['id']: item for item in output}
        self.assertTrue(all(replies[index]['result']['isError'] for index in range(8)))
        self.assertTrue(replies[8]['result']['content'][-1]['text'].startswith('HARNESS_CLIPBOARD_OUTPUT'))

    def test_native_crash_exits_while_client_stdin_is_still_open(self):
        (self.root / 'crash').touch()
        process = subprocess.Popen(self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, cwd=self.root)
        try:
            self.assertEqual(process.wait(timeout=5), 7)
        finally:
            if process.poll() is None:
                process.kill()
            process.communicate(timeout=3)


if __name__ == '__main__':
    unittest.main()
