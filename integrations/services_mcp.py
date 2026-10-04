"""Bounded stdio MCP dispatch with fresh configuration and credentials per call."""
import argparse
import json
import os
from pathlib import Path
import sys

from . import common, config, git_hosts, messaging, work_services

MODULES = (git_hosts, work_services, messaging)
TOOLS = {name: tool for module in MODULES for name, tool in module.TOOLS.items()}
WRITE_TOOLS = {name: tool for module in MODULES for name, tool in module.WRITE_TOOLS.items()}
TOOLS['services_status'] = {
    'name': 'services_status',
    'description': 'Offline catalog, configured target, and credential-prerequisite summary for all service adapters. Never contacts services or unlocks Keychain; readiness is not authenticated identity or access. No message or workspace content is read.',
    'inputSchema': {'type': 'object', 'properties': {}, 'additionalProperties': False},
}
ROOT = Path(__file__).resolve().parents[1]
MAX_REQUEST = 300 * 1024
MAX_OUTPUT = 2 * 1024 * 1024


def dispatch(name, args, mode='read'):
    if mode not in ('read', 'write'):
        common.fail('INVALID_MODE', 'Service mode must be read or write.')
    catalog = TOOLS | (WRITE_TOOLS if mode == 'write' else {})
    if not isinstance(name, str) or name not in catalog:
        common.fail('TOOL_DENIED', 'Tool is absent from this profile. External writes require services-write and an authorized task.')
    if not isinstance(args, dict):
        common.fail('INVALID_ARGUMENTS', 'Arguments must be an object.')
    if name == 'services_status':
        if args:
            common.fail('INVALID_ARGUMENTS', 'services_status accepts only an empty object.')
        from lib.service_profiles import readiness
        return readiness('services-write' if mode == 'write' else 'services')
    cfg = config.load()['services']
    service = name.split('_', 1)[0]
    if cfg.get(service, {}).get('enabled') is False:
        common.fail('DISABLED', 'This service is disabled in local configuration.')
    for module in MODULES:
        if name in module.TOOLS or name in module.WRITE_TOOLS:
            return module.call(name, args, cfg)


def guarded(name, args, mode):
    try:
        return dispatch(name, args, mode)
    except common.IntegrationError as error:
        result = {'ok': False, 'code': error.code, 'error': str(error), **error.details}
        if isinstance(name, str) and name in WRITE_TOOLS:
            result['retrySafe'] = False
        return result
    except Exception:
        return {'ok': False, 'code': 'INTEGRATION_FAILED', 'error': 'Service call failed; raw data and credentials are suppressed.', 'retrySafe': False}


def call_bounded(name, args, mode='read'):
    if mode not in ('read', 'write'):
        return {'ok': False, 'code': 'INVALID_MODE', 'retrySafe': False}
    try:
        request = json.dumps({'name': name, 'arguments': args}, allow_nan=False).encode()
    except (TypeError, ValueError, UnicodeError, RecursionError):
        return {'ok': False, 'code': 'INVALID_REQUEST', 'retrySafe': False}
    if len(request) > MAX_REQUEST:
        return {'ok': False, 'code': 'REQUEST_TOO_LARGE', 'retrySafe': False}
    try:
        # Always resolve our own package, regardless of the selected task workdir.
        environment = os.environ.copy()
        environment['PYTHONPATH'] = str(ROOT)
        environment['HARNESS_SERVICES_CONFIG'] = str(config.location())
        raw = common.bounded_command([sys.executable, '-m', 'integrations.services_mcp', '--mode', mode, 'worker'],
                                     input_data=request, timeout=55, limit=MAX_OUTPUT, env=environment, cwd=str(ROOT))
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError('Invalid worker response')
        return result
    except Exception:
        return {'ok': False, 'code': 'WORKER_FAILED', 'error': 'Service worker failed or exceeded its limit; inspect the target before retrying a write.', 'retrySafe': False}


def is_error(result):
    return result.get('ok') is False or result.get('compatible') is False or ('code' in result and result.get('ready') is False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['read', 'write'], default='read')
    parser.add_argument('command', nargs='?', choices=['check', 'worker'])
    args = parser.parse_args()
    os.umask(0o077)
    catalog = TOOLS | (WRITE_TOOLS if args.mode == 'write' else {})
    if args.command == 'worker':
        try:
            raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
            request = json.loads(raw) if len(raw) <= MAX_REQUEST else {}
            result = guarded(request.get('name'), request.get('arguments', {}), args.mode)
        except Exception:
            result = {'ok': False, 'code': 'INVALID_REQUEST', 'retrySafe': False}
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return
    if args.command == 'check':
        from lib.service_profiles import readiness
        result = readiness('services-write' if args.mode == 'write' else 'services')
        print(json.dumps({**result, 'mode': args.mode, 'tool_names': sorted(catalog)}))
        if not result['compatible']:
            sys.exit(2)
        return
    while True:
        line = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if not line:
            break
        if len(line) > MAX_REQUEST:
            break
        request = {}
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or 'id' not in request:
                continue
            method = request.get('method')
            if method == 'initialize':
                result = {'protocolVersion': '2024-11-05', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'claude-harness-services', 'version': '1.0.0'}}
            elif method == 'tools/list':
                result = {'tools': list(catalog.values())}
            elif method == 'ping':
                result = {}
            elif method == 'tools/call':
                params = request.get('params', {})
                name = params.get('name')
                value = call_bounded(name, params.get('arguments', {}), args.mode) if name in catalog else {'ok': False, 'code': 'TOOL_DENIED', 'retrySafe': False}
                result = {'content': [{'type': 'text', 'text': json.dumps(value, ensure_ascii=False, allow_nan=False)}], 'isError': is_error(value)}
            else:
                print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'error': {'code': -32601, 'message': 'Method not found'}}), flush=True)
                continue
            print(json.dumps({'jsonrpc': '2.0', 'id': request['id'], 'result': result}), flush=True)
        except Exception:
            print(json.dumps({'jsonrpc': '2.0', 'id': request.get('id') if isinstance(request, dict) else None, 'error': {'code': -32602, 'message': 'Invalid request'}}), flush=True)


if __name__ == '__main__':
    main()
