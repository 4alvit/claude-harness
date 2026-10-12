"""Reviewed FCC conversion with process-local assistant placeholder repair.

Native FCC handles tool-result images, reasoning ownership and complete tool
rounds. No package files are changed or image content transformed a second time.
"""
from __future__ import annotations

from copy import deepcopy
from functools import wraps
import hashlib
from importlib import import_module
from pathlib import Path

REVIEWED_FCC_REVISION = "4e99ddaa5cf453d4ef22fae7c17f7f3aacc3c52b"
EXPECTED_CONVERSION_SHA256 = "2359440773063f55bb2e935a132e7645e8cc82c4e26d52418a7290bac9e4236d"
# Native image handling now lives outside conversion.py. Guard its reviewed
# implementation too, rather than accepting a mixed or partially upgraded copy.
EXPECTED_SOURCE_SHA256 = {
    "free_claude_code.core.anthropic.conversion": EXPECTED_CONVERSION_SHA256,
    "free_claude_code.core.openai_chat": "8ade5bca06dcb6e924ba659b430eb2c80d031b509ab46cec078624d634cb677f",
    "free_claude_code.core.anthropic.tool_results": "67a5b3e0edee73490b5a3ed0d777f54b34667822f0ff5874de071df812a7005f",
    "free_claude_code.core.anthropic.image_sources": "6694eb2e9f164870a9411412cd8702646a4c8ef03dc58e5cb9c2f608fc7c9696",
}
ASSISTANT_PLACEHOLDER = "[No visible assistant text.]"


def compatibility() -> dict:
    sources = {}
    for name, expected in EXPECTED_SOURCE_SHA256.items():
        path = Path(import_module(name).__file__).resolve()
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        sources[name] = {
            "source": str(path), "actual_sha256": actual,
            "expected_sha256": expected, "compatible": actual == expected,
        }
    conversion = sources["free_claude_code.core.anthropic.conversion"]
    return {
        **conversion,
        "compatible": all(source["compatible"] for source in sources.values()),
        "reviewed_fcc_revision": REVIEWED_FCC_REVISION,
        "sources": sources,
        "installed_files_modified": False,
        "native_tool_images": True,
        "assistant_placeholder_adapter": True,
    }


def normalize_assistant_placeholders(messages):
    """Make invisible assistant placeholders acceptable to strict chat endpoints.

    FCC emits whitespace-only assistant rows for native-reasoning-only history
    and synthetic boundaries after completed tools. Some endpoints trim that
    whitespace and reject a row without visible content or tool calls. Keep
    the row, its exact position, reasoning fields, and synthetic marker type;
    replace only its invisible text with an explicit neutral placeholder.
    User/tool rows and assistant tool-call rows are never changed here.
    """
    output = []
    for message in messages:
        content = message.get("content")
        if message.get("role") == "assistant" and not message.get("tool_calls") and isinstance(content, str) and not content.strip():
            replacement = deepcopy(message)
            replacement["content"] = ASSISTANT_PLACEHOLDER
            output.append(replacement)
        else:
            output.append(message)
    return output


def install():
    """Install this adapter in the current interpreter only; refuse source drift."""
    from free_claude_code.core.anthropic import conversion
    report = compatibility()
    if not report["compatible"]:
        raise RuntimeError("FCC conversion sources changed; refusing unreviewed adapter. Run bin/fcc-vision-server check.")
    converter = conversion.AnthropicToOpenAIConverter
    if getattr(converter, "_victron_vision_adapter", False):
        return report
    original = converter.convert_messages

    @wraps(original)
    def convert_messages(messages, **kwargs):
        return normalize_assistant_placeholders(original(messages, **kwargs))

    converter.convert_messages = staticmethod(convert_messages)
    converter._victron_vision_adapter = True
    return report
