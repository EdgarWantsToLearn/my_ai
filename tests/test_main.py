"""
Unit tests for agent/core.py — CodingAgent autonomous execution.

All Anthropic API calls, ChromaDB access, and plan-file I/O are mocked so
the suite runs without credentials, network access, or local services.

Coverage
--------
1. run_task() returns TaskOutcome(reason='done') for a plain text response.
2. The agentic loop executes a tool call and re-prompts the model.
3. finish_task() stops the loop without a second API call.
4. request_input() pauses the loop; continue_with() resumes it.
5. The circuit breaker fires after MAX_AUTONOMOUS_STEPS consecutive tool calls.

Usage: python -m pytest tests/test_main.py -v
       python -m unittest test_main -v
"""

import unittest
import asyncio
import threading
from unittest.mock import AsyncMock, MagicMock, patch

from agent.core import CodingAgent, TaskOutcome
from config import MAX_AUTONOMOUS_STEPS


# ── Mock response factories ─────────────────────────────────────────────────────

def _text_response(text: str = "Hello!") -> MagicMock:
    """Simulate a model response with a single text block (stop_reason='end_turn')."""
    block = MagicMock()
    block.type = "text"
    block.text = text
    response = MagicMock()
    response.stop_reason = "end_turn"
    response.content = [block]
    return response


def _tool_response(tool_id: str, name: str, input_: dict) -> MagicMock:
    """Simulate a model response with a single tool_use block (stop_reason='tool_use')."""
    block = MagicMock()
    block.type = "tool_use"
    block.id = tool_id
    block.name = name
    block.input = input_
    response = MagicMock()
    response.stop_reason = "tool_use"
    response.content = [block]
    return response


def _multi_tool_response(tools: list) -> MagicMock:
    """
    Simulate a model response with multiple tool_use blocks.

    tools: list of (tool_id, name, input_dict) triples.
    """
    blocks = []
    for tool_id, name, input_ in tools:
        block = MagicMock()
        block.type = "tool_use"
        block.id = tool_id
        block.name = name
        block.input = input_
        blocks.append(block)
    response = MagicMock()
    response.stop_reason = "tool_use"
    response.content = blocks
    return response


# ── Base test class ─────────────────────────────────────────────────────────────

class AgentTestBase(unittest.IsolatedAsyncioTestCase):
    """
    Patches four external dependencies before each test:

      agent.core.Memory                   — no ChromaDB / filesystem access
      agent.core.load_plan                — no data/active_plan.json access
      agent.core._call_with_retry         — no Anthropic API calls (AsyncMock)
      agent.core.security                 — no real tool execution
    """

    def setUp(self):
        self.shared_memory_patcher = patch("agent.core._shared_memory", None)
        self.shared_memory_patcher.start()

        # ── Memory (ChromaDB) ──────────────────────────────────────────────────
        self.memory_patcher = patch("agent.core.Memory")
        MockMemory = self.memory_patcher.start()
        self.mock_memory = MagicMock()
        MockMemory.return_value = self.mock_memory
        self.mock_memory.search_corrections.return_value = []
        self.mock_memory.search_knowledge.return_value = []
        self.mock_memory.search_conversations.return_value = []
        self.mock_memory.stats.return_value = {
            "conversations": 0,
            "knowledge_chunks": 0,
            "corrections": 0,
        }

        # ── Plan file ─────────────────────────────────────────────────────────
        self.plan_patcher = patch("agent.core.load_plan")
        self.mock_load_plan = self.plan_patcher.start()

        # ── Anthropic API ─────────────────────────────────────────────────────
        # AsyncMock is required because _call_with_retry is async def and is
        # called with `await _call_with_retry(...)` inside chat() / _continue().
        # side_effect / return_value behave identically to MagicMock, but each
        # call returns a coroutine that resolves to the configured value.
        self.api_patcher = patch(
            "agent.core._call_with_retry", new_callable=AsyncMock
        )
        self.mock_api = self.api_patcher.start()

        # ── Security / tool execution ─────────────────────────────────────────
        # security.call() is a sync function run via asyncio.to_thread(); a
        # plain MagicMock is the correct choice here.
        self.security_patcher = patch("agent.core.security")
        self.mock_security = self.security_patcher.start()

        self.agent = CodingAgent()

    def tearDown(self):
        self.shared_memory_patcher.stop()
        self.memory_patcher.stop()
        self.plan_patcher.stop()
        self.api_patcher.stop()
        self.security_patcher.stop()


