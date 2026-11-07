"""Optional saved-scenario research capability; never a trading interface."""
from __future__ import annotations
import re
import datetime as dt
import hashlib
import json
import math
import os
import stat

READ_TOOLS = ('research_status', 'watchlist_brief', 'forecast_history', 'forecast_quality')
FORECAST_TOOLS = READ_TOOLS + ('forecast',)
PROFILES = ('kronos', 'kronos-forecast')


def server_config(host='mp', remote_command='/home/alvit/.local/share/robinhood-research/bin/robinhood-research'):
    if not isinstance(host, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', host):
        raise ValueError('Use an SSH host alias without options')
    if (not isinstance(remote_command, str) or not re.fullmatch(r'/[A-Za-z0-9_./-]+', remote_command)
            or '..' in remote_command.split('/')):
        raise ValueError('Use an absolute remote executable without shell syntax')
    return {'command': '/usr/bin/ssh', 'args': ['-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=30', host, remote_command]}


def worker_environment(profile):
    if profile not in PROFILES:
        return {}
    return {'MCP_TIMEOUT': '180000', 'MCP_CONNECT_TIMEOUT_MS': '180000',
            'MCP_CONNECTION_NONBLOCKING': '0', 'MCP_TOOL_TIMEOUT': '900000',
            'CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT': '900000'}


SAVED_REPORT_TOOLS = frozenset({'mcp__kronos__watchlist_brief', 'mcp__kronos__forecast_quality'})


def projects_saved_report(profile, selected):
    return profile == 'kronos' and SAVED_REPORT_TOOLS <= set(selected)


def _text(value, limit=128):
    if not isinstance(value, str) or not value or len(value) > limit or any(ord(c) < 32 for c in value):
        raise ValueError('Invalid saved text')
    return value


def _timestamp(value):
    value = _text(value)
    if 'T' not in value:
        raise ValueError('Timestamp requires an explicit time')
    dt.datetime.fromisoformat(value)
    return value  # Preserve precision and an absent or present UTC offset exactly.


def _display_time(value):
    return value + (' [timezone unspecified]' if dt.datetime.fromisoformat(value).tzinfo is None else '')


def _integer(value, minimum=0):
    if type(value) is not int or not minimum <= value <= 1000000:
        raise ValueError('Invalid saved count')
    return value


def _percent(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError('Invalid saved quantile')
    scaled = value * 100
    if not math.isfinite(scaled):
        raise ValueError('Scaled percent is not finite')
    return f'{scaled:+.4f}%'


def _json(value):
    def unique(pairs):
        result = {}
        for key, item in pairs:
            if key in result:
                raise ValueError('Duplicate JSON key')
            result[key] = item
        return result
    return json.loads(value, object_pairs_hook=unique)


def _saved_projection(brief, quality):
    if not isinstance(brief, dict) or brief.get('error') or not isinstance(quality, dict) or quality.get('error'):
        raise ValueError('Saved service failure')
    if brief.get('research_only') is not True or brief.get('calibration_status') != 'unvalidated' or quality.get('calibrated') is not False:
        raise ValueError('Unexpected research/calibration contract')
    rows = brief.get('results')
    if not isinstance(rows, list) or not 1 <= len(rows) <= 16:
        raise ValueError('Invalid saved rows')
    measured = _integer(quality.get('measured_forecasts'))
    if type(quality.get('calibrated')) is not bool:
        raise ValueError('Missing calibration status')
    quality_symbol = quality.get('symbol')
    if quality_symbol is not None:
        quality_symbol = _text(quality_symbol, 24)
    scope = _text(quality.get('scope'))
    assets, unavailable, seen, lines = [], [], set(), ['Saved research; population=valid_ohlcva_paths_only.']
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Invalid saved row')
        symbol = _text(row.get('symbol'), 24)
        if not re.fullmatch(r'[A-Za-z0-9.^=_-]+', symbol) or symbol in seen:
            raise ValueError('Invalid or duplicate symbol')
        seen.add(symbol)
        if row.get('available') is False:
            unavailable.append(symbol)
            lines.append(f'{symbol}: no saved scenario.')
            continue
        if row.get('available') is not True:
            raise ValueError('Unknown availability')
        summary = row.get('summary')
        joint = summary.get('joint_valid_summary') if isinstance(summary, dict) else None
        if not isinstance(joint, dict) or joint.get('summary_population') != 'valid_ohlcva_paths_only':
            raise ValueError('Missing joint-valid population; no close-only substitution')
        count = _integer(joint.get('path_count'), 1)
        samples = _integer(summary.get('sample_count'), 1)
        if count > samples:
            raise ValueError('Invalid population counts')
        q = joint.get('return_quantiles')
        if not isinstance(q, dict):
            raise ValueError('Missing quantiles')
        percents = {key: _percent(q.get(key)) for key in ('p10', 'p50', 'p90')}
        if not q['p10'] <= q['p50'] <= q['p90']:
            raise ValueError('Unordered quantiles')
        targets = row.get('future_timestamps')
        horizon = _integer(summary.get('horizon'), 1)
        if not isinstance(targets, list) or not 1 <= len(targets) <= 5 or len(targets) != horizon:
            raise ValueError('Invalid target horizon')
        targets = [_timestamp(value) for value in targets]
        flags = row.get('quality_flags')
        if not isinstance(flags, list) or len(flags) > 64:
            raise ValueError('Missing quality flags')
        asset = {'symbol': symbol, 'targets': targets, 'as_of': _timestamp(row.get('as_of')),
                 'generated_at': _timestamp(row.get('generated_at')), 'horizon': horizon,
                 'timing': _text(row.get('timing'), 64), 'valid_paths': count, 'sample_count': samples,
                 'return_percent': percents, 'quality_flags': [_text(flag) for flag in flags]}
        assets.append(asset)
        lines.append(f"{symbol}: p50={percents['p50']}, P10/P90={percents['p10']}/{percents['p90']}, "
                     f"valid={count}/{samples}; target={','.join(_display_time(t) for t in targets)}; as_of={_display_time(asset['as_of'])}; "
                     f"generated_at={_display_time(asset['generated_at'])}; horizon={horizon}; timing={asset['timing']}.")
    lines.append(f'measured_forecasts={measured}; quality_symbol={quality_symbol or "all"}; scope={scope}; '
                 f'calibrated={str(quality["calibrated"]).lower()}.')
    if measured == 0:
        lines.append('Accuracy unmeasured: no measured outcomes.')
    lines.append('Research only; model unvalidated. Scenario range is not a calibrated confidence interval.')
    text = '\n'.join(lines)
    if len(text) > 2000:
        raise ValueError('Complete saved summary exceeds compact bound')
    return {'available': True, 'summary': text, 'assets': assets, 'unavailable_symbols': unavailable,
            'population': 'valid_ohlcva_paths_only', 'return_units': 'percent',
            'research_only': True, 'calibration_status': 'unvalidated',
            'quality': {'measured_forecasts': measured, 'symbol': quality_symbol, 'scope': scope,
                        'calibrated': quality['calibrated']}}


def saved_observations(transcript):
    """Project actual linked MCP responses, never model narrative or acceptance."""
    base = {'schema_version': 1, 'kind': 'host_saved_research_observations',
            'scope': 'linked retained MCP tool results; not provider authenticity or task acceptance',
            'independently_accepted': False}
    try:
        with os.fdopen(os.open(transcript, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as handle:
            before = os.fstat(handle.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_size > 8 * 1024 * 1024:
                raise ValueError('Invalid transcript size/type')
            raw = handle.read(8 * 1024 * 1024 + 1)
            after = os.fstat(handle.fileno())
            if len(raw) != before.st_size or (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                raise ValueError('Transcript changed during projection')
        calls, results, tool_ids, result_ids = {}, {}, set(), set()
        for line in raw.splitlines():
            event = _json(line)
            if not isinstance(event, dict) or event.get('type') not in ('assistant', 'user'):
                continue
            message = event.get('message')
            if not isinstance(message, dict) or not isinstance(message.get('content'), list):
                continue
            if message.get('role', event['type']) != event['type']:
                raise ValueError('Conflicting transcript message role')
            for block in message['content']:
                if not isinstance(block, dict):
                    continue
                if event['type'] == 'assistant' and block.get('type') == 'tool_use':
                    identity = _text(block.get('id'))
                    if identity in tool_ids:
                        raise ValueError('Reused tool call identity')
                    tool_ids.add(identity)
                    name = block.get('name')
                    if name == 'mcp__kronos__forecast':
                        raise ValueError('Forecast action attempt in saved-only transcript')
                    if name not in SAVED_REPORT_TOOLS:
                        continue
                    if name in calls.values() or not isinstance(block.get('input'), dict):
                        raise ValueError('Ambiguous saved calls')
                    calls[identity] = name
                elif event['type'] == 'user' and block.get('type') == 'tool_result':
                    identity = _text(block.get('tool_use_id'))
                    if identity not in tool_ids or identity in result_ids:
                        raise ValueError('Unlinked or reused tool result identity')
                    result_ids.add(identity)
                    if identity not in calls:
                        continue
                    if block.get('is_error') or not isinstance(block.get('content'), str):
                        raise ValueError('Ambiguous or failed saved result')
                    results[identity] = _json(block['content'])
        if set(calls.values()) != SAVED_REPORT_TOOLS or set(results) != set(calls):
            raise ValueError('Required saved responses missing')
        payloads = {name: results[identity] for identity, name in calls.items()}
        projected = _saved_projection(payloads['mcp__kronos__watchlist_brief'], payloads['mcp__kronos__forecast_quality'])
        return {**base, **projected, 'transcript_sha256': hashlib.sha256(raw).hexdigest()}
    except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return {**base, 'available': False, 'reason': 'saved_evidence_missing_invalid_or_exceeds_bound'}
