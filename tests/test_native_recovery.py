"""Backend-aware report-only recovery preserves one-shot and legacy evidence."""
import json
import os
from pathlib import Path
import unittest
from unittest import mock

import test_report_recovery as legacy

recovery = legacy.recovery


class NativeRecoveryTests(unittest.TestCase):
    setUp = legacy.RecoveryTests.setUp
    prepare = legacy.RecoveryTests.prepare

    def install(self, backend='claude-native', auth='subscription'):
        path = self.root / '.state/installation.json'
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({'schema_version': 1, 'backend': backend, 'auth': auth}))

    def write_result(self, command, *, overrides=None):
        def option(name):
            return command[command.index(name) + 1]
        run_id = option('--run-id')
        directory = self.root / '.runs' / run_id
        directory.mkdir(mode=0o700, exist_ok=True)
        status = {'run_id': run_id, 'report_only': True, 'profile': 'workspace',
                  'permitted_tools': [], 'process_exit_code': 0, 'mode': 'run',
                  'status': 'completed', 'finished_at': 'now', 'workdir': option('--workdir'),
                  'backend': option('--backend'), 'model': option('--model')}
        if '--auth' in command:
            status['auth'] = option('--auth')
        status.update(overrides or {})
        (directory / 'status.json').write_text(json.dumps(status))
        (directory / 'result.json').write_text(json.dumps({'status': 'completed',
                    'task_outcome': 'succeeded', 'worker_report': self.report}))
        (directory / 'task.md').write_bytes(Path(option('--task-file')).read_bytes())
        return directory

    def test_native_recovery_pins_model_backend_auth_without_fcc_selection(self):
        self.install()
        identifier = self.prepare()
        original = {p.name: p.read_bytes() for p in self.source.iterdir()}
        def launch(command, *_):
            self.assertEqual(command[-4:], ['--backend', 'claude-native', '--auth', 'subscription'])
            self.assertIn('--report-only', command)
            self.assertNotIn('--only-tools', command)
            self.write_result(command)
        with mock.patch('model_policy.resolve_alias', side_effect=AssertionError('FCC model selection reached')):
            with mock.patch.object(recovery, '_dispatch', side_effect=launch) as dispatch:
                result = recovery.run(self.root, identifier, 'sonnet')
        self.assertEqual(dispatch.call_count, 1)
        self.assertTrue(result['delivery_contract_passed'])
        self.assertFalse(result['independently_accepted'])
        intent = json.loads((self.root / '.state/report-recovery' / identifier / 'dispatch.json').read_text())
        self.assertEqual((intent['backend'], intent['auth'], intent['model']),
                         ('claude-native', 'subscription', 'sonnet'))
        self.assertEqual(original, {p.name: p.read_bytes() for p in self.source.iterdir()})

    def test_invalid_native_selection_does_not_consume_dispatch_intent(self):
        self.install()
        identifier = self.prepare()
        directory, _ = recovery.load(self.root, identifier)
        for model, options in [('north', {}), ('sonnet', {'auth': 'invalid'}),
                               ('open_router/openrouter/free', {})]:
            with self.subTest(model=model, options=options), mock.patch.object(recovery, '_dispatch') as dispatch:
                with self.assertRaises(ValueError):
                    recovery.run(self.root, identifier, model, **options)
                dispatch.assert_not_called()
                self.assertFalse((directory / 'dispatch.json').exists())
                self.assertFalse((directory / 'dispatch-task.md').exists())

    def test_collect_uses_frozen_native_policy_after_installation_changes(self):
        self.install()
        identifier = self.prepare()
        commands = []
        with mock.patch.object(recovery, '_dispatch', side_effect=lambda command, *_: commands.append(command)):
            with self.assertRaisesRegex(ValueError, 'without a terminal result'):
                recovery.run(self.root, identifier, 'sonnet')
        directory, _ = recovery.load(self.root, identifier)
        before = (directory / 'dispatch.json').read_bytes()
        self.install('fcc', 'subscription')
        self.write_result(commands[0])
        with mock.patch.object(recovery, '_dispatch') as dispatch:
            result = recovery.run(self.root, identifier, 'sonnet')
            dispatch.assert_not_called()
        self.assertTrue(result['delivery_contract_passed'])
        self.assertEqual((directory / 'dispatch.json').read_bytes(), before)

    def test_native_collection_rejects_changed_execution_policy_and_model(self):
        self.install()
        identifier = self.prepare()
        commands = []
        def launch(command, *_):
            commands.append(command)
            self.write_result(command, overrides={'auth': 'api'})
        with mock.patch.object(recovery, '_dispatch', side_effect=launch):
            with self.assertRaisesRegex(ValueError, 'bound report-only stage'):
                recovery.run(self.root, identifier, 'sonnet')
        with mock.patch.object(recovery, '_dispatch') as dispatch:
            for override in ({'backend': 'fcc'}, {'model': 'haiku'}):
                self.write_result(commands[0], overrides=override)
                with self.assertRaisesRegex(ValueError, 'bound report-only stage'):
                    recovery.run(self.root, identifier, 'sonnet')
            self.write_result(commands[0])
            with self.assertRaisesRegex(ValueError, 'already frozen'):
                recovery.run(self.root, identifier, 'sonnet', auth='api')
            dispatch.assert_not_called()

    def test_legacy_intent_collects_unchanged_after_native_installation(self):
        identifier = self.prepare()
        directory, _ = recovery.load(self.root, identifier)
        task = (directory / 'task.md').read_bytes()
        run_id = '20261009T120001Z-12345678'
        intent = {'run_id': run_id, 'model': 'north', 'timeout': 120,
                  'task_sha256': recovery._hash(task)}
        (directory / 'dispatch.json').write_text(json.dumps(intent))
        before = (directory / 'dispatch.json').read_bytes()
        command = ['harness', '--run-id', run_id, '--model', 'north', '--backend', 'fcc',
                   '--workdir', str(directory / 'workspace'), '--task-file', str(directory / 'task.md')]
        result_dir = self.write_result(command)
        status = json.loads((result_dir / 'status.json').read_text())
        del status['backend']
        (result_dir / 'status.json').write_text(json.dumps(status))
        self.install()
        with mock.patch.object(recovery, '_dispatch') as dispatch:
            result = recovery.run(self.root, identifier, 'north')
            dispatch.assert_not_called()
        self.assertTrue(result['delivery_contract_passed'])
        self.assertEqual(before, (directory / 'dispatch.json').read_bytes())

    def test_explicit_native_api_requires_key_before_dispatch_and_never_records_it(self):
        identifier = self.prepare()
        directory, _ = recovery.load(self.root, identifier)
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(recovery, '_dispatch') as dispatch:
            with self.assertRaisesRegex(ValueError, 'ANTHROPIC_API_KEY'):
                recovery.run(self.root, identifier, 'haiku', backend='claude-native', auth='api')
            dispatch.assert_not_called()
            self.assertFalse((directory / 'dispatch.json').exists())
        secret = 'native-recovery-private-fixture-key'
        with mock.patch.dict(os.environ, {'ANTHROPIC_API_KEY': secret}):
            with mock.patch.object(recovery, '_dispatch', side_effect=lambda command, *_: self.write_result(command)):
                self.assertTrue(recovery.run(self.root, identifier, 'haiku',
                                  backend='claude-native', auth='api')['delivery_contract_passed'])
        self.assertNotIn(secret, (directory / 'dispatch.json').read_text())

    def test_new_fcc_dispatch_is_explicit_even_if_installation_changes_midflight(self):
        identifier = self.prepare()
        def launch(command, *_):
            self.assertEqual(command[-2:], ['--backend', 'fcc'])
            self.install()
            self.write_result(command)
        with mock.patch.object(recovery, '_dispatch', side_effect=launch):
            self.assertTrue(recovery.run(self.root, identifier, 'north')['delivery_contract_passed'])