class TestPlanIsolation(AgentTestBase):
    async def test_plan_and_reset_belong_to_one_agent(self):
        other = CodingAgent()
        self.mock_api.side_effect = [
            _tool_response("plan_1", "update_plan", {"content": "[ ] TASK-593"}),
            _text_response("Plan stored."),
        ]
        await self.agent.run_task("Plan TASK-593")
        self.assertIn("TASK-593", self.agent._build_system_prompt())
        self.assertNotIn("TASK-593", other._build_system_prompt())
        other.reset()
        self.assertIn("TASK-593", self.agent._build_system_prompt())
        self.agent.reset()
        self.assertNotIn("TASK-593", self.agent._build_system_prompt())


class TestMemoryConfirmation(AgentTestBase):
    async def test_failed_memory_write_never_streams_success(self):
        self.mock_api.side_effect = [_text_response("Saved.")]
        self.mock_memory.add_user_fact.side_effect = OSError("disk full")
        streamed = []
        with self.assertRaises(OSError):
            await self.agent.run_task("Remember: the release is 2.3.4", on_text_chunk=streamed.append)
        self.assertEqual(streamed, [])

    async def test_project_memory_has_one_durable_write(self):
        self.mock_api.side_effect = [_text_response("Saved.")]
        streamed = []
        await self.agent.run_task("Remember: the release is 2.3.4", on_text_chunk=streamed.append)
        self.mock_memory.add_user_fact.assert_called_once_with("the release is 2.3.4")
        self.mock_memory.save_exchange.assert_not_called()
        self.assertEqual(streamed, ["Saved project memory: the release is 2.3.4"])

    async def test_project_correction_confirms_stored_value(self):
        self.mock_api.side_effect = [_text_response("I cannot update the database.")]
        self.mock_memory.correct_user_fact.return_value = "project Bench97 uses port 8097"
        streamed = []
        outcome = await self.agent.run_task(
            "Correction: project Bench97 uses port 8097, not 7097.", on_text_chunk=streamed.append,
        )
        self.assertEqual(outcome.response, "Updated project memory: project Bench97 uses port 8097")
        self.assertEqual(streamed, [outcome.response])
        self.mock_memory.correct_user_fact.assert_called_once()


# ── Test 1: Simple text response ────────────────────────────────────────────────

