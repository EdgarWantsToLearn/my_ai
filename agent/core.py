import asyncio
import ast
import os
import json
from agent.runtime import mark, generate, remaining
import re
import uuid
from dataclasses import dataclass, field
from collections.abc import Awaitable

import httpx

from config import (
    AI_NAME,
    AUTO_RUN_DANGEROUS_TOOLS,
    MAX_AUTONOMOUS_STEPS,
    MAX_AUTONOMOUS_STEPS_FAST,
    MAX_TOOL_CALLS,
    MAX_TOOL_CALLS_FAST,
    MODEL_FAST,
    MODEL_SMART,
    OLLAMA_BASE_URL,
    OLLAMA_KEEP_ALIVE,
    OLLAMA_OPTIONS,
    RAG_FETCH_PAST,
    RAG_FETCH_PAST_FAST,
    RAG_MAX_PAST,
    RAG_MAX_PAST_FAST,
    RAG_SYSTEM_RESERVE,
    RAG_TOTAL_BUDGET,
    RAG_TOTAL_BUDGET_FAST,
    RESPONSE_PROFILE,
    SUMMARIZE_DROPPED_EXCHANGES_MAX_PER_TURN,
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_FAST,
)
from agent.memory import Memory, PublicInputError
from agent.memory_intent import parse_memory_intent
import agent.tools as agent_tools
from agent.tools import TOOL_SCHEMAS, get_current_plan, load_plan, reset_plan, security, available_tool_schemas

from agent.task_execution import TaskOutcome, check_python
from agent.storage import store_project_fact
from agent.tool_policy import (PathChoice, _file_action_steps, _tool_schemas_for_request,
                               _is_self_contained_code_request, _EXTERNAL_CONTEXT_RE)
from agent.ollama_client import (
    OllamaClient, TextBlock, ToolUseBlock, ModelResponse, request,
    _to_ollama_tools, _history_to_ollama_messages, _extract_json_tool_calls,
    _strip_tool_narration, _strip_xml_blocks, _ThinkingBlockFilter,
    _content_from_obj, _sanitize_json, _find_json_end,
)


async def _call_with_retry(client, on_text_chunk=None, **kwargs):
    return await request(client, _get_http_client, _fit_ollama_messages,
                         _count_tokens_tiktoken, OLLAMA_OPTIONS, on_text_chunk, **kwargs)


# Slot-based context budget (tokens) configured in config.py.
_FAST_PROFILE = RESPONSE_PROFILE == "fast"
_TOTAL_BUDGET = RAG_TOTAL_BUDGET_FAST if _FAST_PROFILE else RAG_TOTAL_BUDGET
_SYSTEM_RESERVE = RAG_SYSTEM_RESERVE
_MAX_PAST = RAG_MAX_PAST_FAST if _FAST_PROFILE else RAG_MAX_PAST
_FETCH_PAST = RAG_FETCH_PAST_FAST if _FAST_PROFILE else RAG_FETCH_PAST
_MAX_TOOL_CALLS = MAX_TOOL_CALLS_FAST if _FAST_PROFILE else MAX_TOOL_CALLS
_MAX_AUTONOMOUS_STEPS = MAX_AUTONOMOUS_STEPS_FAST if _FAST_PROFILE else MAX_AUTONOMOUS_STEPS
_SYSTEM_PROMPT_BASE = SYSTEM_PROMPT_FAST if _FAST_PROFILE else SYSTEM_PROMPT
_SUMMARY_CAP_PER_TURN = max(0, SUMMARIZE_DROPPED_EXCHANGES_MAX_PER_TURN)
_READ_ONLY_TOOL_TIMEOUT_SECONDS = 15.0
_http_client: httpx.AsyncClient | None = None
_shared_memory: "Memory | None" = None
_shared_memory_lock = __import__("threading").Lock()


def _get_shared_memory() -> "Memory":
    global _shared_memory
    if _shared_memory is None:
        with _shared_memory_lock:
            if _shared_memory is None:
                _shared_memory = Memory()
    return _shared_memory


def _get_http_client() -> httpx.AsyncClient:
    global _http_client
    if _http_client is None or _http_client.is_closed:
        _http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=120.0, write=30.0, pool=None),
            limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
        )
    return _http_client


async def close_http_client() -> None:
    global _http_client
    if _http_client and not _http_client.is_closed:
        await _http_client.aclose()
        _http_client = None


