"""Opt-in real Serena/LSP acceptance against a tiny synthetic project."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from test_semantic import module

@unittest.skipUnless(os.environ.get('HARNESS_TEST_SERENA') == '1', 'Set HARNESS_TEST_SERENA=1 with reviewed Serena and three language servers installed')
class LiveSemanticTests(unittest.TestCase):
    def test_python_go_typescript_definitions_and_references(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve(); work=root/'work'; out=root/'out'
            work.mkdir(); out.mkdir()
            subprocess.run(['git','init','-q',str(work)],check=True)
            files={
                'maths.py':'def total(a, b):\n    return a+b\n\ndef example():\n    return total(2,3)\n',
                'maths.go':'package fixture\nfunc Total(a,b int) int { return a+b }\nfunc Example() int { return Total(2,3) }\n',
                'maths.ts':'export function total(a:number,b:number) { return a+b; }\nexport function example() { return total(2,3); }\n',
                'go.mod':'module example.com/fixture\n\ngo 1.21\n',
            }
            for name,content in files.items(): (work/name).write_text(content)
            session=module.Session(work,out,os.environ['SERENA_EXECUTABLE'])
            try:
                fingerprints=set()
                for path,symbol in [('maths.py','total'),('maths.go','Total'),('maths.ts','total')]:
                    outline=session.call('semantic_outline',{'path':path})
                    definition=session.call('semantic_definition',{'path':path,'symbol':symbol,'include_body':True})
                    references=session.call('semantic_references',{'path':path,'symbol':symbol})
                    for result in [outline,definition,references]:
                        fingerprints.add(result['snapshot_sha256'])
                        self.assertIsNone(result['next_offset'])
                        self.assertFalse(result['backend_truncated'])
                    self.assertIn(symbol,outline['text'])
                    self.assertIn('return a',definition['text'])
                    self.assertIn(symbol+'(2',references['text'])
                self.assertEqual(len(fingerprints),1)
                self.assertEqual({name:(work/name).read_text() for name in files},files)
            finally: session.close()
            self.assertEqual(list(out.iterdir()),[])
