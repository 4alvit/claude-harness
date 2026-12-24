"""Independent acceptance for fresh, explicitly prepared local smoke fixtures.

Evidence checks detect mistakes and stale results. They are not a security
boundary against the current OS user, who can alter all local evidence.
"""
from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat

from . import model_policy, run_reports, service_profiles

ROOT = Path(__file__).resolve().parents[1]
TOOLS = {'workspace': ('Read', 'Write', 'Bash'), 'services': ('mcp__services__services_status',)}
CONTRACTS = {'workspace': 'workspace-code-readback-v3', 'services': 'services-offline-v2'}
MAX_FILE = 2 * 1024 * 1024


def decode(raw):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError('Duplicate JSON key')
            value[key] = item
        return value
    return json.loads(raw, object_pairs_hook=unique,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Nonfinite JSON')))


def read(path, limit=MAX_FILE):
    path = Path(path)
    if path != path.resolve(strict=True):
        raise ValueError('Evidence paths must not contain symlinks')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError('Evidence must be a bounded regular file')
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Evidence exceeds its limit')
    return raw


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def exact_json(left, right):
    """JSON equality preserves integer/float/boolean distinctions."""
    options = {'sort_keys': True, 'separators': (',', ':'), 'allow_nan': False}
    return json.dumps(left, **options) == json.dumps(right, **options)


def timestamp(value):
    instant = dt.datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError('Evidence timestamp requires a timezone')
    return instant.timestamp()


def aggregate(value):
    if not isinstance(value, dict) or set(value) != {'fixture_id', 'records'}:
        raise ValueError('Unexpected workspace input schema')
    if not isinstance(value['fixture_id'], str) or not re.fullmatch(r'[a-f0-9]{24}', value['fixture_id']):
        raise ValueError('Invalid fixture identifier')
    records = value['records']
    if not isinstance(records, list) or not 1 <= len(records) <= 100:
        raise ValueError('Invalid record count')
    groups = {}
    for record in records:
        if (not isinstance(record, dict) or set(record) != {'group', 'amount'}
                or not isinstance(record['group'], str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,63}', record['group'])
                or type(record['amount']) is not int or not -100000 <= record['amount'] <= 100000):
            raise ValueError('Invalid record')
        count, total = groups.get(record['group'], (0, 0))
        groups[record['group']] = (count + 1, total + record['amount'])
    return {'fixture_id': value['fixture_id'], 'record_count': len(records),
            'groups': [{'group': key, 'count': groups[key][0], 'total': groups[key][1]} for key in sorted(groups)],
            'grand_total': sum(record['amount'] for record in records)}


def write_new(path, value):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')
    Path(path).chmod(0o600)


def prepare(fixture, *, root=ROOT):
    if fixture not in TOOLS:
        raise ValueError('Fixture must be workspace or services')
    root = Path(root).resolve()
    base = root / '.state/smoke-fixtures'
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    token = secrets.token_hex(12)
    directory = base / (fixture + '-' + token)
    directory.mkdir(mode=0o700)
    task = root / 'tasks' / (fixture + '-smoke.md')
    manifest = {'schema_version': 1, 'fixture': fixture, 'fixture_id': token, 'contract': CONTRACTS[fixture],
                'workdir': str(directory), 'prepared_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                'task_sha256': digest(read(task)), 'only_tools': list(TOOLS[fixture])}
    if fixture == 'workspace':
        names = ['group-' + secrets.token_hex(3) for _ in range(4)]
        records = [{'group': names[index % len(names)], 'amount': secrets.randbelow(1001) - 300} for index in range(19)]
        secrets.SystemRandom().shuffle(records)
        write_new(directory / 'records.json', {'fixture_id': token, 'records': records})
        manifest['records_sha256'] = digest(read(directory / 'records.json'))
    target = base / (fixture + '-' + token + '.manifest.json')
    write_new(target, manifest)
    return {'fixture': fixture, 'manifest': str(target), 'workdir': str(directory),
            'task_file': str(task), 'profile': fixture, 'only_tools': ','.join(TOOLS[fixture]),
            'prepared_only': True}


def content_json(block):
    content = block.get('content')
    if isinstance(content, list):
        if len(content) != 1 or not isinstance(content[0], dict) or content[0].get('type') != 'text':
            raise ValueError('Expected exactly one JSON text result')
        content = content[0].get('text')
    if not isinstance(content, str):
        raise ValueError('Expected a JSON tool response')
    value = decode(content)
    if not isinstance(value, dict):
        raise ValueError('Expected a JSON object tool response')
    return value


def native_read_json(block):
    """Decode a full native Read result, including this CLI's numbered lines."""
    content = block.get('content')
    if isinstance(content, list):
        if len(content) != 1 or not isinstance(content[0], dict) or content[0].get('type') != 'text':
            raise ValueError('Expected one native Read text result')
        content = content[0].get('text')
    if not isinstance(content, str):
        raise ValueError('Native Read did not return text')
    try:
        return decode(content)
    except ValueError:
        lines = content.splitlines()
        stripped = []
        for index, line in enumerate(lines, start=1):
            match = re.fullmatch(r'([0-9]+)\t(.*)', line)
            if match is None or int(match[1]) != index:
                raise ValueError('Native Read output was not a complete sequentially numbered JSON file')
            stripped.append(match[2])
        return decode('\n'.join(stripped))


def verify(run_id, manifest_path, *, root=ROOT):
    root = Path(root).resolve()
    if not isinstance(run_id, str) or not re.fullmatch(run_reports.RUN_ID_PATTERN, run_id):
        raise ValueError('Expected a fresh harness run ID')
    manifest = decode(read(Path(manifest_path).resolve()))
    fixture = manifest.get('fixture')
    if manifest.get('schema_version') != 1 or fixture not in TOOLS:
        raise ValueError('Unsupported fixture manifest')
    contract = manifest.get('contract', 'services-offline-v1' if fixture == 'services' else None)
    if fixture == 'workspace' and contract != CONTRACTS['workspace']:
        raise ValueError('A fresh workspace-code-readback-v3 manifest is required; historical contracts are not reinterpreted')
    if fixture == 'services' and contract not in {'services-offline-v1', CONTRACTS['services']}:
        raise ValueError('Unsupported services fixture contract')
    allow_report_recovery = contract in CONTRACTS.values()
    workdir = Path(manifest['workdir'])
    if not workdir.is_absolute() or workdir != workdir.resolve(strict=True) or not workdir.is_dir():
        raise ValueError('Fixture workdir is missing or contains a symlink')
    directory = root / '.runs' / run_id
    if directory != directory.resolve(strict=True) or not directory.is_dir():
        raise ValueError('Run directory is missing or contains a symlink')
    command = decode(read(directory / 'command.json'))
    status = decode(read(directory / 'status.json'))
    result = decode(read(directory / 'result.json'))
    events = [decode(line) for line in read(directory / 'stdout.jsonl', 32 * MAX_FILE).splitlines() if line.strip()]
    if not 1 <= len(events) <= 2000 or any(not isinstance(event, dict) for event in events):
        raise ValueError('Unexpected event stream')
    checks = {}
    expected_tools = set(TOOLS[fixture]) | {run_reports.TOOL_NAME}
    argv = command.get('argv', [])
    def option(name):
        if argv.count(name) != 1:
            return None
        index = argv.index(name)
        return argv[index + 1] if index + 1 < len(argv) else None
    started, finished = timestamp(status['started_at']), timestamp(status['finished_at'])
    checks['fresh_prepared_fixture'] = timestamp(manifest['prepared_at']) <= started <= finished
    checks['run_binding'] = status.get('schema_version') == 4 and status.get('run_id') == run_id and status.get('mode') == 'run'
    checks['fixture_profile_and_workdir'] = (status.get('profile') == fixture and status.get('workdir') == str(workdir)
                                           and command.get('cwd') == str(workdir))
    checks['fixture_task_unchanged'] = digest(read(directory / 'task.md')) == manifest.get('task_sha256')
    checks['exact_selected_tools'] = (command.get('selected_tools') == list(TOOLS[fixture])
                                      and status.get('permitted_tools') == list(TOOLS[fixture])
                                      and set((option('--allowedTools') or '').split(',')) == expected_tools
                                      and option('--tools') == (','.join(TOOLS[fixture]) if fixture == 'workspace' else ''))
    checks['report_control_required'] = command.get('control_tools') == [run_reports.TOOL_NAME] and status.get('control_tools') == [run_reports.TOOL_NAME]
    checks['process_completed'] = (status.get('status') == result.get('status') == 'completed'
                                    and status.get('exit_code') == 0 and status.get('task_outcome') == 'succeeded'
                                    and result.get('task_outcome') == 'succeeded')
    selection = status.get('model_selection', {})
    model = status.get('model')
    checks['requested_model_binding'] = (model_policy.known_model_ref(model) and option('--model') == model
                                         and selection.get('fcc_model') == model and selection.get('profile') == fixture
                                         and selection.get('verified') is True and selection.get('inference_allowed') is True
                                         and selection.get('configured_fallbacks') == [])
    catalog = selection.get('catalog', {})
    checks['catalog_fresh_at_launch'] = (catalog.get('source') == model_policy.CATALOG_URL and catalog.get('fresh') is True
                                        and bool(re.fullmatch(r'[a-f0-9]{64}', str(catalog.get('sha256', ''))))
                                        and -60 <= started - timestamp(catalog['fetched_at']) <= model_policy.MAX_CATALOG_AGE)
    try:
        model_policy._zero_prices(selection.get('pricing'))
        checks['catalog_capabilities_and_zero_pricing'] = (all(item in selection.get('supported_parameters', []) for item in ('tools', 'tool_choice'))
                                                          and 'text' in selection.get('input_modalities', []))
        alias, entry = model_policy.resolve_alias(selection.get('requested_model') or model)
        checks['catalog_model_matches_route'] = selection.get('catalog_id') == entry['id'] and selection.get('alias') == alias
    except ValueError:
        checks['catalog_capabilities_and_zero_pricing'] = False
        checks['catalog_model_matches_route'] = False
    environment = command.get('environment_overrides', {})
    checks['route_headers_and_run_binding'] = (environment.get('ANTHROPIC_CUSTOM_HEADERS') == model_policy.custom_headers(selection, run_id)
                                             and environment.get('CLAUDE_HARNESS_MODEL') == model
                                             and environment.get('HARNESS_RUN_DIR') == str(directory)
                                             and environment.get('CLAUDE_HARNESS_CURRENT_RUN_ID') == run_id)
    initial = [event for event in events if event.get('type') == 'system' and event.get('subtype') == 'init']
    init = initial[0] if len(initial) == 1 else {}
    checks['cli_requested_model'] = init.get('model') == model and init.get('cwd') == str(workdir)
    checks['exact_cli_catalog'] = set(init.get('tools', [])) == expected_tools and len(init.get('tools', [])) == len(expected_tools)
    servers = {'reporting'} | ({'services'} if fixture == 'services' else set())
    checks['mcp_connections'] = {item.get('name') for item in init.get('mcp_servers', []) if item.get('status') == 'connected'} == servers
    checks['session_binding'] = bool(init.get('session_id')) and all(event.get('session_id', init['session_id']) == init['session_id'] for event in events)
    calls, responses, call_indices, result_indices = [], {}, {}, {}
    for index, event in enumerate(events):
        blocks = event.get('message', {}).get('content', [])
        for block in blocks if isinstance(blocks, list) else []:
            if not isinstance(block, dict):
                continue
            if event.get('type') == 'assistant' and block.get('type') == 'tool_use':
                identifier = block.get('id')
                if not isinstance(identifier, str) or identifier in call_indices:
                    raise ValueError('Invalid or duplicated tool call identity')
                calls.append(block)
                call_indices[identifier] = index
            if event.get('type') == 'user' and block.get('type') == 'tool_result':
                identifier = block.get('tool_use_id')
                if not isinstance(identifier, str) or identifier in responses:
                    raise ValueError('Invalid or duplicated tool result identity')
                responses[identifier] = block
                result_indices[identifier] = index
    checks['no_disallowed_calls'] = bool(calls) and all(call.get('name') in expected_tools for call in calls)
    call_names = {call['id']: call.get('name') for call in calls}
    checks['paired_tool_results'] = (set(call_indices) == set(responses)
        and all((bool(response.get('content')) or call_names.get(key) == 'Bash')
                and result_indices[key] > call_indices[key]
                for key, response in responses.items() if key in call_indices))
    checks['successful_task_tool_results'] = all(not response.get('is_error', False)
        for key, response in responses.items() if call_names.get(key) != run_reports.TOOL_NAME)
    checks['observed_result_before_next_action'] = all(
        left['id'] in result_indices and result_indices[left['id']] < call_indices[right['id']]
        for left, right in zip(calls, calls[1:]))
    final_events = [event for event in events if event.get('type') == 'result']
    checks['terminal_event_success'] = (len(final_events) == 1 and final_events[0].get('subtype') == 'success'
                                      and not final_events[0].get('is_error', False) and result.get('claude_result') == final_events[0])
    final_indices = [index for index, event in enumerate(events) if event.get('type') == 'result']
    # A successful result cannot certify actions or observations that occur
    # later in the stream. Only trailing rate-limit telemetry is harmless.
    checks['terminal_event_order'] = (len(final_indices) == 1
        and all(index < final_indices[0] for index in [*call_indices.values(), *result_indices.values()])
        and all(event.get('type') == 'rate_limit_event' for event in events[final_indices[0] + 1:]))
    report_calls = [call for call in calls if call.get('name') == run_reports.TOOL_NAME]
    context = decode(read(directory / run_reports.CONTEXT_FILE, 4096))
    report = run_reports.read_report(directory, run_id, context.get('nonce'))
    checks['fresh_reporting_artifact'] = (report is not None and report.get('outcome') == 'succeeded'
                                        and result.get('worker_report') == report
                                        and result.get('report_source') == status.get('report_source') == 'report_result'
                                        and result.get('report_error') is None and status.get('report_error') is None)
    checks['report_tool_evidence'] = False
    checks['reporting_is_final_contiguous_phase'] = bool(report_calls) and calls[-len(report_calls):] == report_calls
    checks['report_validation_recovery_only'] = False
    maximum_attempts = 3 if allow_report_recovery else 1
    if 1 <= len(report_calls) <= maximum_attempts:
        valid_failures = True
        for call in report_calls[:-1]:
            response = responses.get(call['id'], {})
            receipt = content_json(response)
            validation_code = None
            try:
                run_reports.validate_report(call.get('input'))
            except run_reports.ReportError as error:
                validation_code = error.code
            valid_failures = valid_failures and (response.get('is_error') is True
                and isinstance(receipt, dict) and receipt.get('ok') is False
                and receipt.get('code') == 'INVALID_REPORT' and receipt.get('recorded') is False
                and validation_code == 'INVALID_REPORT')
        checks['report_validation_recovery_only'] = valid_failures
    if report_calls and calls[-1] == report_calls[-1] and report_calls[-1]['id'] in responses:
        publication = report_calls[-1]
        response = responses[publication['id']]
        receipt = content_json(response)
        checks['report_tool_evidence'] = (publication.get('input') == report and not response.get('is_error', False)
                                        and receipt.get('ok') is True
                                        and receipt.get('recorded') is True and receipt.get('run_id') == run_id
                                        and receipt.get('independently_verified') is False
                                        and receipt.get('outcome') == report.get('outcome'))
    actions = [call for call in calls if call.get('name') != run_reports.TOOL_NAME]
    if fixture == 'workspace':
        records_raw = read(workdir / 'records.json')
        expected = aggregate(decode(records_raw))
        actual = decode(read(workdir / 'summary.json'))
        checks['original_input_unchanged'] = digest(records_raw) == manifest.get('records_sha256') and expected['fixture_id'] == manifest.get('fixture_id')
        checks['independent_aggregate'] = exact_json(actual, expected)
        checks['only_scoped_fixture_files'] = {path.name for path in workdir.iterdir()} == {'records.json', 'aggregate.py', 'summary.json'}
        checks['workspace_exact_action_sequence'] = [call.get('name') for call in actions] == ['Read', 'Write', 'Bash', 'Read']
        checks['workspace_exact_paths_and_content'] = False
        checks['workspace_exact_execution_command'] = False
        checks['workspace_observed_output_readback'] = False
        script_raw = read(workdir / 'aggregate.py')
        script = script_raw.decode('utf-8')
        tree = ast.parse(script, filename='aggregate.py')
        imports = [name.name for node in ast.walk(tree) if isinstance(node, ast.Import) for name in node.names]
        imports += [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        checks['workspace_standard_library_imports'] = bool(imports) and all(name in {'json', 'collections', 'pathlib'} for name in imports)
        if len(actions) == 4:
            read_input, write_input, bash_input, readback_input = [call.get('input', {}) for call in actions]
            def target(value):
                return (workdir / value).resolve() if isinstance(value, str) else None
            checks['workspace_exact_paths_and_content'] = (target(read_input.get('file_path')) == workdir / 'records.json'
                and target(write_input.get('file_path')) == workdir / 'aggregate.py'
                and isinstance(write_input.get('content'), str) and write_input['content'] == script)
            checks['workspace_exact_execution_command'] = (bash_input.get('command') == 'python3 aggregate.py'
                and set(bash_input).issubset({'command', 'description', 'timeout', 'run_in_background'})
                and bash_input.get('run_in_background', False) is False)
            if actions[3]['id'] in responses:
                observed_output = native_read_json(responses[actions[3]['id']])
                checks['workspace_observed_output_readback'] = (target(readback_input.get('file_path')) == workdir / 'summary.json'
                    and set(readback_input) == {'file_path'} and exact_json(observed_output, actual)
                    and exact_json(observed_output, expected))
        evidence = {'records_sha256': digest(records_raw), 'summary_sha256': digest(read(workdir / 'summary.json')),
                    'script_sha256': digest(script_raw),
                    'record_count': expected['record_count'], 'group_count': len(expected['groups'])}
    else:
        checks['services_exactly_one_offline_call'] = len(actions) == 1 and actions[0].get('name') == TOOLS[fixture][0] and actions[0].get('input') == {}
        checks['services_offline_result'] = False
        if len(actions) == 1 and actions[0]['id'] in responses:
            observed = content_json(responses[actions[0]['id']])
            services = observed.get('services', {})
            checks['services_offline_result'] = (observed.get('profile') == 'services' and observed.get('compatible') is True
                and observed.get('catalog_ready') is True and observed.get('config_valid') is True
                and observed.get('network_used') is False and observed.get('authentication_verified') is False
                and set(observed.get('tool_names', [])) == set(service_profiles.RAW_READ_TOOLS)
                and set(services) == set(service_profiles.config.SERVICES)
                and all(isinstance(value, dict) and value.get('network_used') is False and value.get('authentication_verified') is False
                        and value.get('read_access_verified') is False and value.get('write_access_verified') is False for value in services.values()))
        checks['no_fixture_files_created'] = not any(workdir.iterdir())
        evidence = {'scope': 'Offline adapter capabilities only; remote authentication and target access were not tested.'}
    return {'accepted': all(checks.values()), 'run_id': run_id, 'fixture': fixture, 'contract': contract, 'checks': checks,
            'evidence': evidence, 'requested_model': model,
            'model_provenance': 'Pinned requested CLI route verified; actual upstream model/provider remains unverified.',
            'tool_call_counts': {name: sum(call.get('name') == name for call in calls) for name in sorted(expected_tools)}}
