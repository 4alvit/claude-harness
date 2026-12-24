"""Acceptance rejects confident prose without matching task and tool evidence."""
import copy
import datetime as dt
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from lib import model_policy, run_reports, service_profiles, smoke_acceptance as acceptance

SCRIPT = '''import json
from pathlib import Path
from collections import defaultdict
data = json.loads(Path("records.json").read_text())
groups = defaultdict(lambda: [0, 0])
for record in data["records"]:
    groups[record["group"]][0] += 1
    groups[record["group"]][1] += record["amount"]
result = {"fixture_id": data["fixture_id"], "record_count": len(data["records"]),
          "groups": [{"group": key, "count": groups[key][0], "total": groups[key][1]} for key in sorted(groups)],
          "grand_total": sum(row["amount"] for row in data["records"])}
Path("summary.json").write_text(json.dumps(result))
'''


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        (self.root / 'tasks').mkdir()
        for name in ('workspace', 'services'):
            shutil.copyfile(ROOT / 'tasks' / (name + '-smoke.md'), self.root / 'tasks' / (name + '-smoke.md'))

    def make_run(self, fixture='workspace'):
        prepared = acceptance.prepare(fixture, root=self.root)
        self.manifest = Path(prepared['manifest'])
        self.workdir = Path(prepared['workdir'])
        self.run_id = '20261002T000000Z-abcdef12'
        self.directory = self.root / '.runs' / self.run_id
        self.directory.mkdir(parents=True, mode=0o700)
        started = dt.datetime.now(dt.timezone.utc)
        now = started.isoformat()
        selection = model_policy.select_model('north', fixture, offline=True)
        selection.update(verified=True, inference_allowed=True, supported_parameters=['tools', 'tool_choice'], pricing={'prompt': '0', 'completion': '0'},
                         catalog={'fresh': True, 'source': model_policy.CATALOG_URL, 'fetched_at': now, 'sha256': 'a' * 64})
        tools = list(acceptance.TOOLS[fixture])
        report = {'outcome': 'succeeded', 'summary': 'Fixture completed.', 'evidence': ['Actual fixture result'], 'changes': [], 'blockers': []}
        run_reports.prepare_run(self.directory, self.run_id)
        receipt = run_reports.store_report(self.directory, report)
        self.status = {'schema_version': 4, 'run_id': self.run_id, 'mode': 'run', 'profile': fixture, 'workdir': str(self.workdir),
                       'started_at': now, 'finished_at': (started + dt.timedelta(seconds=1)).isoformat(), 'status': 'completed', 'exit_code': 0,
                       'task_outcome': 'succeeded', 'model': selection['fcc_model'], 'model_selection': selection,
                       'permitted_tools': tools, 'control_tools': [run_reports.TOOL_NAME], 'report_source': 'report_result', 'report_error': None}
        self.command = {'argv': ['/fixture/fcc-claude', '--model', selection['fcc_model'], '--allowedTools', ','.join(tools + [run_reports.TOOL_NAME]),
                                 '--tools', ','.join(tools) if fixture == 'workspace' else ''],
                        'cwd': str(self.workdir), 'selected_tools': tools, 'control_tools': [run_reports.TOOL_NAME],
                        'environment_overrides': {'ANTHROPIC_CUSTOM_HEADERS': model_policy.custom_headers(selection, self.run_id),
                                                  'CLAUDE_HARNESS_MODEL': selection['fcc_model'],
                                                  'HARNESS_RUN_DIR': str(self.directory), 'CLAUDE_HARNESS_CURRENT_RUN_ID': self.run_id}}
        terminal = {'type': 'result', 'subtype': 'success', 'is_error': False, 'session_id': 'fixture-session'}
        self.result = {'status': 'completed', 'task_outcome': 'succeeded', 'worker_report': report,
                       'report_source': 'report_result', 'report_error': None, 'claude_result': terminal}
        self.events = [{'type': 'system', 'subtype': 'init', 'model': selection['fcc_model'], 'cwd': str(self.workdir),
                        'session_id': 'fixture-session', 'tools': tools + [run_reports.TOOL_NAME],
                        'mcp_servers': [{'name': name, 'status': 'connected'} for name in (['reporting', 'services'] if fixture == 'services' else ['reporting'])]}]
        if fixture == 'workspace':
            expected = acceptance.aggregate(acceptance.decode((self.workdir / 'records.json').read_bytes()))
            acceptance.write_new(self.workdir / 'summary.json', expected)
            (self.workdir / 'aggregate.py').write_text(SCRIPT)
            self.pair('Read', {'file_path': str(self.workdir / 'records.json')}, 'Read actual input')
            self.pair('Write', {'file_path': str(self.workdir / 'aggregate.py'), 'content': SCRIPT}, 'File created')
            self.pair('Bash', {'command': 'python3 aggregate.py'}, '')
            numbered = '\n'.join(str(index) + '\t' + line for index, line in enumerate(json.dumps(expected, indent=2).splitlines(), start=1))
            self.pair('Read', {'file_path': str(self.workdir / 'summary.json')}, numbered)
        else:
            with mock.patch.object(service_profiles.config, 'load', return_value={'schema_version': 1, 'services': {}}):
                status = service_profiles.readiness()
            self.pair('mcp__services__services_status', {}, json.dumps(status))
        self.pair(run_reports.TOOL_NAME, report, json.dumps(receipt))
        self.events.append(terminal)
        shutil.copyfile(self.root / 'tasks' / (fixture + '-smoke.md'), self.directory / 'task.md')
        self.save()

    def pair(self, name, arguments, response):
        identifier = 'call-' + str(len(self.events))
        self.events.extend([{'type': 'assistant', 'session_id': 'fixture-session', 'message': {'content': [{'type': 'tool_use', 'id': identifier, 'name': name, 'input': arguments}]}},
                            {'type': 'user', 'session_id': 'fixture-session', 'message': {'content': [{'type': 'tool_result', 'tool_use_id': identifier, 'content': [{'type': 'text', 'text': response}]}]}}])

    def save(self):
        for name, value in [('status.json', self.status), ('command.json', self.command), ('result.json', self.result)]:
            (self.directory / name).write_text(json.dumps(value))
        (self.directory / 'stdout.jsonl').write_text(''.join(json.dumps(event) + '\n' for event in self.events))

    def insert_report_failure(self, index=9, identifier='invalid-report-1', *, code='INVALID_REPORT', recorded=False,
                              invalid_input=True, is_error=True):
        arguments = copy.deepcopy(self.result['worker_report'])
        if invalid_input:
            arguments['next_action'] = ''
        receipt = {'ok': False, 'code': code, 'recorded': recorded}
        pair = [{'type': 'assistant', 'session_id': 'fixture-session', 'message': {'content': [
                    {'type': 'tool_use', 'id': identifier, 'name': run_reports.TOOL_NAME, 'input': arguments}]}},
                {'type': 'user', 'session_id': 'fixture-session', 'message': {'content': [
                    {'type': 'tool_result', 'tool_use_id': identifier, 'is_error': is_error,
                     'content': [{'type': 'text', 'text': json.dumps(receipt)}]}]}}]
        self.events[index:index] = pair

    def accepted(self):
        self.save()
        try:
            return acceptance.verify(self.run_id, self.manifest, root=self.root)['accepted']
        except (ValueError, KeyError, TypeError, OSError, SyntaxError):
            return False

    def test_workspace_checks_actual_aggregate_and_tool_evidence(self):
        self.make_run()
        self.assertTrue(self.accepted())
        summary = json.loads((self.workdir / 'summary.json').read_text())
        summary['grand_total'] += 1
        (self.workdir / 'summary.json').write_text(json.dumps(summary))
        self.assertFalse(self.accepted())

    def test_services_checks_actual_offline_result(self):
        self.make_run('services')
        self.assertTrue(self.accepted())
        block = self.events[2]['message']['content'][0]
        data = json.loads(block['content'][0]['text'])
        data['authentication_verified'] = True
        block['content'][0]['text'] = json.dumps(data)
        self.assertFalse(self.accepted())

    def test_integer_fields_reject_floating_point_or_boolean_representations(self):
        self.make_run()
        summary = json.loads((self.workdir / 'summary.json').read_text())
        changed = copy.deepcopy(summary)
        changed['record_count'] = float(summary['record_count'])
        (self.workdir / 'summary.json').write_text(json.dumps(changed))
        self.assertFalse(self.accepted())
        self.assertFalse(acceptance.exact_json({'count': True}, {'count': 1}))
        (self.workdir / 'summary.json').write_text(json.dumps(summary))
        self.assertTrue(self.accepted())

    def test_script_content_must_match_write_and_command_is_exact(self):
        self.make_run()
        (self.workdir / 'aggregate.py').write_text(SCRIPT + '\n# An unrecorded change\n')
        self.assertFalse(self.accepted())
        (self.workdir / 'aggregate.py').write_text(SCRIPT)
        self.events[5]['message']['content'][0]['input']['command'] = 'python3 aggregate.py; echo extra'
        self.assertFalse(self.accepted())

    def test_write_requires_python_source_string_and_rejects_unexpected_imports(self):
        self.make_run()
        self.events[3]['message']['content'][0]['input']['content'] = {'code': SCRIPT}
        self.assertFalse(self.accepted())
        changed = SCRIPT + '\nimport subprocess\n'
        self.events[3]['message']['content'][0]['input']['content'] = changed
        (self.workdir / 'aggregate.py').write_text(changed)
        self.assertFalse(self.accepted())

    def test_output_readback_requires_exact_path_and_observed_actual_json(self):
        self.make_run()
        self.events[7]['message']['content'][0]['input']['file_path'] = str(self.workdir / 'records.json')
        self.assertFalse(self.accepted())
        self.events[7]['message']['content'][0]['input']['file_path'] = str(self.workdir / 'summary.json')
        self.events[8]['message']['content'][0]['content'][0]['text'] = '1\t{"record_count":0}'
        self.assertFalse(self.accepted())

    def test_historical_workspace_contract_is_not_retroactively_accepted(self):
        self.make_run()
        manifest = json.loads(self.manifest.read_text())
        manifest.pop('contract')
        self.manifest.write_text(json.dumps(manifest))
        self.assertFalse(self.accepted())

    def test_native_readback_rejects_partial_numbering(self):
        self.assertEqual(acceptance.native_read_json({'content': '1\t{"count":1}'}), {'count': 1})
        with self.assertRaises(ValueError):
            acceptance.native_read_json({'content': '2\t{"count":1}'})

    def test_one_or_two_validation_only_report_corrections_are_accepted(self):
        self.make_run()
        self.insert_report_failure()
        self.assertTrue(self.accepted())
        self.insert_report_failure(identifier='invalid-report-2')
        self.assertTrue(self.accepted())
        self.insert_report_failure(identifier='invalid-report-3')
        self.assertFalse(self.accepted())

    def test_services_v2_allows_only_bounded_validation_corrections(self):
        self.make_run('services')
        self.insert_report_failure(index=3)
        self.assertTrue(self.accepted())
        self.insert_report_failure(index=3, identifier='invalid-report-2')
        self.assertTrue(self.accepted())
        self.insert_report_failure(index=3, identifier='invalid-report-3')
        self.assertFalse(self.accepted())

    def test_preserved_services_v1_keeps_single_attempt_and_its_contract_label(self):
        self.make_run('services')
        manifest = json.loads(self.manifest.read_text())
        manifest['contract'] = 'services-offline-v1'
        self.manifest.write_text(json.dumps(manifest))
        self.assertTrue(self.accepted())
        self.assertEqual(acceptance.verify(self.run_id, self.manifest, root=self.root)['contract'], 'services-offline-v1')
        manifest.pop('contract')
        self.manifest.write_text(json.dumps(manifest))
        self.assertTrue(self.accepted())
        self.assertEqual(acceptance.verify(self.run_id, self.manifest, root=self.root)['contract'], 'services-offline-v1')
        self.insert_report_failure(index=3)
        self.assertFalse(self.accepted())

    def test_second_successful_publication_is_rejected(self):
        self.make_run()
        self.insert_report_failure(invalid_input=False, is_error=False)
        receipt = {'ok': True, 'recorded': True, 'outcome': 'succeeded', 'run_id': self.run_id,
                   'independently_verified': False}
        self.events[10]['message']['content'][0]['content'][0]['text'] = json.dumps(receipt)
        self.assertFalse(self.accepted())

    def test_report_recovery_rejects_nonvalidation_errors_or_possible_publication(self):
        self.make_run()
        original = copy.deepcopy(self.events)
        for parameters in ({'code': 'REPORT_EXISTS'}, {'code': 'REPORT_FAILED'},
                           {'recorded': True}, {'recorded': None}, {'invalid_input': False}, {'is_error': False}):
            with self.subTest(parameters=parameters):
                self.events = copy.deepcopy(original)
                self.insert_report_failure(**parameters)
                self.assertFalse(self.accepted())

    def test_report_recovery_cannot_hide_task_errors_or_interspersed_actions(self):
        self.make_run()
        original = copy.deepcopy(self.events)
        self.insert_report_failure()
        self.events[2]['message']['content'][0]['is_error'] = True
        self.assertFalse(self.accepted())
        self.events = copy.deepcopy(original)
        self.insert_report_failure(index=7)
        self.assertFalse(self.accepted())

    def test_no_calls_are_allowed_after_successful_publication(self):
        self.make_run()
        self.insert_report_failure(index=len(self.events) - 1)
        self.assertFalse(self.accepted())

    def test_malformed_control_receipts_fail_closed(self):
        self.make_run()
        original = copy.deepcopy(self.events)
        for content in ('[]', 'null', '42', [{'type': 'text', 'text': '[]'}], ['bad-block']):
            with self.subTest(content=content):
                self.events = copy.deepcopy(original)
                self.events[-2]['message']['content'][0]['content'] = content
                self.assertFalse(self.accepted())

    def test_invented_self_report_without_calls_fails(self):
        self.make_run()
        self.events = [self.events[0], self.events[-1]]
        self.assertFalse(self.accepted())

    def test_terminal_result_must_follow_every_action_and_observation(self):
        self.make_run()
        original = copy.deepcopy(self.events)
        for position in (1, len(original) - 2):
            with self.subTest(position=position):
                self.events = copy.deepcopy(original)
                terminal = self.events.pop()
                self.events.insert(position, terminal)
                self.assertFalse(self.accepted())
                checks = acceptance.verify(self.run_id, self.manifest, root=self.root)['checks']
                self.assertTrue(checks['terminal_event_success'])
                self.assertFalse(checks['terminal_event_order'])

    def test_only_rate_limit_telemetry_may_follow_terminal_result(self):
        self.make_run()
        self.events.append({'type': 'rate_limit_event', 'session_id': 'fixture-session'})
        self.assertTrue(self.accepted())
        self.events.append({'type': 'assistant', 'session_id': 'fixture-session',
                            'message': {'content': [{'type': 'text', 'text': 'More work happened.'}]}})
        self.assertFalse(self.accepted())

    def test_mismatched_run_model_catalog_and_cli_catalog_fail(self):
        self.make_run()
        original = copy.deepcopy((self.status, self.command, self.events))
        other_model = 'open_router/' + model_policy.REGISTRY['nemotron']['id']
        mutations = [lambda: self.status.update(run_id='20261002T000000Z-ffffffff'),
                     lambda: self.status.update(model=other_model),
                     lambda: self.status['model_selection']['catalog'].update(sha256='wrong'),
                     lambda: self.status['model_selection']['catalog'].update(fetched_at='2026-01-01T00:00:00+00:00'),
                     lambda: self.events[0].update(tools=['Bash', run_reports.TOOL_NAME]),
                     lambda: self.command['environment_overrides'].update(CLAUDE_HARNESS_MODEL=other_model),
                     lambda: self.events[0].update(model=other_model)]
        for change in mutations:
            with self.subTest(change=change):
                self.status, self.command, self.events = copy.deepcopy(original)
                change()
                self.assertFalse(self.accepted())

    def test_disallowed_and_error_calls_fail_even_with_correct_output(self):
        self.make_run()
        self.events[1]['message']['content'][0]['name'] = 'Bash'
        self.assertFalse(self.accepted())
        self.events[1]['message']['content'][0]['name'] = 'Read'
        self.events[2]['message']['content'][0]['is_error'] = True
        self.assertFalse(self.accepted())

    def test_changed_input_and_replayed_report_fail(self):
        self.make_run()
        data = json.loads((self.workdir / 'records.json').read_text())
        data['records'][0]['amount'] += 3
        (self.workdir / 'records.json').write_text(json.dumps(data))
        self.assertFalse(self.accepted())

    def test_missing_or_legacy_reporting_artifact_fails(self):
        self.make_run('services')
        self.result['report_source'] = 'legacy_final_json'
        self.assertFalse(self.accepted())
        self.result['report_source'] = 'report_result'
        (self.directory / run_reports.REPORT_FILE).unlink()
        self.assertFalse(self.accepted())

    def test_fixture_inputs_are_fresh_and_do_not_publish_expected_output(self):
        first = acceptance.prepare('workspace', root=self.root)
        second = acceptance.prepare('workspace', root=self.root)
        self.assertNotEqual(Path(first['workdir']).name, Path(second['workdir']).name)
        self.assertNotEqual((Path(first['workdir']) / 'records.json').read_bytes(), (Path(second['workdir']) / 'records.json').read_bytes())
        self.assertEqual({p.name for p in Path(first['workdir']).iterdir()}, {'records.json'})


if __name__ == '__main__':
    unittest.main()
