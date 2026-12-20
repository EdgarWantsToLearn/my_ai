import asyncio
import json

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from agent.core import _count_tokens_tiktoken, _fit_ollama_messages, _prune_context


def test_offline_counter_has_fallback(monkeypatch):
    import agent.core as core

    monkeypatch.setattr(core, "_tiktoken_encoder", None)
    import tiktoken
    monkeypatch.setattr(tiktoken, "get_encoding", lambda _: (_ for _ in ()).throw(OSError("offline")))
    assert _count_tokens_tiktoken("hello world") > 0


def test_code_answer_without_project_context_needs_no_tools():
    import agent.core as core

    assert core._is_self_contained_code_request("fait moi une fonction python pour calculer pi")
    assert core._is_self_contained_code_request("Write a Python function that computes pi")
    assert not core._is_self_contained_code_request("Crée une fonction dans utils.py")
    assert not core._is_self_contained_code_request("Analyse le code Python du projet")
    assert not core._is_self_contained_code_request("Lis requirements.txt puis écris une fonction")


def test_direct_code_answer_streams_once_without_tools():
    import agent.core as core

    async def check():
        memory = MagicMock()
        memory.revision = 0
        memory.search_corrections.return_value = []
        memory.search_knowledge.return_value = []
        memory.search_conversations.return_value = []
        chunks, offered = [], []
        async def respond(*args, **kwargs):
            offered.extend(kwargs["tools"])
            kwargs["on_text_chunk"]("def calculate_pi(): pass")
            return core.ModelResponse(
                content=[core.TextBlock(type="text", text="def calculate_pi(): pass")],
                stop_reason="end_turn",
            )
        with patch.object(core, "_shared_memory", memory), \
             patch.object(core, "_call_with_retry", new_callable=AsyncMock) as call:
            call.side_effect = respond
            agent = core.CodingAgent()
            agent.history = [{"role": "user", "content": "An earlier topic"},
                             {"role": "assistant", "content": "Earlier answer"}]
            outcome = await agent.run_task(
                "fait moi une fonction python pour calculer pi", on_text_chunk=chunks.append,
            )
        assert offered == []
        assert chunks == ["def calculate_pi(): pass"]
        assert outcome.reason == "done" and outcome.was_streamed

    asyncio.run(check())


def test_file_request_keeps_file_tools():
    import agent.core as core

    async def check():
        memory = MagicMock()
        memory.revision = 0
        memory.search_corrections.return_value = []
        memory.search_knowledge.return_value = []
        memory.search_conversations.return_value = []
        with patch.object(core, "_shared_memory", memory), \
             patch.object(core, "_call_with_retry", new_callable=AsyncMock) as call:
            call.return_value = core.ModelResponse(
                content=[core.TextBlock(type="text", text="Done")], stop_reason="end_turn",
            )
            await core.CodingAgent().run_task("Read requirements.txt and explain it")
        assert "read_file" in {schema["name"] for schema in call.call_args.kwargs["tools"]}

    asyncio.run(check())


def test_read_then_remember_is_routed_to_file_tools():
    import agent.core as core

    async def check():
        memory = MagicMock()
        memory.revision = 0
        memory.search_corrections.return_value = []
        memory.search_knowledge.return_value = []
        memory.search_conversations.return_value = []
        with patch.object(core, "_shared_memory", memory), \
             patch.object(core, "_call_with_retry", new_callable=AsyncMock) as call:
            call.return_value = core.ModelResponse(
                content=[core.TextBlock(type="text", text="Done")], stop_reason="end_turn",
            )
            await core.CodingAgent().run_task("Read steps.txt and remember its code for my next question.")
        kwargs = call.call_args.kwargs
        assert "read_file" in {schema["name"] for schema in kwargs["tools"]}
        latest = kwargs["messages"][-1]["content"]
        assert "Memory search found no matching fact" not in latest

    asyncio.run(check())


def test_named_file_requests_offer_relevant_tools():
    import agent.core as core

    read = {tool["name"] for tool in core._tool_schemas_for_request("Read requirements.txt and explain it")}
    edit = {tool["name"] for tool in core._tool_schemas_for_request("Read checklist.md and add one step")}
    assert "read_file" in read and "search_web" not in read and "write_file" not in read
    assert {"read_file", "write_file"} <= edit
    assert "search_web" not in edit
    mixed = {tool["name"] for tool in core._tool_schemas_for_request("Read requirements.txt and search the web for the latest version")}
    assert {"read_file", "search_web"} <= mixed


