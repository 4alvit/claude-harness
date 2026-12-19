#!/usr/bin/env python3
"""Opt-in, bounded ARTEMIS atomic tools; no discovery, installation or repair."""
from __future__ import annotations

import argparse
import base64
import fcntl
import hashlib
import http.client
import importlib.metadata
import io
import json
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET

REQUEST_LIMIT = 65536
TEXT_LIMIT = 1024 * 1024
IMAGE_LIMIT = 8 * 1024 * 1024
PIXEL_LIMIT = 16000000
CALL_TIMEOUT = 30
PILLOW_VERSION = "13.0.0"
DEFAULT_KEYS = frozenset({"4", "19", "20", "21", "22", "23", "61", "66", "67", "112", "122", "123"})
PACKAGE = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+")


class MobileError(ValueError):
    """Public errors contain fixed messages, never remote payloads or credentials."""


class Interrupted(BaseException):
    def __init__(self, signum):
        self.signum = signum


def interrupt(signum, _frame):
    raise Interrupted(signum)


def require(condition, message):
    if not condition:
        raise MobileError(message)


def require_image_runtime():
    """Validate the decoder before any target/config access, including direct use."""
    try:
        import PIL
        version = importlib.metadata.version("Pillow")
        require(version == PILLOW_VERSION and PIL.__version__ == version,
                "ARTEMIS requires the reviewed Pillow 13.0.0 runtime; rerun setup with --pillow-wheel.")
    except (ImportError, importlib.metadata.PackageNotFoundError):
        raise MobileError("ARTEMIS requires the reviewed Pillow 13.0.0 runtime; rerun setup with --pillow-wheel.") from None
    return version


def strict_json(data):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result, "Duplicate JSON field.")
            result[key] = value
        return result

    def constant(_value):
        raise MobileError("Non-finite JSON number.")

    return json.loads(data, object_pairs_hook=pairs, parse_constant=constant)


def private_read(path, limit):
    require(isinstance(path, (str, Path)) and Path(path).is_absolute(), "Private file path must be absolute.")
    # Every caller passes a path this MCP server composed itself under the managed Artemis directory, after
    # requiring an absolute path; the checks below demand an owned private regular file.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)  # NOSONAR
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "Private file must be owned by this user with no group/world permissions.")
        require(info.st_size <= limit, "Private file exceeds its size limit.")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        require(len(data) <= limit, "Private file exceeds its size limit.")
        return data
    finally:
        os.close(fd)


def credential(config):
    value = private_read(config["credential_file"], 256).strip()
    require(re.fullmatch(rb"[a-fA-F0-9]{32,128}", value) is not None,
            "Helper credential must contain the existing session's hexadecimal token.")
    return value.decode("ascii")


