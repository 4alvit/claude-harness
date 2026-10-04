"""Process-local FCC adapter for images and invisible assistant placeholders.

No package files are changed. The upstream converter remains responsible for
ordering complete tool rounds and its synthetic assistant boundary.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
from pathlib import Path

EXPECTED_CONVERSION_SHA256 = "44d2b4131ba4f4d1067dbd74949c2d73ff7cb9263579a2bdbe78949b34488d34"
ASSISTANT_PLACEHOLDER = "[No visible assistant text.]"


def compatibility() -> dict:
    from free_claude_code.core.anthropic import conversion
    path = Path(conversion.__file__).resolve()
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "compatible": actual == EXPECTED_CONVERSION_SHA256,
        "source": str(path),
        "actual_sha256": actual,
        "expected_sha256": EXPECTED_CONVERSION_SHA256,
        "installed_files_modified": False,
        "assistant_placeholder_adapter": True,
    }


def hoist_tool_images(messages):
    """Move nested tool images into model-visible user content, without aliasing.

    Tool text keeps a caption at each image position; image blocks are appended
    to that user message in encounter order. FCC's history ledger ensures all
    pending tool results precede these images, including parallel tool calls.
    """
    from free_claude_code.core.anthropic.content import get_block_attr, get_block_type
    from free_claude_code.core.anthropic.conversion import _openai_user_image_part

    output = []
    for message in messages:
        if message.role != "user" or not isinstance(message.content, list):
            output.append(message)
            continue
        image_blocks = []
        replacement = []
        for block in message.content:
            content = get_block_attr(block, "content")
            if get_block_type(block) != "tool_result" or not isinstance(content, list):
                replacement.append(block)
                continue
            kept = []
            image_number = 0
            for part in content:
                if get_block_type(part) != "image":
                    kept.append(deepcopy(part))
                    continue
                # Reuse upstream validation; do not turn malformed images into text.
                _openai_user_image_part(part)
                image_number += 1
                tool_id = get_block_attr(block, "tool_use_id", "unknown")
                caption = f"[Image {image_number} from tool result {tool_id}; image content follows the completed tool round.]"
                kept.append({"type": "text", "text": caption})
                image_blocks.extend([{"type": "text", "text": caption}, deepcopy(part)])
            if not image_number:
                replacement.append(block)
                continue
            rewritten = deepcopy(block)
            if isinstance(rewritten, dict):
                rewritten["content"] = kept
            else:
                rewritten.content = kept
            replacement.append(rewritten)
        if image_blocks:
            rewritten_message = deepcopy(message)
            rewritten_message.content = [*replacement, *image_blocks]
            output.append(rewritten_message)
        else:
            output.append(message)
    return output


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
        raise RuntimeError("FCC converter changed; refusing unreviewed vision overlay. Run fcc-vision-server check.")
    converter = conversion.AnthropicToOpenAIConverter
    if getattr(converter, "_victron_vision_adapter", False):
        return report
    original = converter.convert_messages

    def convert_messages(messages, **kwargs):
        return normalize_assistant_placeholders(original(hoist_tool_images(messages), **kwargs))

    converter.convert_messages = staticmethod(convert_messages)
    converter._victron_vision_adapter = True
    return report
