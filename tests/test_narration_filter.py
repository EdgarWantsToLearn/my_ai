"""
Tests for the narration/meta-commentary stripping logic in agent/core.py.

These tests verify that:
1. _strip_tool_narration removes the known meta-commentary patterns.
2. _strip_tool_narration leaves legitimate answers untouched.
3. _extract_json_tool_calls extracts a raw JSON update_plan call and strips narration.
4. CodingAgent.run_task does NOT stream narration to the user when the model
   returns narration + a raw JSON tool call (the exact failure mode reported).
5. CodingAgent._continue does NOT stream narration to the user (the primary
   bug: _continue had no buffer-and-discard protection).

Usage:
    python -m pytest tests/test_narration_filter.py -v
    python -m unittest test_narration_filter -v
"""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from agent.core import (
    CodingAgent,
    TaskOutcome,
    TextBlock,
    ToolUseBlock,
    ModelResponse,
    _strip_tool_narration,
    _extract_json_tool_calls,
    _strip_xml_blocks,
    _normalize_response,
)


# ── Unit tests for _strip_tool_narration ────────────────────────────────────────

class TestStripToolNarration(unittest.TestCase):
    """_strip_tool_narration must remove meta-commentary lines."""

    def _strip(self, text):
        return _strip_tool_narration(text)

    # ── Patterns that must be removed ──────────────────────────────────────────

    def test_removes_ill_follow_the_protocol(self):
        text = "I'll follow the protocol by providing a JSON function call.\nhello"
        result = self._strip(text)
        self.assertNotIn("follow the protocol", result)
        self.assertIn("hello", result)

    def test_removes_heres_the_json(self):
        text = "Here's the JSON for updating the plan:\nhello"
        result = self._strip(text)
        self.assertNotIn("Here's the JSON", result)
        self.assertIn("hello", result)

    def test_removes_providing_a_json(self):
        text = "I'm providing a JSON function call to update the plan.\nhello"
        result = self._strip(text)
        self.assertNotIn("providing a JSON", result)
        self.assertIn("hello", result)

    def test_removes_the_protocol_requires(self):
        text = "The protocol requires it for consistency.\nhello"
        result = self._strip(text)
        self.assertNotIn("protocol requires", result)
        self.assertIn("hello", result)

    def test_removes_not_strictly_necessary(self):
        text = "even though it's not strictly necessary in this case.\nhello"
        result = self._strip(text)
        self.assertNotIn("not strictly necessary in this case", result)
        self.assertIn("hello", result)

    # ── NEW patterns added in the fix ──────────────────────────────────────────

    def test_removes_since_the_user_greeting(self):
        """The exact opening line from the reported bug."""
        text = (
            'Since the user\'s message is a simple greeting ("hi"), '
            "I can provide a direct answer without any additional steps.\nhello"
        )
        result = self._strip(text)
        self.assertNotIn("Since the user", result)
        self.assertIn("hello", result)

    def test_removes_since_the_user_simple(self):
        text = "Since the user's request is simple, I can answer directly.\nhello"
        result = self._strip(text)
        self.assertNotIn("Since the user", result)
        self.assertIn("hello", result)

    def test_removes_i_can_provide_direct_answer(self):
        text = "I can provide a direct answer without any additional steps.\nhello"
        result = self._strip(text)
        self.assertNotIn("I can provide a direct answer", result)
        self.assertIn("hello", result)

    def test_removes_this_is_because_the_protocol(self):
        text = "This is because the protocol requires consistency.\nhello"
        result = self._strip(text)
        self.assertNotIn("This is because the protocol", result)
        self.assertIn("hello", result)

    def test_removes_entire_leaked_preamble(self):
        """Strip the full 4-line preamble from the reported bug."""
        preamble = (
            'Since the user\'s message is a simple greeting ("hi"), '
            "I can provide a direct answer without any additional steps.\n"
            "However, I'll follow the protocol for a simple response by "
            "providing a JSON function call to update the plan, even though "
            "it's not strictly necessary in this case. "
            "This is because the protocol requires it for consistency.\n"
            "Here's the JSON for updating the plan with the current task:\n"
        )
        result = self._strip(preamble)
        self.assertEqual(result.strip(), "")

    # ── Legitimate answers must NOT be stripped ────────────────────────────────

    def test_preserves_normal_hello_response(self):
        self.assertEqual(self._strip("hello"), "hello")

    def test_preserves_code_answer(self):
        code = "```python\nprint('hello')\n```"
        self.assertEqual(self._strip(code), code)

    def test_preserves_explanation(self):
        text = "The function returns a list of strings."
        self.assertEqual(self._strip(text), text)


