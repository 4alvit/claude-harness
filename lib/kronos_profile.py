"""Optional saved-scenario research capability; never a trading interface."""
from __future__ import annotations
import math
import re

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


def _percent(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 'н/д'
    return f'{value * 100:+.4f}%'


def render_saved(brief, quality):
    """Deterministic Russian reference summary for retained, untrusted service data."""
    lines = ['Kronos — исследовательские сценарии, модель не валидирована.']
    if not isinstance(brief, dict) or brief.get('error'):
        lines.append('Сохранённые прогнозы недоступны: ошибка сервиса.')
    else:
        rows = brief.get('results', [])
        if not isinstance(rows, list) or not rows:
            lines.append('Сохранённых прогнозов нет.')
            rows = []
        for row in rows:
            if not isinstance(row, dict):
                lines.append('Некорректная запись прогноза.'); continue
            symbol = str(row.get('symbol', 'н/д'))
            if row.get('available') is not True:
                lines.append(f'{symbol}: сохранённый прогноз отсутствует.'); continue
            summary = row.get('summary') if isinstance(row.get('summary'), dict) else {}
            joint = summary.get('joint_valid_summary')
            lines.append(f"{symbol}: цель {row.get('future_timestamps', [])}; as_of={row.get('as_of', 'н/д')}; generated_at={row.get('generated_at', 'н/д')}; horizon={summary.get('horizon', 'н/д')}; timing={row.get('timing', 'н/д')}; age_seconds={row.get('age_seconds', 'н/д')}.")
            if not isinstance(joint, dict) or joint.get('summary_population') != 'valid_ohlcva_paths_only' or not isinstance(joint.get('path_count'), int) or isinstance(joint.get('path_count'), bool) or joint['path_count'] < 1:
                lines.append('Нет сводки корректных OHLCVA-сценариев; медиана и диапазон не представлены.')
            else:
                q = joint.get('return_quantiles') if isinstance(joint.get('return_quantiles'), dict) else {}
                lines.append(f"OHLCVA-valid {joint['path_count']}/{summary.get('sample_count', 'н/д')}: медиана {_percent(q.get('p50'))}; P10–P90 {_percent(q.get('p10'))} … {_percent(q.get('p90'))}. Популяция: valid_ohlcva_paths_only.")
            lines.append(f"Флаги качества: {row.get('quality_flags', [])}.")
    if not isinstance(quality, dict) or quality.get('error'):
        lines.append('Измеренная точность недоступна: ошибка или отсутствующий ответ.')
    elif quality.get('measured_forecasts') == 0:
        lines.append('Измеренных исходов: 0. Точность пока не измерена.')
    else:
        lines.append(f"Измеренных исходов: {quality.get('measured_forecasts', 'н/д')}; группы качества необходимо сравнивать отдельно по символу, модели, горизонту и конфигурации.")
    lines.append('P10–P90 — распределение выбранных сценариев, не калиброванный доверительный интервал. Торговых рекомендаций нет.')
    return '\n'.join(lines)