def origin(url):
    require(isinstance(url, str) and len(url) <= 4096 and not any(ord(c) < 33 for c in url), "Invalid URL.")
    parsed = urlsplit(url)
    require(parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password,
            "Only explicit HTTPS origins without credentials are supported.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise MobileError("Invalid URL port.") from exc
    require(not parsed.fragment, "URL fragments are not supported.")
    return "https://" + parsed.hostname.lower() + (":" + str(port) if port and port != 443 else "")


def load_config(path):
    """Validate private configuration and credential locally; never contact a target."""
    config = strict_json(private_read(path, REQUEST_LIMIT))
    required = {"schema_version", "adb", "target", "packages", "origins", "credential_file"}
    require(isinstance(config, dict) and required <= config.keys() and config.keys() <= required | {"allowed_keycodes", "targeted_input"},
            "Invalid target configuration fields.")
    require(type(config["schema_version"]) is int and config["schema_version"] == 1, "Unsupported configuration version.")
    adb = config["adb"]
    require(isinstance(adb, dict) and set(adb) == {"host", "port"}, "Invalid ADB endpoint fields.")
    require(adb["host"] in ("127.0.0.1", "::1") and type(adb["port"]) is int and 1 <= adb["port"] <= 65535,
            "ADB endpoint must be an explicit loopback address and port.")
    target = config["target"]
    require(isinstance(target, dict) and set(target) == {"serial", "model", "android_id", "min_api"}, "Invalid target identity fields.")
    for key in ("serial", "model"):
        value = target[key]
        require(isinstance(value, str) and 0 < len(value) <= 128 and value == value.strip()
                and not any(ord(c) < 32 for c in value), "Invalid target identity.")
    require(not any(c.isspace() for c in target["serial"]), "Invalid target serial.")
    require(isinstance(target["android_id"], str) and re.fullmatch(r"[0-9a-f]{16}", target["android_id"]), "Invalid Android identity.")
    require(type(target["min_api"]) is int and 24 <= target["min_api"] <= 100, "ARTEMIS requires Android API 24 or later.")
    packages = config["packages"]
    require(isinstance(packages, list) and 0 < len(packages) <= 64 and all(isinstance(p, str) and PACKAGE.fullmatch(p) for p in packages)
            and len(set(packages)) == len(packages), "Explicit, unique allowed package names are required.")
    if "targeted_input" in config:
        mode = config["targeted_input"]
        require(isinstance(mode, dict) and set(mode) == {"protocol", "ime_packages"}
                and type(mode["protocol"]) is int and mode["protocol"] == 1, "Invalid targeted input configuration.")
        imes = mode["ime_packages"]
        require(isinstance(imes, list) and len(imes) <= 8
                and all(isinstance(p, str) and PACKAGE.fullmatch(p) for p in imes)
                and len(set(imes)) == len(imes) and not set(imes).intersection(packages),
                "IME packages must be unique and separate from application packages.")
    origins = config["origins"]
    require(isinstance(origins, list) and len(origins) <= 64, "Invalid allowed origins.")
    require(all(isinstance(o, str) and origin(o) == o and not urlsplit(o).path for o in origins)
            and len(set(origins)) == len(origins), "Origins must be unique canonical HTTPS origins, without paths.")
    keys = config.get("allowed_keycodes", [])
    require(isinstance(keys, list) and len(keys) <= 64 and all(isinstance(k, str) and re.fullmatch(r"[1-9][0-9]{0,2}", k) for k in keys)
            and len(set(keys)) == len(keys), "Allowed keycodes must be unique numeric strings.")
    credential(config)
    return config


def config_digest(config):
    """Bind a worker to every validated field, including credential location."""
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


def targeted_capability(ping):
    capability = ping.get("targeted_input_v1")
    require(isinstance(capability, dict) and set(capability) == {"version", "instance", "generation", "ttl_ms"}
            and type(capability["version"]) is int and capability["version"] == 1
            and isinstance(capability["instance"], str) and re.fullmatch(r"[0-9a-f]{32}", capability["instance"])
            and type(capability["generation"]) is int and 0 < capability["generation"] <= 9007199254740991
            and type(capability["ttl_ms"]) is int and capability["ttl_ms"] == 5000,
            "The explicitly selected targeted input protocol is unavailable; no fallback was attempted.")
    return capability


def schema(properties=None, required=()):
    return {"type": "object", "properties": properties or {}, "required": list(required), "additionalProperties": False}


POINT = {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 16384}, "minItems": 2, "maxItems": 2}
SWIPE = {**POINT, "minItems": 4, "maxItems": 4}
SPECS = {
    "tap": ("Tap an allowed app. Receipt confirms dispatch, not the application outcome.", schema({"coordinates": POINT, "times": {"type": "integer", "minimum": 1, "maximum": 3}, "delay_ms": {"type": "integer", "minimum": 0, "maximum": 1000}}, ("coordinates",))),
    "long_press_on": ("Long press an allowed app; duration is milliseconds (500–2000).", schema({"coordinates": POINT, "duration": {"type": "integer", "minimum": 500, "maximum": 2000}}, ("coordinates",))),
    "swipe": ("Swipe within an allowed app; duration is milliseconds (50–2000).", schema({"coordinates": SWIPE, "duration": {"type": "integer", "minimum": 50, "maximum": 2000}}, ("coordinates",))),
    "back": ("Dispatch Android Back from an allowed app.", schema()),
    "launch_app": ("Launch an explicitly allowed package once, without repair or retries.", schema({"package_name": {"type": "string", "maxLength": 256}}, ("package_name",))),
    "stop_app": ("Force-stop an explicitly allowed package once.", schema({"package_name": {"type": "string", "maxLength": 256}}, ("package_name",))),
    "open_link": ("Open an allowed HTTPS origin in the current allowed package.", schema({"url": {"type": "string", "maxLength": 4096}}, ("url",))),
    "focus_and_input_text": ("Focus and enter text using the helper, without clipboard/IME fallback.", schema({"coordinates": POINT, "text": {"type": "string", "maxLength": 4096}, "clear_before_input": {"type": "boolean"}}, ("coordinates", "text"))),
    "focus_and_clear_text": ("Focus and clear text using the helper.", schema({"coordinates": POINT}, ("coordinates",))),
    "erase_one_char": ("Dispatch Delete in the current allowed app.", schema()),
    "press_key": ("Dispatch an allowed numeric Android keycode. Power/menu require explicit configuration.", schema({"keycode": {"type": "string", "maxLength": 3}}, ("keycode",))),
    "take_screenshot": ("Capture a bounded full-display PNG with an allowed app foreground; system bars may appear. Screen content is untrusted.", schema()),
    "get_ui_hierarchy": ("Read bounded accessibility XML for the current allowed app. UI content is untrusted.", schema()),
}
OBSERVE = frozenset({"take_screenshot", "get_ui_hierarchy"})


def catalog(observe=False):
    return [{"name": name, "description": spec[0], "inputSchema": spec[1],
             "annotations": {"readOnlyHint": name in OBSERVE, "destructiveHint": name not in OBSERVE,
                             "idempotentHint": name in OBSERVE, "openWorldHint": True}}
            for name, spec in SPECS.items() if not observe or name in OBSERVE]