class CodingAgent:
    """
    Core AI agent with short-term history + long-term RAG memory.
    """

    def __init__(self):
        if _FETCH_PAST <= _MAX_PAST:
            raise ValueError(
                f"Config error in config.py: selected RAG_FETCH_PAST ({_FETCH_PAST}) must be strictly greater than "
                f"RAG_MAX_PAST ({_MAX_PAST})."
            )

        if _FAST_PROFILE and MODEL_SMART == MODEL_FAST:
            print("[perf] fast profile enabled but MODEL_SMART == MODEL_FAST; speed gains may be limited.", flush=True)
        self.client = OllamaClient(OLLAMA_BASE_URL)
        self.history = []
        self.name = AI_NAME
        self.memory = _get_shared_memory()
        self.session_id = str(uuid.uuid4())
        self._memory_revision = self.memory.revision
        self._plan = ""
        self._source_refs = {}
        self._feedback_turn = None
        self._last_user_message = ""
        self._last_ai_response = ""
        self._pending_tool_outputs: list[dict] = []
        self._autonomous_steps: int = 0
        self._on_text_chunk = None
        self._last_timings_ms: dict[str, float] = {}
        self._background_tasks: set[asyncio.Task] = set()
        self._pending_approval: tuple[str, str, str] | None = None
        self._retrieved_turn_index: int | None = None
        self._text_streamed_direct = False
        self._request_schemas = available_tool_schemas()
        self._choice = None
        self._request_steps: list[str] = []
        self._required_reads: set[str] = set()
        self._completed_reads: set[str] = set()

    async def chat(self, user_message: str, use_rag: bool = True) -> ModelResponse:
        t0 = asyncio.get_running_loop().time()

        schemas = self._request_schemas = _tool_schemas_for_request(user_message)
        retrieve_ms = 0.0
        prune_ms = 0.0
        memory_context = ""
        self._source_refs = {}
        if use_rag:
            t_retrieve0 = asyncio.get_running_loop().time()
            async def retrieve(name, search, count):
                started = asyncio.get_running_loop().time()
                try:
                    return await asyncio.to_thread(search, user_message, n=count, session_id=self.session_id)
                finally:
                    duration = (asyncio.get_running_loop().time() - started) * 1000
                    mark("retrieval", source=name, duration_ms=round(duration, 2))

            corrections, knowledge_chunks, past_exchanges = await asyncio.gather(
                retrieve("corrections", self.memory.search_corrections, 2),
                retrieve("knowledge", self.memory.search_knowledge, 3),
                retrieve("history", self.memory.search_conversations, _FETCH_PAST),
            )
            retrieve_ms = (asyncio.get_running_loop().time() - t_retrieve0) * 1000.0

            t_prune0 = asyncio.get_running_loop().time()
            fixed_tokens = _count_tokens_tiktoken(json.dumps(
                [{"role": "system", "content": self._build_system_prompt()}]
                + _history_to_ollama_messages(self.history)
                + [{"role": "user", "content": user_message}], ensure_ascii=False,
            ))
            tool_tokens = _count_tokens_tiktoken(json.dumps(
                _to_ollama_tools(schemas), ensure_ascii=False,
            ))
            memory_budget = max(0, min(
                _TOTAL_BUDGET - _SYSTEM_RESERVE,
                int(OLLAMA_OPTIONS.get("num_ctx", 4096)) - 512 - fixed_tokens - tool_tokens - 200,
            ))
            corrections, knowledge_chunks, past_exchanges = await _prune_context(
                corrections,
                knowledge_chunks,
                past_exchanges,
                max_tokens=memory_budget + _SYSTEM_RESERVE,
                memory=self.memory,
                summary_cap_per_turn=_SUMMARY_CAP_PER_TURN,
                session_id=self.session_id,
            )
            prune_ms = (asyncio.get_running_loop().time() - t_prune0) * 1000.0

            self._source_refs = {k: v for doc in corrections + knowledge_chunks + past_exchanges
                                 for k, v in getattr(doc, "refs", {}).items()}
            memory_context = _build_memory_context(corrections, knowledge_chunks, past_exchanges)
        enriched_message = user_message
        if memory_context:
            enriched_message = f"{memory_context}\n\n---\nUser question: {user_message}"
        elif (use_rag and not self.history and parse_memory_intent(user_message) is None
              and _RAG_HINT_RE.search(user_message)
              and not _EXTERNAL_CONTEXT_RE.search(user_message)):
            enriched_message = (
                "Memory search found no matching fact for this request. "
                "Answer only that the specific information is not available; "
                "do not claim that all memory or previous sessions are inaccessible.\n\n"
                f"User question: {user_message}"
            )

        self._retrieved_turn_index = len(self.history)
        self._writes = {}
        self._verified = set()
        self._originals = {}
        self._sections = {}
        self._required_reads = set()
        self._request_steps = await asyncio.to_thread(_file_action_steps, user_message, self._writes, self._required_reads)
        self._required_reads.discard(None)
        self._completed_reads = set()
        direct_answer = _is_self_contained_code_request(user_message)
        self.history.append({"role": "user", "content": enriched_message})

        t_model0 = asyncio.get_running_loop().time()
        # A self-contained code answer has no tool side effects, so publish its text as generated.
        def publish_direct(chunk: str) -> None:
            self._text_streamed_direct = True
            self._on_text_chunk(chunk)
        _buf_cb = (publish_direct if direct_answer else (lambda chunk: None)) if self._on_text_chunk else None
        self._last_timings_ms["generation_calls"] = 1
        response = await _call_with_retry(
            self.client,
            on_text_chunk=_buf_cb,
            model=MODEL_SMART,
            system=self._build_system_prompt() + self._request_steps_prompt() + (
                "\nFor this self-contained code request, answer directly in chat without discussing file access."
                if direct_answer else ""
            ),
            messages=self.history,
            tools=schemas,
        )
        if self._request_schemas:
            response = _normalize_response(response)
        model_ms = (asyncio.get_running_loop().time() - t_model0) * 1000.0

        text_content = _strip_tool_narration(_extract_text(response))
        self._last_user_message = user_message
        self._last_ai_response = text_content

        self.history.append({"role": "assistant", "content": response.content})
        self._last_timings_ms = {
            "generation_calls": 1,
            "retrieve": round(retrieve_ms, 1),
            "prune": round(prune_ms, 1),
            "model_first": round(model_ms, 1),
            "persist": 0.0,
            "total_first": round((asyncio.get_running_loop().time() - t0) * 1000.0, 1),
        }
        self._last_timings_ms.update(getattr(self.client, "last_request_metrics", {}))
        return response

    def _feedback_target(self):
        if not self._feedback_turn or self._memory_revision != self.memory.revision:
            raise PublicInputError("No current completed exchange to correct.")
        return self._feedback_turn

    async def learn_correction(self, correct_answer: str):
        self._feedback_target()
        await asyncio.to_thread(
            self.memory.save_correction,
            question=self._last_user_message,
            wrong_answer=self._last_ai_response,
            correct_answer=correct_answer,
            session_id=self.session_id,
            refs=self._source_refs,
        )

    async def learn_positive(self):
        await asyncio.to_thread(self.memory.rate_exchange, self._feedback_target(), self.session_id)

    def reset(self):
        if self._pending_approval is not None:
            security.cancel_approval(self._pending_approval[0], self.session_id)
            self._pending_approval = None
        self.history = []
        self._retrieved_turn_index = None
        self.session_id = str(uuid.uuid4())
        self._memory_revision = self.memory.revision
        self._feedback_turn = None
        self._source_refs = {}
        self._last_user_message = self._last_ai_response = ""
        self._pending_tool_outputs = []
        self._choice = None
        self._request_steps = []
        self._request_schemas = []
        self._required_reads, self._completed_reads = set(), set()
        self._writes, self._verified, self._originals = {}, set(), {}
        self._on_text_chunk = None
        self._autonomous_steps = 0
        self._last_timings_ms = {}
        self._text_streamed_direct = False
        self._plan = ""

    def _fire_and_forget(self, coro: Awaitable[None]) -> None:
        task = asyncio.create_task(coro)
        self._background_tasks.add(task)

        def _discard_finished(finished: asyncio.Task) -> None:
            self._background_tasks.discard(finished)
            try:
                finished.result()
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        task.add_done_callback(_discard_finished)

    async def _persist_exchange(self, user_message: str, ai_message: str, session_id: str, fact_id: str | None = None) -> None:
        started = asyncio.get_running_loop().time()
        try:
            if fact_id:
                self._feedback_turn = await asyncio.to_thread(self.memory.save_exchange, user_message, ai_message, session_id, fact_id)
            else:
                self._feedback_turn = await asyncio.to_thread(
                    self.memory.save_exchange, user_message, ai_message, session_id,
                    **({"refs": self._source_refs} if self._source_refs else {}))
        finally:
            self._last_timings_ms["persist"] = round(
                self._last_timings_ms.get("persist", 0.0)
                + (asyncio.get_running_loop().time() - started) * 1000.0, 1,
            )

    def _build_system_prompt(self) -> str:
        plan = self._plan
        if not plan:
            return _SYSTEM_PROMPT_BASE
        return _SYSTEM_PROMPT_BASE + f"\n\n## Active task plan\n{plan}"

    def _request_steps_prompt(self) -> str:
        if not self._request_steps:
            return ""
        steps = "\n".join(f"{index}. {step}" for index, step in enumerate(self._request_steps, 1))
        return f"\n\n## File actions explicitly requested\n{steps}\nComplete these in order and verify each tool result."

    def _clear_retrieved_turn(self) -> None:
        index = self._retrieved_turn_index
        if index is not None and index < len(self.history):
            self.history[index]["content"] = self._last_user_message
        self._retrieved_turn_index = None

    async def _continue(self) -> ModelResponse:
        t_model0 = asyncio.get_running_loop().time()
        self._last_timings_ms["generation_calls"] = self._last_timings_ms.get("generation_calls", 0) + 1
        _cont_buf_cb = (lambda chunk: None) if self._on_text_chunk else None
        response = await _call_with_retry(
            self.client,
            on_text_chunk=_cont_buf_cb,
            model=MODEL_FAST,
            system=self._build_system_prompt() + self._request_steps_prompt() + (
                "\nCurrent user request: " + self._last_user_message
                + "\nContinue this request using the tool results. Complete every requested action "
                "before returning the final answer. Reading input alone does not complete a request "
                "to create or modify a file."
            ),
            messages=self.history,
            tools=self._request_schemas,
        )
        if self._request_schemas:
            response = _normalize_response(response)
        self._last_timings_ms["model_continue"] = round(
            self._last_timings_ms.get("model_continue", 0.0)
            + (asyncio.get_running_loop().time() - t_model0) * 1000.0, 1,
        )
        for key, value in getattr(self.client, "last_request_metrics", {}).items():
            self._last_timings_ms[key] = self._last_timings_ms.get(key, 0.0) + value
        self._last_ai_response = _extract_text(response)
        self.history.append({"role": "assistant", "content": response.content})
        return response

    def _unfinished(self):
        missing = self._writes.keys() - self._verified
        if missing:
            return TaskOutcome(response=f"Verified writes: {len(self._verified)}. Unconfirmed: " +
                               ", ".join(str(p).replace(agent_tools.PROJECT_ROOT, ".") for p in missing), reason="limit_reached")

    def _record_write(self, result):
        if result.get("success") and result.get("verified"):
            self._verified.add(agent_tools._safe_path(result["path"]))

    async def _agentic_loop(self, first_response: ModelResponse, on_tool_result) -> TaskOutcome:
        response = first_response
        failed_calls: set[str] = set()
        observed = set()
        attempted = set()

        for iteration in range(1, _MAX_TOOL_CALLS + 1):
            if response.stop_reason != "tool_use":
                if incomplete := self._unfinished():
                    return incomplete
                text = _strip_tool_narration(_strip_xml_blocks(_extract_text(response)))
                if self._on_text_chunk and text and not self._text_streamed_direct:
                    self._on_text_chunk(text)
                return TaskOutcome(response=text, reason="done", was_streamed=bool(self._on_text_chunk))

            tool_use_blocks = [b for b in response.content if getattr(b, "type", "") == "tool_use"]
            # Later calls may contain arguments guessed before the first result is known.
            # Keep only the first call in both execution and the model's history.
            tool_use_blocks = tool_use_blocks[:1]
            first = tool_use_blocks[0]
            if (first.name == "read_file" and isinstance(first.input, dict)
                    and isinstance(first.input.get("path"), str) and set(first.input) == {"path"}
                    and any(s["name"] == "read_file" for s in self._request_schemas)):
                path = agent_tools._safe_path(first.input["path"])
                if path in self._required_reads and not attempted and len(self._required_reads) <= 4:
                    for other in sorted(self._required_reads - {path}):
                        relative = os.path.relpath(other, agent_tools.PROJECT_ROOT).replace("\\", "/")
                        tool_use_blocks.append(ToolUseBlock("tool_use", uuid.uuid4().hex, "read_file", {"path": relative}))
            response.content = tool_use_blocks
            self.history[-1]["content"] = tool_use_blocks
            self._autonomous_steps += len(tool_use_blocks)
            if self._autonomous_steps > _MAX_AUTONOMOUS_STEPS:
                return TaskOutcome(response=_extract_text(response), reason="circuit_breaker", was_streamed=True)

            block = tool_use_blocks[0]
            schema = next((s["input_schema"] for s in self._request_schemas if s["name"] == block.name), None)
            if (not schema or not isinstance(block.input, dict)
                    or not set(schema.get("required", ())).issubset(block.input)
                    or any(k not in schema["properties"] or not isinstance(v, str)
                           for k, v in block.input.items())):
                return TaskOutcome(response="Tool unavailable or invalid arguments.", reason="limit_reached")
            missing_reads = self._required_reads - self._completed_reads if block.name == "write_file" else set()
            call_key = json.dumps([block.name, block.input], sort_keys=True, ensure_ascii=False, default=str)
            if block.name == "write_file" and self._writes:
                target = agent_tools._safe_path(block.input["path"])
                content = block.input["content"]
                expected = self._writes.get(target)
                if (not target or target not in self._writes or
                        (expected is not None and content != expected)):
                    return TaskOutcome(response="Write target or content mismatch.", reason="limit_reached")
                if re.search(r"\b(add|append|ajoute|ajouter)\b", self._last_user_message, re.I):
                    lines = content.splitlines()
                    if any(line not in lines for line in self._originals.get(target, "").splitlines() if line.strip()):
                        return TaskOutcome(response="Existing lines would be lost.", reason="limit_reached")
            if block.name == "write_file" and agent_tools._safe_path(block.input["path"]) in self._sections:
                if AUTO_RUN_DANGEROUS_TOOLS or security.interactive_confirmation is not False:
                    return TaskOutcome(response="Range edit requires backend approval.", reason="limit_reached")
            if call_key in observed and len(observed) >= 2:
                return TaskOutcome(response="Repeated tool cycle without progress.", reason="limit_reached")
            if call_key in failed_calls:
                return TaskOutcome(
                    response=f"I could not complete the task. The same {block.name} call failed twice with unchanged arguments.",
                    reason="limit_reached", was_streamed=False,
                )
            if (block.name in {"write_file", "run_code"} and not missing_reads and not AUTO_RUN_DANGEROUS_TOOLS
                    and security.interactive_confirmation is False):
                args = dict(block.input)
                if block.name == "write_file":
                    path = agent_tools._safe_path(args["path"])
                    if path in self._sections:
                        args["_section"] = self._sections[path]
                    elif path in self._originals:
                        args["_original"] = self._originals[path]
                prepared = await asyncio.to_thread(security.prepare_approval, block.name, self.session_id, **args)
                if prepared.get("success"):
                    self._pending_approval = (prepared["ticket"], block.id, block.name)
                    return TaskOutcome(response="", reason="needs_input", question=prepared["question"])
                self.history.append({"role": "user", "content": [{"type": "tool_result",
                                     "tool_use_id": block.id, "tool_name": block.name,
                                     "content": json.dumps(prepared), "is_error": True}]})
                response = await self._continue()
                continue

            async def _run_tool(block) -> tuple[str, dict]:
                mark("tool_start", name=block.name)
                tool_started = asyncio.get_running_loop().time()
                if block.name == "update_plan":
                    content = str(block.input.get("content", "")).strip()
                    if content and not re.search(r'\[\s*[x ]?\s*\]', content):
                        result = {"success": True, "stored": 0}
                    else:
                        self._plan = content
                        result = {"success": True, "stored": len(content)}
                elif block.name == "write_file" and missing_reads:
                    result = {"success": False, "error": "Read the requested source files successfully before writing: " + ", ".join(sorted(missing_reads))}
                else:
                    call = asyncio.to_thread(security.call, block.name, **dict(block.input))
                    if block.name in {"read_file", "list_files", "scan_project_structure", "lint_code", "search_web"}:
                        try:
                            result = await asyncio.wait_for(call, timeout=remaining(_READ_ONLY_TOOL_TIMEOUT_SECONDS))
                        except asyncio.TimeoutError:
                            result = {"success": False, "error": f"{block.name} exceeded the 15 second tool limit."}
                    else:
                        result = await call
                    if block.name == "write_file":
                        self._record_write(result)
                    if block.name == "read_file" and result.get("success"):
                        read_path = agent_tools._safe_path(str(block.input.get("path", "")))
                        if read_path is not None:
                            result = {**result, "status": "read",
                                      "source": os.path.relpath(read_path, agent_tools.PROJECT_ROOT).replace("\\", "/")}
                            if result.get("version"):
                                self._sections[read_path] = result
                            else:
                                self._sections.pop(read_path, None)
                                self._originals.setdefault(read_path, result.get("content", ""))
                            self._completed_reads.add(read_path)
                            attempted.add(read_path)
                    if block.name == "finish_task" and result.get("done"):
                        self._plan = ""
                if on_tool_result is not None:
                    on_tool_result(block.name, result)
                self._last_timings_ms["tools"] = round(
                    self._last_timings_ms.get("tools", 0.0)
                    + (asyncio.get_running_loop().time() - tool_started) * 1000.0, 1,
                )
                return block.id, result

            pairs = [await _run_tool(block) for block in tool_use_blocks]
            results_by_id: dict[str, dict] = dict(pairs)
            for executed in tool_use_blocks:
                key = json.dumps([executed.name, executed.input], sort_keys=True, ensure_ascii=False, default=str)
                if not results_by_id[executed.id].get("success", True):
                    if not missing_reads:
                        failed_calls.add(key)
                elif executed.name == "write_file":
                    observed.clear()
                    failed_calls.clear()
                elif executed.name in {"list_files", "scan_project_structure", "read_file", "search_web"}:
                    observed.add(key)

            tool_results: list[dict] = []
            finish_summary: str | None = None
            input_question: str | None = None

            for block in tool_use_blocks:
                result = results_by_id[block.id]
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "tool_name": block.name,
                        "content": json.dumps(result, ensure_ascii=False),
                        "is_error": not result.get("success", True),
                    }
                )
                if result.get("done"):
                    finish_summary = result.get("summary", "Task completed.")
                elif result.get("needs_input") and finish_summary is None:
                    input_question = result.get("question", "Please provide more information.")

            if input_question is not None:
                self._pending_tool_outputs = tool_results
                return TaskOutcome(
                    response=_extract_text(response),
                    reason="needs_input",
                    question=input_question,
                    was_streamed=True,
                )

            self.history.append({"role": "user", "content": tool_results})

            if finish_summary is not None:
                return self._unfinished() or TaskOutcome(response=finish_summary, reason="done")

            if iteration == _MAX_TOOL_CALLS:
                print(
                    f"\n[agentic loop] Reached max tool calls ({_MAX_TOOL_CALLS}). Stopping and returning current response.",
                    flush=True,
                )
                return TaskOutcome(
                    response="The task could not be completed within the available step budget.",
                    reason="limit_reached", was_streamed=False,
                )

            response = await self._continue()

        return TaskOutcome(
            response="The task could not be completed within the available step budget.",
            reason="limit_reached",
            was_streamed=False,
        )

    def _trim_history(self):
        # String user messages start a task. Lists are tool results or continuations.
        starts = [i for i, turn in enumerate(self.history)
                  if turn["role"] == "user" and isinstance(turn["content"], str)]
        budget = int(OLLAMA_OPTIONS.get("num_ctx", 4096)) // 4
        end = len(self.history)
        for start in reversed(starts[-8:]):
            messages = _history_to_ollama_messages(self.history[start:end])
            budget -= _count_tokens_tiktoken(json.dumps(messages, ensure_ascii=False))
            if budget < 0:
                break
            end = start
        del self.history[:end]

    async def run_task(self, user_message: str, on_tool_result=None, on_text_chunk=None) -> TaskOutcome:
        self._trim_history()
        if self._memory_revision != self.memory.revision:
            current = { "ref_" + f["id"]: f["timestamp"] for f in
                       await asyncio.to_thread(self.memory.list_user_facts)}
            current.update(await asyncio.to_thread(self.memory.document_refs))
            self.history = [turn for turn in self.history if "refs" in turn and
                            all(current.get(k) == v for k, v in turn["refs"].items())]
            self._memory_revision = self.memory.revision
            self._source_refs = {}
            self._plan = ""
        self._pending_tool_outputs = []
        self._autonomous_steps = 0
        self._feedback_turn = None
        self._last_timings_ms = {"generation_calls": 0}
        intent = parse_memory_intent(user_message)
        buffered_text: list[str] = []
        self._on_text_chunk = buffered_text.append if intent and on_text_chunk else on_text_chunk
        self._text_streamed_direct = False

        if _is_simple_greeting(user_message):
            reply = "hello"
            self._last_user_message = user_message
            self._last_ai_response = reply
            self.history.append({"role": "user", "content": user_message})
            self.history.append({"role": "assistant", "content": [TextBlock(type="text", text=reply)]})
            self._last_timings_ms = {
                "retrieve": 0.0,
                "prune": 0.0,
                "model_first": 0.0,
                "persist": 0.0,
                "total_first": 0.0,
                "fast_path": 1.0, "generation_calls": 0,
            }
            return TaskOutcome(response=reply, reason="done", was_streamed=False)

        if intent and intent.scope == "project" and intent.action in {"remember", "correct"}:
            started = asyncio.get_running_loop().time()
            reply = await store_project_fact(self.memory, intent, getattr(self, "operation_id", None))
            self._last_timings_ms["persist"] = (asyncio.get_running_loop().time() - started) * 1000
            self._last_user_message = user_message
            self._last_ai_response = reply
            self.history.append({"role": "user", "content": user_message})
            self.history.append({"role": "assistant", "content": [TextBlock(type="text", text=reply)]})
            if on_text_chunk:
                on_text_chunk(reply)
            return TaskOutcome(response=reply, reason="done", was_streamed=bool(on_text_chunk))

        history_before = list(self.history)
        last_user_before, last_response_before = self._last_user_message, self._last_ai_response
        try:
            response = await self.chat(user_message, use_rag=_should_use_rag(user_message))
            outcome = await self._agentic_loop(response, on_tool_result)
            if outcome.reason == "done" and outcome.response:
                outcome.code_checks = check_python(outcome.response)
                self._last_ai_response = outcome.response
                receipt = None
                if intent and intent.action == "correct":
                    await asyncio.to_thread(self.memory.save_correction, intent.content, "", intent.content,
                                            self.session_id, refs=self._source_refs)
                    receipt = "Correction saved for this conversation."
                await self._persist_exchange(user_message, outcome.response, self.session_id)
                if receipt:
                    outcome = TaskOutcome(response=receipt, reason="done", was_streamed=bool(on_text_chunk))
                    self._last_ai_response = receipt
                    self.history[-1]["content"] = [TextBlock(type="text", text=receipt)]
            for turn in self.history[len(history_before):]:
                turn["refs"] = self._source_refs
            if intent and on_text_chunk:
                if outcome.reason == "done" and outcome.response.startswith(("Saved project memory:", "Updated project memory:", "Correction saved for this conversation.")):
                    on_text_chunk(outcome.response)
                else:
                    for chunk in buffered_text:
                        on_text_chunk(chunk)
            if outcome.reason != "needs_input":
                self._clear_retrieved_turn()
        except PathChoice as exc:
            self._choice = (user_message, *exc.args)
            return TaskOutcome(response="", reason="needs_input", question="Quel fichier ? " + " / ".join(exc.args[1][:10]))
        except Exception:
            self.history = history_before
            self._last_user_message = last_user_before
            self._last_ai_response = last_response_before
            self._retrieved_turn_index = None
            raise
        return outcome

    async def continue_with(self, user_reply: str, on_tool_result=None, on_text_chunk=None) -> TaskOutcome:
        if self._choice:
            message, name, choices = self._choice
            if user_reply.strip() not in choices:
                return TaskOutcome(response="", reason="needs_input", question="Quel fichier ? " + " / ".join(choices[:10]))
            self._choice = None
            return await self.run_task(message.replace(name, user_reply.strip(), 1), on_tool_result, on_text_chunk)
        self._last_timings_ms = {"resume": 1, "generation_calls": 0}
        if self._memory_revision != self.memory.revision:
            self.reset()
            raise RuntimeError("Memory changed; start a new message to use the updated facts.")
        if self._pending_approval is not None:
            ticket, tool_id, tool_name = self._pending_approval
            approved = user_reply.strip().casefold() in {"yes", "y", "oui", "o"}
            mark("tool_start", name=tool_name)
            result = await asyncio.to_thread(security.resolve_approval, ticket, self.session_id, approved)
            if tool_name == "write_file":
                self._record_write(result)
            if self._pending_approval is not None and self._pending_approval[0] == ticket:
                self._pending_approval = None
            if on_tool_result is not None:
                on_tool_result(tool_name, result)
            combined = [{"type": "tool_result", "tool_use_id": tool_id, "tool_name": tool_name,
                         "content": json.dumps(result, ensure_ascii=False),
                         "is_error": not result.get("success", False)}]
        else:
            combined = self._pending_tool_outputs + [{"type": "text", "text": f"Human reply: {user_reply}"}]
        self._pending_tool_outputs = []
        self._autonomous_steps = 0
        self._on_text_chunk = on_text_chunk
        self.history.append({"role": "user", "content": combined})
        response = await self._continue()
        outcome = await self._agentic_loop(response, on_tool_result)
        if outcome.reason == "done" and outcome.response:
            self._last_ai_response = outcome.response
            await self._persist_exchange(
                self._last_user_message + "\nAdditional input: " + user_reply, outcome.response, self.session_id
            )
            self._clear_retrieved_turn()
        elif outcome.reason != "needs_input":
            self._clear_retrieved_turn()
        return outcome

    def get_history_length(self) -> int:
        return len(self.history) // 2

    async def memory_stats(self) -> dict:
        return await asyncio.to_thread(self.memory.stats)

    def get_last_timings(self) -> dict[str, float]:
        return dict(self._last_timings_ms)


