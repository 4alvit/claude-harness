"""Regression tests against the reviewed FCC converter and tool stream.

Run with FCC's Python interpreter; these tests use no provider/network/UI.
"""
from copy import deepcopy
import inspect
import json
from pathlib import Path
from types import SimpleNamespace as Message
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import fcc_vision
from free_claude_code.core.anthropic.conversion import AnthropicToOpenAIConverter, OpenAIConversionError, ReasoningReplayMode
from free_claude_code.core.openai_chat import IMAGE_TOOL_RESULT_MARKER, is_synthetic_chat_tool_turn_boundary

# Other fixture classes may install the process-local overlay. Keep native
# conversion independently callable so these regressions prove upstream behavior.
NATIVE_CONVERT = inspect.unwrap(AnthropicToOpenAIConverter.convert_messages)


def picture(data="YQ==", kind="base64"):
    source = {"type": "base64", "media_type": "image/png", "data": data} if kind == "base64" else {"type": "url", "url": data}
    return {"type": "image", "source": source}


def request(*ids):
    return Message(role="assistant", content=[{"type": "tool_use", "id": tool_id, "name": "see", "input": {}} for tool_id in ids])


def result(tool_id, *parts):
    return {"type": "tool_result", "tool_use_id": tool_id, "content": list(parts)}


def images(messages):
    return [part for message in messages if isinstance(message.get("content"), list) for part in message["content"] if part.get("type") == "image_url"]


