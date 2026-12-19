"""Dynamic credential references and bounded authenticated HTTPS transport."""
from __future__ import annotations

import base64
import ctypes
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import selectors
import socket
import ssl
import stat
import subprocess
import time
import urllib.parse

MAX_RESPONSE = 2 * 1024 * 1024
MAX_SECRET = 16384
SENSITIVE = re.compile(r'(?i)^(?:access_?token|refresh_?token|api_?key|authorization|password|passwd|client_secret|private_key|cookie|set-cookie|secret|token)$')


class IntegrationError(ValueError):
    def __init__(self, code, message, details=None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


def fail(code, message, details=None):
    raise IntegrationError(code, message, details)


def bounded_command(argv, *, input_data=None, timeout=15, limit=MAX_SECRET, env=None, cwd=None):
    """Bound input and output concurrently, including a child that stops reading."""
    process = subprocess.Popen(argv, stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=cwd)
    deadline = time.monotonic() + timeout
    output = bytearray()
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ, 'out')
            pending = memoryview(input_data or b'')
            if input_data is not None:
                os.set_blocking(process.stdin.fileno(), False)
                if pending:
                    selector.register(process.stdin, selectors.EVENT_WRITE, 'in')
                else:
                    process.stdin.close()
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    fail('CREDENTIAL_TIMEOUT', 'The local provider did not respond in time.')
                for key, _ in selector.select(min(remaining, 0.1)):
                    if key.data == 'in':
                        try:
                            written = os.write(key.fileobj.fileno(), pending[:4096])
                            pending = pending[written:]
                        except (BlockingIOError, InterruptedError):
                            # Readiness is advisory. Retain the exact suffix
                            # and retry within the original command deadline.
                            continue
                        except BrokenPipeError:
                            pending = pending[len(pending):]
                        if not pending:
                            selector.unregister(key.fileobj)
                            key.fileobj.close()
                    else:
                        block = os.read(key.fileobj.fileno(), min(8192, limit + 1 - len(output)))
                        if not block:
                            selector.unregister(key.fileobj)
                            continue
                        output.extend(block)
                        if len(output) > limit:
                            fail('CREDENTIAL_INVALID', 'The local provider response exceeded its limit.')
            code = process.wait(timeout=max(0.01, deadline - time.monotonic()))
        if code:
            fail('CREDENTIAL_UNAVAILABLE', 'The configured local provider is unavailable; complete its login or unlock step.')
        return bytes(output)
    except subprocess.TimeoutExpired:
        fail('CREDENTIAL_TIMEOUT', 'The local provider did not respond in time.')
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)
        for stream in (process.stdin, process.stdout):
            if stream is not None and not stream.closed:
                stream.close()


def read_private_json(path, limit=256 * 1024):
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > limit:
                fail('CREDENTIAL_INVALID', 'Credential file must be a bounded regular file owned by this user.')
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            fail('CREDENTIAL_INVALID', 'Credential file is too large.')
        return json.loads(raw)
    except (OSError, ValueError, UnicodeError):
        fail('CREDENTIAL_UNAVAILABLE', 'The configured credential file is missing or invalid.')


def valid_host(value):
    if not isinstance(value, str) or len(value) > 253 or value != value.lower() or not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', value) or '..' in value:
        fail('INVALID_CONFIG', 'Host must be an explicit lowercase DNS hostname without a scheme, path, or port.')
    return value


def validate_reference(reference):
    if not isinstance(reference, dict):
        fail('NOT_CONFIGURED', 'Configure a credential reference, not a token in a task or config file.')
    kind = reference.get('kind')
    if kind == 'env':
        if set(reference) != {'kind', 'name'} or not isinstance(reference['name'], str) or not re.fullmatch(r'[A-Z][A-Z0-9_]{0,127}', reference['name']):
            fail('INVALID_CONFIG', 'Environment credentials require only kind and a valid variable name.')
    elif kind == 'keychain':
        if set(reference) != {'kind', 'service', 'account'}:
            fail('INVALID_CONFIG', 'Keychain credentials require kind, service, and account.')
        if not isinstance(reference['service'], str) or not re.fullmatch(r'claude-harness/[a-z0-9-]{1,63}', reference['service']):
            fail('INVALID_CONFIG', 'Use a dedicated claude-harness/SERVICE Keychain item.')
        if not isinstance(reference['account'], str) or not re.fullmatch(r'[A-Za-z0-9._@-]{1,128}', reference['account']):
            fail('INVALID_CONFIG', 'Keychain account alias has an invalid format.')
    elif kind == 'terraform_cli':
        if set(reference) != {'kind', 'host'}:
            fail('INVALID_CONFIG', 'Terraform credentials require kind and the exact host.')
        valid_host(reference['host'])
    else:
        fail('INVALID_CONFIG', 'Supported credential references are env, keychain, and terraform_cli.')
    return kind