# ── Unit tests for _strip_xml_blocks ───────────────────────────────────────────

class TestStripXmlBlocks(unittest.TestCase):
    def test_strips_thinking_block(self):
        text = "<thinking>internal reasoning</thinking>hello"
        self.assertEqual(_strip_xml_blocks(text), "hello")

    def test_strips_plan_block(self):
        text = "<plan>Task: do something\n[ ] step 1</plan>hello"
        self.assertEqual(_strip_xml_blocks(text), "hello")

    def test_passthrough_plain_text(self):
        self.assertEqual(_strip_xml_blocks("hello"), "hello")


# ── Unit tests for _extract_json_tool_calls ────────────────────────────────────

class TestExtractJsonToolCalls(unittest.TestCase):
    """_extract_json_tool_calls must extract the update_plan JSON and clean the text."""

    def test_extracts_update_plan_call(self):
        text = (
            'Here\'s the JSON for updating the plan:\n'
            '{"name": "update_plan", "parameters": {"content": "say hello"}}'
        )
        tcs, clean = _extract_json_tool_calls(text)
        self.assertEqual(len(tcs), 1)
        fn = tcs[0].get("function") or {}
        self.assertEqual(fn.get("name"), "update_plan")
        # The JSON block must not appear in the cleaned text.
        self.assertNotIn('"update_plan"', clean)

    def test_clean_text_does_not_contain_json_block(self):
        text = (
            "Preamble line.\n"
            '{"name": "finish_task", "parameters": {"summary": "done"}}\n'
            "Postamble line."
        )
        tcs, clean = _extract_json_tool_calls(text)
        self.assertEqual(len(tcs), 1)
        self.assertNotIn('"finish_task"', clean)

    def test_returns_empty_for_plain_text(self):
        tcs, clean = _extract_json_tool_calls("hello world")
        self.assertEqual(tcs, [])
        self.assertEqual(clean, "hello world")


class TestNormalizeResponse(unittest.TestCase):
    def test_converts_raw_json_text_into_tool_call(self):
        response = _make_response(
            text='{"name": "update_plan", "parameters": {"content": "say hello"}}'
        )
        normalized = _normalize_response(response)

        tool_calls = [b for b in normalized.content if getattr(b, "type", "") == "tool_use"]
        self.assertEqual(len(tool_calls), 1)
        self.assertEqual(tool_calls[0].name, "update_plan")
        self.assertEqual(tool_calls[0].input.get("content"), "say hello")
        self.assertEqual(normalized.stop_reason, "tool_use")

    def test_leaves_plain_text_untouched(self):
        response = _make_response(text="hello")
        normalized = _normalize_response(response)
        self.assertEqual(normalized.content[0].text, "hello")


# ── Integration tests: CodingAgent streaming behaviour ─────────────────────────

def _make_response(text: str = "", tool_name: str | None = None,
                   tool_id: str = "t1", tool_input: dict | None = None) -> ModelResponse:
    """Build a ModelResponse with optional text and/or a single tool-use block."""
    blocks = []
    if text:
        blocks.append(TextBlock(type="text", text=text))
    if tool_name:
        blocks.append(ToolUseBlock(
            type="tool_use",
            id=tool_id,
            name=tool_name,
            input=tool_input or {},
        ))
    stop = "tool_use" if tool_name else "end_turn"
    return ModelResponse(content=blocks, stop_reason=stop)


def _streaming_api(*responses: ModelResponse):
    """
    Create an AsyncMock for _call_with_retry that correctly simulates streaming.

    Each call to the mock:
    1. Calls on_text_chunk with text from TextBlocks (simulates what the real
       _call_with_retry does via the streaming path).
    2. Returns the corresponding ModelResponse.

    This is critical: without calling on_text_chunk, _stream_chunks / _cont_chunks
    in chat() / _continue() are always empty and the replay logic never fires.
    """
    responses_iter = iter(responses)

    async def _side_effect(client, on_text_chunk=None, **kwargs):
        resp = next(responses_iter)
        if on_text_chunk:
            for block in resp.content:
                if getattr(block, "type", "") == "text" and block.text:
                    on_text_chunk(block.text)
        return resp

    mock = AsyncMock(side_effect=_side_effect)
    return mock


