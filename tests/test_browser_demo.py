"""Exercise independent fixture acceptance without touching a real browser."""
import json
from pathlib import Path
import re
import select
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request

SOURCE = Path(__file__).resolve().parents[1] / 'bin/browser-demo'


class BrowserDemoTests(unittest.TestCase):
    def test_incomplete_request_cannot_outlive_fixture(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'bin').mkdir()
            script = root / 'bin/browser-demo'
            shutil.copy2(SOURCE, script)
            process = subprocess.Popen([sys.executable, '-c',
                "import runpy,sys;runpy.run_path(sys.argv[1])['serve'](lifetime=0.3)", str(script)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                self.assertTrue(select.select([process.stdout], [], [], 5)[0])
                metadata = json.loads(process.stdout.readline())
                address = urllib.parse.urlparse(metadata['url'])
                with socket.create_connection((address.hostname, address.port), timeout=1) as connection:
                    connection.sendall(b'GET / HTTP/1.1\r\nHost: ')
                    self.assertEqual(process.wait(timeout=2), 0)
                self.assertFalse(Path(metadata['result_path']).exists())
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=5)
                process.stdout.close()
                process.stderr.close()

    def test_acceptance_requires_origin_nonce_and_exact_visible_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / 'bin').mkdir()
            script = root / 'bin/browser-demo'
            shutil.copy2(SOURCE, script)
            process = subprocess.Popen([sys.executable, str(script), '--lifetime', '20'],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                self.assertTrue(select.select([process.stdout], [], [], 5)[0])
                metadata = json.loads(process.stdout.readline())
                url = metadata['url']
                result_path = Path(metadata['result_path'])
                with urllib.request.urlopen(url, timeout=3) as response:
                    page = response.read().decode()
                code = re.search(r'Challenge code: <strong>([A-F0-9]+)</strong>', page)[1]
                nonce = re.search(r'name="nonce" value="([^"]+)"', page)[1]
                self.assertFalse(result_path.exists())

                def submit(values, origin):
                    request = urllib.request.Request(url + 'submit',
                        data=urllib.parse.urlencode(values).encode(), headers={'Origin': origin})
                    with urllib.request.urlopen(request, timeout=3) as response:
                        return json.load(response)

                values = {'nonce': nonce, 'code': code, 'transport': 'igw', 'confirmed': 'yes'}
                with self.assertRaises(urllib.error.HTTPError) as error:
                    submit(values, 'https://unrelated.invalid')
                self.assertEqual(error.exception.code, 403)
                error.exception.close()
                self.assertFalse(result_path.exists())
                with self.assertRaises(urllib.error.HTTPError) as error:
                    submit({**values, 'nonce': 'wrong'}, url.rstrip('/'))
                error.exception.close()
                self.assertFalse(result_path.exists())
                rejected = submit({**values, 'code': 'wrong'}, url.rstrip('/'))
                self.assertFalse(rejected['success'])
                accepted = submit(values, url.rstrip('/'))
                self.assertTrue(accepted['success'])
                self.assertEqual(accepted['attempt'], 2)
                self.assertEqual(accepted['fixture_id'], metadata['fixture_id'])
                self.assertEqual(json.loads(result_path.read_text()), accepted)
                self.assertNotIn(code, result_path.read_text())
            finally:
                process.terminate()
                process.wait(timeout=5)
                process.stdout.close()
                process.stderr.close()
