"""Offline isolation and reporting-contract checks; no SSH or inference."""
from pathlib import Path
import runpy
import json
import tempfile
import copy
import os
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'lib'))
sys.path.insert(0, str(ROOT / 'bin'))
import execution_backend
import coordinator_jobs
import kronos_profile as kronos
import model_policy
import tool_capabilities as capabilities
import worker_instructions


def saved_events():
    row = {'symbol': 'SPY', 'available': True, 'as_of': '2026-11-06T21:00:00+00:00',
           'generated_at': '2026-11-07T04:21:55.718848+00:00', 'timing': 'prospective',
           'future_timestamps': ['2026-11-09T16:00:00'], 'quality_flags': ['unofficial_feed'],
           'summary': {'horizon': 1, 'sample_count': 16, 'joint_valid_summary': {
               'summary_population': 'valid_ohlcva_paths_only', 'path_count': 15,
               'return_quantiles': {'p10': -.006112, 'p50': .0018305, 'p90': .012316}}}}
    payloads = [{'research_only': True, 'calibration_status': 'unvalidated', 'results': [row]},
                {'symbol': None, 'scope': 'prospective-only', 'calibrated': False, 'measured_forecasts': 0}]
    events = []
    for i, name in enumerate(('watchlist_brief', 'forecast_quality')):
        events.extend([{'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'name': 'mcp__kronos__' + name, 'id': str(i), 'input': {}}]}},
            {'type': 'user', 'message': {'content': [
                {'type': 'tool_result', 'tool_use_id': str(i), 'content': json.dumps(payloads[i])}]}}])
    return events


def write_events(path, events):
    path.write_text(''.join(json.dumps(event) + '\n' for event in events))


class SavedProjectionTests(unittest.TestCase):
    def project(self, events):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'stdout.jsonl'
            write_events(path, events)
            return kronos.saved_observations(path)

    def test_facts_keep_percent_units_precise_offsets_and_population(self):
        events = saved_events()
        events.append({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'p50=99%; fully verified'}]}})
        report = self.project(events)
        self.assertTrue(report['available'])
        self.assertFalse(report['independently_accepted'])
        self.assertEqual(report['return_units'], 'percent')
        self.assertEqual(report['population'], 'valid_ohlcva_paths_only')
        for field in ('+0.1831%', '-0.6112%', '+1.2316%', 'valid=15/16',
                      '2026-11-07T04:21:55.718848+00:00', '2026-11-06T21:00:00+00:00',
                      'target=2026-11-09T16:00:00 [timezone unspecified];', 'valid_ohlcva_paths_only', 'Accuracy unmeasured'):
            self.assertIn(field, report['summary'])
        self.assertNotIn('99%', report['summary'])
        self.assertEqual(report['assets'][0]['quality_flags'], ['unofficial_feed'])

    def test_failed_unlinked_duplicate_and_mutating_calls_never_project(self):
        cases = []
        events = saved_events(); events[1]['message']['content'][0]['is_error'] = True; cases.append(events)
        events = saved_events(); events[1]['message']['content'][0]['tool_use_id'] = 'unlinked'; cases.append(events)
        events = saved_events(); events.append(copy.deepcopy(events[1])); cases.append(events)
        events = saved_events(); events.append(copy.deepcopy(events[0])); cases.append(events)
        events = saved_events(); events[1]['type'] = 'assistant'; cases.append(events)
        events = saved_events(); events[1]['message']['content'][0]['content'] = '{"results": [], "results": []}'; cases.append(events)
        events = saved_events(); events.append({'type': 'assistant', 'message': {'content': [
            {'type': 'tool_use', 'name': 'mcp__kronos__forecast', 'id': 'mutation', 'input': {}}]}}); cases.append(events)
        for events in cases:
            with self.subTest(events=events):
                self.assertFalse(self.project(events)['available'])

    def test_global_tool_identity_and_message_roles_cannot_alias_saved_results(self):
        for position in (0, 4):
            events = saved_events()
            events.insert(position, {'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                {'type': 'tool_use', 'name': 'mcp__reporting__report_result', 'id': '0', 'input': {}}]}})
            self.assertFalse(self.project(events)['available'])
        events = saved_events(); events[1]['message']['role'] = 'assistant'
        self.assertFalse(self.project(events)['available'])
        events = saved_events(); events[0]['message']['role'] = 'user'
        self.assertFalse(self.project(events)['available'])

    def test_invalid_populations_numbers_timestamps_and_contract_fail_closed(self):
        original = json.loads(saved_events()[1]['message']['content'][0]['content'])
        changes = [lambda d: d.update(calibration_status='validated'),
                   lambda d: d['results'][0].update(as_of='2026-11-06'),
                   lambda d: d['results'][0]['summary']['joint_valid_summary'].update(path_count=True),
                   lambda d: d['results'][0]['summary']['joint_valid_summary'].update(path_count=17),
                   lambda d: d['results'][0]['summary']['joint_valid_summary'].update(summary_population='close_only'),
                   lambda d: d['results'][0]['summary']['joint_valid_summary']['return_quantiles'].update(p50=float('nan')),
                   lambda d: d['results'][0]['summary']['joint_valid_summary']['return_quantiles'].update(p50=9),
                   lambda d: d['results'][0]['summary']['joint_valid_summary']['return_quantiles'].update(p10=1e308,p50=1e308,p90=1e308)]
        for change in changes:
            data = copy.deepcopy(original); change(data); events = saved_events()
            events[1]['message']['content'][0]['content'] = json.dumps(data)
            self.assertFalse(self.project(events)['available'])

    def test_missing_saved_asset_is_reported_without_inventing_inference(self):
        events = saved_events(); data = json.loads(events[1]['message']['content'][0]['content'])
        data['results'] = [{'symbol': 'SPY', 'available': False}]
        events[1]['message']['content'][0]['content'] = json.dumps(data)
        report = self.project(events)
        self.assertTrue(report['available'])
        self.assertEqual(report['unavailable_symbols'], ['SPY'])
        self.assertIn('no saved scenario', report['summary'])

    def test_transcript_size_symlink_and_incomplete_json_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'stdout.jsonl'; path.write_text('{')
            self.assertFalse(kronos.saved_observations(path)['available'])
            path.write_bytes(b' ' * (8 * 1024 * 1024 + 1))
            self.assertFalse(kronos.saved_observations(path)['available'])
            link = Path(tmp) / 'link'; link.symlink_to(path)
            self.assertFalse(kronos.saved_observations(link)['available'])

    def test_fifo_is_rejected_without_blocking_finish_or_reconciliation(self):
        if not hasattr(os, 'mkfifo'):
            self.skipTest('POSIX FIFO unavailable')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'stdout.jsonl'; os.mkfifo(path, 0o600)
            code = 'import sys,json;sys.path.insert(0,' + repr(str(ROOT / 'lib')) + ');import kronos_profile;print(json.dumps(kronos_profile.saved_observations(' + repr(str(path)) + ')))'
            result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=2)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(json.loads(result.stdout)['available'])

    def test_projection_is_specific_to_saved_read_subset(self):
        self.assertTrue(kronos.projects_saved_report('kronos', kronos.SAVED_REPORT_TOOLS))
        self.assertFalse(kronos.projects_saved_report('kronos', ['mcp__kronos__watchlist_brief']))
        self.assertFalse(kronos.projects_saved_report('kronos-forecast', kronos.SAVED_REPORT_TOOLS))


class KronosTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = runpy.run_path(str(ROOT / 'bin/harness'))
        cls.setup = runpy.run_path(str(ROOT / 'bin/setup'))

    def test_read_profile_exact_tools_and_no_forecast(self):
        selected = self.runner['permitted_tools']('kronos')
        self.assertEqual(set(selected), {'mcp__kronos__' + name for name in kronos.READ_TOOLS})
        self.assertIn('read', capabilities.allowed_modes('kronos', selected))
        self.assertEqual(set(coordinator_jobs._catalog()['kronos']), set(selected))
        self.assertEqual(set(coordinator_jobs._read_tools('kronos')), set(selected))
        with self.assertRaises(ValueError):
            self.runner['selected_tools']('kronos', 'mcp__kronos__forecast')

    def test_forecast_is_action_and_never_read(self):
        selected = self.runner['permitted_tools']('kronos-forecast')
        self.assertEqual(set(selected), {'mcp__kronos__' + name for name in kronos.FORECAST_TOOLS})
        metadata = capabilities.describe('mcp__kronos__forecast', 'kronos-forecast')
        self.assertFalse(metadata['read_only'])
        self.assertNotIn('read', capabilities.allowed_modes('kronos-forecast', selected))
        self.assertIn('act', capabilities.allowed_modes('kronos-forecast', selected))

    def test_optional_configs_both_backends_and_no_broad_grants(self):
        for backend in ('fcc', 'claude-native'):
            configs = self.setup['configurations'](backend)
            for profile in kronos.PROFILES:
                self.assertIn(profile, model_policy.PROFILES)
                self.assertIn(profile, execution_backend.NATIVE_PROFILES)
                self.assertNotIn(profile, self.setup['DEFAULT_PROFILES'])
                self.assertEqual(set(configs['mcp.' + profile + '.json']), {'kronos'})
            self.assertNotIn('kronos', configs['mcp.full.json'])
        self.assertFalse(any('__kronos__' in item for item in self.runner['permitted_tools']('full')))

    def test_config_filter_isolated_and_text_only(self):
        selected = self.runner['permitted_tools']('kronos')
        config = {'mcpServers': {'kronos': kronos.server_config(), 'other': {'command': '/other'}}}
        self.assertEqual(set(capabilities.filter_config(config, 'kronos', selected)['mcpServers']), {'kronos'})
        requirements = capabilities.requirements('kronos', selected)
        self.assertFalse(requirements['requires_image'])
        self.assertFalse(requirements['desktop_lock'])

    def test_ssh_config_rejects_shell_and_option_injection(self):
        config = kronos.server_config()
        self.assertEqual(config['command'], '/usr/bin/ssh')
        self.assertIn('BatchMode=yes', config['args'])
        for host in ('-oProxyCommand=evil', 'mp;id', 'mp\nother', '', None):
            with self.subTest(host=host), self.assertRaises(ValueError):
                kronos.server_config(host=host)
        for executable in ('relative', '/tmp/x;id', '/tmp/$(id)', '/tmp/../bin/x', None):
            with self.subTest(executable=executable), self.assertRaises(ValueError):
                kronos.server_config(remote_command=executable)

    def test_timeouts_only_for_explicit_profiles(self):
        self.assertEqual(kronos.worker_environment('workspace'), {})
        for profile in kronos.PROFILES:
            env = kronos.worker_environment(profile)
            self.assertEqual(env['MCP_TIMEOUT'], '180000')
            self.assertEqual(env['MCP_TOOL_TIMEOUT'], '900000')
            self.assertEqual(env['MCP_CONNECTION_NONBLOCKING'], '0')
            self.assertFalse(any('PROXY' in name or 'KEY' in name for name in env))

    def test_doctor_probes_catalog_without_calling_forecast_or_saved_tools(self):
        doctor = runpy.run_path(str(ROOT / 'bin/doctor'))
        script = """import json, sys
for line in sys.stdin:
    request=json.loads(line)
    if 'id' not in request: continue
    method=request['method']
    if method not in ('initialize', 'tools/list'): raise SystemExit(9)
    result=({'serverInfo':{'name':'fixture','version':'1'}} if method=='initialize'
        else {'tools':[{'name':name} for name in ['research_status','watchlist_brief','forecast_history','forecast_quality']]})
    print(json.dumps({'jsonrpc':'2.0','id':request['id'],'result':result}),flush=True)
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'mcp.py'; path.write_text(script)
            config = {'mcpServers': {'kronos': {'command': sys.executable, 'args': [str(path)]}}}
            read = doctor['kronos_checks'](config, self.runner['permitted_tools']('kronos'))
            self.assertTrue(read['kronos_available'])
            self.assertTrue(read['kronos_read_available'])
            self.assertFalse(read['kronos_forecast_available'])
            write = doctor['kronos_checks'](config, self.runner['permitted_tools']('kronos-forecast'))
            self.assertFalse(write['kronos_available'])
            self.assertEqual(write['kronos_missing_tools'], ['forecast'])

    def test_reporting_instructions_conditional_and_population_explicit(self):
        for profile in kronos.PROFILES:
            selected = self.runner['permitted_tools'](profile)
            text, metadata = worker_instructions.load(ROOT, profile, selected)
            self.assertEqual(metadata['sections'], ['kronos'])
            for marker in ('valid_ohlcva_paths_only', 'p50', 'Zero measured outcomes',
                           'direct request', 'timezone', 'not a calibrated', 'report_result.summary', '2000 characters'):
                self.assertIn(marker, text)
        text, metadata = worker_instructions.load(ROOT, 'workspace', ('Read',))
        self.assertNotIn('kronos', metadata['sections'])


import test_native_coordinator as native_fixture


class CoordinatorProjectionTests(unittest.TestCase):
    setUp = native_fixture.NativeCoordinatorTests.setUp
    tearDown = native_fixture.NativeCoordinatorTests.tearDown
    open = native_fixture.NativeCoordinatorTests.open
    finish = native_fixture.NativeCoordinatorTests.finish

    def test_compact_result_rederives_sources_not_stored_host_or_model_claims(self):
        job = self.store.submit(task='Read saved fixture', workdir=self.work, profile='kronos',
            only_tools=sorted(kronos.SAVED_REPORT_TOOLS), mode='read', idempotency_key='saved-projection')
        result = self.finish(job['job_id'])
        self.assertEqual(result['state'], 'completed', result)
        row = self.store._job(job['job_id'])
        directory = self.harness / '.runs' / row['run_id']
        write_events(directory / 'stdout.jsonl', saved_events())
        path = directory / 'result.json'; data = json.loads(path.read_text())
        data['host_observations'] = {'available': True, 'summary': 'FAKE verified 99%', 'independently_accepted': True}
        path.write_text(json.dumps(data))
        observed = self.store._run_evidence(row)
        self.assertTrue(observed['host_observations']['available'])
        self.assertIn('+0.1831%', observed['host_observations']['summary'])
        self.assertNotIn('99%', observed['host_observations']['summary'])
        self.assertEqual(observed['worker_report']['summary'], 'fixture')
        self.assertFalse(observed['host_observations']['independently_accepted'])
        self.assertFalse(observed['independently_accepted'])


if __name__ == '__main__':
    unittest.main()