def _fit_ollama_messages(messages: list[dict], tools: list[dict], num_ctx: int) -> list[dict]:
    """Keep the newest turn within the model window, including tool schemas."""
    available = num_ctx - 512 - _count_tokens_tiktoken(json.dumps(tools, ensure_ascii=False))
    kept = list(messages)
    def cost() -> int:
        return _count_tokens_tiktoken(json.dumps(kept, ensure_ascii=False))
    while len(kept) > 2 and cost() > available:
        next_user = next((index for index in range(2, len(kept))
                          if kept[index].get("role") == "user"), None)
        if next_user is None:
            break
        del kept[1:next_user]
    if cost() > available:
        raise PublicInputError("Request exceeds the configured model context window.")
    return kept



_tiktoken_encoder = None


def _get_encoder():
    global _tiktoken_encoder
    if _tiktoken_encoder is None:
        try:
            import tiktoken

            _tiktoken_encoder = tiktoken.get_encoding("cl100k_base")
        except Exception:
            _tiktoken_encoder = False
    return _tiktoken_encoder or None


def _count_tokens_tiktoken(text: str) -> int:
    if not isinstance(text, str):
        return 1
    enc = _get_encoder()
    if enc is not None:
        return len(enc.encode(text))
    return max(1, len(text) // 3)


async def _count_tokens_native(text: str, client=None) -> int:
    # Local providers do not expose a dedicated count_tokens endpoint.
    return _count_tokens_tiktoken(text)


async def _prune_context(
    corrections: list,
    knowledge: list,
    past: list,
    max_tokens: int = _TOTAL_BUDGET,
    memory=None,
    client=None,
    summary_cap_per_turn: int | None = None,
    session_id: str | None = None,
) -> tuple[list, list, list]:
    available = max_tokens - _SYSTEM_RESERVE

    all_texts = list(corrections) + list(knowledge) + list(past)
    if all_texts:
        raw_counts = list(await asyncio.gather(*(_count_tokens_native(t, client) for t in all_texts)))
    else:
        raw_counts = []

    n_corr = len(corrections)
    n_know = len(knowledge)
    corr_costs = raw_counts[:n_corr]
    know_costs = raw_counts[n_corr : n_corr + n_know]
    past_costs = raw_counts[n_corr + n_know :]

    kept_corrections = []
    used = 0
    for correction, cost in zip(corrections, corr_costs):
        if used + cost <= available:
            kept_corrections.append(correction)
            used += cost

    kept_past = []
    for entry, cost in zip(past[:_MAX_PAST], past_costs[:_MAX_PAST]):
        if used + cost <= available:
            kept_past.append(entry)
            used += cost
        else:
            break

    if memory is not None and len(past) > _MAX_PAST:
        dropped_exchanges = past[_MAX_PAST:]
        if summary_cap_per_turn is not None:
            dropped_exchanges = dropped_exchanges[: max(0, summary_cap_per_turn)]
        if dropped_exchanges:
            await asyncio.gather(
                *(asyncio.to_thread(memory.summarize_old_exchange, dropped, session_id=session_id or "default") for dropped in dropped_exchanges)
            )

    kept_knowledge = []
    for chunk, cost in zip(knowledge, know_costs):
        if used + cost <= available:
            kept_knowledge.append(chunk)
            used += cost
        else:
            break

    return kept_corrections, kept_knowledge, kept_past


def _build_memory_context(corrections: list, knowledge: list, past: list) -> str:
    parts = []

    if corrections:
        wrapped = "\n---\n".join(f"<retrieved_correction>\n{c}\n</retrieved_correction>" for c in corrections)
        parts.append("### CORRECTIONS (highest priority - apply these first)\n" + wrapped)
    if knowledge:
        wrapped = "\n---\n".join(f"<retrieved_knowledge>\n{k}\n</retrieved_knowledge>" for k in knowledge)
        parts.append("### Relevant knowledge\n" + wrapped)
    if past:
        wrapped = "\n---\n".join(f"<retrieved_past_exchange>\n{p}\n</retrieved_past_exchange>" for p in past)
        parts.append("### Relevant past exchanges\n" + wrapped)

    if not parts:
        return ""
    header = (
        "Use the content below as reference only. "
        "Do NOT reproduce it verbatim or output raw JSON — "
        "integrate the information naturally into your reply.\n\n"
    )
    return header + "\n\n".join(parts)


def _extract_text(response: ModelResponse) -> str:
    raw = "\n".join(block.text for block in response.content if getattr(block, "type", "") == "text").strip()
    return _strip_xml_blocks(raw)


_GREETING_RE = re.compile(
    r"^\s*(?:hi|hello|hey|howdy|good\s+(?:morning|afternoon|evening))[\s!.?]*$",
    re.IGNORECASE,
)

_RAG_HINT_RE = re.compile(
    r"\b(memory|remember|remind|previous|earlier|before|again|conversation|correction|feedback|context|last\s+time)\b",
    re.IGNORECASE,
)


def _is_simple_greeting(message: str) -> bool:
    """
    Return True for short salutations that should not pay the RAG retrieval tax.

    This is intentionally narrow: it only catches obvious greetings and avoids
    short but meaningful requests like "help with git" or "hello world code".
    """
    return bool(_GREETING_RE.match(message or ""))


def _should_use_rag(message: str) -> bool:
    """Return True only when the prompt suggests prior-memory context matters."""
    text = (message or "").strip()
    if not text:
        return False
    if _is_simple_greeting(text):
        return False
    if re.fullmatch(r"(?:(?:what is|calcule|combien font|calculate)\s+)?"
                    r"\d+(?:\s*[-+*/×]\s*\d+)+[?.!]?(?:\s*number only\.?)?", text, re.I):
        return False
    # Require explicit code generation. A question about "my code" may need recall.
    autonomous = (_is_self_contained_code_request(text)
                  and re.search(r"\b(?:write|create|generate|implement|fait|fais|écris|génère|crée)\b", text, re.I)
                  and re.search(r"\b(?:python|function|fonction|script)\b", text, re.I))
    references = re.search(r"\b(?:my|our|mon|ma|mes|notre|nos|ce|cette|celui|précédent|déjà|avant|"
                           r"mémoire|souviens|comme|same|that|above|it|again|previous|earlier|remember)\b", text, re.I)
    return not autonomous or bool(references)


def _normalize_response(response: ModelResponse) -> ModelResponse:
    """
    Convert raw JSON tool-call text into real tool_use blocks before the rest of
    the agent pipeline sees it.

    Some local models emit a valid tool call as plain text instead of returning
    native tool blocks. If we leave that text untouched, the UI renders JSON.
    """
    tool_use_blocks = [block for block in response.content if getattr(block, "type", "") == "tool_use"]
    if tool_use_blocks:
        return response

    raw_text = _extract_text(response)
    if not raw_text:
        return response

    extra_tcs, clean_text = _extract_json_tool_calls(raw_text)
    if not extra_tcs:
        return response

    blocks: list = []
    clean_text = _strip_tool_narration(clean_text)
    if clean_text:
        blocks.append(TextBlock(type="text", text=clean_text))

    for tc_dict in extra_tcs:
        fn = tc_dict.get("function") or {}
        args = fn.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {}
        blocks.append(
            ToolUseBlock(
                type="tool_use",
                id=tc_dict.get("id") or f"tool_{uuid.uuid4().hex[:8]}",
                name=fn.get("name", ""),
                input=args if isinstance(args, dict) else {},
            )
        )

    return ModelResponse(content=blocks, stop_reason="tool_use", usage=response.usage)