class TestSimpleTextResponse(AgentTestBase):
    """
    When the model replies with a plain text message (no tool calls),
    run_task() must return immediately with reason='done'.
    """

    async def test_returns_done_with_model_text(self):
        self.mock_api.side_effect = [_text_response("The answer is 42.")]

        outcome = await self.agent.run_task("What is the answer?")

        self.assertIsInstance(outcome, TaskOutcome)
        self.assertEqual(outcome.reason, "done")
        self.assertEqual(outcome.response, "The answer is 42.")
        self.assertIn("persist", self.agent.get_last_timings())

    async def test_api_called_exactly_once(self):
        self.mock_api.side_effect = [_text_response("Hello!")]

        await self.agent.run_task("What is the answer?")

        # chat() makes one API call; no _continue() needed when there are no tools.
        self.assertEqual(self.mock_api.call_count, 1)

    async def test_no_tool_calls_made(self):
        self.mock_api.side_effect = [_text_response("Here is the answer.")]

        await self.agent.run_task("Explain recursion.")

        self.mock_security.call.assert_not_called()

    async def test_generic_prompt_checks_memory(self):
        self.mock_api.side_effect = [_text_response("Here is the answer.")]

        await self.agent.run_task("What is the answer?")

        self.mock_memory.search_corrections.assert_called_once()
        self.mock_memory.search_knowledge.assert_called_once()
        self.mock_memory.search_conversations.assert_called_once()

    async def test_memory_prompt_uses_rag(self):
        self.mock_api.side_effect = [_text_response("Here is the answer.")]

        await self.agent.run_task("Do you remember the earlier plan?")

        self.assertEqual(self.mock_memory.search_corrections.call_count, 1)
        self.assertEqual(self.mock_memory.search_knowledge.call_count, 1)
        self.assertEqual(self.mock_memory.search_conversations.call_count, 1)

    async def test_private_correction_stays_in_session(self):
        self.mock_api.side_effect = [_text_response("Understood.")]
        session_id = self.agent.session_id
        await self.agent.run_task("Correction pour cette conversation uniquement : le badge du projet Orion est vert.")
        self.mock_memory.save_correction.assert_called_once()
        self.assertEqual(self.mock_memory.save_correction.call_args.args[-1], session_id)
        self.mock_memory.correct_user_fact.assert_not_called()

    async def test_external_memory_change_clears_stale_history(self):
        previous_session = self.agent.session_id
        self.agent.history = [{"role": "user", "content": "forgotten fact"}]
        self.mock_memory.revision = 1
        self.mock_api.side_effect = [_text_response("No record.")]
        await self.agent.run_task("What do you know now?")
        self.assertEqual(self.agent.session_id, previous_session)
        self.assertNotIn("forgotten fact", str(self.agent.history))

    async def test_persistence_failure_is_reported(self):
        self.mock_memory.save_exchange.side_effect = OSError("disk full")
        self.mock_api.side_effect = [_text_response("The answer is 42.")]
        with self.assertRaisesRegex(OSError, "disk full"):
            await self.agent.run_task("What is the answer?")

    async def test_response_waits_for_persistence(self):
        gate = threading.Event()
        entered = threading.Event()

        def slow_save(*args, **kwargs):
            entered.set()
            assert gate.wait(timeout=3.0)

        self.mock_memory.save_exchange.side_effect = slow_save
        self.mock_api.side_effect = [_text_response("The answer is 42.")]
        task = asyncio.create_task(self.agent.run_task("What is the answer?"))
        assert await asyncio.to_thread(entered.wait, 2.0)
        assert not task.done()
        gate.set()
        outcome = await task
        self.assertEqual(outcome.reason, "done")
        self.mock_memory.save_exchange.assert_called_once()


class TestGreetingFastPath(AgentTestBase):
    """
    Obvious greetings should bypass RAG retrieval and model calls so the agent
    answers immediately instead of spending seconds searching memory first.
    """

    async def test_simple_greeting_returns_immediately(self):
        outcome = await self.agent.run_task("hi")

        self.assertEqual(outcome.reason, "done")
        self.assertEqual(outcome.response, "hello")
        self.assertEqual(self.agent.get_last_timings().get("persist"), 0.0)
        self.assertEqual(self.mock_api.call_count, 0)
        self.mock_memory.search_corrections.assert_not_called()
        self.mock_memory.search_knowledge.assert_not_called()
        self.mock_memory.search_conversations.assert_not_called()


# ── Test 2: Tool call followed by final response ─────────────────────────────────

class TestAgenticLoopToolCall(AgentTestBase):
    """
    When the model issues a tool call, _agentic_loop must:
      1. Execute the tool via security.call.
      2. Inject the tool_result into history.
      3. Call _continue() to re-prompt the model.
      4. Return the final response.
    """

    def setUp(self):
        super().setUp()
        # First API call: model wants to read a file.
        # Second API call: model gives the final answer after seeing the result.
        self.mock_api.side_effect = [
            _tool_response("tu_1", "read_file", {"path": "main.py"}),
            _text_response("The file contains the main entry point."),
        ]
        self.mock_security.call.return_value = {
            "success": True,
            "content": "# main.py\nif __name__ == '__main__': ...",
        }

    async def test_returns_done_with_final_text(self):
        outcome = await self.agent.run_task("Read main.py and summarise it.")

        self.assertEqual(outcome.reason, "done")
        self.assertEqual(outcome.response, "The file contains the main entry point.")

    async def test_api_called_twice(self):
        await self.agent.run_task("Read main.py and summarise it.")

        # chat() + one _continue() after injecting the tool result.
        self.assertEqual(self.mock_api.call_count, 2)

    async def test_tool_executed_with_correct_arguments(self):
        await self.agent.run_task("Read main.py and summarise it.")

        self.mock_security.call.assert_called_once_with("read_file", path="main.py")

    async def test_tool_result_injected_into_history(self):
        await self.agent.run_task("Read main.py and summarise it.")

        # History: [user, assistant(tool_use), user(tool_result), assistant(text)]
        roles = [turn["role"] for turn in self.agent.history]
        self.assertEqual(roles, ["user", "assistant", "user", "assistant"])

        # The third history entry must be the tool_result user turn.
        tool_result_turn = self.agent.history[2]["content"]
        self.assertIsInstance(tool_result_turn, list)
        self.assertEqual(tool_result_turn[0]["type"], "tool_result")
        self.assertEqual(tool_result_turn[0]["tool_use_id"], "tu_1")


