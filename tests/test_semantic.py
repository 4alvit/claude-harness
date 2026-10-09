"""Semantic snapshots and pagination must preserve scope and revision identity."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('semantic_adapter', ROOT/'semantic/semantic_mcp.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

class FakeBackend:
    calls = []
    def __init__(self, executable, snapshot, state):
        self.snapshot = snapshot
        self.closed = False
    def request(self, method, params):
        self.calls.append((method, params))
        return {'content':[{'type':'text','text':'definition ' * 1000}]}
    def close(self):
        self.closed = True

class SemanticTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.work = self.root/'work'; self.work.mkdir()
        self.out = self.root/'out'; self.out.mkdir()
        subprocess.run(['git','init','-q',str(self.work)], check=True)
        (self.work/'example.py').write_text('def total(a, b):\n    return a+b\n')
        self.session = module.Session(self.work,self.out,sys.executable,FakeBackend)
        self.language = mock.patch.object(module.Session,'language_settings',return_value={})
        self.language.start()
        FakeBackend.calls = []
    def tearDown(self):
        self.session.close(); self.language.stop(); self.tmp.cleanup()
    def test_pages_reuse_same_query_and_snapshot(self):
        first = self.session.call('semantic_definition',{'path':'example.py','symbol':'total','limit':256})
        second = self.session.call('semantic_definition',{'path':'example.py','symbol':'total','limit':256,'offset':first['next_offset']})
        self.assertEqual(first['snapshot_sha256'],second['snapshot_sha256'])
        self.assertEqual(first['query_sha256'],second['query_sha256'])
        self.assertEqual(len(FakeBackend.calls),1)
        self.assertEqual(first['source_line_base'],0)
        self.assertEqual(first['text']+second['text'],('definition '*1000)[:512])
    def test_changed_source_rejects_stale_index(self):
        self.session.call('semantic_outline',{'path':'example.py'})
        (self.work/'example.py').write_text('def different(): pass\n')
        with self.assertRaisesRegex(ValueError,'Source changed'):
            self.session.call('semantic_outline',{'path':'example.py'})
    def test_symlink_not_copied(self):
        (self.root/'secret.py').write_text('private=1')
        (self.work/'leak.py').symlink_to(self.root/'secret.py')
        with self.assertRaises(OSError): module.capture(self.work)
    def test_outside_path_and_arbitrary_tool_refused(self):
        for name,args in [('execute_shell_command',{'path':'example.py'}),('semantic_outline',{'path':'../secret.py'}),('semantic_outline',{'path':'example.py','depth':True})]:
            with self.subTest(name=name,args=args), self.assertRaises(ValueError): self.session.call(name,args)
    def test_project_settings_and_hidden_files_never_copied(self):
        (self.work/'.serena').mkdir(); (self.work/'.serena/project.yml').write_text('activation_command: bad')
        (self.work/'.secret.py').write_text('password=1')
        files,_ = module.capture(self.work)
        self.assertEqual(set(files),{'example.py'})
    def test_budget_and_backend_message_caps(self):
        self.session.used = module.TOTAL_RESPONSE
        with self.assertRaisesRegex(ValueError,'budget exhausted'):
            self.session.call('semantic_outline',{'path':'example.py'})
    def test_cleanup_removes_private_snapshot(self):
        self.session.call('semantic_outline',{'path':'example.py'})
        backend=self.session.backend; location=backend.snapshot
        self.session.close()
        self.assertTrue(backend.closed); self.assertFalse(location.exists())


    def test_git_inventory_does_not_execute_repo_fsmonitor(self):
        monitor = self.root / "monitor"
        marker = self.root / "executed"
        monitor.write_text("#!/bin/sh\ntouch '" + str(marker) + "'\nprintf 'token\\000'\n")
        monitor.chmod(0o700)
        subprocess.run(['git','-C',str(self.work),'config','core.fsmonitor',str(monitor)],check=True)
        self.assertEqual(module.source_files(self.work), ['example.py'])
        self.assertFalse(marker.exists(), "Read-only source inventory executed a repository hook")

    def test_malformed_mcp_parameters_do_not_kill_server(self):
        messages = [
            {'jsonrpc':'2.0','id':1,'method':'tools/call','params':None},
            {'jsonrpc':'2.0','id':2,'method':'ping'},
        ]
        env = dict(os.environ, CLAUDE_HARNESS_WORKDIR=str(self.work), CLAUDE_HARNESS_ARTIFACT_DIR=str(self.out), SERENA_EXECUTABLE=sys.executable)
        result = subprocess.run([sys.executable,str(ROOT/'semantic/semantic_mcp.py'),'mcp'], input='\n'.join(map(json.dumps,messages))+'\n', text=True,capture_output=True,env=env,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertTrue(replies[0]['result']['isError'])
        self.assertEqual(replies[1]['result'],{})

    def test_exhausted_budget_does_not_launch_another_backend(self):
        self.session.used=module.TOTAL_RESPONSE
        with self.assertRaisesRegex(ValueError,'budget exhausted'):
            self.session.call('semantic_outline',{'path':'example.py'})
        self.assertIsNone(self.session.backend)
        self.assertFalse(FakeBackend.calls)