class AgentNarrationTestBase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        shared = patch("agent.core._shared_memory", None)
        shared.start()
        self.addCleanup(shared.stop)
        self.memory_patcher = patch("agent.core.Memory")
        MockMemory = self.memory_patcher.start()
        mock_mem = MagicMock()
        MockMemory.return_value = mock_mem
        mock_mem.search_corrections.return_value = []
        mock_mem.search_knowledge.return_value = []
        mock_mem.search_conversations.return_value = []
        mock_mem.stats.return_value = {"conversations": 0, "knowledge_chunks": 0, "corrections": 0}

        self.plan_patcher = patch("agent.core.load_plan")
        self.plan_patcher.start()

        self.api_patcher = patch("agent.core._call_with_retry", new_callable=AsyncMock)
        self.mock_api = self.api_patcher.start()

        self.security_patcher = patch("agent.core.security")
        self.mock_security = self.security_patcher.start()

        self.agent = CodingAgent()

    def tearDown(self):
        self.memory_patcher.stop()
        self.plan_patcher.stop()
        self.api_patcher.stop()
        self.security_patcher.stop()


class TestGreetingNarrationNotShown(AgentNarrationTestBase):
    """
    Scenario: model returns a PLAIN TEXT response that contains narration lines.
    The narration must be stripped before reaching the user.

    This simulates the case where _extract_json_tool_calls failed to extract
    a JSON tool call (e.g., model used unusual syntax) so has_tool_calls=False
    and the buffered stream is replayed — but after our fix, it is stripped first.
    """

    async def test_narration_stripped_from_plain_text_response(self):
        leaked_narration = (
            'Since the user\'s message is a simple greeting ("hi"), '
            "I can provide a direct answer without any additional steps.\n"
            "hello"
        )
        self.mock_api.side_effect = _streaming_api(
            _make_response(text=leaked_narration)
        ).side_effect

        received: list[str] = []
        await self.agent.run_task("Explain the bug", on_text_chunk=lambda c: received.append(c))

        full = "".join(received)
        self.assertNotIn("Since the user", full,
                         "Narration preamble must not reach the user")
        self.assertIn("hello", full,
                      "The actual answer must still be shown")

    async def test_simple_hello_response_unaffected(self):
        """Pure 'hello' must reach the user unchanged."""
        self.mock_api.side_effect = _streaming_api(
            _make_response(text="hello")
        ).side_effect

        received: list[str] = []
        await self.agent.run_task("Explain the bug", on_text_chunk=lambda c: received.append(c))

        self.assertIn("hello", "".join(received))

    async def test_code_response_unaffected(self):
        """A legitimate code answer must not be stripped."""
        code = "```python\nprint('hello')\n```"
        self.mock_api.side_effect = _streaming_api(
            _make_response(text=code)
        ).side_effect

        received: list[str] = []
        await self.agent.run_task("write hello", on_text_chunk=lambda c: received.append(c))

        self.assertIn("print", "".join(received))


class TestContinueNarrationNotShown(AgentNarrationTestBase):
    """
    Scenario: chat() correctly discards the buffered stream (has_tool_calls=True),
    update_plan is called, then _continue() returns a response that contains
    narration.  Before the fix, _continue() streamed directly to the terminal
    with no buffer-and-discard protection.  After the fix it must be clean.
    """

    def setUp(self):
        super().setUp()
        # chat(): narration + update_plan tool call
        first = _make_response(
            text=(
                'Since the user\'s message is a simple greeting ("hi"), '
                "I can provide a direct answer without any additional steps.\n"
                "Here's the JSON for updating the plan with the current task:\n"
            ),
            tool_name="update_plan",
            tool_input={"content": "Respond to 'hi' with 'hello'"},
        )
        # _continue(): model gives "hello" cleanly (no narration)
        second = _make_response(text="hello")

        self.mock_api.side_effect = _streaming_api(first, second).side_effect
        self.mock_security.call.return_value = {"success": True}

    async def test_narration_from_first_call_not_shown(self):
        received: list[str] = []
        await self.agent.run_task("Plan the task", on_text_chunk=lambda c: received.append(c))

        full = "".join(received)
        self.assertNotIn("Since the user", full)
        self.assertNotIn("Here's the JSON", full)

    async def test_final_answer_is_shown(self):
        received: list[str] = []
        await self.agent.run_task("Plan the task", on_text_chunk=lambda c: received.append(c))

        self.assertIn("hello", "".join(received))