class TestRepeatedFailedToolCall(AgentTestBase):
    async def test_stops_before_reexecuting_same_failed_call(self):
        self.mock_api.side_effect = [
            _tool_response("failure_1", "read_file", {"path": "missing.txt"}),
            _tool_response("failure_2", "read_file", {"path": "missing.txt"}),
        ]
        self.mock_security.call.return_value = {"success": False, "content": "File not found"}
        outcome = await self.agent.run_task("Read missing.txt")
        self.assertEqual(outcome.reason, "limit_reached")
        self.assertIn("failed twice", outcome.response)
        self.mock_security.call.assert_called_once()

    async def test_slow_read_returns_bounded_tool_error(self):
        import time
        import agent.core as core
        self.mock_api.side_effect = [
            _tool_response("slow_1", "read_file", {"path": "slow.txt"}),
            _text_response("The read timed out."),
        ]
        self.mock_security.call.side_effect = lambda *a, **k: time.sleep(0.1)
        with patch.object(core, "_READ_ONLY_TOOL_TIMEOUT_SECONDS", 0.01):
            outcome = await self.agent.run_task("Read slow.txt")
        self.assertEqual(outcome.reason, "done")
        self.assertIn("timed out", outcome.response)
        self.assertIn("exceeded", str(self.agent.history))


class TestFileActionOrder(AgentTestBase):
    async def test_write_waits_for_successful_source_read(self):
        import agent.core as core
        self.mock_api.side_effect = [
            _tool_response("write_early", "write_file", {"path": "output.txt", "content": "ok"}),
            _tool_response("read_source", "read_file", {"path": "source.txt"}),
            _tool_response("write_later", "write_file", {"path": "output.txt", "content": "ok"}),
            _text_response("Created output.txt"),
        ]
        def result(name, **kwargs):
            return {"success": True, "content": "source"} if name == "read_file" else {"success": True, "verified": True, "path": kwargs["path"]}
        self.mock_security.call.side_effect = result
        with patch.object(core, "AUTO_RUN_DANGEROUS_TOOLS", True):
            outcome = await self.agent.run_task("Read source.txt, then create output.txt containing exactly ok.")
        self.assertEqual(outcome.reason, "done")
        self.assertEqual([call.args[0] for call in self.mock_security.call.call_args_list], ["read_file", "write_file"])
        self.assertIn("Read the requested source files", str(self.agent.history))


# ── Test 3: finish_task stops the loop ──────────────────────────────────────────

class TestFinishTaskStopsLoop(AgentTestBase):
    """
    When finish_task is called, _agentic_loop must return immediately
    with reason='done' and the provided summary — without a second API call.
    """

    def setUp(self):
        super().setUp()
        self.mock_api.side_effect = [
            _tool_response("tu_2", "finish_task", {"summary": "All steps completed."}),
        ]
        self.mock_security.call.return_value = {
            "success": True,
            "done": True,
            "summary": "All steps completed.",
        }

    async def test_returns_done_with_finish_summary(self):
        outcome = await self.agent.run_task("Do the task.")

        self.assertEqual(outcome.reason, "done")
        self.assertEqual(outcome.response, "All steps completed.")

    async def test_no_second_api_call_after_finish_task(self):
        await self.agent.run_task("Do the task.")

        # Only chat() is called — no _continue() because finish_task exits first.
        self.assertEqual(self.mock_api.call_count, 1)

    async def test_finish_task_tool_was_executed(self):
        await self.agent.run_task("Do the task.")

        self.mock_security.call.assert_called_once_with(
            "finish_task", summary="All steps completed."
        )


# ── Test 4: request_input pauses; continue_with resumes ─────────────────────────

