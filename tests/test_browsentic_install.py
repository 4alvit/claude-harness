"""Optional installation is direct, pinned, bounded and never starts the browser."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
INSTALL = runpy.run_path(str(ROOT / 'bin/setup-browsentic'))


class BrowsenticInstallTests(unittest.TestCase):
    def test_direct_environment_does_not_edit_parent_or_inherit_proxy(self):
        source = {'HTTP_PROXY': 'http://fixture.invalid:9', 'https_proxy': 'http://fixture.invalid:9',
                  'ALL_PROXY': 'socks5://fixture.invalid:9', 'NPM_CONFIG_HTTPS_PROXY': 'http://fixture.invalid:9',
                  'NO_PROXY': 'example.invalid', 'NODE_OPTIONS': '--require=/untrusted',
                  'NODE_PATH': '/untrusted', 'PATH': '/fixture', 'KEEP': 'present'}
        with mock.patch.dict(os.environ, source, clear=True):
            value = INSTALL['direct_environment']()
            self.assertEqual(dict(os.environ), source)
        self.assertEqual(value['NO_PROXY'], '*')
        self.assertEqual(value['no_proxy'], '*')
        self.assertEqual(value['npm_config_registry'], INSTALL['REGISTRY'])
        self.assertEqual(value['KEEP'], 'present')
        self.assertNotIn('NODE_OPTIONS', value)
        self.assertNotIn('NODE_PATH', value)
        self.assertFalse(any('fixture.invalid:9' == item for item in value.values()))
        self.assertFalse(any(key.lower() in {'http_proxy', 'https_proxy', 'all_proxy'} for key in value))

    def test_plan_does_not_run_node_or_npm(self):
        with mock.patch.object(subprocess, 'run') as run, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(INSTALL['main'](['--plan']), 0)
        run.assert_not_called()
        value = json.loads(out.getvalue())
        self.assertFalse(value['starts_bridge'])
        self.assertFalse(value['pairs_browser'])
        self.assertIn('--ignore-scripts', value['command'])
        self.assertIn('--proxy=direct', value['command'])

    def test_install_uses_lock_and_only_checks_local_adapter(self):
        with mock.patch.object(INSTALL['shutil'], 'which', side_effect=lambda name: '/tools/' + name), \
             mock.patch.object(subprocess, 'run') as run, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(INSTALL['main']([]), 0)
        self.assertEqual(len(run.call_args_list), 3)
        node, npm, check = run.call_args_list
        self.assertEqual(node.args[0][0], '/tools/node')
        self.assertEqual(npm.args[0][:2], ['/tools/npm', 'ci'])
        self.assertIn('--ignore-scripts', npm.args[0])
        self.assertIn('--fetch-retries=0', npm.args[0])
        self.assertEqual(npm.kwargs['cwd'], ROOT / 'browsentic')
        self.assertEqual(npm.kwargs['timeout'], 180)
        self.assertEqual(check.args[0][-2:], [str(ROOT / 'bin/browsentic'), 'check'])

    def test_missing_lock_does_not_install(self):
        main = INSTALL['main']
        with tempfile.TemporaryDirectory() as temporary, \
             mock.patch.dict(main.__globals__, {'RUNTIME': Path(temporary)}), \
             mock.patch.object(INSTALL['shutil'], 'which', return_value='/tools/node'), \
             mock.patch.object(subprocess, 'run') as run, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main([])
        self.assertEqual(run.call_count, 1)

    def test_npm_failure_prevents_check_and_browser_start(self):
        with mock.patch.object(INSTALL['shutil'], 'which', side_effect=lambda name: '/tools/' + name), \
             mock.patch.object(subprocess, 'run', side_effect=[None, subprocess.CalledProcessError(1, ['npm'])]) as run, \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(INSTALL['main']([]), 1)
        self.assertEqual(run.call_count, 2)

    def test_checked_in_lock_has_one_exact_optional_dependency(self):
        package = json.loads((ROOT / 'browsentic/package.json').read_text())
        lock = json.loads((ROOT / 'browsentic/package-lock.json').read_text())
        self.assertEqual(package['dependencies'], {'browsentic': '0.9.2'})
        self.assertEqual(set(lock['packages']), {'', 'node_modules/browsentic'})
        pinned = lock['packages']['node_modules/browsentic']
        self.assertEqual(pinned['version'], '0.9.2')
        self.assertEqual(lock['lockfileVersion'], 3)
        self.assertEqual(lock['packages']['']['dependencies'], package['dependencies'])
        self.assertEqual(pinned['integrity'], 'sha512-H/fh4CHpwe1HiaTu1cxbTkGHp5Wqobs2AXMvpvCZ6m+guCmi6WzhAjSwpRMDXwtSKWDEfo3V4foWYTFtYfss3A==')
        source = json.loads((ROOT / 'browsentic/source.json').read_text())
        self.assertEqual(source['version'], '0.9.2')
        self.assertEqual(source['integrity'], pinned['integrity'])
        self.assertEqual(source['commit'], '9c0892a457e86cf2a5c3d1f4a8eea7eeb0900632')
        self.assertEqual(pinned['resolved'], 'https://registry.npmjs.org/browsentic/-/browsentic-0.9.2.tgz')


if __name__ == '__main__':
    unittest.main()
