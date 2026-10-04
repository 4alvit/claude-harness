"""Regression tests against the locally installed FCC history converter.

Run with FCC's Python interpreter; these tests use no provider/network/UI.
"""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as Message
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import fcc_vision
from free_claude_code.core.anthropic.conversion import AnthropicToOpenAIConverter, OpenAIConversionError, ReasoningReplayMode, is_synthetic_openai_tool_turn_boundary


def picture(data="AAA", kind="base64"):
    source = {"type": "base64", "media_type": "image/png", "data": data} if kind == "base64" else {"type": "url", "url": data}
    return {"type": "image", "source": source}


def request(*ids):
    return Message(role="assistant", content=[{"type": "tool_use", "id": tool_id, "name": "see", "input": {}} for tool_id in ids])


def result(tool_id, *parts):
    return {"type": "tool_result", "tool_use_id": tool_id, "content": list(parts)}


def convert(messages):
    return AnthropicToOpenAIConverter.convert_messages(fcc_vision.hoist_tool_images(messages))


def images(messages):
    return [part for message in messages if isinstance(message.get("content"), list) for part in message["content"] if part.get("type") == "image_url"]


class VisionTests(unittest.TestCase):
    def test_known_source(self):
        self.assertTrue(fcc_vision.compatibility()["compatible"])

    def test_upstream_bug_and_adapter(self):
        history = [request("a"), Message(role="user", content=[result("a", {"type": "text", "text": "Map"}, picture())])]
        original = AnthropicToOpenAIConverter.convert_messages(history)
        self.assertEqual(images(original), [])
        converted = convert(history)
        self.assertEqual([row["role"] for row in converted], ["assistant", "tool", "assistant", "user"])
        self.assertEqual(images(converted)[0]["image_url"]["url"], "data:image/png;base64,AAA")
        self.assertNotIn("AAA", converted[1]["content"])
        self.assertIn("Map", converted[1]["content"])

    def test_input_unchanged(self):
        history = [request("a"), Message(role="user", content=[result("a", picture())])]
        before = deepcopy(history)
        convert(history)
        self.assertEqual(history, before)

    def test_parallel_results_complete_before_images(self):
        history = [request("a", "b"), Message(role="user", content=[result("b", picture("BBB"))]), Message(role="user", content=[result("a", picture("AAA"))])]
        converted = convert(history)
        self.assertEqual([row["role"] for row in converted], ["assistant", "tool", "tool", "assistant", "user"])
        self.assertEqual([row["tool_call_id"] for row in converted if row["role"] == "tool"], ["a", "b"])
        self.assertEqual([image["image_url"]["url"] for image in images(converted)], ["data:image/png;base64,BBB", "data:image/png;base64,AAA"])

    def test_multiple_images_and_user_text(self):
        history = [request("a"), Message(role="user", content=[result("a", picture(), picture("https://example.invalid/s.png", "url")), {"type": "text", "text": "Please continue"}])]
        converted = convert(history)
        self.assertEqual(len(images(converted)), 2)
        self.assertIn("Please continue", str(converted[-1]["content"]))

    def test_text_only_is_identical(self):
        history = [request("a"), Message(role="user", content=[result("a", {"type": "text", "text": "done"})])]
        self.assertEqual(convert(history), AnthropicToOpenAIConverter.convert_messages(history))

    def test_top_level_image_unchanged(self):
        history = [Message(role="user", content=[picture()])]
        self.assertEqual(convert(history), AnthropicToOpenAIConverter.convert_messages(history))

    def test_invalid_image_fails_closed(self):
        history = [request("a"), Message(role="user", content=[result("a", picture(""))])]
        with self.assertRaises(OpenAIConversionError):
            convert(history)

    def test_incomplete_tool_round_still_rejected(self):
        with self.assertRaises(OpenAIConversionError):
            convert([request("a", "b"), Message(role="user", content=[result("a", picture())])])

    def test_pydantic_content_supported(self):
        from free_claude_code.core.anthropic.models import Message as FCCMessage
        user = FCCMessage(role="user", content=[result("a", picture())])
        self.assertEqual(len(images(convert([request("a"), user]))), 1)

    def test_second_transform_does_not_duplicate(self):
        history = [request("a"), Message(role="user", content=[result("a", picture())])]
        once = fcc_vision.hoist_tool_images(history)
        twice = fcc_vision.hoist_tool_images(once)
        self.assertEqual(once, twice)

    def test_unknown_source_is_rejected(self):
        with patch.object(fcc_vision, "compatibility", return_value={"compatible": False}):
            with self.assertRaises(RuntimeError):
                fcc_vision.install()

    def test_native_reasoning_only_placeholder_preserves_reasoning_and_order(self):
        thinking = Message(role="assistant", content=[{"type": "thinking", "thinking": "synthetic reasoning"}])
        history = [Message(role="user", content="fixture"), thinking, request("a"), Message(role="user", content=[result("a", {"type": "text", "text": "fixture result"})])]
        original = AnthropicToOpenAIConverter.convert_messages(history, reasoning_replay=ReasoningReplayMode.REASONING_CONTENT)
        before = deepcopy(original)
        self.assertEqual(original[1]["content"], " ")
        adapted = fcc_vision.normalize_assistant_placeholders(original)
        self.assertEqual(adapted[1]["content"], fcc_vision.ASSISTANT_PLACEHOLDER)
        self.assertEqual(adapted[1]["reasoning_content"], "synthetic reasoning")
        self.assertEqual([row["role"] for row in adapted], ["user", "assistant", "assistant", "tool"])
        self.assertEqual(adapted[2:], original[2:])
        self.assertEqual(original, before)

    def test_deferred_thinking_stays_after_completed_tool_result(self):
        history = [Message(role="assistant", content=[{"type": "tool_use", "id": "a", "name": "Read", "input": {}}, {"type": "thinking", "thinking": "after call"}]), Message(role="user", content=[result("a", {"type": "text", "text": "returned evidence"})])]
        original = AnthropicToOpenAIConverter.convert_messages(history, reasoning_replay=ReasoningReplayMode.REASONING_CONTENT)
        adapted = fcc_vision.normalize_assistant_placeholders(original)
        self.assertEqual([row["role"] for row in adapted], ["assistant", "tool", "assistant"])
        self.assertEqual(adapted[0], original[0])
        self.assertEqual(adapted[1], original[1])
        self.assertEqual(adapted[2]["reasoning_content"], "after call")
        self.assertEqual(adapted[2]["content"], fcc_vision.ASSISTANT_PLACEHOLDER)

    def test_image_boundary_keeps_type_images_and_parallel_tool_order(self):
        history = [request("a", "b"), Message(role="user", content=[result("b", picture("BBB"))]), Message(role="user", content=[result("a", picture("AAA"))])]
        original = convert(history)
        adapted = fcc_vision.normalize_assistant_placeholders(original)
        self.assertTrue(is_synthetic_openai_tool_turn_boundary(original[3]))
        self.assertTrue(is_synthetic_openai_tool_turn_boundary(adapted[3]))
        self.assertEqual(adapted[3]["content"], fcc_vision.ASSISTANT_PLACEHOLDER)
        self.assertEqual([row["tool_call_id"] for row in adapted if row["role"] == "tool"], ["a", "b"])
        self.assertEqual(images(adapted), images(original))
        self.assertEqual([row["role"] for row in adapted], [row["role"] for row in original])

    def test_only_invisible_assistant_without_tools_changes_and_native_fields_stay(self):
        messages = [{"role": "user", "content": " "}, {"role": "tool", "tool_call_id": "a", "content": ""}, {"role": "assistant", "content": "", "tool_calls": [{"id": "a"}]}, {"role": "assistant", "content": "visible"}, {"role": "assistant", "content": "\t\n", "reasoning": "r", "reasoning_content": "rc", "reasoning_details": [{"type": "reasoning.text", "text": "detail"}]}]
        before = deepcopy(messages)
        adapted = fcc_vision.normalize_assistant_placeholders(messages)
        self.assertEqual(adapted[:4], messages[:4])
        expected = {**messages[4], "content": fcc_vision.ASSISTANT_PLACEHOLDER}
        self.assertEqual(adapted[4], expected)
        self.assertEqual(messages, before)
        self.assertEqual(fcc_vision.normalize_assistant_placeholders(adapted), adapted)

    def test_process_local_install_composes_both_repairs_and_is_idempotent(self):
        original = AnthropicToOpenAIConverter.convert_messages
        history = [request("a"), Message(role="user", content=[result("a", picture("AAA"))])]
        with patch.object(AnthropicToOpenAIConverter, "_victron_vision_adapter", False, create=True), patch.object(AnthropicToOpenAIConverter, "convert_messages", original):
            fcc_vision.install()
            installed = AnthropicToOpenAIConverter.convert_messages
            converted = installed(history, reasoning_replay=ReasoningReplayMode.REASONING_CONTENT)
            self.assertEqual(len(images(converted)), 1)
            self.assertEqual(converted[2]["content"], fcc_vision.ASSISTANT_PLACEHOLDER)
            self.assertTrue(is_synthetic_openai_tool_turn_boundary(converted[2]))
            fcc_vision.install()
            self.assertIs(AnthropicToOpenAIConverter.convert_messages, installed)
        self.assertIs(AnthropicToOpenAIConverter.convert_messages, original)


if __name__ == "__main__":
    unittest.main()