class TestRequestInputAndContinueWith(AgentTestBase):
    """
    request_input must pause the loop and buffer the tool_result.
    continue_with must drain the buffer, combine it with the human reply
    in one user turn, and resume autonomous execution.
    """

    def setUp(self):
        super().setUp()
        # Phase 1: model asks a clarifying question via request_input.
        # Phase 2: after the human replies, model gives a final answer.
        self.mock_api.side_effect = [
            _tool_response(
                "tu_3", "request_input",
                {"question": "Which file should I read?"}
            ),
            _text_response("Got it, reading config.py now."),
        ]
        self.mock_security.call.return_value = {
            "success": True,
            "needs_input": True,
            "question": "Which file should I read?",
        }

    async def test_run_task_pauses_with_needs_input(self):
        outcome = await self.agent.run_task("Analyse the project.")

        self.assertEqual(outcome.reason, "needs_input")
        self.assertEqual(outcome.question, "Which file should I read?")

    async def test_pending_tool_outputs_buffered(self):
        await self.agent.run_task("Analyse the project.")

        # One tool_result dict must be buffered for continue_with().
        self.assertEqual(len(self.agent._pending_tool_outputs), 1)
        self.assertEqual(self.agent._pending_tool_outputs[0]["type"], "tool_result")
        self.assertEqual(self.agent._pending_tool_outputs[0]["tool_use_id"], "tu_3")

    async def test_continue_with_resumes_and_returns_done(self):
        await self.agent.run_task("Analyse the project.")

        outcome = await self.agent.continue_with("Read config.py please.")

        self.assertEqual(outcome.reason, "done")
        self.assertEqual(outcome.response, "Got it, reading config.py now.")

    async def test_pending_buffer_drained_after_continue_with(self):
        await self.agent.run_task("Analyse the project.")
        await self.agent.continue_with("Read config.py please.")

        self.assertEqual(self.agent._pending_tool_outputs, [])

    async def test_circuit_breaker_reset_after_human_intervenes(self):
        await self.agent.run_task("Analyse the project.")
        await self.agent.continue_with("Read config.py please.")

        self.assertEqual(self.agent._autonomous_steps, 0)

    async def test_combined_user_turn_contains_tool_result_and_reply(self):
        await self.agent.run_task("Analyse the project.")
        await self.agent.continue_with("Read config.py please.")

        # History: [user, assistant(tool_use), user(tool_result+text), assistant(text)]
        combined_turn = self.agent.history[2]["content"]
        types = [item["type"] for item in combined_turn]
        self.assertIn("tool_result", types)
        self.assertIn("text", types)


# ── Test 5: Circuit breaker ─────────────────────────────────────────────────────

class TestCircuitBreaker(AgentTestBase):
    """
    When the number of consecutive individual tool calls exceeds
    MAX_AUTONOMOUS_STEPS, _agentic_loop must return reason='circuit_breaker'
    without calling finish_task or request_input.
    """

    async def test_circuit_breaker_fires_after_limit(self):
        # Use a tiny limit so the test doesn't need many iterations.
        with patch("agent.core._MAX_AUTONOMOUS_STEPS", 2):
            # Every API call returns a tool_use block — the loop never escapes.
            self.mock_api.return_value = _tool_response(
                "tu_loop", "list_files", {"directory": "."}
            )
            self.mock_security.call.return_value = {
                "success": True,
                "output": "hello",
            }

            outcome = await self.agent.run_task("Loop forever.")

        self.assertEqual(outcome.reason, "circuit_breaker")

    async def test_autonomous_steps_counter_exceeds_limit(self):
        with patch("agent.core._MAX_AUTONOMOUS_STEPS", 2):
            self.mock_api.return_value = _tool_response(
                "tu_loop", "list_files", {"directory": "."}
            )
            self.mock_security.call.return_value = {"success": True, "output": ""}

            await self.agent.run_task("Loop forever.")

        self.assertGreater(self.agent._autonomous_steps, 2)

    async def test_circuit_breaker_counts_multi_block_responses(self):
        """
        A response with N tool_use blocks consumes N steps at once.
        A two-block response must saturate a limit of 1 on the first iteration.
        """
        with patch("agent.core._MAX_AUTONOMOUS_STEPS", 1):
            self.mock_api.return_value = _multi_tool_response([
                ("tu_a", "read_file", {"path": "a.py"}),
                ("tu_b", "read_file", {"path": "b.py"}),
            ])
            self.mock_security.call.return_value = {"success": True, "content": ""}

            outcome = await self.agent.run_task("Read two files at once.")

        self.assertEqual(outcome.reason, "circuit_breaker")
        # Both blocks counted: _autonomous_steps == 2 > 1.
        self.assertEqual(self.agent._autonomous_steps, 2)

    async def test_circuit_breaker_resets_on_new_run_task(self):
        with patch("agent.core._MAX_AUTONOMOUS_STEPS", 2):
            self.mock_api.return_value = _tool_response(
                "tu_loop", "list_files", {"directory": "."}
            )
            self.mock_security.call.return_value = {"success": True, "output": ""}
            await self.agent.run_task("Loop forever.")

        # After circuit breaker fires, starting a fresh task resets the counter.
        self.mock_api.side_effect = [_text_response("Fresh start.")]
        outcome = await self.agent.run_task("New task.")

        self.assertEqual(self.agent._autonomous_steps, 0)
        self.assertEqual(outcome.reason, "done")