class VisionTests(unittest.TestCase):
    def test_known_source_includes_native_image_modules(self):
        report = fcc_vision.compatibility()
        self.assertTrue(report["compatible"])
        self.assertTrue(report["native_tool_images"])
        self.assertEqual(len(report["sources"]), 4)
        self.assertTrue(all(source["compatible"] for source in report["sources"].values()))
        self.assertEqual(report["actual_sha256"], fcc_vision.EXPECTED_CONVERSION_SHA256)

    def test_native_tool_images_need_no_hoisting_overlay(self):
        history = [request("a"), Message(role="user", content=[result("a", {"type": "text", "text": "Map"}, picture())])]
        converted = NATIVE_CONVERT(history)
        self.assertEqual([row["role"] for row in converted], ["assistant", "tool", "assistant", "user"])
        self.assertEqual(images(converted), [{"type": "image_url", "image_url": {"url": "data:image/png;base64,YQ=="}}])
        self.assertEqual(converted[1]["content"], IMAGE_TOOL_RESULT_MARKER)
        self.assertEqual(converted[-1]["content"][1], {"type": "text", "text": "Map"})
        self.assertIn('"a"', converted[-1]["content"][0]["text"])
        self.assertNotIn("YQ==", converted[1]["content"])

    def test_repeated_conversion_does_not_mutate_or_duplicate_images(self):
        history = [request("a", "b"), Message(role="user", content=[result("b", picture()), result("a", picture())])]
        before = deepcopy(history)
        first = NATIVE_CONVERT(history)
        second = NATIVE_CONVERT(history)
        self.assertEqual(history, before)
        self.assertEqual(first, second)
        # Equal image data belongs to two results; neither duplicate nor dedupe it.
        self.assertEqual(len(images(first)), 2)
        self.assertEqual([row["tool_call_id"] for row in first if row["role"] == "tool"], ["a", "b"])

    def test_parallel_results_and_images_follow_tool_call_order(self):
        history = [request("a", "b"), Message(role="user", content=[result("b", picture("Yg=="))]), Message(role="user", content=[result("a", picture())])]
        converted = NATIVE_CONVERT(history)
        self.assertEqual([row["role"] for row in converted], ["assistant", "tool", "tool", "assistant", "user"])
        self.assertEqual([row["tool_call_id"] for row in converted if row["role"] == "tool"], ["a", "b"])
        self.assertEqual([image["image_url"]["url"] for image in images(converted)], ["data:image/png;base64,YQ==", "data:image/png;base64,Yg=="])
        self.assertEqual(sum(is_synthetic_chat_tool_turn_boundary(row) for row in converted), 1)

    def test_multiple_rounds_keep_each_image_with_its_own_tool_id(self):
        history = [request("a"), Message(role="user", content=[result("a", picture())]), request("b"), Message(role="user", content=[result("b", picture("Yg=="))])]
        converted = NATIVE_CONVERT(history)
        self.assertEqual([row["role"] for row in converted], ["assistant", "tool", "assistant", "user"] * 2)
        self.assertEqual([row["tool_call_id"] for row in converted if row["role"] == "tool"], ["a", "b"])
        self.assertIn('"a"', converted[3]["content"][0]["text"])
        self.assertIn('"b"', converted[7]["content"][0]["text"])
        self.assertEqual(len(images(converted)), 2)

    def test_multiple_images_and_user_text_preserve_encounter_order(self):
        history = [request("a"), Message(role="user", content=[result("a", picture(), {"type": "text", "text": "second image"}, picture("https://example.invalid/s.png", "url")), {"type": "text", "text": "Please continue"}])]
        converted = NATIVE_CONVERT(history)
        self.assertEqual(len(images(converted)), 2)
        self.assertEqual([part["type"] for part in converted[-1]["content"]], ["text", "image_url", "text", "image_url", "text"])
        self.assertEqual(converted[-1]["content"][-1]["text"], "Please continue")

    def test_text_only_and_top_level_images_need_no_repair(self):
        for history in ([request("a"), Message(role="user", content=[result("a", {"type": "text", "text": "done"})])], [Message(role="user", content=[picture()])]):
            original = NATIVE_CONVERT(history)
            self.assertEqual(fcc_vision.normalize_assistant_placeholders(original), original)

    def test_native_image_validation_fails_closed(self):
        for data in ("", "not!base64", "data:image/jpeg;base64,YQ=="):
            with self.subTest(data=data), self.assertRaises(OpenAIConversionError):
                NATIVE_CONVERT([request("a"), Message(role="user", content=[result("a", picture(data))])])
        image = picture()
        image["source"]["media_type"] = "text/html"
        with self.assertRaises(OpenAIConversionError):
            NATIVE_CONVERT([Message(role="user", content=[image])])

    def test_native_image_canonicalization_does_not_duplicate_data_url(self):
        converted = NATIVE_CONVERT([request("a"), Message(role="user", content=[result("a", picture("data:image/png;base64,YQ==\n"))])])
        self.assertEqual(images(converted)[0]["image_url"]["url"], "data:image/png;base64,YQ==")

    def test_incomplete_tool_round_still_rejected(self):
        with self.assertRaises(OpenAIConversionError):
            NATIVE_CONVERT([request("a", "b"), Message(role="user", content=[result("a", picture())])])

    def test_pydantic_content_supported(self):
        from free_claude_code.core.anthropic.models import Message as FCCMessage
        user = FCCMessage(role="user", content=[result("a", picture())])
        self.assertEqual(len(images(NATIVE_CONVERT([request("a"), user]))), 1)

    def test_native_helper_source_drift_is_rejected_even_after_install(self):
        original_read = Path.read_bytes
        def drift(path):
            content = original_read(path)
            return content + b"\n# drift\n" if path.name == "image_sources.py" else content
        with patch.object(Path, "read_bytes", drift):
            report = fcc_vision.compatibility()
            self.assertFalse(report["compatible"])
            self.assertEqual(report["actual_sha256"], report["expected_sha256"])
            self.assertFalse(report["sources"]["free_claude_code.core.anthropic.image_sources"]["compatible"])
            with patch.object(AnthropicToOpenAIConverter, "_victron_vision_adapter", True, create=True), self.assertRaises(RuntimeError):
                fcc_vision.install()

    def test_unknown_source_is_rejected(self):
        with patch.object(fcc_vision, "compatibility", return_value={"compatible": False}):
            with self.assertRaises(RuntimeError):
                fcc_vision.install()

    def test_native_reasoning_only_placeholder_preserves_reasoning_and_order(self):
        thinking = Message(role="assistant", content=[{"type": "thinking", "thinking": "synthetic reasoning"}])
        history = [Message(role="user", content="fixture"), thinking, request("a"), Message(role="user", content=[result("a", {"type": "text", "text": "fixture result"})])]
        original = NATIVE_CONVERT(history, reasoning_replay=ReasoningReplayMode.REASONING_CONTENT)
        before = deepcopy(original)
        self.assertEqual(original[1]["content"], " ")
        adapted = fcc_vision.normalize_assistant_placeholders(original)
        self.assertEqual(adapted[1]["content"], fcc_vision.ASSISTANT_PLACEHOLDER)
        self.assertEqual(adapted[1]["reasoning_content"], "synthetic reasoning")
        self.assertEqual([row["role"] for row in adapted], ["user", "assistant", "assistant", "tool"])
        self.assertEqual(adapted[2:], original[2:])
        self.assertEqual(original, before)

    def test_thinking_stays_with_tool_call_but_later_text_is_deferred(self):
        history = [Message(role="assistant", content=[{"type": "tool_use", "id": "a", "name": "Read", "input": {}}, {"type": "thinking", "thinking": "call reasoning"}, {"type": "text", "text": "after result"}]), Message(role="user", content=[result("a", {"type": "text", "text": "returned evidence"})])]
        original = NATIVE_CONVERT(history, reasoning_replay=ReasoningReplayMode.REASONING_CONTENT)
        adapted = fcc_vision.normalize_assistant_placeholders(original)
        self.assertEqual([row["role"] for row in adapted], ["assistant", "tool", "assistant"])
        self.assertEqual(adapted[0]["reasoning_content"], "call reasoning")
        self.assertEqual(adapted[0]["content"], "")
        self.assertEqual(adapted[2]["content"], "after result")
        self.assertNotIn("reasoning_content", adapted[2])
        self.assertEqual(adapted, original)

    def test_structured_reasoning_and_tool_metadata_stay_owned_by_original_call(self):
        history = [Message(role="assistant", content=[{"type": "thinking", "thinking": "reasoning", "signature": "opaque"}, {"type": "tool_use", "id": "a", "name": "Read", "input": {}, "extra_content": {"provider": {"signature": "tool-opaque"}}}]), Message(role="user", content=[result("a", picture())])]
        original = NATIVE_CONVERT(history, structured_reasoning_details=True)
        adapted = fcc_vision.normalize_assistant_placeholders(original)
        self.assertEqual(adapted[0]["reasoning_details"], [{"type": "reasoning.text", "text": "reasoning", "signature": "opaque"}])
        self.assertEqual(adapted[0]["tool_calls"][0]["extra_content"], {"provider": {"signature": "tool-opaque"}})
        self.assertEqual(adapted[0], original[0])
        self.assertEqual(len(images(adapted)), 1)

    def test_image_boundary_keeps_type_images_and_parallel_tool_order(self):
        history = [request("a", "b"), Message(role="user", content=[result("b", picture("Yg=="))]), Message(role="user", content=[result("a", picture())])]
        original = NATIVE_CONVERT(history)
        adapted = fcc_vision.normalize_assistant_placeholders(original)
        self.assertTrue(is_synthetic_chat_tool_turn_boundary(original[3]))
        self.assertTrue(is_synthetic_chat_tool_turn_boundary(adapted[3]))
        self.assertEqual(adapted[3]["content"], fcc_vision.ASSISTANT_PLACEHOLDER)
        self.assertEqual([row["tool_call_id"] for row in adapted if row["role"] == "tool"], ["a", "b"])
        self.assertEqual(images(adapted), images(original))
        self.assertEqual([row["role"] for row in adapted], [row["role"] for row in original])

    def test_only_invisible_assistant_without_tools_changes_and_native_fields_stay(self):
        messages = [{"role": "user", "content": " "}, {"role": "tool", "tool_call_id": "a", "content": ""}, {"role": "assistant", "content": "", "tool_calls": [{"id": "a"}]}, {"role": "assistant", "content": "visible"}, {"role": "assistant", "content": "\t\n", "reasoning": "r", "reasoning_content": "rc", "reasoning_details": [{"type": "reasoning.text", "text": "detail"}]}]
        before = deepcopy(messages)
        adapted = fcc_vision.normalize_assistant_placeholders(messages)
        self.assertEqual(adapted[:4], messages[:4])
        self.assertEqual(adapted[4], {**messages[4], "content": fcc_vision.ASSISTANT_PLACEHOLDER})
        self.assertEqual(messages, before)
        self.assertEqual(fcc_vision.normalize_assistant_placeholders(adapted), adapted)

    def test_process_local_install_preserves_native_images_and_is_idempotent(self):
        before = fcc_vision.compatibility()
        history = [request("a"), Message(role="user", content=[result("a", picture())])]
        with patch.object(AnthropicToOpenAIConverter, "_victron_vision_adapter", False, create=True), patch.object(AnthropicToOpenAIConverter, "convert_messages", NATIVE_CONVERT):
            fcc_vision.install()
            installed = AnthropicToOpenAIConverter.convert_messages
            converted = installed(history, reasoning_replay=ReasoningReplayMode.REASONING_CONTENT)
            self.assertEqual(len(images(converted)), 1)
            self.assertEqual(converted[2]["content"], fcc_vision.ASSISTANT_PLACEHOLDER)
            self.assertTrue(is_synthetic_chat_tool_turn_boundary(converted[2]))
            self.assertEqual(inspect.unwrap(installed), NATIVE_CONVERT)
            fcc_vision.install()
            self.assertIs(AnthropicToOpenAIConverter.convert_messages, installed)
            self.assertEqual(installed(history, reasoning_replay=ReasoningReplayMode.REASONING_CONTENT), converted)
        self.assertEqual(fcc_vision.compatibility(), before)