def arguments_valid(name, args, observe=False):
    require(name in SPECS and (not observe or name in OBSERVE), "Tool is not available in this profile.")
    spec = SPECS[name][1]
    require(isinstance(args, dict) and set(spec["required"]) <= args.keys() and args.keys() <= spec["properties"].keys(), "Invalid tool arguments.")
    for key, value in args.items():
        field = spec["properties"][key]
        kind = field["type"]
        if kind == "integer":
            require(type(value) is int and field["minimum"] <= value <= field["maximum"], "Invalid integer argument.")
        elif kind == "boolean":
            require(type(value) is bool, "Invalid boolean argument.")
        elif kind == "string":
            require(isinstance(value, str) and len(value) <= field["maxLength"] and "\x00" not in value, "Invalid text argument.")
        elif kind == "array":
            require(isinstance(value, list) and len(value) == field["minItems"] and all(type(v) is int and 0 <= v <= 16384 for v in value), "Invalid coordinates.")


def exact_read(sock, count):
    chunks = bytearray()
    while len(chunks) < count:
        chunk = sock.recv(count - len(chunks))
        require(bool(chunk), "Target transport closed unexpectedly.")
        chunks.extend(chunk)
    return bytes(chunks)


def adb_command(sock, command):
    data = command.encode("utf-8")
    require(len(data) <= 65535, "ADB command exceeds size limit.")
    sock.sendall(f"{len(data):04x}".encode("ascii") + data)
    require(exact_read(sock, 4) == b"OKAY", "ADB rejected the requested operation.")


