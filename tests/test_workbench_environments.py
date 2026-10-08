"""Offline VM boundary tests; no real VM, network or provider is required."""
from __future__ import annotations

import base64
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from workbench.environments import EnvironmentManager, EnvironmentError, guest_provider, template


def guest_module(name):
    path = Path(__file__).resolve().parents[1] / 'workbench' / 'guest' / (name + '.py')
    spec = importlib.util.spec_from_file_location('test_guest_' + name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EnvironmentsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='wbv-', dir='/tmp')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.manager = EnvironmentManager(self.root / 'e')
        self.manager.limactl = '/test/limactl'
        self.source = self.root / 'repo'
        self.source.mkdir()
        (self.source / 'README.md').write_text('committed\n')
        for args in (['init', '-q'], ['add', '.'], ['-c', 'commit.gpgsign=false',
                '-c', 'user.name=Test', '-c', 'user.email=test@localhost', 'commit', '-qm', 'initial']):
            subprocess.run(['git', '-C', str(self.source), *args], check=True, capture_output=True)

    def reserve(self, name='Example'):
        with patch('workbench.environments.platform.system', return_value='Darwin'), \
             patch('workbench.environments.platform.machine', return_value='arm64'):
            return self.manager.reserve(self.source, name)

    def ready(self):
        row = self.reserve()
        return self.manager._change(row['id'], status='running', provisioned=True)

    def test_template_has_no_host_filesystem_or_credentials(self):
        value = template('aarch64')
        self.assertEqual(value['mounts'], [])
        self.assertFalse(value['ssh']['forwardAgent'])
        self.assertFalse(value['ssh']['loadDotSSHPubKeys'])
        self.assertEqual(value['containerd'], {'system': False, 'user': False})
        self.assertTrue(value['portForwards'][0]['ignore'])
        self.assertFalse(value['propagateProxyEnv'])
        self.assertEqual(value['cpus'], 2)
        self.assertEqual(value['memory'], '2GiB')
        self.assertEqual(value['disk'], '10GiB')
        self.assertTrue(value['images'][0]['digest'].startswith('sha256:'))
        self.assertIn('sha256sum --check', value['provision'][-1]['script'])

    def test_reservation_snapshots_only_committed_files_and_persists(self):
        (self.source / 'README.md').write_text('dirty content')
        (self.source / 'untracked-secret').write_text('do not copy')
        row = self.reserve()
        snapshot = self.manager.root / row['id'] / 'snapshot.tar'
        with tarfile.open(snapshot) as archive:
            self.assertEqual(archive.extractfile('README.md').read(), b'committed\n')
            self.assertEqual(archive.getnames(), ['README.md'])
        self.assertEqual(EnvironmentManager(self.root / 'e').list(), [row])
        self.assertTrue(Path(self.manager.project(row['id'])['path']).is_dir())

    def test_reservation_rejects_symlinks_before_provisioning(self):
        (self.source / 'outside').symlink_to('/etc/passwd')
        subprocess.run(['git', '-C', str(self.source), 'add', '.'], check=True)
        subprocess.run(['git', '-C', str(self.source), '-c', 'commit.gpgsign=false',
            '-c', 'user.name=Test', '-c', 'user.email=test@localhost', 'commit', '-qm', 'link'], check=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            self.reserve()
        self.assertEqual(self.manager.list(), [])

    def test_reservation_limits_total_vm_count(self):
        self.reserve('One'); self.reserve('Two')
        with self.assertRaisesRegex(ValueError, 'two'):
            self.reserve('Three')

    def test_reservation_retry_is_idempotent_and_changed_body_rejected(self):
        with patch('workbench.environments.platform.system', return_value='Darwin'), \
             patch('workbench.environments.platform.machine', return_value='arm64'):
            first = self.manager.reserve(self.source, 'Once', idempotency_key='request_1')
            (self.source / 'new-untracked').write_text('not part of initial snapshot')
            second = self.manager.reserve(self.source, 'Once', idempotency_key='request_1')
            self.assertEqual(first, second)
            with self.assertRaisesRegex(ValueError, 'different request'):
                self.manager.reserve(self.source, 'Changed', idempotency_key='request_1')
        self.assertEqual(len(self.manager.list()), 1)

    def test_recovery_marks_abandoned_creation_but_not_leased_operation(self):
        first, second = self.reserve('Abandoned'), self.reserve('In progress')
        with self.manager._operation(second['id']):
            self.manager.recover_interrupted()
        rows = {row['id']: row for row in self.manager.list()}
        self.assertEqual(rows[first['id']]['status'], 'error')
        self.assertIn('interrupted', rows[first['id']]['error'])
        self.assertEqual(rows[second['id']]['status'], 'creating')

    def test_failed_stop_records_error(self):
        row = self.ready()
        with patch.object(self.manager, '_run', side_effect=EnvironmentError('cannot stop')):
            with self.assertRaises(EnvironmentError):
                self.manager.stop(row['id'])
        self.assertEqual(self.manager.list()[0]['status'], 'error')

    def test_host_environment_does_not_forward_secrets_or_global_lima(self):
        with patch.dict('os.environ', {'LIMA_HOME': '/unrelated', 'SSH_AUTH_SOCK': '/agent',
                                       'OPENAI_API_KEY': 'not-copied', 'HTTP_PROXY': 'not-copied'}):
            env = self.manager.host_environment()
        self.assertEqual(env['LIMA_HOME'], str(self.manager.lima_home))
        for key in ('SSH_AUTH_SOCK', 'OPENAI_API_KEY', 'HTTP_PROXY'):
            self.assertNotIn(key, env)

    def test_guest_launch_preserves_literal_prompt_and_uses_durable_bridge(self):
        row = self.ready()
        prompt = '$(touch bad); "literal"\n--help'
        argv = self.manager.execution_argv(row['id'], 'job-test', ['/bin/echo', prompt], {}, 60)
        self.assertIn('/usr/local/lib/workbench-jobs.py', argv)
        payload = json.loads(base64.b64decode(argv[-1]))
        self.assertEqual(payload['argv'], ['/bin/echo', prompt])
        self.assertEqual(payload['env']['HOME'], '/home/workbench')
        self.assertNotIn('--preserve-env', argv)

    def test_launch_rejects_stopped_guest_and_bad_job_identifier(self):
        row = self.reserve()
        with self.assertRaisesRegex(ValueError, 'running'):
            self.manager.terminal_argv(row['id'])
        with self.assertRaisesRegex(ValueError, 'identifier'):
            self.manager.execution_argv(row['id'], '../oops', ['/bin/true'], {}, 60)

    def test_provision_error_is_durable_and_never_marks_ready(self):
        row = self.reserve()
        with patch.object(self.manager, '_run', side_effect=EnvironmentError('download failed')):
            with self.assertRaises(EnvironmentError):
                self.manager.provision(row['id'])
        self.assertEqual(self.manager.list()[0]['status'], 'error')
        self.assertIn('download failed', self.manager.list()[0]['error'])

    def test_cancel_requires_explicit_guest_confirmation(self):
        row = self.ready()
        for result, expected in ((subprocess.CompletedProcess([], 0, b'{"confirmed":true}', b''), True),
                                 (subprocess.CompletedProcess([], 1, b'{"confirmed":true}', b''), False),
                                 (subprocess.CompletedProcess([], 0, b'not json', b''), False)):
            with patch.object(self.manager, '_run', return_value=result):
                self.assertEqual(self.manager.cancel(row['id'], 'job-test'), expected)

    def test_guest_provider_pins_all_model_routes_and_no_host_paths(self):
        cfg = guest_provider()
        policy = json.loads(cfg['env']['OPENCODE_CONFIG_CONTENT'])
        self.assertEqual(cfg['cost_class'], 'free')
        self.assertEqual(policy['small_model'], cfg['model'])
        self.assertEqual({agent['model'] for agent in policy['agent'].values()}, {cfg['model']})
        self.assertEqual(policy['enabled_providers'], ['opencode'])


class GuestBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='wb-guest-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.jobs = guest_module('jobs')
        self.jobs.ROOT = self.root / 'jobs'
        self.workspace = guest_module('workspace')
        self.workspace.ROOT = self.root / 'workspace'

    def test_cancel_before_launch_leaves_tombstone_and_prevents_late_spawn(self):
        with patch.object(self.jobs, 'systemctl') as ctl, \
             patch.object(self.jobs, 'inactive', return_value=True), patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(self.jobs.cancel('job-late'), 0)
        encoded = base64.b64encode(json.dumps({'argv': ['/bin/true'], 'env': {}}).encode()).decode()
        with patch.object(self.jobs.subprocess, 'run') as launch, patch('sys.stderr', new_callable=io.StringIO):
            self.assertEqual(self.jobs.run('job-late', 1, encoded), 143)
            launch.assert_not_called()
        self.assertTrue((self.jobs.ROOT / 'job-late' / 'cancelled').exists())

    def test_existing_intent_is_never_replayed(self):
        path = self.jobs.folder('job-old')
        (path / 'intent.json').write_text('{}')
        with patch.object(self.jobs.subprocess, 'run') as launch, patch('sys.stderr', new_callable=io.StringIO):
            self.assertEqual(self.jobs.run('job-old', 1, 'unused'), 125)
            launch.assert_not_called()

    def test_delayed_systemd_service_checks_cancellation_before_child_spawn(self):
        path = self.jobs.folder('job-delayed-unit')
        (path / 'intent.json').write_text(json.dumps({'argv': ['/bin/false'], 'env': {}}))
        (path / 'cancelled').touch()
        with patch.object(self.jobs.subprocess, 'Popen') as launch:
            self.assertEqual(self.jobs.execute('job-delayed-unit'), 143)
            launch.assert_not_called()

    def test_closed_output_streams_do_not_terminate_running_leader(self):
        path = self.jobs.folder('job-close-output')
        code = 'import os,time; os.close(1); os.close(2); time.sleep(1.1); open("finished","w").write("ok")'
        (path / 'intent.json').write_text(json.dumps({'argv': [sys.executable, '-c', code], 'env': {}}))
        original = subprocess.Popen
        def local_process(*args, **kwargs):
            kwargs['cwd'] = str(self.root)
            return original(*args, **kwargs)
        with patch.object(self.jobs.subprocess, 'Popen', side_effect=local_process):
            self.assertEqual(self.jobs.execute('job-close-output'), 0)
        self.assertEqual((self.root / 'finished').read_text(), 'ok')
        self.assertEqual(json.loads((path / 'result.json').read_text())['exit_code'], 0)

    def test_cancel_uses_cgroup_unit_and_reports_uncertainty(self):
        with patch.object(self.jobs, 'systemctl') as ctl, \
             patch.object(self.jobs, 'inactive', return_value=False), patch('sys.stdout', new_callable=io.StringIO) as out:
            self.assertEqual(self.jobs.cancel('job-active'), 1)
            ctl.assert_called_once_with('job-active', 'stop')
            self.assertFalse(json.loads(out.getvalue())['confirmed'])

    def test_snapshot_import_rejects_links_traversal_and_device_members(self):
        for name, kind in (('../escape', tarfile.REGTYPE), ('link', tarfile.SYMTYPE), ('dev', tarfile.CHRTYPE)):
            data = io.BytesIO()
            with tarfile.open(fileobj=data, mode='w') as archive:
                member = tarfile.TarInfo(name); member.type = kind
                archive.addfile(member)
            data.seek(0)
            with self.assertRaisesRegex(ValueError, 'unsafe'):
                self.workspace.import_snapshot(data)
            self.assertFalse(self.workspace.ROOT.exists())

    def test_snapshot_import_does_not_overwrite_existing_work(self):
        self.workspace.ROOT.mkdir()
        (self.workspace.ROOT / 'work').write_text('keep')
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode='w'):
            pass
        data.seek(0)
        with self.assertRaisesRegex(ValueError, 'overwrite'):
            self.workspace.import_snapshot(data)
        self.assertEqual((self.workspace.ROOT / 'work').read_text(), 'keep')

    def test_read_rejects_escape_symlink_and_oversized_output(self):
        self.workspace.ROOT.mkdir()
        outside = self.root / 'private'; outside.write_text('not shared')
        (self.workspace.ROOT / 'link').symlink_to(outside)
        for path in ('../private', '/etc/passwd', 'link'):
            with self.assertRaises(ValueError):
                self.workspace.read_file(path, 20)
        (self.workspace.ROOT / 'large').write_text('too large')
        with self.assertRaisesRegex(ValueError, 'limit'):
            self.workspace.read_file('large', 2)

    def test_read_rejects_symlink_parent_and_fifo(self):
        self.workspace.ROOT.mkdir()
        outside = self.root / 'private'; outside.mkdir()
        (outside / 'result').write_text('outside')
        (self.workspace.ROOT / 'parent').symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            self.workspace.read_file('parent/result', 20)
        import os
        os.mkfifo(self.workspace.ROOT / 'pipe')
        with self.assertRaisesRegex(ValueError, 'regular file'):
            self.workspace.read_file('pipe', 20)


if __name__ == '__main__':
    unittest.main()
