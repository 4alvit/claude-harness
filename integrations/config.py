"""Private service targets and credential references; never inline credentials."""
import json
import os
from pathlib import Path
import stat
import tempfile

from .common import base_parts, fail, read_private_json, valid_host, validate_reference

ROOT = Path(__file__).resolve().parents[1]
SERVICES = ('github', 'gitlab', 'slack', 'confluence', 'terraform', 'telegram', 'irc')
FIELDS = {
    'github': {'host', 'account', 'repositories'},
    'gitlab': {'host', 'account', 'projects'},
    'slack': {'base_url', 'auth_type', 'credential', 'team_id', 'channel_ids'},
    'confluence': {'base_url', 'auth_type', 'credential', 'username', 'deployment', 'space_keys', 'allow_private_network'},
    'terraform': {'base_url', 'auth_type', 'credential', 'organizations', 'workspace_names', 'allow_private_network'},
    'telegram': {'base_url', 'auth_type', 'credential', 'chat_ids'},
    'irc': {'server', 'port', 'tls', 'nickname', 'sasl_mechanism', 'sasl_username', 'credential'},
}
LISTS = {'repositories', 'projects', 'channel_ids', 'space_keys', 'organizations', 'workspace_names', 'chat_ids'}


def location():
    return Path(os.environ.get('HARNESS_SERVICES_CONFIG', str(ROOT / '.state/services.json'))).expanduser().absolute()


def validate(value):
    if not isinstance(value, dict) or set(value) != {'schema_version', 'services'} or type(value['schema_version']) is not int or value['schema_version'] != 1 or not isinstance(value['services'], dict):
        fail('INVALID_CONFIG', 'Expected schema_version 1 and a services object.')
    for service, cfg in value['services'].items():
        if service not in SERVICES or not isinstance(cfg, dict) or set(cfg) - FIELDS[service] - {'enabled'}:
            fail('INVALID_CONFIG', 'Unknown service or field; inline secrets are not allowed.')
        for key, item in cfg.items():
            if key == 'credential':
                validate_reference(item)
            elif key in LISTS:
                if not isinstance(item, list) or len(item) > 100 or any(not isinstance(x, str) or not x or len(x) > 512 or any(ord(c) < 32 for c in x) for x in item):
                    fail('INVALID_CONFIG', 'Scope lists require at most 100 bounded string identifiers.')
            elif key in {'tls', 'allow_private_network', 'enabled'}:
                if type(item) is not bool:
                    fail('INVALID_CONFIG', 'Configuration flags must be booleans.')
            elif key == 'port':
                if type(item) is not int or not 1 <= item <= 65535:
                    fail('INVALID_CONFIG', 'IRC port must be between 1 and 65535.')
            elif not isinstance(item, str) or not item or len(item) > 2048 or any(ord(c) <= 31 or ord(c) == 127 for c in item):
                fail('INVALID_CONFIG', 'Configuration strings must be bounded and contain no control characters.')
        if 'host' in cfg:
            valid_host(cfg['host'])
        if 'server' in cfg:
            valid_host(cfg['server'])
        if 'base_url' in cfg:
            base_parts(cfg)
        auth = cfg.get('auth_type')
        allowed_auth = {'slack': {'bearer'}, 'confluence': {'bearer', 'basic'},
                        'terraform': {'bearer'}, 'telegram': {'telegram_bot'}}
        if auth is not None and service in allowed_auth and auth not in allowed_auth[service]:
            fail('INVALID_CONFIG', 'Authentication type is unsupported for this service.')
        if service == 'confluence' and 'deployment' in cfg and cfg['deployment'] not in {'cloud', 'data_center'}:
            fail('INVALID_CONFIG', 'Confluence deployment must be cloud or data_center.')
        if auth == 'basic' and (not cfg.get('username') or ':' in cfg['username']):
            fail('INVALID_CONFIG', 'Basic authentication requires an explicit username without colons.')
        ref = cfg.get('credential', {})
        if ref.get('kind') == 'terraform_cli' and (service != 'terraform' or base_parts(cfg).hostname != ref['host']):
            fail('INVALID_CONFIG', 'Terraform CLI credentials must match the Terraform API hostname.')
        if service in {'slack', 'telegram'} and cfg.get('base_url') not in ({'https://slack.com/api'} if service == 'slack' else {'https://api.telegram.org'}):
            fail('INVALID_CONFIG', 'Slack and Telegram require their fixed official API origin.')
    return value


def load():
    path = location()
    if not path.exists() and not path.is_symlink():
        return {'schema_version': 1, 'services': {}}
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        fail('INVALID_CONFIG', 'Service config must be a private regular file owned by this user (chmod 600).')
    return validate(read_private_json(path))


def save(value):
    validate(value)
    path = location()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_uid != os.getuid())):
        fail('INVALID_CONFIG', 'Refusing to replace a symlink or foreign config file.')
    descriptor, temporary = tempfile.mkstemp(prefix='.services-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w') as stream:
            json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=False)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
