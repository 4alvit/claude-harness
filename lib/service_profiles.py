"""Shared service catalogs, MCP launch configuration, and honest offline readiness.

No discovery scans, account switches, Keychain reads, or network requests occur in
readiness(). Identity probes require one explicitly selected configured service.
"""
from __future__ import annotations

from pathlib import Path
import os
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from integrations import common, config, git_hosts, messaging, services_mcp, work_services

RAW_READ_TOOLS = tuple(sorted(services_mcp.TOOLS))
RAW_WRITE_TOOLS = tuple(sorted(services_mcp.WRITE_TOOLS))
READ_TOOLS = tuple('mcp__services__' + name for name in RAW_READ_TOOLS)
WRITE_TOOLS = tuple('mcp__services__' + name for name in RAW_WRITE_TOOLS)
PROFILES = ('services', 'services-write')


def mode_for(profile='services'):
    if profile not in PROFILES:
        raise ValueError('Service profile must be services or services-write')
    return 'write' if profile == 'services-write' else 'read'


def tool_names(profile='services'):
    return list(READ_TOOLS + (WRITE_TOOLS if mode_for(profile) == 'write' else ()))


def mcp_config(root=ROOT, profile='services', python=None):
    """Return an absolute launch command without serializing any credential values."""
    launcher = str(Path(root).resolve() / 'integrations/services-mcp')
    command = str(python) if python is not None else launcher
    args = ([launcher] if python is not None else []) + ['--mode', mode_for(profile)]
    return {'mcpServers': {'services': {'command': command, 'args': args}}}


def _offline(service, services):
    cfg = services.get(service)
    result = {
        'service': service, 'configured': cfg is not None,
        'configuration_valid': False, 'local_prerequisites_present': False,
        'authentication_verified': False, 'read_access_verified': False,
        'write_access_verified': False, 'network_used': False,
    }
    if cfg is None:
        return {**result, 'state': 'unconfigured'}
    if cfg.get('enabled') is False:
        return {**result, 'configuration_valid': True, 'state': 'disabled'}
    try:
        if service in ('github', 'gitlab'):
            settings, host, account = git_hosts.configuration(service, services)
            executable = shutil.which(git_hosts.CLI[service])
            key = 'repositories' if service == 'github' else 'projects'
            targets = settings.get(key)
            if targets is not None:
                for target in targets:
                    git_hosts.target_name(service, target)
            # Check only the host associated with existing token variables; no
            # token is read, serialized, extracted, or sent by this operation.
            git_hosts.cli_environment(service, host)
            return {**result, 'configuration_valid': True, 'host': host,
                    'account_pinned': account is not None, 'cli_available': executable is not None,
                    'target_allowlist_configured': targets is not None,
                    'allowed_target_count': len(targets) if targets is not None else None,
                    'write_prerequisites_present': bool(account and targets and executable),
                    'local_prerequisites_present': executable is not None,
                    'credential_available': None,
                    'state': 'not_verified' if executable else 'cli_missing'}
        if service in ('slack', 'confluence', 'terraform'):
            selected = work_services.configured_service(services, service)
            detail = work_services.status(service, {}, services)
            credential = detail.get('credential', {})
        elif service == 'telegram':
            selected = messaging.telegram_config(services)
            detail = messaging.telegram_status({}, services)
            credential = {'credential_available': detail.get('credential_available'),
                          'source': detail.get('credential_source'),
                          'probe_required': detail.get('credential_probe_required', False)}
        else:
            detail = messaging.irc_status(services)
            return {**result, 'configuration_valid': all(detail.get('checks', {}).values()),
                    'host': cfg.get('server'), 'state': 'adapter_not_implemented',
                    'local_prerequisites_present': detail.get('prerequisites_present', False),
                    'connection_adapter_implemented': False,
                    'credential_available': detail.get('credential_available'),
                    'missing_or_unsupported': detail.get('missing_or_unsupported', [])}
        scope_key = {'slack': 'channel_ids', 'confluence': 'space_keys',
                     'terraform': 'organizations', 'telegram': 'chat_ids'}[service]
        scopes = selected.get(scope_key)
        credential_available = credential.get('credential_available')
        local_present = credential_available is True
        return {**result, 'configuration_valid': True, 'host': common.base_parts(selected).hostname,
                'state': detail.get('state', 'not_verified'),
                'local_prerequisites_present': local_present,
                'credential_available': credential_available,
                'credential_source': credential.get('source'),
                'credential_probe_required': bool(credential.get('probe_required')),
                'target_allowlist_configured': scopes is not None,
                'allowed_target_count': len(scopes) if scopes is not None else None,
                'write_prerequisites_present': bool(local_present and scopes and service != 'terraform')}
    except (common.IntegrationError, git_hosts.GitHostError) as error:
        return {**result, 'state': 'configuration_error', 'code': error.code}


def check_service(service, probe=False):
    """Inspect one configured service; only explicit probe=True can contact it."""
    if service not in config.SERVICES or type(probe) is not bool:
        raise ValueError('Select a known service and a boolean probe value')
    services = config.load()['services']
    result = _offline(service, services)
    if not probe or not result['configuration_valid'] or service == 'irc' or result.get('state') == 'disabled':
        return {**result, 'probe_requested': probe}
    arguments = {} if service in ('github', 'gitlab') else {'probe': True}
    detail = services_mcp.call_bounded(service + '_status', arguments)
    verified = detail.get('authenticated') is True or detail.get('verified') is True
    return {**result, 'probe_requested': True, 'authentication_verified': verified,
            'state': 'authenticated' if verified else 'probe_failed',
            'probe': detail,
            # This marks use of the probe path, including a rejected/failed
            # request. It does not assert that a network connection succeeded.
            'network_used': True if verified else None, 'identity_probe_attempted': True}


def readiness(profile='services'):
    """Adapter readiness is separate from authenticated access to any target."""
    mode = mode_for(profile)
    result = {'profile': profile, 'compatible': True, 'catalog_ready': True,
              'config_valid': False, 'configuration_present': config.location().exists(),
              'config': str(config.location()), 'network_used': False,
              'authentication_verified': False, 'services': {},
              'tool_names': list(RAW_READ_TOOLS + (RAW_WRITE_TOOLS if mode == 'write' else ())),
              'next_step': 'Select a configured service and run bin/services status SERVICE --probe to check identity. Then verify the exact task target separately.'}
    try:
        value = config.load()
        result['config_valid'] = True
        result['services'] = {name: _offline(name, value['services']) for name in config.SERVICES}
        result['configured_count'] = len(value['services'])
    except common.IntegrationError as error:
        result.update(compatible=False, code=error.code, error=str(error), configured_count=0)
    return result
