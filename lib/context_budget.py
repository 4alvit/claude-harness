"""Conservative, content-free admission evidence for complete FCC requests.

UTF-8 JSON bytes remain conservative admission units; optional pinned local
model tokenizers measure serialized text separately. Images receive a dimension
reservation. Neither diagnostic proves provider-template or actual usage counts.
"""
from __future__ import annotations

import base64
import binascii
import json
import math
import struct

if __package__:
    from .token_accounting import diagnostics as tokenizer_diagnostics
else:
    from token_accounting import diagnostics as tokenizer_diagnostics

POLICY_VERSION = 1
ESTIMATOR = "utf8_bytes_plus_image_reserve_v1"
# Reviewed FCC 6.16.0 uses this for omitted, null or zero max_tokens.
FCC_DEFAULT_OUTPUT_TOKENS = 81920
MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_IMAGE_PIXELS = 16 * 1024 * 1024


class ContextBudgetError(ValueError):
    """A fixed message and numeric-only evidence, never submitted content."""

    def __init__(self, message: str, details: dict | None = None):
        super().__init__(message)
        self.details = details or {}


def _positive_int(value):
    return type(value) is int and value > 0


def catalog_limits(row: dict) -> dict:
    """Validate advertised capacity without pretending it pins the routed endpoint."""
    context = row.get("context_length")
    provider = row.get("top_provider")
    if not _positive_int(context) or (provider is not None and not isinstance(provider, dict)):
        raise ContextBudgetError("Model catalog lacks a valid context capacity; refresh or select another reviewed model")
    provider = provider or {}
    provider_context = provider.get("context_length")
    completion = provider.get("max_completion_tokens")
    for value in (provider_context, completion):
        if value is not None and not _positive_int(value):
            raise ContextBudgetError("Model catalog contains an invalid provider token limit")
    return {"context_length": min(context, provider_context) if provider_context else context,
            "model_context_length": context, "provider_context_length": provider_context,
            "max_completion_tokens": completion,
            "capacity_provenance": "catalog advertisement; routed endpoint identity unknown"}