class NativeToolIdentityTests(unittest.TestCase):
    """Exercise the target's actual SSE assembler, without a local ID workaround."""

    def assembler(self, reserved=()):
        from free_claude_code.providers.openai_chat.stream_output import AnthropicChatStreamOutput
        from free_claude_code.providers.openai_chat.tool_calls import OpenAIToolCallAssembler
        output = AnthropicChatStreamOutput(message_id="fixture", model="fixture", input_tokens=0)
        return OpenAIToolCallAssembler(reserved_tool_ids=reserved), output

    def feed(self, assembler, output, index, identity, argument, name="see"):
        return list(assembler.process_tool_call({"index": index, "id": identity, "function": {"name": name, "arguments": argument}}, output))

    def test_reused_indexes_keep_parallel_fragments_separate(self):
        assembler, output = self.assembler()
        events = []
        for values in ((0, "a", '{"path":'), (0, "b", '{"path":'), (0, "b", '"b"}', None), (0, "a", '"a"}', None)):
            events.extend(self.feed(assembler, output, *values))
        self.assertEqual({state.tool_id: json.loads(state.content) for state in output.tool_states.values()}, {"a": {"path": "a"}, "b": {"path": "b"}})
        self.assertEqual(sum('event: content_block_start' in event for event in events), 2)

    def test_reused_ids_are_replaced_without_changing_fragment_ownership(self):
        assembler, output = self.assembler(reserved=("prior",))
        events = []
        for values in ((0, "prior", '{"n":'), (1, "prior", '{"n":'), (0, "prior", '1}', None), (1, "prior", '2}', None)):
            events.extend(self.feed(assembler, output, *values))
        states = list(output.tool_states.values())
        self.assertEqual(len({state.tool_id for state in states}), 2)
        self.assertNotIn("prior", {state.tool_id for state in states})
        self.assertEqual([json.loads(state.content) for state in states], [{"n": 1}, {"n": 2}])
        self.assertEqual(sum('event: content_block_start' in event for event in events), 2)

    def test_ambiguous_fragment_fails_before_modifying_other_call(self):
        from free_claude_code.providers.failure_policy import RetryableToolProtocolError
        assembler, output = self.assembler()
        self.feed(assembler, output, 0, "a", "{}")
        self.feed(assembler, output, 0, "b", "{}")
        before = deepcopy(output.tool_states)
        with self.assertRaises(RetryableToolProtocolError):
            self.feed(assembler, output, 0, None, "unassignable", None)
        self.assertEqual(output.tool_states, before)


if __name__ == "__main__":
    unittest.main()