def test_file_actions_are_split_in_order():
    import agent.core as core

    assert core._file_action_steps("Read source.txt and companion.txt, then create summary.md") == [
        "Read source.txt with read_file.",
        "Read companion.txt with read_file.",
        "Write summary.md with write_file.",
    ]
    assert core._file_action_steps("Modify checklist.md and keep its existing steps") == [
        "Read checklist.md with read_file before editing.",
        "Write checklist.md with write_file.",
    ]
    assert core._file_action_steps("Read source.txt, then create output.txt containing exactly RESULT-42. Verify it.") == [
        "Read source.txt with read_file.",
        "Write output.txt with write_file using exactly this content: 'RESULT-42'.",
    ]
    assert core._file_action_steps("Read docs/source.txt, then create notes/output.md") == [
        "Read docs/source.txt with read_file.",
        "Write notes/output.md with write_file.",
    ]


def test_oversized_correction_is_bounded():
    correction = "correction " * 2000
    kept = asyncio.run(_prune_context([correction], [], [], max_tokens=550))
    assert sum(_count_tokens_tiktoken(text) for group in kept for text in group) <= 50


def test_full_payload_includes_tools_and_output_reserve():
    messages = [{"role": "system", "content": "system"},
                {"role": "user", "content": "old " * 1600},
                {"role": "assistant", "content": "answer"},
                {"role": "user", "content": "latest"}]
    tools = [{"type": "function", "function": {"description": "tool " * 200}}]
    kept = _fit_ollama_messages(messages, tools, 1024)
    assert kept[0] == messages[0] and kept[-1] == messages[-1]
    assert len(kept) < len(messages)
    assert (_count_tokens_tiktoken(json.dumps(kept, ensure_ascii=False))
            + _count_tokens_tiktoken(json.dumps(tools, ensure_ascii=False)) + 512 <= 1024)


def test_oversized_latest_request_is_rejected():
    with pytest.raises(ValueError, match="context window"):
        _fit_ollama_messages([{"role": "system", "content": "system"},
                              {"role": "user", "content": "long " * 2000}], [], 1024)


def test_ollama_usage_and_context_truncation_are_recorded():
    import httpx
    import agent.core as core

    async def check():
        transport = httpx.MockTransport(lambda request: httpx.Response(200, json={
            "done": True, "message": {"content": "ok"}, "prompt_eval_count": 240, "eval_count": 7,
        }))
        async with httpx.AsyncClient(transport=transport) as http_client:
            with patch.object(core, "_get_http_client", return_value=http_client):
                client = core.OllamaClient("http://local")
                history = [{"role": "user", "content": "old " * 3000},
                           {"role": "assistant", "content": "old answer"},
                           {"role": "user", "content": "new question"}]
                response = await core._call_with_retry(client, model="test", system="system",
                                                       messages=history, tools=[], options={"num_ctx": 1024})
        assert response.usage == {"prompt_eval_count": 240, "eval_count": 7}
        assert client.last_request_metrics["truncated_messages"] == 2
        assert client.last_request_metrics["estimated_prompt_tokens"] < 512

    asyncio.run(check())


def test_retrieved_memory_does_not_accumulate_in_history():
    asyncio.run(_check_retrieved_memory_history())


async def _check_retrieved_memory_history():
    import agent.core as core

    memory = MagicMock()
    memory.revision = 0
    memory.search_corrections.return_value = ["The private correction"]
    memory.search_knowledge.return_value = []
    memory.search_conversations.return_value = []
    answer = core.ModelResponse(content=[core.TextBlock(type="text", text="Answer")], stop_reason="end_turn")
    with patch.object(core, "_shared_memory", memory), patch.object(core, "_call_with_retry", new_callable=AsyncMock) as call:
        seen = []
        async def respond(*args, **kwargs):
            seen.append(kwargs["messages"][-1]["content"])
            return answer
        call.side_effect = respond
        agent = core.CodingAgent()
        result = await agent.run_task("Explain the current setting")
    assert result.reason == "done"
    assert "The private correction" in seen[0]
    assert agent.history[0]["content"] == "Explain the current setting"
