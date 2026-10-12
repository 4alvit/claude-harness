"""Complete request admission is conservative, bounded and content-free."""
from copy import deepcopy
import base64
import json
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from context_budget import ContextBudgetError, FCC_DEFAULT_OUTPUT_TOKENS, admit_request, catalog_limits


def selection(context=256000, completion=64000):
    return {"context_limits": catalog_limits({"context_length": context, "top_provider": {"max_completion_tokens": completion}})}


def request():
    return {"model": "fixture", "max_tokens": 32000, "system": "rules", "tools": [{"name": "read", "input_schema": {"type": "object"}}], "messages": [{"role": "user", "content": "task"}]}


def png(width=64, height=64):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">II5B", width, height, 8, 2, 0, 0, 0)) + chunk(b"IEND", b"")
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(raw).decode()}}


class ContextBudgetTests(unittest.TestCase):
    def setUp(self):
        # Production installs the process-local adapter for its lifetime. Keep
        # these integration projections scoped so stock-converter regressions
        # elsewhere still exercise genuinely unpatched FCC, in any test order.
        from free_claude_code.core.anthropic.conversion import AnthropicToOpenAIConverter as converter
        self.enterContext(patch.object(converter, "convert_messages", staticmethod(converter.convert_messages)))
        self.enterContext(patch.object(converter, "_victron_vision_adapter", getattr(converter, "_victron_vision_adapter", False), create=True))

    def test_catalog_uses_lower_advertisement_and_rejects_invalid_limits(self):
        limits = catalog_limits({"context_length": 256000, "top_provider": {"context_length": 128000, "max_completion_tokens": 4096}})
        self.assertEqual(limits["context_length"], 128000)
        self.assertEqual(limits["max_completion_tokens"], 4096)
        for row in [{}, {"context_length": True}, {"context_length": 0}, {"context_length": "100"}, {"context_length": 100, "top_provider": []}, {"context_length": 100, "top_provider": {"max_completion_tokens": -1}}]:
            with self.subTest(row=row), self.assertRaises(ContextBudgetError):
                catalog_limits(row)
        self.assertIsNone(catalog_limits({"context_length": 100})["max_completion_tokens"])

    def test_every_request_component_and_unicode_are_counted_without_mutation(self):
        payload = request()
        payload.update(metadata={"fixture": "Привет"}, thinking={"type": "enabled", "budget_tokens": 1024})
        before = deepcopy(payload)
        metrics = admit_request(payload, selection())
        self.assertEqual(payload, before)
        self.assertEqual(metrics["text_json_bytes"], len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()))
        self.assertEqual(metrics["input_token_estimate"], metrics["text_json_bytes"])
        self.assertFalse(metrics["exact_tokens"])
        self.assertEqual(metrics["input_token_allowance"], 128000)
        for field in ("system", "tools", "messages", "metadata"):
            larger = deepcopy(payload)
            larger[field] = str(larger[field]) + "x" * 1000
            self.assertGreater(admit_request(larger, selection())["input_token_estimate"], metrics["input_token_estimate"])

    def test_initial_and_later_history_have_separate_gates(self):
        payload = request()
        payload["messages"][0]["content"] = "x" * 140000
        with self.assertRaises(ContextBudgetError) as caught:
            admit_request(payload, selection())
        self.assertEqual(caught.exception.details["stage"], "initial")
        payload["messages"].insert(0, {"role": "assistant", "content": "previous"})
        self.assertEqual(admit_request(payload, selection())["stage"], "continued")
        payload["messages"].append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "x" * 60000}]})
        with self.assertRaises(ContextBudgetError) as caught:
            admit_request(payload, selection())
        self.assertLess(caught.exception.details["estimated_remaining_tokens"], 0)
        self.assertNotIn("previous", str(caught.exception.details))

    def test_completion_limits_and_fcc_zero_default_are_reserved(self):
        payload = request()
        for value in (None, 0):
            payload["max_tokens"] = value
            with self.assertRaises(ContextBudgetError) as caught:
                admit_request(payload, selection())
            self.assertEqual(caught.exception.details["output_token_reserve"], FCC_DEFAULT_OUTPUT_TOKENS)
        for value in (True, -1, 1.5, "100"):
            payload["max_tokens"] = value
            with self.assertRaises(ContextBudgetError):
                admit_request(payload, selection())
        del payload["max_tokens"]
        self.assertEqual(admit_request(payload, selection(), token_count=True)["output_token_reserve"], 0)
        self.assertEqual(admit_request(payload, selection(completion=None))["output_token_reserve"], FCC_DEFAULT_OUTPUT_TOKENS)

    def test_images_in_tool_results_are_reserved_separately(self):
        payload = request()
        payload["messages"].append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": [png(1024, 768)]}]})
        metrics = admit_request(payload, selection())
        self.assertEqual(metrics["image_count"], 1)
        self.assertEqual(metrics["image_token_reserve"], 4096 + 4 * 64 * 48)
        self.assertEqual(metrics["input_token_estimate"], metrics["text_json_bytes"] + metrics["image_token_reserve"])
        payload["messages"][-1]["content"][0]["content"] = [png(16384, 16384)]
        with self.assertRaises(ContextBudgetError):
            admit_request(payload, selection())

    def test_remote_malformed_and_animated_images_fail_without_fetching(self):
        for image in [{"type": "image", "source": {"type": "url", "url": "https://SECRET"}}, {"type": "image", "source": {"type": "base64", "data": "SECRET"}}, {"type": "image", "source": {"type": "base64", "data": base64.b64encode(b"GIF89a\x01\x00\x01\x00").decode()}}]:
            payload = request()
            payload["messages"][0]["content"] = [image]
            with self.assertRaises(ContextBudgetError) as caught:
                admit_request(payload, selection())
            self.assertNotIn("SECRET", str(caught.exception))

    def test_webp_reserves_actual_frame_when_canvas_header_disagrees(self):
        def chunk(kind, data):
            return kind + struct.pack("<I", len(data)) + data + (b"\0" if len(data) % 2 else b"")
        canvas = bytes(10)  # Deliberately claims a 1x1 canvas.
        frame = b"\0\0\0\x9d\x01\x2a" + struct.pack("<HH", 1024, 768)
        contents = b"WEBP" + chunk(b"VP8X", canvas) + chunk(b"VP8 ", frame)
        raw = b"RIFF" + struct.pack("<I", len(contents)) + contents
        payload = request()
        payload["messages"][0]["content"] = [{"type": "image", "source": {"type": "base64", "data": base64.b64encode(raw).decode()}}]
        self.assertEqual(admit_request(payload, selection())["image_token_reserve"], 4096 + 4 * 64 * 48)
        contents += chunk(b"ANIM", bytes(6))
        raw = b"RIFF" + struct.pack("<I", len(contents)) + contents
        payload["messages"][0]["content"][0]["source"]["data"] = base64.b64encode(raw).decode()
        with self.assertRaises(ContextBudgetError):
            admit_request(payload, selection())

    def test_tool_argument_with_image_shape_is_text_not_decoded(self):
        payload = request()
        payload["messages"].append({"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "read", "input": {"type": "image", "source": {"data": "not base64"}}}]})
        self.assertEqual(admit_request(payload, selection())["image_count"], 0)

    def test_converted_request_expansion_is_also_admitted(self):
        payload = request()
        converted = {"model": "fixture", "max_tokens": 32000, "messages": [{"role": "system", "content": "x" * 140000}]}
        with self.assertRaises(ContextBudgetError) as caught:
            admit_request(payload, selection(), converted_payload=converted)
        self.assertGreater(caught.exception.details["converted_text_json_bytes"], 140000)
        self.assertEqual(caught.exception.details["measurement_scope"], "anthropic_and_fcc_openrouter_projection")

    def test_actual_fcc_projection_keeps_complete_tool_and_image_history(self):
        from fcc_vision_server import preview_fcc_request
        from model_policy import _probe_image
        payload = request()
        payload["messages"] += [
            {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "read", "input": {"path": "fixture"}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": [{"type": "text", "text": "retained result"}, {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": _probe_image((1, 2, 3))}}]}]},
        ]
        before = deepcopy(payload)
        converted = preview_fcc_request(payload)
        self.assertEqual(payload, before)
        self.assertEqual(converted["messages"][0]["role"], "system")
        self.assertIn("retained result", json.dumps(converted))
        self.assertTrue(any(message.get("role") == "tool" for message in converted["messages"]))
        self.assertTrue(any(block.get("type") == "image_url" for message in converted["messages"] if isinstance(message.get("content"), list) for block in message["content"]))
        metrics = admit_request(payload, selection(), converted_payload=converted)
        self.assertEqual(metrics["image_count"], 1)
        self.assertEqual(metrics["stage"], "continued")
        self.assertGreater(metrics["converted_text_json_bytes"], 0)

    def test_missing_capacity_fails_closed(self):
        with self.assertRaises(ContextBudgetError):
            admit_request(request(), {})

    def test_pinned_fcc_output_default_matches_installed_converter(self):
        from free_claude_code.config.constants import ANTHROPIC_DEFAULT_MAX_OUTPUT_TOKENS
        self.assertEqual(FCC_DEFAULT_OUTPUT_TOKENS, ANTHROPIC_DEFAULT_MAX_OUTPUT_TOKENS)

    def test_preview_preserves_openrouter_structured_reasoning_for_budgeting(self):
        from fcc_vision_server import preview_fcc_request
        payload = request()
        payload["messages"] += [
            {"role": "assistant", "content": [
                {"type": "thinking", "thinking": "retained reasoning", "signature": "opaque-signature"},
                {"type": "text", "text": "previous answer"}]},
            {"role": "user", "content": "continue"},
        ]
        projected = preview_fcc_request(payload)
        assistant = next(row for row in projected["messages"] if row["role"] == "assistant")
        self.assertEqual(assistant["reasoning_details"], [{
            "type": "reasoning.text", "text": "retained reasoning", "signature": "opaque-signature"}])
        self.assertEqual(projected["max_tokens"], payload["max_tokens"])


if __name__ == "__main__":
    unittest.main()