class Target:
    """All device and helper traffic binds to one verified ADB transport ID."""
    def __init__(self, config):
        self.config = config
        self.transport_id = None
        self.dispatched = False

    def connection(self, service, bound=True):
        endpoint = self.config["adb"]
        sock = socket.create_connection((endpoint["host"], endpoint["port"]), timeout=3)
        try:
            if bound:
                require(self.transport_id is not None, "Target identity has not been verified.")
                adb_command(sock, "host:transport-id:" + self.transport_id)
            adb_command(sock, service)
            return sock
        except BaseException:
            sock.close()
            raise

    def devices(self):
        with self.connection("host:devices-l", bound=False) as sock:
            size = int(exact_read(sock, 4), 16)
            require(size <= REQUEST_LIMIT, "ADB device list exceeds size limit.")
            rows = exact_read(sock, size).decode("utf-8").splitlines()
        matches = [row.split() for row in rows if row.split() and row.split()[0] == self.config["target"]["serial"]]
        require(len(matches) == 1 and matches[0][1:2] == ["device"], "Exact target is absent, duplicated, offline or unauthorized.")
        ids = [x.partition(":")[2] for x in matches[0] if x.startswith("transport_id:")]
        require(len(ids) == 1 and re.fullmatch(r"[1-9][0-9]{0,15}", ids[0]), "ADB transport identity is unavailable.")
        return ids[0]

    def shell(self, argv):
        # argv is an argument vector this server assembles from reviewed literals; the ADB shell-v2 transport
        # parses one joined string on the device, so shlex.join is the quoting, and no shell runs locally.
        with self.connection("shell,v2:" + shlex.join(argv)) as sock:  # NOSONAR
            output = bytearray()
            consumed = 0
            while True:
                header = exact_read(sock, 5)
                kind, size = header[0], int.from_bytes(header[1:], "little")
                consumed += size
                require(kind in (1, 2, 3) and consumed <= TEXT_LIMIT, "Invalid or oversized ADB shell response.")
                data = exact_read(sock, size)
                if kind == 3:
                    require(size == 1 and data[0] == 0, "ADB command did not complete successfully.")
                    return output.decode("utf-8").strip()
                if kind == 1:
                    output.extend(data)

    def verify(self, expected=None):
        observed = self.devices()
        require(expected is None or observed == expected, "Target reconnected; start a new session and observe again.")
        self.transport_id = observed
        target = self.config["target"]
        require(self.shell(["getprop", "ro.product.model"]) == target["model"], "Target model does not match configured identity.")
        api = self.shell(["getprop", "ro.build.version.sdk"])
        require(api.isdecimal() and int(api) >= target["min_api"], "Target Android version is unsupported.")
        require(self.shell(["settings", "get", "secure", "android_id"]) == target["android_id"], "Target Android identity does not match.")
        require(self.devices() == self.transport_id, "Target transport changed during verification.")
        ping = self.helper("/ping")
        require(ping.get("success") is True and ping.get("service") == "ArtemisAccessibilityService"
                and ping.get("protocol_version") == 2 and ping.get("version_code") == 6, "Helper protocol/version does not match the pinned integration.")
        require(ping.get("authenticated") is True, "Helper credential is missing or rotated; operator setup is required.")
        return ping

    def helper(self, path, payload=None):
        # Device-local TCP travels through the same transport, never a separate forward.
        sock = self.connection("tcp:18888")
        connection = http.client.HTTPConnection("127.0.0.1", 18888, timeout=3)
        connection.sock = sock
        try:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
            headers = {"X-Artemis-Token": credential(self.config), "Connection": "close"}
            if body is not None:
                headers["Content-Type"] = "application/json"
            connection.request("POST" if body is not None else "GET", path, body, headers)
            response = connection.getresponse()
            require(response.status == 200, "Helper request rejected; no authentication repair or retry was attempted.")
            lengths = response.headers.get_all("Content-Length", [])
            require(len(lengths) == 1 and response.getheader("Transfer-Encoding") is None,
                    "Helper response has ambiguous or unsupported framing.")
            declared = lengths[0]
            require(declared.isdecimal() and int(declared) <= TEXT_LIMIT, "Helper response exceeds size limit.")
            data = response.read(TEXT_LIMIT + 1)
            require(len(data) == int(declared), "Helper response was truncated.")
            result = strict_json(data)
            require(isinstance(result, dict), "Invalid helper response.")
            return result
        finally:
            connection.close()

    def action(self, payload, input_coordinates=None):
        document = self.ensure_foreground()
        points = []
        if payload["cmd"] in ("tap", "long_press"):
            points = [(payload["x"], payload["y"])]
        elif payload["cmd"] == "swipe":
            points = [(payload["x1"], payload["y1"]), (payload["x2"], payload["y2"])]
        for point in points:
            require(any(self.contains(root, point) for root in document if root.get("package") in self.config["packages"]),
                    "Gesture point is outside the allowed app windows.")
            require(not any(self.contains(root, point) for root in document if root.get("package") not in self.config["packages"]),
                    "Gesture point overlaps an unapproved system window.")
        if payload["cmd"] in ("type", "clear"):
            focused = [node for node in document.iter("node") if node.get("focused") == "true"]
            require(len(focused) == 1 and focused[0].get("package") in self.config["packages"] and focused[0].get("editable") == "true",
                    "Text input requires one focused editable node in an allowed package.")
            node = focused[0]
            bounds = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
            require(bounds is not None and input_coordinates is not None and node.get("enabled") == "true"
                    and node.get("visible-to-user") == "true", "Focused text input is not observable and enabled.")
            x1, y1, x2, y2 = map(int, bounds.groups())
            x, y = input_coordinates
            require(x1 <= x < x2 and y1 <= y < y2, "Focus does not match the requested text field; no input was sent.")
        self.dispatched = True
        result = self.helper("/action", payload)
        require(result.get("success") is True, "Helper could not confirm action completion; inspect before retrying.")

    @staticmethod
    def contains(node, point):
        bounds = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
        if bounds is None:
            return False
        x1, y1, x2, y2 = map(int, bounds.groups())
        return x1 <= point[0] < x2 and y1 <= point[1] < y2

    def ensure_foreground(self, allow_input_method=False):
        snapshot = self.helper("/dump?fields=xml")
        require(snapshot.get("success") is True and snapshot.get("truncated") is False,
                "A complete current hierarchy is required before this operation.")
        xml = snapshot.get("xml")
        require(isinstance(xml, str) and len(xml) <= TEXT_LIMIT and "<!DOCTYPE" not in xml and "<!ENTITY" not in xml,
                "Invalid helper hierarchy.")
        document = ET.fromstring(xml)
        require(document.tag == "hierarchy" and len(list(document.iter())) <= 8001, "Invalid or oversized helper hierarchy.")
        width, height = snapshot.get("width"), snapshot.get("height")
        require(type(width) is int and type(height) is int and 1 < width <= 16384 and 1 < height <= 16384,
                "Current display dimensions are unavailable.")
        document.set("display-width", str(width))
        document.set("display-height", str(height))
        active = False
        ime_count = 0
        for root in document:
            require(root.tag == "node", "Unknown helper window structure.")
            foreground = root.get("window-active") == "true" or root.get("window-focused") == "true"
            allowed = root.get("package") in self.config["packages"]
            # Only identifiable, non-focused SystemUI bars may accompany an allowed app.
            system_bar = root.get("window-type") == "system" and root.get("package") == "com.android.systemui" and not foreground
            ime = (allow_input_method and root.get("window-type") == "input_method"
                   and root.get("package") in self.config.get("targeted_input", {}).get("ime_packages", []))
            ime_count += int(ime)
            require(allowed or system_bar or ime, "Unapproved or ambiguous visible window; explicitly scope its package first.")
            require(not foreground or allowed or ime, "Focused window is outside the configured package allowlist.")
            active |= foreground and allowed
        require(ime_count <= 1, "Multiple input-method windows are ambiguous.")
        require(active, "No current allowed foreground window could be verified.")
        return document

    def input_intent(self, document, coordinates):
        """Bind XML intent; only the helper can bind it to a live Android node."""
        applications = [root for root in document if root.get("package") in self.config["packages"]]
        require(len(applications) == 1 and applications[0].get("window-type") == "application",
                "Targeted input requires exactly one application window.")
        application = applications[0]
        require(application.get("window-active") == "true" or application.get("window-focused") == "true",
                "Targeted input requires the application foreground.")
        for root in document:
            if root is application:
                continue
            require(not self.contains(root, coordinates), "Another window covers the requested input point.")
            focused = [node for node in root.iter("node") if node.get("focused") == "true"]
            ime = root.get("window-type") == "input_method"
            require(not focused or (ime and len(focused) == 1
                    and focused[0].get("package") == root.get("package") and focused[0].get("editable") != "true"),
                    "Another window has ambiguous input focus.")
        focused = [node for node in application.iter("node") if node.get("focused") == "true"]
        require(len(focused) == 1, "Targeted input requires one focused application field.")
        node = focused[0]
        require(node.get("package") == application.get("package") and node.get("editable") == "true"
                and node.get("enabled") == "true" and node.get("visible-to-user") == "true"
                and node.get("password") == "false" and self.contains(node, coordinates),
                "Targeted input requires the requested visible, enabled, non-password field.")
        window_id = application.get("window-id", "")
        class_name, resource_id = node.get("class", ""), node.get("resource-id", "")
        require(re.fullmatch(r"[0-9]{1,10}", window_id) and int(window_id) <= 2147483647
                and 0 < len(class_name) <= 512 and len(resource_id) <= 512
                and not any(ord(c) < 32 for c in class_name + resource_id), "Input target metadata is unavailable.")
        bounds = list(map(int, re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds")).groups()))
        require(0 <= bounds[0] < bounds[2] <= int(document.get("display-width"))
                and 0 <= bounds[1] < bounds[3] <= int(document.get("display-height"))
                and self.contains(application, bounds[:2])
                and self.contains(application, (bounds[2] - 1, bounds[3] - 1)), "Invalid input target bounds.")
        return {"package": node.get("package"), "window_id": int(window_id), "class": class_name,
                "resource_id": resource_id, "bounds": bounds, "coordinates": coordinates}

    def targeted_input(self, name, args, capability):
        operation = "clear" if name == "focus_and_clear_text" else "replace" if args.get("clear_before_input", False) else "append"
        text = "" if operation == "clear" else args["text"]
        require(not any(0xD800 <= ord(c) <= 0xDFFF for c in text), "Invalid input text encoding.")
        document = self.ensure_foreground(allow_input_method=True)
        coordinates = args["coordinates"]
        focused = [node for root in document if root.get("package") in self.config["packages"]
                   for node in root.iter("node") if node.get("focused") == "true"]
        if not (len(focused) == 1 and self.contains(focused[0], coordinates)):
            require(not any(root.get("window-type") == "input_method" for root in document),
                    "Focus the intended field before targeted input; no keyboard repair was attempted.")
            # This remains the ordinary strict-scope tap, never an IME-authorized gesture.
            self.action({"cmd": "tap", "x": coordinates[0], "y": coordinates[1]})
            document = self.ensure_foreground(allow_input_method=True)
        intent = self.input_intent(document, coordinates)
        binding = {"protocol": 1, "instance": capability["instance"], "generation": capability["generation"]}
        deadline = time.monotonic() + capability["ttl_ms"] / 1000
        prepared = self.helper("/input/prepare", {**binding, "target": intent,
                               "ime_packages": self.config["targeted_input"]["ime_packages"]})
        require(set(prepared) == {"success", "protocol", "instance", "generation", "ticket", "ttl_ms", "target", "dispatch_state"}
                and prepared.get("success") is True and prepared.get("dispatch_state") == "not_dispatched"
                and all(type(prepared.get(k)) is type(v) and prepared.get(k) == v for k, v in binding.items())
                and type(prepared.get("ttl_ms")) is int and prepared["ttl_ms"] == capability["ttl_ms"]
                and isinstance(prepared.get("ticket"), str) and re.fullmatch(r"[0-9a-f]{64}", prepared["ticket"])
                and json.dumps(prepared.get("target"), sort_keys=True) == json.dumps(intent, sort_keys=True),
                "Helper did not prepare the requested input target; no text was sent.")
        require(time.monotonic() < deadline, "Input preparation expired; no text was sent.")
        prior_dispatch = self.dispatched
        self.dispatched = True
        result = self.helper("/input/commit", {**binding, "ticket": prepared["ticket"], "operation": operation, "text": text})
        require(set(result) == {"success", "protocol", "instance", "generation", "dispatch_state", "code"}
                and all(type(result.get(k)) is type(v) and result.get(k) == v for k, v in binding.items()),
                "Input completion is unconfirmed; inspect the application before any further action.")
        refusals = {"invalid_request", "capability_mismatch", "busy", "expired", "invalid_ticket", "auth_changed",
                    "scope_rejected", "focus_rejected", "target_changed", "unsupported_action"}
        if result.get("success") is False and result.get("dispatch_state") == "not_dispatched" and result.get("code") in refusals:
            self.dispatched = prior_dispatch
            raise MobileError("Helper rejected the prepared input target before text dispatch.")
        require(result.get("success") is True and result.get("dispatch_state") == "dispatched" and result.get("code") == "applied",
                "Input completion is unconfirmed; inspect the application before any further action.")

    def scoped_hierarchy(self, document):
        removed = 0
        pending = [document]
        while pending:
            parent = pending.pop()
            for node in list(parent):
                if node.get("package") not in self.config["packages"]:
                    removed += len(list(node.iter()))
                    parent.remove(node)
                else:
                    pending.append(node)
        return {"untrusted_content": True, "scope": "configured_packages", "filtered_nodes": removed,
                "source_truncated": False, "full_system_hierarchy": False, "xml": ET.tostring(document, encoding="unicode")}

    def mutate_shell(self, argv, scoped_package=False):
        if not scoped_package:
            self.ensure_foreground()
        self.dispatched = True
        return self.shell(argv)

    def screenshot(self):
        require_image_runtime()
        from PIL import Image
        with self.connection("exec:screencap -p") as sock:
            data = bytearray()
            while len(data) <= IMAGE_LIMIT:
                chunk = sock.recv(min(65536, IMAGE_LIMIT + 1 - len(data)))
                if not chunk:
                    break
                data.extend(chunk)
        require(len(data) <= IMAGE_LIMIT, "Screenshot exceeds size limit.")
        with Image.open(io.BytesIO(data)) as img:
            width, height = img.size
            require(img.format == "PNG" and width > 1 and height > 1 and width * height <= PIXEL_LIMIT, "Invalid or oversized screenshot; no placeholder was produced.")
            img.verify()
        return {"type": "image", "mimeType": "image/png", "data": base64.b64encode(data).decode("ascii")}, width, height


def text_result(value, failed=False):
    return {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}], "isError": failed}