def credential(cfg):
    """Resolve on every request; returned values never enter a model tool schema."""
    reference = cfg.get('credential')
    kind = validate_reference(reference)
    if kind == 'env':
        value = os.environ.get(reference['name'], '')
    elif kind == 'keychain':
        value = bounded_command(['/usr/bin/security', 'find-generic-password', '-s', reference['service'],
                                 '-a', reference['account'], '-w']).decode('utf-8').rstrip('\n')
    else:
        host = reference['host']
        # Terraform's documented hostname mapping uses underscores for dots and
        # double underscores for hyphens. An explicit env reference is also supported.
        variable = 'TF_TOKEN_' + host.replace('.', '_').replace('-', '__')
        value = os.environ.get(variable, '')
        if not value:
            data = read_private_json(Path.home() / '.terraform.d/credentials.tfrc.json')
            entries = data.get('credentials') if isinstance(data, dict) else None
            entry = entries.get(host) if isinstance(entries, dict) else None
            if entry is not None and not isinstance(entry, dict):
                fail('CREDENTIAL_INVALID', 'The selected Terraform credential entry has an invalid shape.')
            value = entry.get('token', '') if isinstance(entry, dict) else ''
    if not isinstance(value, str) or not value:
        fail('CREDENTIAL_MISSING', 'The configured credential is missing. Complete the provider login or local credential setup.')
    if len(value.encode('utf-8')) > MAX_SECRET or any(ord(c) < 32 or ord(c) == 127 for c in value):
        fail('CREDENTIAL_INVALID', 'Credential contains unsupported characters or exceeds its size limit.')
    return value


def credential_status(cfg):
    try:
        kind = validate_reference(cfg.get('credential'))
        if kind == 'keychain':
            return {'configured': True, 'credential_available': None, 'source': kind, 'probe_required': True}
        credential(cfg)
        return {'configured': True, 'credential_available': True, 'source': kind, 'authenticated': None}
    except IntegrationError as error:
        return {'configured': isinstance(cfg.get('credential'), dict), 'credential_available': False,
                'source': cfg.get('credential', {}).get('kind') if isinstance(cfg.get('credential'), dict) else None,
                'code': error.code, 'authenticated': None}


def keychain_store(reference, value):
    """Operator-only Keychain write through Security.framework, never argv."""
    if validate_reference(reference) != 'keychain':
        fail('INVALID_CONFIG', 'Select a dedicated Keychain credential reference first.')
    if not isinstance(value, str) or not value or len(value.encode()) > MAX_SECRET or any(ord(c) < 32 or ord(c) == 127 for c in value):
        fail('CREDENTIAL_INVALID', 'Credential must be nonempty bounded text without control characters.')
    security = ctypes.CDLL('/System/Library/Frameworks/Security.framework/Security')
    foundation = ctypes.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    pointer = ctypes.c_void_p
    unsigned = ctypes.c_uint32
    security.SecKeychainFindGenericPassword.argtypes = [pointer,unsigned,pointer,unsigned,pointer,pointer,pointer,ctypes.POINTER(pointer)]
    security.SecKeychainFindGenericPassword.restype = ctypes.c_int32
    security.SecKeychainAddGenericPassword.argtypes = [pointer,unsigned,pointer,unsigned,pointer,unsigned,pointer,ctypes.POINTER(pointer)]
    security.SecKeychainAddGenericPassword.restype = ctypes.c_int32
    security.SecKeychainItemModifyAttributesAndData.argtypes = [pointer,pointer,unsigned,pointer]
    security.SecKeychainItemModifyAttributesAndData.restype = ctypes.c_int32
    foundation.CFRelease.argtypes = [pointer]
    service, account, secret = [ctypes.create_string_buffer(x.encode()) for x in (reference['service'], reference['account'], value)]
    item = pointer()
    result = security.SecKeychainFindGenericPassword(None,len(service.value),service,len(account.value),account,None,None,ctypes.byref(item))
    try:
        if result == -25300:
            result = security.SecKeychainAddGenericPassword(None,len(service.value),service,len(account.value),account,len(secret.value),secret,ctypes.byref(item))
        elif result == 0:
            result = security.SecKeychainItemModifyAttributesAndData(item,None,len(secret.value),secret)
        if result:
            fail('KEYCHAIN_FAILED', 'macOS did not save the credential; complete any local Keychain authorization step.', {'os_status': result})
    finally:
        ctypes.memset(ctypes.addressof(secret), 0, ctypes.sizeof(secret))
        if item:
            foundation.CFRelease(item)