class TestContinueNarrationInSecondCall(AgentNarrationTestBase):
    """
    Scenario: _continue() itself returns a response with narration lines.
    This is the bug described in the issue: _continue() had no buffer-and-discard.
    The response from _continue() should be clean.
    """

    def setUp(self):
        super().setUp()
        # chat(): update_plan with clean text (no narration in first call)
        first = _make_response(
            tool_name="update_plan",
            tool_input={"content": "Respond to 'hi' with 'hello'"},
        )
        # _continue(): narration + plain answer (no more tool calls)
        second = _make_response(
            text=(
                'Since the user\'s message is a simple greeting ("hi"), '
                "I can provide a direct answer without any additional steps.\n"
                "hello"
            ),
        )
        self.mock_api.side_effect = _streaming_api(first, second).side_effect
        self.mock_security.call.return_value = {"success": True}

    async def test_narration_from_continue_not_shown(self):
        received: list[str] = []
        await self.agent.run_task("Plan the task", on_text_chunk=lambda c: received.append(c))

        full = "".join(received)
        self.assertNotIn("Since the user", full,
                         "Narration from _continue() must be stripped")

    async def test_final_answer_from_continue_is_shown(self):
        received: list[str] = []
        await self.agent.run_task("Plan the task", on_text_chunk=lambda c: received.append(c))

        self.assertIn("hello", "".join(received))


class TestRawJsonToolCallNormalized(AgentNarrationTestBase):
    """
    Scenario: the model emits a raw JSON tool call as plain text.
    The agent should normalize it into a real tool call so the JSON itself
    never reaches the UI.
    """

    def setUp(self):
        super().setUp()
        first = _make_response(
            text='{"name": "update_plan", "parameters": {"content": "Respond to \'hi\' with a simple \'hello\'"}}'
        )
        second = _make_response(text="hello")
        self.mock_api.side_effect = _streaming_api(first, second).side_effect
        self.mock_security.call.return_value = {"success": True}

    async def test_raw_json_is_not_shown(self):
        received: list[str] = []
        await self.agent.run_task("Please update the plan", on_text_chunk=lambda c: received.append(c))

        full = "".join(received)
        self.assertNotIn('"name": "update_plan"', full)
        self.assertIn("hello", full)


class TestContinueWithToolCallNarrationDiscarded(AgentNarrationTestBase):
    """
    Scenario: _continue() returns narration + ANOTHER tool call.
    The narration must be discarded (has_tool_calls=True) and tool execution
    continues — after the fix _continue() uses the same buffer-and-discard
    logic as chat().
    """

    def setUp(self):
        super().setUp()
        # chat(): update_plan call
        first = _make_response(
            tool_name="update_plan",
            tool_input={"content": "step 1"},
        )
        # _continue() round 1: narration + finish_task
        second = _make_response(
            text=(
                "Since the user's message is a simple greeting, "
                "I can provide a direct answer.\n"
            ),
            tool_name="finish_task",
            tool_input={"summary": "Task complete."},
        )
        self.mock_api.side_effect = _streaming_api(first, second).side_effect
        self.mock_security.call.side_effect = [
            {"success": True, "done": True, "summary": "Task complete."},  # finish_task
        ]

    async def test_narration_discarded_when_continue_has_tool_call(self):
        received: list[str] = []
        outcome = await self.agent.run_task("Please update the plan", on_text_chunk=lambda c: received.append(c))

        full = "".join(received)
        self.assertNotIn("Since the user", full)
        self.assertEqual(outcome.reason, "done")


if __name__ == "__main__":
    unittest.main(verbosity=2)