class TestDependentToolOrder(AgentTestBase):
    async def test_dependent_call_waits_for_a_new_model_decision(self):
        written = False
        observed = []

        def execute(name, **kwargs):
            nonlocal written
            if name == "write_file":
                written = True
                return {"success": True, "verified": True, "path": kwargs["path"]}
            observed.append((kwargs["path"], written))
            return {"success": written, "content": "saved"}

        self.mock_security.call.side_effect = execute
        self.mock_api.side_effect = [
            _multi_tool_response([
                ("save", "write_file", {"path": "output.txt", "content": "saved"}),
                ("guessed", "read_file", {"path": "guessed.txt"}),
            ]),
            _tool_response("verify", "read_file", {"path": "output.txt"}),
            _text_response("Saved and verified."),
        ]

        outcome = await self.agent.run_task("Create output.txt and verify its contents.")

        self.assertEqual(observed, [("output.txt", True)])
        self.assertEqual(outcome.reason, "done")
        first_assistant = next(turn for turn in self.agent.history if turn["role"] == "assistant")
        self.assertEqual(len(first_assistant["content"]), 1)


class TestOllamaToolStreaming(unittest.IsolatedAsyncioTestCase):
    async def test_complete_tool_call_closes_stream_before_speculative_calls(self):
        import json
        import httpx
        import agent.core as core

        class ToolStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                for arguments in [{}, {"path": "input.txt"}]:
                    packet = {"message": {"tool_calls": [{
                        "function": {"name": "read_file", "arguments": arguments}
                    }]}, "done": False}
                    yield (json.dumps(packet) + "\n").encode()
                raise AssertionError("The backend consumed generation after a complete tool call")

        async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, stream=ToolStream())
        )) as client:
            with patch.object(core, "_get_http_client", return_value=client):
                response = await core._call_with_retry(
                    core.OllamaClient("http://local"), model="test", system="Read input",
                    messages=[{"role": "user", "content": "Read input.txt"}],
                    tools=[schema for schema in core.TOOL_SCHEMAS if schema["name"] == "read_file"],
                    on_text_chunk=lambda chunk: None,
                )

        self.assertEqual(response.stop_reason, "tool_use")
        self.assertEqual(len(response.content), 1)
        self.assertEqual(response.content[0].input, {"path": "input.txt"})


class TestOllamaGpuOptions(unittest.IsolatedAsyncioTestCase):
    async def test_gpu_defaults_merge_with_per_call_options(self):
        import json
        import httpx
        import agent.core as core

        payloads = []

        def handle(request):
            payloads.append(json.loads(request.content))
            return httpx.Response(200, json={"done": True, "message": {"content": "ok"}})

        defaults = {"num_gpu": 99, "main_gpu": 0}
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            with patch.object(core, "_get_http_client", return_value=client), patch.object(core, "OLLAMA_OPTIONS", defaults):
                for options in [None, {"num_ctx": 4096}, {"num_gpu": 0}]:
                    await core._call_with_retry(
                        core.OllamaClient("http://local"), model="test",
                        messages=[{"role": "user", "content": "Hello"}], options=options,
                    )

        self.assertEqual([payload["options"] for payload in payloads], [
            {"num_gpu": 99, "main_gpu": 0},
            {"num_gpu": 99, "main_gpu": 0, "num_ctx": 4096},
            {"num_gpu": 0, "main_gpu": 0},
        ])


if __name__ == "__main__":
    unittest.main(verbosity=2)