def base_parts(cfg):
    value = cfg.get('base_url')
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) <= 32 for c in value):
        fail('NOT_CONFIGURED', 'Configure an exact HTTPS service base URL.')
    parts = urllib.parse.urlsplit(value)
    if parts.scheme != 'https' or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
        fail('INVALID_CONFIG', 'Service base URL must use HTTPS and contain no credentials, query, or fragment.')
    valid_host(parts.hostname)
    try:
        if parts.port not in (None,443):
            fail('INVALID_CONFIG', 'Only HTTPS port 443 is supported by this adapter.')
    except ValueError:
        fail('INVALID_CONFIG', 'Invalid HTTPS port.')
    if '%' in parts.path or '\\' in parts.path or any(x in ('.','..') for x in parts.path.split('/')):
        fail('INVALID_CONFIG', 'Service base URL path must be a literal path without traversal.')
    return parts


def safe_result(value, secrets=(), depth=0):
    if depth > 30:
        return '[truncated nesting]'
    if isinstance(value, dict):
        return {str(k): safe_result(v,secrets,depth+1) for k,v in value.items() if not SENSITIVE.fullmatch(str(k))}
    if isinstance(value, list):
        return [safe_result(v,secrets,depth+1) for v in value]
    if isinstance(value, str):
        for secret in secrets:
            if secret:
                value = value.replace(secret,'[REDACTED]')
    return value


class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout):
        context = ssl.create_default_context()
        super().__init__(host, timeout=timeout, context=context)
        self.address = address

    def connect(self):
        connection = socket.create_connection((self.address,443),self.timeout)
        try:
            self.sock = self._context.wrap_socket(connection,server_hostname=self.host)
        except BaseException:
            connection.close()
            raise


