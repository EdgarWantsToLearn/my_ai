import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field

import httpx

from config import (
    AI_NAME,
    MAX_AUTONOMOUS_STEPS,
    MAX_AUTONOMOUS_STEPS_FAST,
    MAX_TOOL_CALLS,
    MAX_TOOL_CALLS_FAST,
    MODEL_FAST,
    MODEL_SMART,
    OLLAMA_BASE_URL,
    OLLAMA_KEEP_ALIVE,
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
from agent.memory import Memory
from agent.tools import TOOL_SCHEMAS, get_current_plan, load_plan, reset_plan, security

# Exponential backoff delays in seconds (3 retries -> 4 total attempts max).
_RETRY_DELAYS = (1, 2, 4)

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


@dataclass
class TextBlock:
    type: str
    text: str


@dataclass
class ToolUseBlock:
    type: str
    id: str
    name: str
    input: dict


@dataclass
class ModelResponse:
    content: list
    stop_reason: str


@dataclass
class TaskOutcome:
    response: str
    reason: str
    question: str = field(default="")
    was_streamed: bool = field(default=False)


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


class OllamaClient:
    def __init__(self, base_url: str):
        normalized = base_url.rstrip("/")
        for suffix in ("/api/chat", "/api", "/v1/chat/completions", "/v1"):
            if normalized.endswith(suffix):
                normalized = normalized[: -len(suffix)]
                break
        self.base_url = normalized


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
        load_plan()
        self._last_user_message = ""
        self._last_ai_response = ""
        self._pending_tool_outputs: list[dict] = []
        self._autonomous_steps: int = 0
        self._on_text_chunk = None
        self._last_timings_ms: dict[str, float] = {}

    async def chat(self, user_message: str) -> ModelResponse:
        t0 = asyncio.get_running_loop().time()

        t_retrieve0 = asyncio.get_running_loop().time()
        corrections, knowledge_chunks, past_exchanges = await asyncio.gather(
            asyncio.to_thread(self.memory.search_corrections, user_message, n=2),
            asyncio.to_thread(self.memory.search_knowledge, user_message, n=3),
            asyncio.to_thread(self.memory.search_conversations, user_message, n=_FETCH_PAST),
        )
        retrieve_ms = (asyncio.get_running_loop().time() - t_retrieve0) * 1000.0

        t_prune0 = asyncio.get_running_loop().time()
        corrections, knowledge_chunks, past_exchanges = await _prune_context(
            corrections,
            knowledge_chunks,
            past_exchanges,
            memory=self.memory,
            summary_cap_per_turn=_SUMMARY_CAP_PER_TURN,
        )
        prune_ms = (asyncio.get_running_loop().time() - t_prune0) * 1000.0

        memory_context = _build_memory_context(corrections, knowledge_chunks, past_exchanges)
        enriched_message = user_message
        if memory_context:
            enriched_message = f"{memory_context}\n\n---\nUser question: {user_message}"

        self.history.append({"role": "user", "content": enriched_message})

        t_model0 = asyncio.get_running_loop().time()
        response = await _call_with_retry(
            self.client,
            on_text_chunk=self._on_text_chunk,
            model=MODEL_SMART,
            system=self._build_system_prompt(),
            messages=self.history,
            tools=TOOL_SCHEMAS,
        )
        model_ms = (asyncio.get_running_loop().time() - t_model0) * 1000.0

        text_content = _extract_text(response)
        self._last_user_message = user_message
        self._last_ai_response = text_content

        if text_content:
            await asyncio.to_thread(self.memory.save_exchange, user_message, text_content)
        else:
            tools_called = [b.name for b in response.content if getattr(b, "type", "") == "tool_use"]
            if tools_called:
                await asyncio.to_thread(
                    self.memory.save_exchange,
                    user_message,
                    f"[Agent responded with tool calls: {', '.join(tools_called)}]",
                )

        self.history.append({"role": "assistant", "content": response.content})
        self._last_timings_ms = {
            "retrieve": round(retrieve_ms, 1),
            "prune": round(prune_ms, 1),
            "model_first": round(model_ms, 1),
            "total_first": round((asyncio.get_running_loop().time() - t0) * 1000.0, 1),
        }
        return response

    async def learn_correction(self, correct_answer: str):
        await asyncio.to_thread(
            self.memory.save_correction,
            question=self._last_user_message,
            wrong_answer=self._last_ai_response,
            correct_answer=correct_answer,
        )

    async def learn_positive(self):
        await asyncio.to_thread(
            self.memory.save_positive_feedback,
            question=self._last_user_message,
            good_answer=self._last_ai_response,
        )
        await asyncio.to_thread(self.memory.boost_last_exchange)

    def reset(self):
        self.history = []
        self._last_timings_ms = {}
        reset_plan()

    def _build_system_prompt(self) -> str:
        plan = get_current_plan()
        if not plan:
            return _SYSTEM_PROMPT_BASE
        return _SYSTEM_PROMPT_BASE + f"\n\n## Active task plan\n{plan}"

    async def _continue(self) -> ModelResponse:
        t_model0 = asyncio.get_running_loop().time()
        response = await _call_with_retry(
            self.client,
            on_text_chunk=self._on_text_chunk,
            model=MODEL_FAST,
            system=self._build_system_prompt(),
            messages=self.history,
            tools=TOOL_SCHEMAS,
        )
        self._last_timings_ms["model_continue"] = round((asyncio.get_running_loop().time() - t_model0) * 1000.0, 1)
        self._last_ai_response = _extract_text(response)
        self.history.append({"role": "assistant", "content": response.content})
        return response

    async def _agentic_loop(self, first_response: ModelResponse, on_tool_result) -> TaskOutcome:
        response = first_response

        for iteration in range(1, _MAX_TOOL_CALLS + 1):
            if response.stop_reason != "tool_use":
                return TaskOutcome(response=_extract_text(response), reason="done", was_streamed=True)

            tool_use_blocks = [b for b in response.content if getattr(b, "type", "") == "tool_use"]
            self._autonomous_steps += len(tool_use_blocks)
            if self._autonomous_steps > _MAX_AUTONOMOUS_STEPS:
                return TaskOutcome(response=_extract_text(response), reason="circuit_breaker", was_streamed=True)

            async def _run_tool(block) -> tuple[str, dict]:
                result = await asyncio.to_thread(security.call, block.name, **dict(block.input))
                if on_tool_result is not None:
                    on_tool_result(block.name, result)
                return block.id, result

            pairs = await asyncio.gather(*(_run_tool(b) for b in tool_use_blocks))
            results_by_id: dict[str, dict] = dict(pairs)

            tool_results: list[dict] = []
            finish_summary: str | None = None
            input_question: str | None = None

            for block in tool_use_blocks:
                result = results_by_id[block.id]
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": block.id,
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
                return TaskOutcome(response=finish_summary, reason="done")

            if iteration == _MAX_TOOL_CALLS:
                print(
                    f"\n[agentic loop] Reached max tool calls ({_MAX_TOOL_CALLS}). Stopping and returning current response.",
                    flush=True,
                )
                return TaskOutcome(response=_extract_text(response), reason="limit_reached", was_streamed=True)

            response = await self._continue()

        return TaskOutcome(response=_extract_text(response), reason="limit_reached", was_streamed=True)

    async def run_task(self, user_message: str, on_tool_result=None, on_text_chunk=None) -> TaskOutcome:
        self._pending_tool_outputs = []
        self._autonomous_steps = 0
        self._on_text_chunk = on_text_chunk
        response = await self.chat(user_message)
        return await self._agentic_loop(response, on_tool_result)

    async def continue_with(self, user_reply: str, on_tool_result=None, on_text_chunk=None) -> TaskOutcome:
        combined: list[dict] = self._pending_tool_outputs + [{"type": "text", "text": f"Human reply: {user_reply}"}]
        self._pending_tool_outputs = []
        self._autonomous_steps = 0
        self._on_text_chunk = on_text_chunk
        self.history.append({"role": "user", "content": combined})
        response = await self._continue()
        return await self._agentic_loop(response, on_tool_result)

    def get_history_length(self) -> int:
        return len(self.history) // 2

    async def memory_stats(self) -> dict:
        return await asyncio.to_thread(self.memory.stats)

    def get_last_timings(self) -> dict[str, float]:
        return dict(self._last_timings_ms)


def _to_ollama_tools(tool_schemas: list[dict]) -> list[dict]:
    converted = []
    for schema in tool_schemas:
        converted.append(
            {
                "type": "function",
                "function": {
                    "name": schema.get("name", ""),
                    "description": schema.get("description", ""),
                    "parameters": schema.get("input_schema", {"type": "object", "properties": {}}),
                },
            }
        )
    return converted


def _history_to_ollama_messages(history: list[dict]) -> list[dict]:
    messages: list[dict] = []

    for turn in history:
        role = turn.get("role", "user")
        content = turn.get("content", "")

        if isinstance(content, str):
            messages.append({"role": role, "content": content})
            continue

        if not isinstance(content, list):
            messages.append({"role": role, "content": str(content)})
            continue

        if role == "assistant":
            text_parts = []
            tool_calls = []
            for block in content:
                block_type = getattr(block, "type", block.get("type") if isinstance(block, dict) else None)
                if block_type == "text":
                    text_value = getattr(block, "text", None)
                    if text_value is None and isinstance(block, dict):
                        text_value = block.get("text", "")
                    if text_value:
                        text_parts.append(text_value)
                elif block_type == "tool_use":
                    tool_name = getattr(block, "name", None)
                    if tool_name is None and isinstance(block, dict):
                        tool_name = block.get("name", "")
                    tool_input = getattr(block, "input", None)
                    if tool_input is None and isinstance(block, dict):
                        tool_input = block.get("input", {})
                    tool_id = getattr(block, "id", None)
                    if tool_id is None and isinstance(block, dict):
                        tool_id = block.get("id", f"tool_{uuid.uuid4().hex[:8]}")
                    tool_calls.append(
                        {
                            "id": tool_id,
                            "type": "function",
                            "function": {"name": tool_name, "arguments": tool_input or {}},
                        }
                    )

            assistant_msg = {"role": "assistant", "content": "\n".join(text_parts).strip()}
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            messages.append(assistant_msg)
            continue

        # role == user with tool_result + optional human text.
        user_text_parts = []
        for block in content:
            if not isinstance(block, dict):
                user_text_parts.append(str(block))
                continue

            block_type = block.get("type")
            if block_type == "tool_result":
                messages.append(
                    {
                        "role": "tool",
                        "content": block.get("content", ""),
                        "tool_call_id": block.get("tool_use_id"),
                    }
                )
            elif block_type == "text":
                user_text_parts.append(block.get("text", ""))
            else:
                user_text_parts.append(json.dumps(block, ensure_ascii=False))

        if user_text_parts:
            messages.append({"role": "user", "content": "\n".join(p for p in user_text_parts if p).strip()})

    return messages


async def _call_with_retry(client: OllamaClient, on_text_chunk=None, **kwargs) -> ModelResponse:
    retry_statuses = {429, 500, 502, 503, 504}

    async def _one_attempt() -> ModelResponse:
        model = kwargs["model"]
        system = kwargs.get("system", "")
        history = kwargs.get("messages", [])
        tools = kwargs.get("tools", [])

        payload = {
            "model": model,
            "messages": [{"role": "system", "content": system}] + _history_to_ollama_messages(history),
            "tools": _to_ollama_tools(tools),
            "stream": bool(on_text_chunk),
            "keep_alive": OLLAMA_KEEP_ALIVE,
        }

        text_parts: list[str] = []
        tool_calls: list[ToolUseBlock] = []

        endpoint = f"{client.base_url}/api/chat"
        http_client = _get_http_client()
        if on_text_chunk is not None:
            async with http_client.stream("POST", endpoint, json=payload) as response:
                if response.status_code >= 400:
                    body = await response.aread()
                    raise httpx.HTTPStatusError(
                        f"Ollama request failed ({response.status_code}) at {endpoint}: {body.decode(errors='replace')}",
                        request=response.request,
                        response=response,
                    )
                async for raw_line in response.aiter_lines():
                    line = raw_line.strip()
                    if not line:
                        continue
                    packet = json.loads(line)
                    message = packet.get("message") or {}

                    delta = message.get("content") or ""
                    if delta:
                        text_parts.append(delta)
                        on_text_chunk(delta)

                    for tc in message.get("tool_calls") or []:
                        fn = tc.get("function") or {}
                        args = fn.get("arguments") or {}
                        if isinstance(args, str):
                            try:
                                args = json.loads(args)
                            except Exception:
                                args = {}
                        tool_calls.append(
                            ToolUseBlock(
                                type="tool_use",
                                id=tc.get("id") or f"tool_{uuid.uuid4().hex[:8]}",
                                name=fn.get("name", ""),
                                input=args if isinstance(args, dict) else {},
                            )
                        )
        else:
            response = await http_client.post(endpoint, json=payload)
            if response.status_code >= 400:
                raise httpx.HTTPStatusError(
                    f"Ollama request failed ({response.status_code}) at {endpoint}: {response.text}",
                    request=response.request,
                    response=response,
                )
            packet = response.json()
            message = packet.get("message") or {}

            content = message.get("content") or ""

            # Fallback parser to catch raw JSON tool calls in text (local models like Llama 3.1)
            json_match = re.search(r'\{\s*"name"\s*:\s*"[^"]+"\s*,\s*"parameters"\s*:\s*\{.*?\}\s*\}', content, re.DOTALL)
            if json_match and not message.get("tool_calls"):
                try:
                    raw_json = json.loads(json_match.group(0))
                    message["tool_calls"] = message.get("tool_calls", [])
                    message["tool_calls"].append({
                        "id": f"tool_{uuid.uuid4().hex[:8]}",
                        "type": "function",
                        "function": {
                            "name": raw_json.get("name"),
                            "arguments": raw_json.get("parameters", {}),
                        },
                    })
                    content = content.replace(json_match.group(0), "").strip()
                except Exception:
                    pass

            if content:
                text_parts.append(content)

            for tc in message.get("tool_calls") or []:
                fn = tc.get("function") or {}
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}
                tool_calls.append(
                    ToolUseBlock(
                        type="tool_use",
                        id=tc.get("id") or f"tool_{uuid.uuid4().hex[:8]}",
                        name=fn.get("name", ""),
                        input=args if isinstance(args, dict) else {},
                    )
                )

        blocks: list = []
        text = "".join(text_parts).strip()
        if text:
            blocks.append(TextBlock(type="text", text=text))
        blocks.extend(tool_calls)

        return ModelResponse(content=blocks, stop_reason="tool_use" if tool_calls else "end_turn")

    for attempt, delay in enumerate(_RETRY_DELAYS, start=1):
        try:
            return await _one_attempt()
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code not in retry_statuses:
                raise
            print(f"[retry] Attempt {attempt} failed - HTTP {code}. Retrying in {delay}s...", flush=True)
            await asyncio.sleep(delay)
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
            print(f"[retry] Attempt {attempt} failed - {type(exc).__name__}. Retrying in {delay}s...", flush=True)
            await asyncio.sleep(delay)

    return await _one_attempt()


_tiktoken_encoder = None


def _get_encoder():
    global _tiktoken_encoder
    if _tiktoken_encoder is None:
        try:
            import tiktoken

            _tiktoken_encoder = tiktoken.get_encoding("cl100k_base")
        except ImportError:
            pass
    return _tiktoken_encoder


def _count_tokens_tiktoken(text: str) -> int:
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

    kept_corrections = list(corrections)
    used = sum(corr_costs)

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
                *(asyncio.to_thread(memory.summarize_old_exchange, dropped) for dropped in dropped_exchanges)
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

    return "\n\n".join(parts)


def _extract_text(response: ModelResponse) -> str:
    return "\n".join(block.text for block in response.content if getattr(block, "type", "") == "text").strip()

