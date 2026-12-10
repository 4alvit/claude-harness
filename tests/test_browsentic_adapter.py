"""Synthetic process tests; no browser, daemon, provider, or network is used."""
import json
import os
from pathlib import Path
import selectors
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from browsentic import adapter


FAKE = r'''
import json,sys,time
from pathlib import Path
log,mode=sys.argv[1:]
for raw in sys.stdin:
    request=json.loads(raw)
    Path(log).open('a').write(json.dumps(request)+'\n')
    if 'id' not in request: continue
    method=request['method']
    if method=='initialize':
        result={'serverInfo':{'name':'browsentic','version':'1.0.0' if mode=='version' else '0.9.2'}}
        if mode=='bad-init': result={'serverInfo':None}
    elif method=='tools/list':
        names=['browsentic_status','page_getPageInfo','page_extractText','page_navigate','page_clickElement','page_fillInput','page_scrollTo','page_runCode','page_solveCaptcha']
        if mode=='catalog': names.remove('page_fillInput')
        result={'tools':[{'name':name} for name in names]}
        if mode=='bad-catalog': result=[]
    else:
        if mode=='timeout': time.sleep(30)
        result={'content':[{'type':'text','text':json.dumps(request['params'])}], 'isError':mode=='deny'}
        if mode=='big': result['content'][0]['text']='x'*70000
    print(json.dumps({'jsonrpc':'2.0','id':request['id'],'result':result}),flush=True)
'''


class BrowsenticTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.fake = self.root / 'upstream.py'
        self.fake.write_text(FAKE)
        self.log = self.root / 'calls.jsonl'

    def command(self, mode='ok'):
        return [sys.executable, str(self.fake), str(self.log), mode]

    def session(self, mode='ok', timeout=2):
        result = adapter.Session(self.command(mode), timeout=timeout)
        self.addCleanup(result.abort)
        return result

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_offline_check_missing_wrong_and_matching_runtime(self):
        with mock.patch.object(adapter.shutil, 'which', return_value='/node'), \
                mock.patch.object(adapter, 'probe_node', return_value={'node_compatible': True}), \
                mock.patch.object(adapter, 'MCPClient') as spawn:
            self.assertFalse(adapter.readiness(self.root)['compatible'])
            pkg = self.root / 'browsentic/node_modules/browsentic'
            (pkg / 'dist').mkdir(parents=True)
            (pkg / 'dist/cli.js').write_text('')
            (pkg / 'package.json').write_text('{"name":"browsentic","version":"1.0.0"}')
            self.assertFalse(adapter.readiness(self.root)['compatible'])
            (pkg / 'package.json').write_text('{"name":"browsentic","version":"0.9.2"}')
            result = adapter.readiness(self.root)
            self.assertTrue(result['compatible'])
            self.assertFalse(result['browser_verified'])
            self.assertFalse(result['network_used'])
            spawn.assert_not_called()

    def node_binary(self, body):
        path = self.root / 'node'
        path.write_text('#!' + sys.executable + '\n' + body + '\n')
        path.chmod(0o700)
        return str(path)

    def test_node_version_probe_rejects_old_broken_and_invalid_output(self):
        for body, reason in [('print("18.20.0")', 'version_too_old'),
                             ('raise SystemExit(1)', 'failed'),
                             ('print("garbage")', 'invalid_output'),
                             ('print("x" * 10000)', 'invalid_output')]:
            with self.subTest(reason=reason):
                result = adapter.probe_node(self.node_binary(body))
                self.assertFalse(result['node_compatible'])
                self.assertEqual(result['node_check'], reason)
        self.assertFalse(adapter.probe_node(str(self.root / 'absent'))['node_compatible'])

    def test_node_probe_timeout_and_clean_environment(self):
        node = self.node_binary('import time; time.sleep(10)')
        started = time.monotonic()
        self.assertEqual(adapter.probe_node(node, timeout=.1)['node_check'], 'timeout')
        self.assertLess(time.monotonic() - started, 2)
        node = self.node_binary('import os; print("20.19.0" if not any(k in os.environ for k in ["NODE_OPTIONS","NODE_PATH"]) else "bad")')
        with mock.patch.dict(os.environ, {'NODE_OPTIONS': '--require /missing', 'NODE_PATH': '/missing'}):
            result = adapter.probe_node(node)
        self.assertTrue(result['node_compatible'])
        self.assertEqual(result['node_version'], '20.19.0')

    def test_readiness_requires_compatible_node_even_with_installed_package(self):
        package = self.root / 'browsentic/node_modules/browsentic'
        (package / 'dist').mkdir(parents=True)
        (package / 'dist/cli.js').write_text('')
        (package / 'package.json').write_text('{"name":"browsentic","version":"0.9.2"}')
        for body in ('print("18.20.0")', 'raise SystemExit(1)', 'print("22.0.0")'):
            with mock.patch.object(adapter.shutil, 'which', return_value=self.node_binary(body)):
                result = adapter.readiness(self.root)
            self.assertEqual(result['compatible'], body == 'print("22.0.0")')
            self.assertFalse(result['network_used'])
            self.assertFalse(result['browser_verified'])

    def test_offline_check_rejects_fifo_and_symlink_metadata(self):
        pkg = self.root / 'browsentic/node_modules/browsentic'
        pkg.mkdir(parents=True)
        metadata = pkg / 'package.json'
        os.mkfifo(metadata)
        start = time.monotonic()
        self.assertFalse(adapter.readiness(self.root)['compatible'])
        self.assertLess(time.monotonic() - start, 1)
        metadata.unlink()
        original = self.root / 'original.json'
        original.write_text('{"name":"browsentic","version":"0.9.2"}')
        metadata.symlink_to(original)
        self.assertFalse(adapter.readiness(self.root)['compatible'])

    def test_unknown_tool_and_unsafe_argument_variants_never_spawn(self):
        session = self.session()
        for name, args in [('page_runCode', {}), ('page_solveCaptcha', {}),
                           ('page_fillInput', {'target': {'selector': '#a'}, 'value': 'x', 'pressEnter': True}),
                           ('page_extractText', {'format': 'html'}),
                           ('page_navigate', {'url': 'file:///tmp/a'}),
                           ('page_navigate', {'url': 'https://user:pass@example.com'}),
                           ('page_getPageInfo', {'maxPerKind': True}),
                           ('page_clickElement', {'target': {'nth': 0}}),
                           ('page_fillInput', {'target': {'selector': '#a'}, 'value': '⟦password:abc@site⟧'})]:
            with self.subTest(name=name, args=args):
                self.assertTrue(session.call(name, args)['isError'])
        self.assertEqual(self.calls(), [])

    def test_calls_get_bounded_arguments_and_no_added_tools(self):
        session = self.session()
        self.assertFalse(session.call('page_getPageInfo', {}).get('isError'))
        self.assertFalse(session.call('page_extractText', {}).get('isError'))
        self.assertFalse(session.call('page_fillInput', {'target': {'selector': '#name'}, 'value': 'test'}).get('isError'))
        self.assertFalse(session.call('page_scrollTo', {'direction': 'down'}).get('isError'))
        args = [x['params']['arguments'] for x in self.calls() if x['method'] == 'tools/call']
        self.assertEqual(args[0], {'maxPerKind': 20, 'geometry': False})
        self.assertEqual(args[1], {'maxLength': 8000, 'format': 'text'})
        self.assertFalse(args[2]['pressEnter'])
        self.assertEqual(args[3]['behavior'], 'instant')

    def test_upstream_refusal_remains_error_without_retry(self):
        session = self.session('deny')
        result = session.call('page_clickElement', {'target': {'selector': '#submit'}})
        self.assertTrue(result['isError'])
        self.assertFalse(session.invalid)
        self.assertEqual(len([x for x in self.calls() if x['method'] == 'tools/call']), 1)

    def test_version_or_catalog_mismatch_never_dispatches_action(self):
        for mode in ('version', 'catalog', 'bad-init', 'bad-catalog'):
            with self.subTest(mode=mode):
                self.log.unlink(missing_ok=True)
                session = self.session(mode)
                result = session.call('page_clickElement', {'target': {'selector': '#a'}})
                self.assertTrue(result['isError'])
                self.assertFalse(json.loads(result['content'][0]['text'])['outcome_uncertain'])
                self.assertTrue(session.invalid)
                self.assertNotIn('tools/call', [x['method'] for x in self.calls()])

    def test_timeout_and_oversize_close_session_without_action_replay(self):
        for mode in ('timeout', 'big'):
            with self.subTest(mode=mode):
                self.log.unlink(missing_ok=True)
                session = self.session(mode, timeout=5)
                # Startup has its own budget; uncertainty is tested after action dispatch.
                session._connect().timeout = .15
                start = time.monotonic()
                result = session.call('page_clickElement', {'target': {'selector': '#a'}})
                self.assertLess(time.monotonic() - start, 5)
                self.assertTrue(json.loads(result['content'][0]['text'])['outcome_uncertain'])
                self.assertTrue(session.invalid)
                self.assertTrue(session.call('page_clickElement', {'target': {'selector': '#a'}})['isError'])
                self.assertEqual(len([x for x in self.calls() if x['method'] == 'tools/call']), 1)
                self.assertIsNotNone(session.client.process.poll())

    def test_total_context_budget_stops_before_another_call(self):
        session = self.session()
        session.total = adapter.TOTAL_RESULTS - adapter.MAX_RESULT + 1
        result = session.call('browsentic_status', {})
        self.assertTrue(result['isError'])
        self.assertEqual(self.calls(), [])

    def test_upstream_launcher_cannot_inherit_an_agent_run_identity(self):
        with mock.patch.dict(os.environ, {'BROWSENTIC_AGENT_RUN': 'side-panel-session',
                                          'BROWSENTIC_RESULT_BYTES': '99999999',
                                          'NODE_OPTIONS': '--require /unrelated/file',
                                          'NODE_PATH': '/unrelated/modules', 'LANG': 'en_US.UTF-8'}), \
                mock.patch.object(adapter, 'readiness', return_value={'compatible': True}), \
                mock.patch.object(adapter.shutil, 'which', return_value='/usr/local/bin/node'), \
                mock.patch.object(adapter.os, 'execve', side_effect=RuntimeError('captured')) as execute:
            with self.assertRaisesRegex(RuntimeError, 'captured'):
                adapter.main(['_upstream'])
        executable, command, environment = execute.call_args.args
        self.assertEqual(executable, '/usr/local/bin/node')
        self.assertEqual(command[-1], 'mcp')
        self.assertFalse(any(key.startswith('BROWSENTIC_') for key in environment))
        self.assertNotIn('NODE_OPTIONS', environment)
        self.assertNotIn('NODE_PATH', environment)
        self.assertEqual(environment['LANG'], 'en_US.UTF-8')

    def server(self, mode='ok'):
        source = 'import sys; from browsentic.adapter import Session,serve; serve(Session(sys.argv[1:],timeout=1))'
        process = subprocess.Popen([sys.executable, '-c', source, *self.command(mode)],
                                   cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: process.poll() is None and process.kill())
        return process

    def send(self, process, method, params=None, identifier=1):
        value = {'jsonrpc': '2.0', 'method': method, 'params': params or {}}
        if identifier is not None:
            value['id'] = identifier
        process.stdin.write(json.dumps(value).encode() + b'\n')
        process.stdin.flush()

    def receive(self, process):
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            self.assertTrue(selector.select(5), 'Timed out waiting for adapter response')
        return json.loads(process.stdout.readline())

    def finish(self, process):
        process.stdin.close()
        process.wait(timeout=6)
        self.assertEqual(process.returncode, 0, process.stderr.read().decode())
        process.stdout.close()
        process.stderr.close()

    def test_stdio_catalog_is_small_offline_and_resources_are_not_forwarded(self):
        process = self.server()
        self.send(process, 'initialize')
        self.assertEqual(self.receive(process)['result']['capabilities'], {'tools': {}})
        self.send(process, 'tools/list')
        names = [x['name'] for x in self.receive(process)['result']['tools']]
        self.assertEqual(names, list(adapter.TOOL_NAMES))
        self.send(process, 'resources/list')
        self.assertEqual(self.receive(process)['result'], {'resources': []})
        self.send(process, 'resources/read', {'uri': 'browsentic://page/current'})
        self.assertEqual(self.receive(process)['error']['code'], -32601)
        self.assertEqual(self.calls(), [])
        self.finish(process)

    def test_stdio_cancellation_invalidates_pending_call(self):
        process = self.server('timeout')
        self.send(process, 'tools/call', {'name': 'page_clickElement', 'arguments': {'target': {'selector': '#x'}}}, 7)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not any(x['method'] == 'tools/call' for x in self.calls()):
            time.sleep(.02)
        self.send(process, 'notifications/cancelled', {'requestId': 7}, None)
        result = self.receive(process)
        self.assertEqual(result['id'], 7)
        self.assertTrue(result['result']['isError'])
        self.assertTrue(json.loads(result['result']['content'][0]['text'])['outcome_uncertain'])
        self.send(process, 'tools/call', {'name': 'browsentic_status', 'arguments': {}}, 8)
        self.assertTrue(self.receive(process)['result']['isError'])
        self.assertEqual(len([x for x in self.calls() if x['method'] == 'tools/call']), 1)
        self.finish(process)


if __name__ == '__main__':
    unittest.main()