def request_json(cfg, *, method='GET', path, params=None, body=None):
    parts = base_parts(cfg)
    if method not in {'GET','POST','PUT'}:
        fail('METHOD_DENIED', 'HTTP method is not supported.')
    if not isinstance(path,str) or not path.startswith('/') or path.startswith('//') or len(path)>4096 or any(c in path for c in ('?','#','\\','\r','\n')):
        fail('INVALID_PATH', 'Adapter must supply an exact relative API path.')
    if any(x in ('.','..') for x in urllib.parse.unquote(path).split('/')):
        fail('INVALID_PATH', 'API path traversal is not supported.')
    if params is not None and (not isinstance(params,dict) or len(params)>20 or any(not isinstance(k,str) or isinstance(v,(dict,list)) for k,v in params.items())):
        fail('INVALID_ARGUMENTS', 'Query parameters must be a bounded scalar map.')
    auth = cfg.get('auth_type','bearer')
    secret = credential(cfg) if auth != 'none' else ''
    headers = {'Accept':'application/json','User-Agent':'claude-harness-services/1.0','Accept-Encoding':'identity'}
    target = parts.path.rstrip('/') + path
    sensitive = [secret]
    if auth == 'bearer':
        headers['Authorization'] = 'Bearer ' + secret
    elif auth == 'basic':
        user = cfg.get('username')
        if not isinstance(user,str) or not user or ':' in user or any(ord(c)<32 for c in user):
            fail('INVALID_CONFIG','Basic authentication requires a configured username without control characters.')
        encoded = base64.b64encode((user+':'+secret).encode()).decode()
        sensitive.append(encoded)
        headers['Authorization'] = 'Basic ' + encoded
    elif auth == 'telegram_bot':
        if parts.hostname != 'api.telegram.org' or parts.path not in ('','/') or not re.fullmatch(r'[0-9]{5,20}:[A-Za-z0-9_-]{20,160}',secret):
            fail('INVALID_CONFIG','Telegram Bot API requires its official origin and a valid bot credential.')
        target = '/bot' + secret + path
    elif auth != 'none':
        fail('INVALID_CONFIG','Unsupported authentication type.')
    if params:
        target += '?' + urllib.parse.urlencode(params)
    payload = None if body is None else json.dumps(body,ensure_ascii=False,allow_nan=False).encode()
    if payload is not None:
        if len(payload)>256*1024 or method=='GET':
            fail('INVALID_ARGUMENTS','Request body is too large or is invalid for GET.')
        headers['Content-Type']='application/json; charset=utf-8'
    connection = response = None
    try:
        addresses = [item[4][0] for item in socket.getaddrinfo(parts.hostname,443,type=socket.SOCK_STREAM)]
        if not addresses or (not cfg.get('allow_private_network',False) and any(not ipaddress.ip_address(a).is_global for a in addresses)):
            fail('NETWORK_TARGET_DENIED','Service resolves to a nonpublic address; a reviewed private-network configuration is required.')
        connection = PinnedHTTPSConnection(parts.hostname,addresses[0],15)
        deadline = time.monotonic()+30
        connection.request(method,target,body=payload,headers=headers)
        active_socket = connection.sock
        response = connection.getresponse()
        status = response.status
        if status in (401,403):
            fail('AUTH_REQUIRED' if status==401 else 'ACCESS_DENIED','Service rejected authentication or scope; renew the selected credential or review the target account.',{'http_status':status,'retrySafe':method=='GET'})
        if status == 429:
            retry_after = response.getheader('Retry-After','')
            fail('RATE_LIMITED','Service rate limit reached; no automatic retry was performed.',{'retry_after_seconds':int(retry_after) if retry_after.isdigit() else None,'retrySafe':method=='GET'})
        if 300<=status<400:
            fail('REDIRECT_DENIED','Authenticated redirects are not followed; configure the service canonical HTTPS base URL.',{'http_status':status,'retrySafe':False})
        if not 200<=status<300:
            fail('HTTP_ERROR','Service API returned an unsuccessful response.',{'http_status':status,'retrySafe':method=='GET'})
        if response.getheader('Content-Encoding','identity').lower() not in ('','identity'):
            fail('RESPONSE_ENCODING','Compressed API responses are not accepted.')
        expected_length = response.length
        if expected_length is not None and expected_length > MAX_RESPONSE:
            fail('RESPONSE_TOO_LARGE','Service response exceeded 2 MiB; request a smaller page.')
        data=bytearray()
        while not response.isclosed():
            remaining=deadline-time.monotonic()
            if remaining<=0:
                fail('NETWORK_TIMEOUT','Service response exceeded its time limit.',{'retrySafe':method=='GET'})
            # getresponse() detaches connection-close sockets; the response
            # still owns that same socket until its body has been consumed.
            if active_socket:
                active_socket.settimeout(min(remaining,15))
            # A filling read can wait indefinitely while a peer dribbles bytes
            # within each socket timeout. Recheck the budget after each read.
            block=response.read1(min(65536,MAX_RESPONSE+1-len(data)))
            if not block:
                break
            data.extend(block)
            if len(data)>MAX_RESPONSE:
                fail('RESPONSE_TOO_LARGE','Service response exceeded 2 MiB; request a smaller page.')
        if expected_length is not None and len(data) != expected_length:
            fail('INVALID_RESPONSE','Service response ended before its declared length.',{'retrySafe':method=='GET'})
        try:
            parsed=json.loads(data)
        except (ValueError,UnicodeError):
            fail('INVALID_RESPONSE','Service did not return readable JSON.')
        return safe_result(parsed,sensitive)
    except IntegrationError:
        raise
    except TimeoutError:
        # A socket can exhaust the remaining body budget inside read1(),
        # before the loop gets another chance to check the deadline.
        fail('NETWORK_TIMEOUT','Service request exceeded its time limit.',{'retrySafe':method=='GET'})
    except (OSError,http.client.HTTPException,ValueError):
        fail('NETWORK_ERROR','Service request failed; no automatic retry was performed.',{'retrySafe':method=='GET'})
    finally:
        if response:
            response.close()
        if connection:
            connection.close()
