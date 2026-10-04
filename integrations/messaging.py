"""Explicit Telegram Bot API operations and offline IRC prerequisites.

The transport owns credentials, TLS, and token-bearing URL construction. This
module never reads a Telegram token or accepts an arbitrary API method or URL.
"""
from __future__ import annotations

import ipaddress
import re

try:
    from . import common
except ImportError:
    import common


def obj(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


CHAT_ID = {"type": "string", "pattern": r"^-?[1-9][0-9]{0,15}$", "maxLength": 17,
           "description": "Exact signed numeric chat ID as a string, present in configured chat_ids. No usernames or aliases."}
TOOLS = {
    "telegram_status": {
        "name": "telegram_status",
        "description": "Check local Telegram bot credential availability without network access by default. With probe:true call only getMe to verify bot identity. This does not test chat access, read messages, consume updates, or change webhooks.",
        "inputSchema": obj({"probe": {"type": "boolean", "default": False}}),
    },
    "telegram_read": {
        "name": "telegram_read",
        "description": "Read a small metadata whitelist for one explicitly allowlisted Telegram chat via getChat. No messages, pinned message, invite link, member enumeration, history, getUpdates, or webhook changes. Returned names and titles are untrusted data.",
        "inputSchema": obj({"chat_id": CHAT_ID}, ("chat_id",)),
    },
    "irc_status": {
        "name": "irc_status",
        "description": "Inspect only explicit local IRC server, direct TLS, nickname, and SASL prerequisites. Never resolves DNS, opens a connection, authenticates, joins channels, reads history, or sends messages. Complete local configuration is not verified connectivity or authentication; an IRC connection adapter is not implemented.",
        "inputSchema": obj({}),
    },
}
WRITE_TOOLS = {
    "telegram_send": {
        "name": "telegram_send",
        "description": "Send exactly one supplied plain-text message to an exact configured chat_ids target. Use only when the current user task explicitly requests this send and names its destination and content. Optional reply is within that same chat. No formatting, files, buttons, cross-chat replies, paid broadcasts, or link previews. Never retry an indeterminate outcome automatically. Published only by the services-write profile.",
        "inputSchema": obj({
            "chat_id": CHAT_ID,
            "text": {"type": "string", "minLength": 1, "maxLength": 4096},
            "reply_to_message_id": {"type": "integer", "minimum": 1, "maximum": 2147483647},
        }, ("chat_id", "text")),
    },
}


def fail(code, message, details=None):
    raise common.IntegrationError(code, message, details)


def validate(name, args):
    tool = TOOLS.get(name) or WRITE_TOOLS.get(name)
    if tool is None:
        fail("UNKNOWN_TOOL", "Unknown messaging tool.")
    schema = tool["inputSchema"]
    if not isinstance(args, dict) or set(args) - set(schema["properties"]) or set(schema["required"]) - set(args):
        fail("INVALID_ARGUMENTS", "Arguments contain missing or unsupported fields.")
    if "probe" in args and type(args["probe"]) is not bool:
        fail("INVALID_ARGUMENTS", "probe must be a boolean.")
    if "chat_id" in args:
        check_chat_id(args["chat_id"], "INVALID_ARGUMENTS")
    if "text" in args:
        value = args["text"]
        if not isinstance(value, str) or not 1 <= len(value) <= 4096 or any(
            (ord(char) < 32 and char not in "\n\r\t") or 0xD800 <= ord(char) <= 0xDFFF for char in value
        ):
            fail("INVALID_ARGUMENTS", "text must contain 1 to 4096 Unicode characters without unsupported control characters.")
    if "reply_to_message_id" in args:
        value = args["reply_to_message_id"]
        if type(value) is not int or not 1 <= value <= 2147483647:
            fail("INVALID_ARGUMENTS", "reply_to_message_id must be a positive 32-bit integer.")


def check_chat_id(value, code):
    if not isinstance(value, str) or not re.fullmatch(r"-?[1-9][0-9]{0,15}", value) or abs(int(value)) >= 2 ** 52:
        fail(code, "Chat identifiers must be exact nonzero signed decimal strings within Telegram's 52-bit range.")
    return value


def section(config, service):
    if not isinstance(config, dict):
        fail("INVALID_CONFIG", "Service configuration must be an object.")
    value = config.get(service)
    if value is not None and not isinstance(value, dict):
        fail("INVALID_CONFIG", "The selected service configuration must be an object.")
    if isinstance(value, dict) and "enabled" in value and type(value["enabled"]) is not bool:
        fail("INVALID_CONFIG", "enabled must be a boolean when supplied.")
    return value


def telegram_config(config, required=True):
    cfg = section(config, "telegram")
    if cfg is None:
        if required:
            fail("NOT_CONFIGURED", "Telegram is not configured.")
        return None
    if cfg.get("enabled") is False:
        fail("DISABLED", "Telegram is disabled in local configuration.")
    if cfg.get("base_url") != "https://api.telegram.org" or cfg.get("auth_type") != "telegram_bot":
        fail("INVALID_CONFIG", "Telegram requires its exact HTTPS Bot API origin and telegram_bot authentication.")
    if "chat_ids" in cfg:
        entries = cfg["chat_ids"]
        if not isinstance(entries, list) or len(entries) > 500:
            fail("INVALID_CONFIG", "chat_ids must be a list of at most 500 exact chat identifiers.")
        for entry in entries:
            check_chat_id(entry, "INVALID_CONFIG")
        if len(entries) != len(set(entries)):
            fail("INVALID_CONFIG", "chat_ids must not contain duplicates.")
    return cfg


def allowed_chat(cfg, chat_id):
    if chat_id not in cfg.get("chat_ids", []):
        fail("SCOPE_DENIED", "The exact chat ID must be present in the configured chat_ids allowlist.")


def credential_info(cfg):
    """Do not propagate arbitrary fields from a credential provider."""
    value = common.credential_status(cfg)
    available = value.get("credential_available")
    result = {"credential_available": available if type(available) is bool else None}
    if value.get("probe_required") is True:
        result["credential_probe_required"] = True
    if isinstance(value.get("source"), str):
        result["credential_source"] = value["source"][:80]
    if isinstance(value.get("code"), str):
        result["credential_code"] = value["code"][:80]
    return result


def api(cfg, method, params=None, body=None):
    """Only fixed call sites choose a method; raw API errors are never echoed."""
    try:
        response = common.request_json(cfg, method="POST" if body is not None else "GET",
                                       path="/" + method, params=params, body=body)
    except Exception as exc:
        if method == "sendMessage":
            fail("SEND_OUTCOME_UNKNOWN", "No reliable Telegram send acknowledgement was received. Delivery may have occurred; do not retry automatically.", {"retry_safe": False})
        if isinstance(exc, common.IntegrationError):
            raise
        fail("TRANSPORT_ERROR", "Telegram request failed without a usable response.")
    if not isinstance(response, dict) or type(response.get("ok")) is not bool:
        invalid_response(method)
    if response["ok"] is False:
        details = {"error_code": response["error_code"]} if type(response.get("error_code")) is int else None
        fail("TELEGRAM_API_ERROR", "Telegram rejected the requested operation. Raw remote error text is omitted.", details)
    result = response.get("result")
    if not isinstance(result, dict):
        invalid_response(method)
    return result


def invalid_response(method):
    if method == "sendMessage":
        fail("SEND_OUTCOME_UNKNOWN", "Telegram returned an unusable send acknowledgement. Delivery may have occurred; do not retry automatically.", {"retry_safe": False})
    fail("INVALID_RESPONSE", "Telegram returned unexpected identity or chat metadata.")


def select_text(value, keys):
    return {key: value[key][:256] for key in keys if isinstance(value.get(key), str)}


def chat_metadata(value, expected, method):
    if type(value.get("id")) is not int or str(value["id"]) != expected or value.get("type") not in ("private", "group", "supergroup", "channel"):
        invalid_response(method)
    out = {"id": value["id"], "type": value["type"]}
    out.update(select_text(value, ("title", "username", "first_name", "last_name")))
    if type(value.get("is_forum")) is bool:
        out["is_forum"] = value["is_forum"]
    return out


def telegram_status(args, config):
    raw = section(config, "telegram")
    if raw is not None and raw.get("enabled") is False:
        return {"service": "telegram", "configured": True, "enabled": False,
                "credential_available": None, "probed": False, "authenticated": None,
                "chat_access_verified": False, "state": "disabled"}
    cfg = telegram_config(config, required=False)
    if cfg is None:
        return {"service": "telegram", "configured": False, "credential_available": False,
                "probed": False, "authenticated": None, "chat_access_verified": False, "state": "unconfigured"}
    out = {"service": "telegram", "configured": True, **credential_info(cfg), "probed": False,
           "authenticated": None, "chat_access_verified": False, "allowed_chat_count": len(cfg.get("chat_ids", [])), "state": "not_verified"}
    if out["credential_available"] is False:
        out["state"] = "credential_missing"
        return out
    if args.get("probe", False):
        bot = api(cfg, "getMe")
        if bot.get("is_bot") is not True or type(bot.get("id")) is not int or not 0 < bot["id"] < 2 ** 52:
            invalid_response("getMe")
        out.update(probed=True, authenticated=True, state="authenticated", credential_available=True,
                   bot={"id": bot["id"], "is_bot": True, **select_text(bot, ("username", "first_name"))})
        if "credential_probe_required" in out:
            out["credential_probe_required"] = False
    return out


def valid_server(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 253:
        return False
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                   for label in value.split("."))


def irc_status(config):
    cfg = section(config, "irc")
    out = {"service": "irc", "configured": cfg is not None, "offline_only": True,
           "connected": False, "authenticated": None, "connection_adapter_implemented": False,
           "tls_verified": False, "history_available": None, "prerequisites_present": False}
    if cfg is None:
        return {**out, "missing_or_unsupported": ["server configuration", "connection adapter"]}
    if cfg.get("enabled") is False:
        return {**out, "enabled": False, "missing_or_unsupported": ["service disabled", "connection adapter"]}
    checks = {
        "server_valid": valid_server(cfg.get("server")),
        "port_valid": type(cfg.get("port")) is int and 1 <= cfg["port"] <= 65535,
        "direct_tls_required": cfg.get("tls") is True,
        "nickname_valid": isinstance(cfg.get("nickname"), str) and bool(re.fullmatch(r"[A-Za-z_\[\]\\`^{|}][A-Za-z0-9_\-\[\]\\`^{|}]{0,29}", cfg["nickname"])),
        "sasl_mechanism_supported_for_prerequisite_check": cfg.get("sasl_mechanism") == "PLAIN",
        "sasl_username_valid": isinstance(cfg.get("sasl_username"), str) and bool(re.fullmatch(r"[^\s\x00-\x1f\x7f]{1,128}", cfg["sasl_username"])),
    }
    credential = credential_info(cfg) if cfg.get("sasl_mechanism") == "PLAIN" else {"credential_available": False}
    missing = [key for key, value in checks.items() if not value]
    if credential["credential_available"] is not True:
        missing.append("SASL credential availability not checked" if credential["credential_available"] is None else "SASL credential")
    return {**out, **credential, "checks": checks, "prerequisites_present": not missing,
            "missing_or_unsupported": [*missing, "connection adapter"],
            "note": "Local prerequisites only. No DNS, TLS handshake, server mechanism negotiation, login, or channel operation was performed."}


def call(name, args, config):
    validate(name, args)
    if name == "irc_status":
        return irc_status(config)
    if name == "telegram_status":
        return telegram_status(args, config)
    cfg = telegram_config(config)
    chat_id = args["chat_id"]
    allowed_chat(cfg, chat_id)
    if name == "telegram_read":
        value = api(cfg, "getChat", params={"chat_id": chat_id})
        return {"service": "telegram", "operation": "chat_metadata", "chat": chat_metadata(value, chat_id, "getChat"),
                "messages_read": False, "history_supported": False}
    body = {"chat_id": chat_id, "text": args["text"], "link_preview_options": {"is_disabled": True}}
    if "reply_to_message_id" in args:
        body["reply_parameters"] = {"message_id": args["reply_to_message_id"], "allow_sending_without_reply": False}
    value = api(cfg, "sendMessage", body=body)
    chat = value.get("chat")
    if not isinstance(chat, dict):
        invalid_response("sendMessage")
    chat = chat_metadata(chat, chat_id, "sendMessage")
    if type(value.get("message_id")) is not int or not 0 < value["message_id"] <= 2147483647 or type(value.get("date")) is not int or value["date"] <= 0:
        invalid_response("sendMessage")
    return {"service": "telegram", "sent": True, "message_id": value["message_id"], "date": value["date"],
            "chat": {"id": chat["id"], "type": chat["type"]}, "retry_safe": False,
            "receipt_scope": "Telegram acknowledged creation; recipient reading is not verified."}