def error_result(message, dispatched=False):
    return text_result({"error": message, "dispatch_state": "unknown" if dispatched else "not_dispatched",
                        "retry_safe": False, "requires_fresh_observation": dispatched}, True)


def image_runtime_failure(name):
    """Text tools and discovery do not load a decoder; image calls fail before IO."""
    if name == "take_screenshot":
        try:
            require_image_runtime()
        except MobileError as exc:
            return error_result(str(exc))
    return None


def runtime_lease_fd():
    """Keep the launcher's installation lease alive through a bounded child."""
    value = os.environ.get("ARTEMIS_RUNTIME_LOCK_FD")
    if value is None:
        return None
    require(re.fullmatch(r"[0-9]{1,7}", value) is not None, "Invalid runtime lease descriptor.")
    fd = int(value)
    info = os.fstat(fd)
    path = Path(__file__).resolve().parents[1] / ".state/artemis/runtime.lock"
    expected = path.lstat()
    require(stat.S_ISREG(info.st_mode) and stat.S_ISREG(expected.st_mode) and info.st_uid == os.getuid()
            and not info.st_mode & 0o077 and (info.st_dev, info.st_ino) == (expected.st_dev, expected.st_ino),
            "Runtime lease does not match this installation.")
    return fd


def execute(config, name, args, expected=None, target_factory=Target):
    failure = image_runtime_failure(name)
    if failure is not None:
        return {"transport_id": None, "result": failure}
    target = target_factory(config)
    try:
        if name != "_probe":
            arguments_valid(name, args)
        ping = target.verify(expected)
        capability = targeted_capability(ping) if "targeted_input" in config else None
        if name == "_probe":
            result = text_result({"compatible": True, "device_verified": True, "actions_dispatched": False})
        else:
            targeted = capability is not None and name in ("focus_and_input_text", "focus_and_clear_text")
            if capability is not None and (targeted or name in OBSERVE):
                document = target.ensure_foreground(allow_input_method=True)
            else:
                document = target.ensure_foreground() if name not in ("launch_app", "stop_app") else None
            package = next((node.get("package") for node in document if node.get("window-focused") == "true"), None) if document is not None else None
            if package is None and document is not None:
                package = next((node.get("package") for node in document if node.get("window-active") == "true"), None)
            if "package_name" in args:
                require(args["package_name"] in config["packages"], "Package is outside the configured allowlist.")
            if "coordinates" in args:
                width, height = int(document.get("display-width")), int(document.get("display-height"))
                require(all(v < (width if i % 2 == 0 else height) for i, v in enumerate(args["coordinates"])), "Coordinates exceed display bounds.")
            if name == "take_screenshot":
                image, width, height = target.screenshot()
                result = text_result({"width": width, "height": height, "coordinate_space": "device_pixels",
                                      "untrusted_content": True, "capture_scope": "full_display",
                                      "app_isolated": False, "may_include_system_bars": True})
                result["content"].append(image)
            elif name == "get_ui_hierarchy":
                result = text_result(target.scoped_hierarchy(document))
            else:
                if name in ("tap", "long_press_on", "focus_and_input_text", "focus_and_clear_text"):
                    x, y = args["coordinates"]
                    if name == "tap":
                        for index in range(args.get("times", 1)):
                            if index:
                                time.sleep(args.get("delay_ms", 100) / 1000)
                            target.action({"cmd": "tap", "x": x, "y": y})
                    elif name == "long_press_on":
                        target.action({"cmd": "long_press", "x": x, "y": y, "duration": args.get("duration", 1000)})
                    elif targeted:
                        target.targeted_input(name, args, capability)
                    else:
                        focused = [node for node in document.iter("node") if node.get("focused") == "true"]
                        already_focused = (len(focused) == 1 and focused[0].get("package") in config["packages"]
                                           and focused[0].get("editable") == "true"
                                           and focused[0].get("enabled") == "true"
                                           and focused[0].get("visible-to-user") == "true"
                                           and Target.contains(focused[0], (x, y)))
                        if not already_focused:
                            target.action({"cmd": "tap", "x": x, "y": y})
                        # action() re-observes and validates the field before sending text.
                        target.action({"cmd": "clear"} if name == "focus_and_clear_text" else
                                      {"cmd": "type", "text": args["text"], "append": not args.get("clear_before_input", False)},
                                      input_coordinates=args["coordinates"])
                elif name == "swipe":
                    x1, y1, x2, y2 = args["coordinates"]
                    target.action({"cmd": "swipe", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "duration": args.get("duration", 400)})
                elif name == "back":
                    target.action({"cmd": "global", "action": "back"})
                elif name in ("press_key", "erase_one_char"):
                    key = args.get("keycode", "67")
                    require(key in DEFAULT_KEYS | set(config.get("allowed_keycodes", [])), "Keycode is not explicitly allowed.")
                    target.mutate_shell(["input", "keyevent", key])
                elif name == "stop_app":
                    target.mutate_shell(["am", "force-stop", args["package_name"]], scoped_package=True)
                elif name == "launch_app":
                    app = args["package_name"]
                    component = target.shell(["cmd", "package", "resolve-activity", "--brief", "-a", "android.intent.action.MAIN", "-c", "android.intent.category.LAUNCHER", app]).splitlines()[-1]
                    require(re.fullmatch(re.escape(app) + r"/[A-Za-z0-9_.$]+", component), "Allowed app has no unambiguous launch activity.")
                    target.mutate_shell(["am", "start", "-n", component], scoped_package=True)
                elif name == "open_link":
                    require(origin(args["url"]) in config["origins"], "URL origin is outside the configured allowlist.")
                    target.mutate_shell(["am", "start", "-a", "android.intent.action.VIEW", "-d", args["url"], "-p", package])
                result = text_result({"dispatch_state": "dispatched", "application_outcome_verified": False,
                                      "requires_fresh_observation": True})
        return {"transport_id": target.transport_id, "result": result}
    except Exception as exc:
        message = str(exc) if isinstance(exc, MobileError) else "Target operation failed; no automatic retry or repair was attempted."
        return {"transport_id": target.transport_id, "result": error_result(message, target.dispatched)}