def _image_dimensions(raw: bytes) -> tuple[int, int]:
    """Read bounded headers only; never decompress or fetch an image."""
    if raw.startswith(b"\x89PNG\r\n\x1a\n") and len(raw) >= 33 and raw[12:16] == b"IHDR":
        offset = 8
        dimensions = None
        while offset + 12 <= len(raw):
            length = int.from_bytes(raw[offset:offset + 4], "big")
            kind = raw[offset + 4:offset + 8]
            if offset + length + 12 > len(raw):
                break
            if kind == b"IHDR":
                if dimensions is not None or length != 13:
                    break
                dimensions = struct.unpack(">II", raw[offset + 8:offset + 16])
            if kind == b"acTL":
                raise ContextBudgetError("Animated PNG budgeting is unsupported; provide a still image")
            offset += length + 12
            if kind == b"IEND" and dimensions and length == 0 and offset == len(raw):
                return dimensions
    if raw[:6] in (b"GIF87a", b"GIF89a") and len(raw) >= 10:
        raise ContextBudgetError("GIF image budgeting is unsupported; provide a still PNG or JPEG")
    if raw.startswith(b"RIFF") and raw[8:12] == b"WEBP" and len(raw) >= 30:
        if int.from_bytes(raw[4:8], "little") + 8 != len(raw):
            raise ContextBudgetError("Invalid WebP container length for context admission")
        offset = 12
        dimensions = []
        frames = 0
        while offset + 8 <= len(raw):
            kind = raw[offset:offset + 4]
            length = int.from_bytes(raw[offset + 4:offset + 8], "little")
            data = raw[offset + 8:offset + 8 + length]
            if len(data) != length:
                break
            if kind in (b"ANIM", b"ANMF") or kind == b"VP8X" and data and data[0] & 2:
                raise ContextBudgetError("Animated WebP budgeting is unsupported; provide a still image")
            if kind == b"VP8X" and length == 10:
                dimensions.append((1 + int.from_bytes(data[4:7], "little"), 1 + int.from_bytes(data[7:10], "little")))
            if kind == b"VP8 " and length >= 10 and data[3:6] == b"\x9d\x01\x2a":
                width, height = struct.unpack("<HH", data[6:10])
                dimensions.append((width & 0x3fff, height & 0x3fff))
                frames += 1
            if kind == b"VP8L" and length >= 5 and data[0] == 0x2f:
                bits = int.from_bytes(data[1:5], "little")
                dimensions.append(((bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1))
                frames += 1
            offset += 8 + length + (length % 2)
        if frames == 1 and offset == len(raw):
            # Account for both the canvas and encoded frame, even if inconsistent.
            return max(item[0] for item in dimensions), max(item[1] for item in dimensions)
    if raw.startswith(b"\xff\xd8"):
        offset = 2
        dimensions = []
        while offset + 4 <= len(raw):
            if raw[offset] != 0xff:
                break
            while offset < len(raw) and raw[offset] == 0xff:
                offset += 1
            if offset >= len(raw):
                break
            marker = raw[offset]
            offset += 1
            if marker in {0x01, *range(0xd0, 0xda)}:
                continue
            length = int.from_bytes(raw[offset:offset + 2], "big")
            if length < 2 or offset + length > len(raw):
                break
            if marker in {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf} and length >= 8:
                height, width = struct.unpack(">HH", raw[offset + 3:offset + 7])
                dimensions.append((width, height))
            if marker == 0xda and dimensions:
                return max(item[0] for item in dimensions), max(item[1] for item in dimensions)
            if marker == 0xd9:
                break
            offset += length
    raise ContextBudgetError("Cannot budget image dimensions; provide a bounded PNG, JPEG or still WebP")


def _image_reservation(block: dict) -> int:
    source = block.get("source")
    if not isinstance(source, dict) or source.get("type") != "base64" or not isinstance(source.get("data"), str):
        raise ContextBudgetError("Context admission requires inline base64 images; remote images have unknown dimensions")
    data = source["data"]
    if len(data) > ((MAX_IMAGE_BYTES + 2) // 3) * 4:
        raise ContextBudgetError("Image exceeds the context admission resource limit")
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error):
        raise ContextBudgetError("Invalid base64 image for context admission") from None
    width, height = _image_dimensions(raw)
    if not 0 < width <= 16384 or not 0 < height <= 16384 or width * height > MAX_IMAGE_PIXELS:
        raise ContextBudgetError("Image dimensions exceed the context admission resource limit")
    # Deliberately generous reservation: four units per 16x16 patch plus 4K.
    # This is a policy heuristic, not a model's visual tokenizer formula.
    return 4096 + 4 * math.ceil(width / 16) * math.ceil(height / 16)


def _measure(payload: dict) -> tuple[dict, int, int, str]:
    image_units = 0
    image_count = 0

    def content(value):
        nonlocal image_units, image_count
        if isinstance(value, list):
            return [content(item) for item in value]
        if isinstance(value, dict):
            if value.get("type") == "image":
                image_units += _image_reservation(value)
                image_count += 1
                # Keep metadata/framing, exclude only actual base64 transport.
                return {**value, "source": {**value["source"], "data": ""}}
            if value.get("type") == "image_url":
                source = value.get("image_url")
                url = source.get("url") if isinstance(source, dict) else None
                if not isinstance(url, str) or not url.startswith("data:image/") or ";base64," not in url:
                    raise ContextBudgetError("Converted image has unbounded dimensions; provide an inline still image")
                image_units += _image_reservation({"source": {"type": "base64", "data": url.split(";base64,", 1)[1]}})
                image_count += 1
                return {**value, "image_url": {**source, "url": ""}}
            # Do not interpret an image-shaped tool argument as an image block.
            return {key: content(item) if key == "content" else item for key, item in value.items()}
        return value

    measured = {**payload}
    for key in ("messages", "system"):
        if key in measured:
            measured[key] = content(measured[key])
    size = lambda value: len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
    components = {key + "_bytes": size(measured[key]) if key in measured else 0 for key in ("system", "tools", "messages")}
    components["other_bytes"] = size({key: value for key, value in measured.items() if key not in ("system", "tools", "messages")})
    # Count complete serialization (including all top-level keys and punctuation).
    serialized = json.dumps(measured, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    components["text_json_bytes"] = len(serialized.encode("utf-8"))
    return components, image_units, image_count, serialized


def admit_request(payload: dict, selection: dict, *, token_count: bool = False, converted_payload: dict | None = None) -> dict:
    """Admit the complete current body without changing or truncating its content."""
    limits = selection.get("context_limits", {})
    context = limits.get("context_length")
    if not _positive_int(context):
        raise ContextBudgetError("Verified model context capacity is unavailable; refresh the catalog")
    output = payload.get("max_tokens")
    if output is not None and (type(output) is not int or output < 0):
        raise ContextBudgetError("max_tokens must be a nonnegative integer")
    output = 0 if token_count else output or FCC_DEFAULT_OUTPUT_TOKENS
    components, image_units, image_count, serialized = _measure(payload)
    converted_units = 0
    converted_bytes = 0
    converted_serialized = None
    if converted_payload is not None:
        converted, converted_images, _, converted_serialized = _measure(converted_payload)
        converted_bytes = converted["text_json_bytes"]
        converted_units = converted_bytes + converted_images
    # A conversation with assistant history is continued. Compacted conversations
    # without it receive the stricter initial cap again; no proxy state is needed.
    messages = payload.get("messages", [])
    continued = isinstance(messages, list) and any(isinstance(message, dict) and message.get("role") == "assistant" for message in messages)
    margin = max(4096, math.ceil(context * 0.15))
    allowance = max(0, context - output - margin)
    if not continued:
        allowance = min(allowance, context // 2)
    estimate = max(components["text_json_bytes"] + image_units, converted_units)
    metrics = {"policy_version": POLICY_VERSION, "estimator": ESTIMATOR, "exact_tokens": False,
               "context_length": context, "max_completion_tokens": limits.get("max_completion_tokens"),
               "stage": "continued" if continued else "initial", **components,
               "image_count": image_count, "image_token_reserve": image_units,
               "converted_text_json_bytes": converted_bytes if converted_payload is not None else None,
               "measurement_scope": ({"local_only": "anthropic_and_fcc_ollama_projection",
                                       "loopback_gateway": "anthropic_and_fcc_gateway_projection"}.get(
                                           selection.get("runtime_scope"), "anthropic_and_fcc_openrouter_projection")) if converted_payload is not None else "anthropic_body",
               "input_token_estimate": estimate, "output_token_reserve": output,
               "uncertainty_token_reserve": margin, "input_token_allowance": allowance,
               "estimated_remaining_tokens": allowance - estimate}
    metrics.update(tokenizer_diagnostics(selection, serialized, converted_serialized))
    completion = limits.get("max_completion_tokens")
    if completion is not None and output > completion:
        raise ContextBudgetError("Requested output exceeds the advertised model completion limit; lower max_tokens or select a reviewed model with sufficient capacity", metrics)
    if estimate > allowance:
        raise ContextBudgetError("Complete request exceeds the harness context budget; narrow tools/skills, shorten the task or tool results, or start a fresh bounded handoff", metrics)
    return metrics
