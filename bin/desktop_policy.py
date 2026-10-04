"""Allowlisted desktop tools; observation profile cannot dispatch UI mutations."""
import copy
import math
import re

OBSERVE = frozenset({'app', 'window', 'menu', 'dialog', 'permissions', 'inspect_ui', 'see', 'image', 'sleep',
                     'verify_state', 'space', 'dock'})
DESKTOP = OBSERVE | {'click', 'type', 'press', 'scroll', 'move', 'drag', 'set_value', 'action', 'paste', 'clipboard'}
PASTE_ARGUMENTS = {'text', 'app', 'pid', 'window_id', 'foreground', 'restore_delay_ms'}
PLAINTEXT_UTIS = ('public.utf8-plain-text', 'public.plain-text')
LIFECYCLE_ALIASES = {'all', 'any', 'frontmost', 'foreground', 'active', 'current', 'focused', 'latest'}


def exact_app_selector(value):
    """Require explicit selector syntax; native Peekaboo resolves exact identity."""
    if (not isinstance(value, str) or not value or value != value.strip() or len(value) > 256
            or value.casefold() in LIFECYCLE_ALIASES or value.isdecimal()
            or any(ord(char) < 32 or char in '*?[]/\\' for char in value)):
        return False
    if value.casefold().startswith('pid:'):
        return bool(re.fullmatch(r'PID:[1-9][0-9]{0,9}', value)) and int(value[4:]) <= 2147483647
    return True


def reject(profile, name, arguments):
    if profile not in {'observe', 'desktop'}:
        return 'Unknown capability profile.'
    if not isinstance(name, str):
        return 'Tool name must be a string.'
    if name not in (OBSERVE if profile == 'observe' else DESKTOP):
        return f'Tool {name!r} is outside the {profile} profile.'
    if not isinstance(arguments, dict):
        return 'Arguments must be an object.'
    if name == 'permissions' and arguments:
        return 'Permission inspection accepts no arguments.'
    if name == 'sleep' and (type(arguments.get('duration')) is not int or not 0 <= arguments['duration'] <= 10000):
        return 'Sleep must be an integer between 0 and 10000 milliseconds.'
    if name in {'see', 'image'} and 'path' in arguments:
        return 'Custom capture paths are disabled; use the returned temporary artifact path.'
    if profile == 'observe':
        if name in {'app', 'window', 'menu', 'dialog', 'space', 'dock'} and arguments.get('action') != 'list':
            return 'Observation profile only permits action=list.'
        if arguments.get('foreground') or arguments.get('web_focus'):
            return 'Observation profile cannot change focus.'
        if 'capture_focus' in arguments and arguments['capture_focus'] != 'background':
            return 'Observation profile requires background capture.'
    if name == 'app':
        if any(key in arguments for key in ('all', 'force', 'except')):
            return 'Bulk and force-quit options are not exposed by this harness.'
        action = arguments.get('action')
        if not isinstance(action, str):
            return 'Application action must be a string.'
        if action in {'quit', 'relaunch'}:
            allowed = {'action', 'name', 'foreground'} | ({'wait'} if action == 'relaunch' else set())
            if set(arguments) - allowed:
                return 'Lifecycle actions accept only an explicit name/PID, foreground, and relaunch wait.'
            if not exact_app_selector(arguments.get('name')):
                return 'Lifecycle requires an exact app name, bundle ID, or positive PID:<number>; aliases are refused.'
            if 'foreground' in arguments and type(arguments['foreground']) is not bool:
                return 'foreground must be a boolean.'
            if action == 'relaunch' and arguments.get('foreground') is not True:
                return 'Relaunch requires explicit foreground=true.'
            if 'wait' in arguments:
                value = arguments['wait']
                if type(value) not in (int, float) or not 0 <= value <= 10 or not math.isfinite(value):
                    return 'Relaunch wait must be a finite number between 0 and 10 seconds.'
    if name == 'dock' and (not isinstance(arguments.get('action'), str)
                           or arguments['action'] not in {'list', 'launch', 'hide', 'show'}):
        return 'Dock permits list, launch, hide and show only.'
    if name == 'paste':
        if set(arguments) - PASTE_ARGUMENTS:
            return 'Paste permits explicit text only; clipboard and binary payloads are disabled.'
        if not isinstance(arguments.get('text'), str) or len(arguments['text']) > 100000:
            return 'Paste requires explicit text of at most 100000 characters.'
        app_ok = isinstance(arguments.get('app'), str) and bool(arguments['app'].strip())
        pid_ok = type(arguments.get('pid')) is int and arguments['pid'] > 0
        if not (app_ok ^ pid_ok) or ('app' in arguments and 'pid' in arguments):
            return 'Paste requires exactly one explicit app or pid.'
        if type(arguments.get('window_id')) is not int or not 1 <= arguments['window_id'] <= 4294967295:
            return 'Paste requires a window_id from a fresh observation.'
    if name == 'clipboard':
        action = arguments.get('action')
        if action == 'get':
            if set(arguments) != {'action', 'prefer'} or arguments['prefer'] not in PLAINTEXT_UTIS:
                return 'Clipboard get requires only action and an explicit plaintext prefer UTI.'
        elif action == 'set':
            if (set(arguments) != {'action', 'text'} or not isinstance(arguments['text'], str)
                    or len(arguments['text']) > 100000):
                return 'Clipboard set requires only action and explicit text of at most 100000 characters.'
        else:
            return 'Clipboard permits explicit plaintext get/set only; no file, binary, clear, save, or restore.'
    return None