class Session:
    def __init__(self, path, observe=False):
        self.path = str(path)
        self.observe = observe
        self.lock_fd = None
        self.config_digest = None
        self.transport_id = None
        self.closed = False

    def acquire(self, config):
        digest = config_digest(config)
        require(self.config_digest is None or digest == self.config_digest, "Target configuration changed; start a new session.")
        if self.lock_fd is not None:
            return
        directory = Path.home().resolve()
        for component in (".local", "state", "claude-harness", "mobile-locks"):
            directory /= component
            directory.mkdir(mode=0o700, exist_ok=True)
            require(not directory.is_symlink(), "Mobile lock path must not contain symlinks.")
        info = directory.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
                "Mobile lock directory must be private and owned by this user.")
        # USB/TCP serial aliases and different local proxies must share the lock.
        # Cloned Android IDs conservatively serialize, while calls still verify
        # the full configured serial/model/API/Android identity and transport.
        identity = {"android_id": config["target"]["android_id"]}
        key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        fd = os.open(directory / (key + ".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            info = os.fstat(fd)
            require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077, "Invalid target lock file.")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise MobileError("Another mobile session owns this target; close it before continuing.") from exc
            self.lock_fd = fd
            self.config_digest = digest
        except BaseException:
            os.close(fd)
            raise

    def close(self):
        if self.lock_fd is not None:
            os.close(self.lock_fd)
            self.lock_fd = None

    def call(self, name, args, *, probe=False):
        child_started = False
        old_handlers = {}
        try:
            require(not self.closed, "Session was interrupted; start a new session and inspect the target before retrying.")
            if not probe:
                arguments_valid(name, args, self.observe)
            else:
                require(name == "_probe" and args == {}, "Invalid probe request.")
            failure = image_runtime_failure(name)
            if failure is not None:
                return failure
            config = load_config(self.path)
            self.acquire(config)
            command = [sys.executable, "-I", str(Path(__file__).resolve()), "--config", self.path, "_call"]
            request = json.dumps({"name": name, "arguments": args, "expected": self.transport_id,
                                  "config_digest": self.config_digest})
            installation_fd = runtime_lease_fd()
            inherited = (self.lock_fd,) if installation_fd is None else (self.lock_fd, installation_fd)
            if threading.current_thread() is threading.main_thread():
                for signum in (signal.SIGTERM, signal.SIGINT):
                    old_handlers[signum] = signal.signal(signum, interrupt)
            # The inherited lock remains held through child exit, including parent interruption.
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  pass_fds=inherited, text=True) as child:
                child_started = True
                try:
                    output, _ = child.communicate(request, timeout=CALL_TIMEOUT)
                except BaseException as exc:
                    child.kill()
                    child.communicate()
                    self.closed = True
                    if isinstance(exc, Interrupted):
                        raise
                    return error_result("Target operation was interrupted; outcome is unknown and the session is closed.", name not in OBSERVE and name != "_probe")
            require(child.returncode == 0 and len(output) <= IMAGE_LIMIT * 2, "Mobile worker failed; no automatic retry was attempted.")
            reply = strict_json(output)
            require(isinstance(reply, dict) and isinstance(reply.get("result"), dict)
                    and type(reply["result"].get("isError")) is bool and isinstance(reply["result"].get("content"), list),
                    "Mobile worker returned an incomplete result.")
            if reply.get("transport_id") is not None:
                require(self.transport_id is None or reply["transport_id"] == self.transport_id,
                        "Target transport changed; start a new session and observe again.")
                self.transport_id = reply["transport_id"]
            return reply["result"]
        except Exception as exc:
            if child_started:
                self.closed = True
            message = str(exc) if isinstance(exc, MobileError) else "Mobile configuration or runtime is unavailable."
            return error_result(message, child_started and name not in OBSERVE and name != "_probe")
        finally:
            for signum, handler in old_handlers.items():
                signal.signal(signum, handler)