def catalog(profile, tools):
    if profile not in {'observe', 'desktop'}:
        return []
    allowed = OBSERVE if profile == 'observe' else DESKTOP
    result = []
    for original in tools:
        if original['name'] not in allowed:
            continue
        item = copy.deepcopy(original)
        props = item['inputSchema'].get('properties', {})
        if item['name'] in {'see', 'image'}:
            props.pop('path', None)
        if profile == 'observe':
            if item['name'] in {'app', 'window', 'menu', 'dialog', 'space', 'dock'}:
                props['action']['enum'] = ['list']
            for key in ('foreground', 'web_focus'):
                if key in props:
                    props[key]['enum'] = [False]
            if 'capture_focus' in props:
                props['capture_focus']['enum'] = ['background']
        if item['name'] == 'app':
            for key in ('all', 'force', 'except'):
                props.pop(key, None)
            if 'wait' in props:
                props['wait'].update(minimum=0, maximum=10)
            item['description'] = ('List and control applications using the exposed action enum. Cold launch, '
                                   'open, newInstance, and unhide require foreground=true; focus/switch '
                                   'activate shared desktop UI. openTargets accepts the task-authorized URLs '
                                   'or files. Graceful quit/relaunch require an exact app name, bundle ID, or '
                                   'positive PID:<number> in name. Lifecycle has no implicit target, bulk/force '
                                   'options, switch aliases, or extra launch arguments. Relaunch requires '
                                   'foreground=true and optional wait of 0–10 seconds. Use lifecycle operations '
                                   'only when the task explicitly requests them and verify the result.')
        if item['name'] == 'sleep':
            props['duration'].update(minimum=0, maximum=10000)
        if item['name'] == 'dock':
            props['action']['enum'] = [a for a in props['action']['enum'] if a in {'list', 'launch', 'hide', 'show'}]
        if item['name'] == 'paste':
            for key in list(props):
                if key not in PASTE_ARGUMENTS:
                    props.pop(key)
            props['text']['maxLength'] = 100000
            item['inputSchema']['required'] = sorted(set(item['inputSchema'].get('required', [])) | {'text', 'window_id'})
            item['description'] = 'Paste explicit text into an observed exact app/pid and window_id. No current clipboard or binary payload. Observe after dispatch; never repeat blindly.'
        if item['name'] == 'clipboard':
            for key in list(props):
                if key not in {'action', 'text', 'prefer'}:
                    props.pop(key)
            props['action']['enum'] = ['get', 'set']
            props['action']['description'] = 'Read preferred plaintext or set explicit text; set replaces the shared clipboard.'
            props['prefer']['enum'] = list(PLAINTEXT_UTIS)
            props['text']['maxLength'] = 100000
            item['inputSchema']['required'] = ['action']
            item['description'] = ('Explicit task-authorized clipboard text access only. get requires prefer '
                                   'public.utf8-plain-text or public.plain-text; the native preference is not '
                                   'a strict MIME guarantee. get exposes clipboard text to the model and logs; '
                                   'never use for diagnostics or secrets. The harness bounds returned text and '
                                   'omits non-text blocks. set requires explicit text of at most 100000 '
                                   'characters and replaces the shared clipboard. No other arguments or actions.')
        result.append(item)
    return result