def serve(session, source=None, output=None):
    source, output = source or sys.stdin, output or sys.stdout
    try:
        while True:
            line = source.readline(REQUEST_LIMIT + 1)
            if not line:
                return
            request = None
            try:
                require(len(line.encode("utf-8")) <= REQUEST_LIMIT, "MCP request exceeds size limit.")
                request = strict_json(line)
                require(isinstance(request, dict) and request.get("jsonrpc") == "2.0" and isinstance(request.get("method"), str), "Invalid JSON-RPC request.")
                if "id" not in request:
                    continue
                method = request["method"]
                if method == "initialize":
                    result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "artemis", "version": "1.0.0"}}
                elif method == "ping":
                    result = {}
                elif method == "tools/list":
                    result = {"tools": catalog(session.observe)}
                elif method == "tools/call":
                    params = request.get("params", {})
                    result = session.call(params.get("name"), params.get("arguments", {})) if isinstance(params, dict) else error_result("Invalid tool call.")
                else:
                    raise MobileError("Unsupported MCP method.")
                response = {"jsonrpc": "2.0", "id": request["id"], "result": result}
            except (ValueError, TypeError):
                response = {"jsonrpc": "2.0", "id": request.get("id") if isinstance(request, dict) else None,
                            "error": {"code": -32600, "message": "Invalid or unsupported MCP request."}}
            output.write(json.dumps(response, ensure_ascii=False) + "\n")
            output.flush()
            if len(line.encode("utf-8")) > REQUEST_LIMIT:
                return
    finally:
        session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--observe", action="store_true")
    parser.add_argument("command", nargs="?", choices=("mcp", "check", "probe", "_call"), default="mcp")
    args = parser.parse_args()
    if args.command == "mcp":
        try:
            serve(Session(args.config, args.observe))
            return 0
        except Interrupted as exc:
            return 128 + exc.signum
    try:
        if args.command == "check":
            pillow_version = require_image_runtime()
            load_config(args.config)
            print(json.dumps({"compatible": True, "device_verified": False, "config_valid": True,
                              "pillow_version": pillow_version, "helper_provisioned": "not_checked"}))
            return 0
        if args.command == "_call":
            def deadline(_signum, _frame):
                raise TimeoutError("Mobile worker deadline exceeded.")
            signal.signal(signal.SIGALRM, deadline)
            signal.setitimer(signal.ITIMER_REAL, CALL_TIMEOUT - 1)
            request = strict_json(sys.stdin.read(REQUEST_LIMIT + 1))
            require(isinstance(request, dict), "Invalid mobile worker request.")
            failure = image_runtime_failure(request.get("name"))
            if failure is not None:
                print(json.dumps({"transport_id": None, "result": failure}))
                return 0
            config = load_config(args.config)
            # configure atomically replaces this path. Never use another target's
            # configuration while holding the parent's original device lock.
            require(request.get("config_digest") == config_digest(config),
                    "Target configuration changed; start a new session.")
            print(json.dumps(execute(config, request["name"], request["arguments"], request.get("expected"))))
            return 0
        session = Session(args.config)
        try:
            result = session.call("_probe", {}, probe=True)
        finally:
            session.close()
        value = strict_json(result["content"][0]["text"])
        print(json.dumps({**value, "compatible": not result["isError"], "device_verified": not result["isError"]}))
        return 2 if result["isError"] else 0
    except Interrupted as exc:
        return 128 + exc.signum
    except Exception as exc:
        message = str(exc) if isinstance(exc, MobileError) else "Mobile configuration or runtime is unavailable."
        print(json.dumps({"compatible": False, "device_verified": False, "error": message}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
