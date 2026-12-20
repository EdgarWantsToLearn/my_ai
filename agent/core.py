import asyncio
import json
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
from agent.memory import Memory
from agent.memory_intent import parse_memory_intent
import agent.tools as agent_tools
from agent.tools import TOOL_SCHEMAS, get_current_plan, load_plan, reset_plan, security, available_tool_schemas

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
_READ_ONLY_TOOL_TIMEOUT_SECONDS = 15.0
_CODE_ANSWER_RE = re.compile(r"\b(?:fonction|function|script|snippet|exemple|example|programme|program|code|python)\b", re.I)
_EXTERNAL_CONTEXT_RE = re.compile(
    r"(?:[/\\]|\b[\w.-]+\.(?:py|txt|md|json|yaml|yml|toml|js|ts|tsx|html|css)\b|"
    r"\b(?:fichier|file|projet|project|repo|repository|dossier|folder|répertoire|directory|"
    r"chemin|path|enregistre|save|sauvegarde|modifie|modify|edit|read|lis|inspect|cherche|search)\b)", re.I,
)
_NAMED_FILE_RE = re.compile(r"(?<![\w.-])(?:[A-Za-z]:[\\/])?(?:[\w.-]+[\\/])*[\w.-]+\.(?:py|txt|md|json|yaml|yml|toml|js|ts|tsx|html|css)\b", re.I)
_FILE_MUTATION_RE = re.compile(r"\b(?:create|write|save|edit|modify|update|replace|delete|remove|add|append|crée|créer|écris|écrire|enregistre|modifie|modifier|remplace|remplacer|supprime|supprimer|ajoute|ajouter)\b", re.I)
_WEB_ACTION_RE = re.compile(r"\b(?:search the web|search online|internet|web|latest|current version|recherche sur le web|cherche sur internet|dernière version)\b", re.I)
_LINT_ACTION_RE = re.compile(r"\b(?:lint|static analysis|analyse statique|flake8|pylint)\b", re.I)
_RUN_ACTION_RE = re.compile(r"\b(?:run the code|execute the code|exécute le code|lance le code)\b", re.I)
_FILE_ACTION_RE = re.compile(
r"\b(read|open|inspect|compare|lis|lisez|ouvre|ouvrir|comparer|"
    r"create|write|save|edit|modify|update|replace|add|append|"
    r"crée|créer|écris|écrire|enregistre|modifie|modifier|remplace|remplacer|ajoute|ajouter)\b", re.I,
)
_READ_ACTIONS = {"read", "open", "inspect", "compare", "lis", "lisez", "ouvre", "ouvrir", "comparer"}
_EDIT_ACTIONS = {"edit", "modify", "update", "replace", "add", "append", "modifie", "modifier", "remplace", "remplacer", "ajoute", "ajouter"}
_EXACT_CONTENT_RE = re.compile(r"\b(?:containing exactly|with exactly|contenant exactement)\s+(.+?)(?:\.(?:\s|$)|;|$)", re.I)


def _file_action_steps(message: str) -> list[str]:
    """Describe explicit file actions in user order without guessing missing paths."""
    actions = list(_FILE_ACTION_RE.finditer(message))
    steps: list[str] = []
    for index, action in enumerate(actions):
        segment = message[action.end():actions[index + 1].start() if index + 1 < len(actions) else None]
        paths = list(dict.fromkeys(_NAMED_FILE_RE.findall(segment)))
        verb = action.group().casefold()
        for path in paths:
            if verb in _READ_ACTIONS:
                steps.append(f"Read {path} with read_file.")
            elif verb in _EDIT_ACTIONS:
                steps.extend([f"Read {path} with read_file before editing.", f"Write {path} with write_file."])
            else:
                exact = _EXACT_CONTENT_RE.search(segment)
                if exact:
                    value = exact.group(1).strip().strip('"\'`')
                    steps.append(f"Write {path} with write_file using exactly this content: {value!r}.")
                else:
                    steps.append(f"Write {path} with write_file.")
    return list(dict.fromkeys(steps))


def _tool_schemas_for_request(message: str) -> list[dict]:
    if _is_self_contained_code_request(message):
        return []
    schemas = available_tool_schemas()
    if not _NAMED_FILE_RE.search(message):
        return schemas
    allowed = {"read_file", "list_files", "scan_project_structure", "request_input", "finish_task", "update_plan"}
    if _FILE_MUTATION_RE.search(message):
        allowed.add("write_file")
    if _WEB_ACTION_RE.search(message):
        allowed.add("search_web")
    if _LINT_ACTION_RE.search(message):
        allowed.add("lint_code")
    if _RUN_ACTION_RE.search(message):
        allowed.add("run_code")
    return [schema for schema in schemas if schema["name"] in allowed]


def _is_self_contained_code_request(message: str) -> bool:
    """A code answer in chat needs no project inspection or file mutation tools."""
    return bool(_CODE_ANSWER_RE.search(message) and not _EXTERNAL_CONTEXT_RE.search(message))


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
    usage: dict[str, int] = field(default_factory=dict)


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
        self.session_id = str(uuid.uuid4())
        self._memory_revision = self.memory.revision
        self._plan = ""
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
        self._request_steps: list[str] = []
        self._required_reads: set[str] = set()
        self._completed_reads: set[str] = set()

    async def chat(self, user_message: str, use_rag: bool = True) -> ModelResponse:
        t0 = asyncio.get_running_loop().time()

        retrieve_ms = 0.0
        prune_ms = 0.0
        memory_context = ""
        if use_rag:
            t_retrieve0 = asyncio.get_running_loop().time()
            corrections, knowledge_chunks, past_exchanges = await asyncio.gather(
                asyncio.to_thread(self.memory.search_corrections, user_message, n=2, session_id=self.session_id),
                asyncio.to_thread(self.memory.search_knowledge, user_message, n=3, session_id=self.session_id),
                asyncio.to_thread(self.memory.search_conversations, user_message, n=_FETCH_PAST, session_id=self.session_id),
            )
            retrieve_ms = (asyncio.get_running_loop().time() - t_retrieve0) * 1000.0

            t_prune0 = asyncio.get_running_loop().time()
            fixed_tokens = _count_tokens_tiktoken(json.dumps(
                [{"role": "system", "content": self._build_system_prompt()}]
                + _history_to_ollama_messages(self.history)
                + [{"role": "user", "content": user_message}], ensure_ascii=False,
            ))
            tool_tokens = _count_tokens_tiktoken(json.dumps(
                _to_ollama_tools(available_tool_schemas()), ensure_ascii=False,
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
        self._request_steps = _file_action_steps(user_message)
        self._required_reads = {
            path for step in self._request_steps
            if step.startswith("Read ")
            for path in [agent_tools._safe_path(step.split(" with read_file", 1)[0][5:])]
            if path is not None
        }
        self._completed_reads = set()
        direct_answer = _is_self_contained_code_request(user_message)
        schemas = self._request_schemas = _tool_schemas_for_request(user_message)
        self.history.append({"role": "user", "content": enriched_message})

        t_model0 = asyncio.get_running_loop().time()
        # A self-contained code answer has no tool side effects, so publish its text as generated.
        def publish_direct(chunk: str) -> None:
            self._text_streamed_direct = True
            self._on_text_chunk(chunk)
        _buf_cb = (publish_direct if direct_answer else (lambda chunk: None)) if self._on_text_chunk else None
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
        response = _normalize_response(response)
        model_ms = (asyncio.get_running_loop().time() - t_model0) * 1000.0

        text_content = _strip_tool_narration(_extract_text(response))
        self._last_user_message = user_message
        self._last_ai_response = text_content

        self.history.append({"role": "assistant", "content": response.content})
        self._last_timings_ms = {
            "retrieve": round(retrieve_ms, 1),
            "prune": round(prune_ms, 1),
            "model_first": round(model_ms, 1),
            "persist": 0.0,
            "total_first": round((asyncio.get_running_loop().time() - t0) * 1000.0, 1),
        }
        self._last_timings_ms.update(getattr(self.client, "last_request_metrics", {}))
        return response

    async def learn_correction(self, correct_answer: str):
        await asyncio.to_thread(
            self.memory.save_correction,
            question=self._last_user_message,
            wrong_answer=self._last_ai_response,
            correct_answer=correct_answer,
            session_id=self.session_id,
        )

    async def learn_positive(self):
        await asyncio.to_thread(
            self.memory.save_positive_feedback,
            question=self._last_user_message,
            good_answer=self._last_ai_response,
        )
        await asyncio.to_thread(self.memory.boost_last_exchange)

    def reset(self):
        if self._pending_approval is not None:
            security.cancel_approval(self._pending_approval[0], self.session_id)
            self._pending_approval = None
        self.history = []
        self._retrieved_turn_index = None
        self.session_id = str(uuid.uuid4())
        self._memory_revision = self.memory.revision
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
                await asyncio.to_thread(self.memory.save_exchange, user_message, ai_message, session_id, fact_id)
            else:
                await asyncio.to_thread(self.memory.save_exchange, user_message, ai_message, session_id)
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
        # Keep candidate text private until the tool loop returns a final answer.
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

    async def _agentic_loop(self, first_response: ModelResponse, on_tool_result) -> TaskOutcome:
        response = first_response
        failed_calls: set[str] = set()

        for iteration in range(1, _MAX_TOOL_CALLS + 1):
            if response.stop_reason != "tool_use":
                text = _strip_tool_narration(_strip_xml_blocks(_extract_text(response)))
                if self._on_text_chunk and text and not self._text_streamed_direct:
                    self._on_text_chunk(text)
                return TaskOutcome(response=text, reason="done", was_streamed=bool(self._on_text_chunk))

            tool_use_blocks = [b for b in response.content if getattr(b, "type", "") == "tool_use"]
            # Later calls may contain arguments guessed before the first result is known.
            # Keep only the first call in both execution and the model's history.
            tool_use_blocks = tool_use_blocks[:1]
            response.content = tool_use_blocks
            self.history[-1]["content"] = tool_use_blocks
            self._autonomous_steps += len(tool_use_blocks)
            if self._autonomous_steps > _MAX_AUTONOMOUS_STEPS:
                return TaskOutcome(response=_extract_text(response), reason="circuit_breaker", was_streamed=True)

            block = tool_use_blocks[0]
            missing_reads = self._required_reads - self._completed_reads if block.name == "write_file" else set()
            call_key = json.dumps([block.name, block.input], sort_keys=True, ensure_ascii=False, default=str)
            if call_key in failed_calls:
                return TaskOutcome(
                    response=f"I could not complete the task. The same {block.name} call failed twice with unchanged arguments.",
                    reason="limit_reached", was_streamed=False,
                )
            if (block.name in {"write_file", "run_code"} and not missing_reads and not AUTO_RUN_DANGEROUS_TOOLS
                    and security.interactive_confirmation is False):
                prepared = security.prepare_approval(block.name, self.session_id, **dict(block.input))
                if prepared.get("success"):
                    self._pending_approval = (prepared["ticket"], block.id, block.name)
                    return TaskOutcome(response="", reason="needs_input", question=prepared["question"])
                self.history.append({"role": "user", "content": [{"type": "tool_result",
                                     "tool_use_id": block.id, "tool_name": block.name,
                                     "content": json.dumps(prepared), "is_error": True}]})
                response = await self._continue()
                continue

            async def _run_tool(block) -> tuple[str, dict]:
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
                            result = await asyncio.wait_for(call, timeout=_READ_ONLY_TOOL_TIMEOUT_SECONDS)
                        except asyncio.TimeoutError:
                            result = {"success": False, "error": f"{block.name} exceeded the 15 second tool limit."}
                    else:
                        result = await call
                    if block.name == "read_file" and result.get("success"):
                        read_path = agent_tools._safe_path(str(block.input.get("path", "")))
                        if read_path is not None:
                            self._completed_reads.add(read_path)
                            failed_calls.clear()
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
            if not results_by_id[block.id].get("success", True):
                failed_calls.add(call_key)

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
                return TaskOutcome(response=finish_summary, reason="done")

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

    async def run_task(self, user_message: str, on_tool_result=None, on_text_chunk=None) -> TaskOutcome:
        if self._memory_revision != self.memory.revision:
            self.history = []
            self.session_id = str(uuid.uuid4())
            self._memory_revision = self.memory.revision
        self._pending_tool_outputs = []
        self._autonomous_steps = 0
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
                "fast_path": 1.0,
            }
            return TaskOutcome(response=reply, reason="done", was_streamed=False)

        if intent and intent.scope == "project" and intent.action in {"remember", "correct"}:
            if intent.action == "remember":
                await asyncio.to_thread(self.memory.add_user_fact, intent.content)
                reply = f"Saved project memory: {intent.content}"
            else:
                corrected = await asyncio.to_thread(self.memory.correct_user_fact, intent.content)
                reply = f"Updated project memory: {corrected}"
            self._last_user_message = user_message
            self._last_ai_response = reply
            self.history.append({"role": "user", "content": user_message})
            self.history.append({"role": "assistant", "content": [TextBlock(type="text", text=reply)]})
            if on_text_chunk:
                on_text_chunk(reply)
            self._memory_revision = self.memory.revision
            return TaskOutcome(response=reply, reason="done", was_streamed=bool(on_text_chunk))

        history_before = list(self.history)
        last_user_before, last_response_before = self._last_user_message, self._last_ai_response
        try:
            response = await self.chat(user_message, use_rag=_should_use_rag(user_message))
            outcome = await self._agentic_loop(response, on_tool_result)
            if outcome.reason == "done" and outcome.response:
                self._last_ai_response = outcome.response
                fact_id = None
                receipt = None
                if intent:
                    if intent.action == "remember" and intent.scope == "project":
                        fact_id = await asyncio.to_thread(self.memory.add_user_fact, intent.content)
                        receipt = f"Saved project memory: {intent.content}"
                    elif intent.action == "correct" and intent.scope == "project":
                        corrected = await asyncio.to_thread(self.memory.correct_user_fact, intent.content)
                        receipt = f"Updated project memory: {corrected}"
                    elif intent.action == "correct":
                        await asyncio.to_thread(self.memory.save_correction, intent.content, "", intent.content, self.session_id)
                        receipt = "Correction saved for this conversation."
                # Project facts are already the durable record. Persisting the
                # same memory request as a conversation would create a second
                # write and allow partial success if that write fails.
                if not intent or intent.scope == "session":
                    await self._persist_exchange(user_message, outcome.response, self.session_id, fact_id)
                if receipt:
                    outcome = TaskOutcome(response=receipt, reason="done", was_streamed=bool(on_text_chunk))
                    self._last_ai_response = receipt
                    self.history[-1]["content"] = [TextBlock(type="text", text=receipt)]
            if intent and on_text_chunk:
                if outcome.reason == "done" and outcome.response.startswith(("Saved project memory:", "Updated project memory:", "Correction saved for this conversation.")):
                    on_text_chunk(outcome.response)
                else:
                    for chunk in buffered_text:
                        on_text_chunk(chunk)
            if outcome.reason != "needs_input":
                self._clear_retrieved_turn()
        except Exception:
            self.history = history_before
            self._last_user_message = last_user_before
            self._last_ai_response = last_response_before
            self._retrieved_turn_index = None
            raise
        return outcome

    async def continue_with(self, user_reply: str, on_tool_result=None, on_text_chunk=None) -> TaskOutcome:
        if self._memory_revision != self.memory.revision:
            self.reset()
            raise RuntimeError("Memory changed; start a new message to use the updated facts.")
        if self._pending_approval is not None:
            ticket, tool_id, tool_name = self._pending_approval
            approved = user_reply.strip().casefold() in {"yes", "y", "oui", "o"}
            result = await asyncio.to_thread(security.resolve_approval, ticket, self.session_id, approved)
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
        raise ValueError("Request exceeds the configured model context window.")
    return kept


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
                        "tool_name": block.get("tool_name", ""),
                    }
                )
            elif block_type == "text":
                user_text_parts.append(block.get("text", ""))
            else:
                user_text_parts.append(json.dumps(block, ensure_ascii=False))

        if user_text_parts:
            messages.append({"role": "user", "content": "\n".join(p for p in user_text_parts if p).strip()})

    return messages


# Matches the start of a raw JSON tool-call block (object or array-wrapped) that
# the model may emit in plain text instead of using the native tool-calling API.
# This regex searches for '{"name":' or '{"function":' with generous spacing.
_JSON_START_RE = re.compile(r'(?:\[\s*)?\{\s*"(?:name|function)"\s*:')
_JSON_DECODER = json.JSONDecoder()

# Set of tool names actually registered in the schema — used to distinguish real
# tool calls from code dicts or hallucinated tool names like write_function.
_VALID_TOOL_NAMES: frozenset[str] = frozenset(
    s["name"] for s in TOOL_SCHEMAS if s.get("name")
)


# Parameter keys to try when extracting displayable content from a hallucinated call.
_CONTENT_KEYS = ("message", "code", "content", "text", "response", "result", "output")

# ── XML block stripping ────────────────────────────────────────────────────────
# The model may emit <thinking> and <plan> blocks as regular text.  We strip
# them before they reach the user — both in the final response and in the stream.
_THINKING_RE = re.compile(r"<thinking>.*?</thinking>", re.DOTALL | re.IGNORECASE)
_PLAN_RE      = re.compile(r"<plan>.*?</plan>",        re.DOTALL | re.IGNORECASE)


def _strip_xml_blocks(text: str) -> str:
    """Remove <thinking>…</thinking> and <plan>…</plan> blocks from text."""
    text = _THINKING_RE.sub("", text)
    text = _PLAN_RE.sub("", text)
    return text.strip()


# Lines matching any of these phrases are pure tool-call meta-commentary and
# should never reach the user.  The phrases are specific enough that they
# cannot appear in a legitimate answer.
_TOOL_NARRATION_RE = re.compile(
    r"(?m)^[ \t]*[^\n]*(?:"
    r"i[\u2019']?ll\s+follow\s+the\s+protocol|"
    r"json\s+function\s+call|"
    r"here[\u2019']?s\s+(?:the\s+)?json\b|"
    r"providing\s+a\s+json|"
    r"the\s+protocol\s+requires|"
    r"not\s+strictly\s+necessary\s+in\s+this\s+case|"
    r"output\s+(?:the\s+)?(?:raw\s+)?json|"
    # Patterns for the "Since the user's message is a simple greeting..." family
    r"since\s+the\s+user.{0,80}(?:greeting|simple|casual|direct\s+answer)|"
    r"i\s+can\s+provide\s+a\s+direct\s+answer\s+without\s+any\s+additional\s+steps|"
    r"this\s+is\s+because\s+the\s+protocol|"
    r"even\s+though\s+it.{0,30}not\s+strictly\s+necessary"
    r")[^\n]*\n?",
    re.IGNORECASE,
)


def _strip_tool_narration(text: str) -> str:
    """Remove lines that are pure meta-commentary about JSON tool calls.

    Local LLMs often preface raw JSON output with sentences like
    "I'll follow the protocol by providing a JSON function call…".
    After the JSON block is extracted, these sentences become noise.
    """
    if not text:
        return text
    cleaned = _TOOL_NARRATION_RE.sub("", text)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()


class _ThinkingBlockFilter:
    """
    Stateful streaming filter that suppresses <thinking> and <plan> blocks.

    Feed incoming stream chunks via feed(); call flush() after the stream ends
    to emit any buffered trailing text.  The real on_text_chunk callback is
    only called with content that is outside a suppressed block.
    """
    _OPEN_TAGS  = ("<thinking>", "<plan>")
    _CLOSE_TAGS = {"<thinking>": "</thinking>", "<plan>": "</plan>"}
    _MAX_TAG_LEN = max(len(t) for t in _OPEN_TAGS)

    def __init__(self, callback):
        self._callback = callback
        self._buf: str = ""
        self._suppressed: str | None = None  # currently open suppressed tag

    def feed(self, chunk: str) -> None:
        self._buf += chunk
        while True:
            if self._suppressed:
                close = self._CLOSE_TAGS[self._suppressed]
                idx = self._buf.find(close)
                if idx == -1:
                    # Still inside block — keep only a tail large enough to
                    # detect a split closing tag on the next chunk.
                    keep = len(close) - 1
                    self._buf = self._buf[-keep:] if len(self._buf) > keep else self._buf
                    break
                # Closing tag found — resume after it.
                self._buf = self._buf[idx + len(close):]
                self._suppressed = None
                # Loop: there may be more content (or another open tag) after.
            else:
                # Search for the earliest opening tag.
                earliest_idx = len(self._buf) + 1
                earliest_tag = None
                for tag in self._OPEN_TAGS:
                    i = self._buf.find(tag)
                    if 0 <= i < earliest_idx:
                        earliest_idx = i
                        earliest_tag = tag

                if earliest_tag is None:
                    # No opening tag found — flush everything except a short tail
                    # in case the next chunk completes a tag that started here.
                    safe_len = max(0, len(self._buf) - self._MAX_TAG_LEN)
                    if safe_len > 0:
                        self._callback(self._buf[:safe_len])
                        self._buf = self._buf[safe_len:]
                    break
                else:
                    # Flush text before the opening tag, then suppress.
                    if earliest_idx > 0:
                        self._callback(self._buf[:earliest_idx])
                    self._buf = self._buf[earliest_idx + len(earliest_tag):]
                    self._suppressed = earliest_tag
                    # Loop: consume the suppressed block.

    def flush(self) -> None:
        """Emit any remaining buffered text (only if not inside a suppressed block)."""
        if not self._suppressed and self._buf:
            self._callback(self._buf)
        self._buf = ""
        self._suppressed = None


def _content_from_obj(obj: dict) -> str:
    """Return the most meaningful string buried in a hallucinated tool call's params."""
    params = obj.get("parameters") or obj.get("arguments") or {}
    if not isinstance(params, dict):
        return ""
    for key in _CONTENT_KEYS:
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    # Fall back to the single string value when there is exactly one.
    str_vals = [v for v in params.values() if isinstance(v, str) and v.strip()]
    if len(str_vals) == 1:
        return str_vals[0].strip()
    return ""


def _sanitize_json(s: str) -> str:
    """Fix the most common Llama 3 JSON encoding mistakes before a second parse attempt.

    Llama often forgets to escape literal newlines / tabs inside string values,
    and sometimes adds trailing commas.  Neither is valid JSON; this fixes both.
    """
    s = s.replace('\n', '\\n').replace('\r', '\\r').replace('\t', '\\t')
    s = re.sub(r',(\s*[}\]])', r'\1', s)   # trailing commas before } or ]
    return s


def _find_json_end(text: str, start: int) -> int:
    """Return the index just past the balanced closing brace/bracket of a JSON
    value that begins at *start*.  Returns -1 when no balanced close is found.

    Works even when the JSON content is malformed — only counts braces/brackets
    that are outside of string literals.
    """
    depth = 0
    in_str = False
    i = start
    while i < len(text):
        ch = text[i]
        if in_str:
            if ch == '\\':
                i += 2          # skip the escaped character
                continue
            if ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch in '{[':
                depth += 1
            elif ch in '}]':
                depth -= 1
                if depth == 0:
                    return i + 1
        i += 1
    return -1


def _extract_json_tool_calls(text: str) -> tuple[list[dict], str]:
    """Scan *text* for raw JSON tool-call blocks and extract them.

    Handles:
    - Single objects:  {"name": "...", "parameters": {...}}
    - Array-wrapped:   [{"name": "...", "parameters": {...}}, ...]
    - Both "parameters" and "arguments" key variants
    - Multiple consecutive tool calls anywhere in the text

    Uses json.JSONDecoder.raw_decode for correct nested-brace handling.
    Returns (tool_call_dicts, cleaned_text) where cleaned_text has every
    matched JSON block removed so nothing leaks into the UI.
    """
    # valid_spans   → real tool calls to execute:   (start, end, [parsed_obj, ...])
    # unknown_spans → hallucinated tools to replace: (start, end, extracted_content)
    # delete_spans  → malformed but tool-shaped:     (start, end)  — silently dropped
    valid_spans:   list[tuple[int, int, list[dict]]] = []
    unknown_spans: list[tuple[int, int, str]]        = []
    delete_spans:  list[tuple[int, int]]             = []

    pos = 0
    while pos < len(text):
        m = _JSON_START_RE.search(text, pos)
        if m is None:
            break

        obj: dict | list | None = None
        end: int = -1

        # ── Strategy 1: strict JSON parsing ──────────────────────────────────
        try:
            obj, end = _JSON_DECODER.raw_decode(text, m.start())
        except json.JSONDecodeError:
            pass

        # ── Strategy 2: sanitized parsing (fixes Llama encoding mistakes) ────
        if obj is None:
            end = _find_json_end(text, m.start())
            if end != -1:
                try:
                    obj = json.loads(_sanitize_json(text[m.start():end]))
                except json.JSONDecodeError:
                    pass

        # ── Strategy 3: shape-based deletion (looks like a call, can't parse) ─
        if obj is None:
            if end != -1:
                candidate = text[m.start():end]
                if re.search(r'"(?:parameters|arguments)"\s*:', candidate):
                    delete_spans.append((m.start(), end))
                    pos = end
                    continue
            pos = m.end()
            continue

        # ── Classify the parsed object ────────────────────────────────────────
        if isinstance(obj, list):
            valid_objs   = [o for o in obj if isinstance(o, dict)
                            and o.get("name") in _VALID_TOOL_NAMES]
            invalid_objs = [o for o in obj if isinstance(o, dict)
                            and "name" in o and o.get("name") not in _VALID_TOOL_NAMES]
            if valid_objs:
                valid_spans.append((m.start(), end, valid_objs))
            elif invalid_objs:
                unknown_spans.append((m.start(), end, _content_from_obj(invalid_objs[0])))
        elif isinstance(obj, dict):
            name = obj.get("name")
            if name in _VALID_TOOL_NAMES:
                valid_spans.append((m.start(), end, [obj]))
            elif "name" in obj:
                unknown_spans.append((m.start(), end, _content_from_obj(obj)))
        pos = end

    tc_dicts: list[dict] = []
    clean = text

    # Merge all span types and process in reverse order so slicing stays valid.
    all_spans: list[tuple[int, int, str, object]] = (
        [(s, e, "valid",   objs)    for s, e, objs    in valid_spans]   +
        [(s, e, "unknown", content) for s, e, content in unknown_spans] +
        [(s, e, "delete",  None)    for s, e          in delete_spans]
    )
    all_spans.sort(key=lambda x: x[0], reverse=True)

    for start, end, kind, data in all_spans:
        if kind == "valid":
            group = []
            for obj in data:  # type: ignore[union-attr]
                args = obj.get("parameters") or obj.get("arguments") or {}
                group.append({
                    "id": f"tool_{uuid.uuid4().hex[:8]}",
                    "type": "function",
                    "function": {"name": obj.get("name"), "arguments": args},
                })
            tc_dicts = group + tc_dicts
            clean = clean[:start] + clean[end:]
        elif kind == "unknown":
            replacement = ("\n" + data + "\n") if data else ""  # type: ignore[operator]
            clean = clean[:start] + replacement + clean[end:]
        else:  # "delete" — malformed tool-call-shaped block, silently removed
            clean = clean[:start] + clean[end:]

    return tc_dicts, clean.strip()


async def _call_with_retry(client: OllamaClient, on_text_chunk=None, **kwargs) -> ModelResponse:
    retry_statuses = {429, 500, 502, 503, 504}

    async def _one_attempt() -> ModelResponse:
        model = kwargs["model"]
        system = kwargs.get("system", "")
        history = kwargs.get("messages", [])
        tools = kwargs.get("tools", [])

        options = {**OLLAMA_OPTIONS, **(kwargs.get("options") or {})}
        ollama_tools = _to_ollama_tools(tools)
        candidate_messages = [{"role": "system", "content": system}] + _history_to_ollama_messages(history)
        ollama_messages = _fit_ollama_messages(
            candidate_messages,
            ollama_tools,
            int(options.get("num_ctx", 4096)),
        )
        client.last_request_metrics = {
            "estimated_prompt_tokens": _count_tokens_tiktoken(json.dumps(
                ollama_messages, ensure_ascii=False,
            )) + _count_tokens_tiktoken(json.dumps(ollama_tools, ensure_ascii=False)),
            "truncated_messages": len(candidate_messages) - len(ollama_messages),
        }
        payload = {
            "model": model,
            "messages": ollama_messages,
            "tools": ollama_tools,
            "stream": bool(on_text_chunk),
            "keep_alive": OLLAMA_KEEP_ALIVE,
            "options": options,
        }

        if "format" in kwargs:
            payload["format"] = kwargs["format"]

        text_parts: list[str] = []
        tool_calls: list[ToolUseBlock] = []
        usage: dict[str, int] = {}

        endpoint = f"{client.base_url}/api/chat"
        http_client = _get_http_client()
        if on_text_chunk is not None:
            _tf = _ThinkingBlockFilter(on_text_chunk)
            stream_buf = ""  # holds text that might be the start of a JSON tool call
            # Text before a JSON candidate is held here instead of being flushed
            # immediately.  When we confirm the candidate is a real tool call we
            # strip any narration sentences and flush the remainder; when it turns
            # out to be a hallucinated call we flush the held text unchanged.
            pending_safe = ""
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
                    if packet.get("done"):
                        usage = {key: int(packet[key]) for key in ("prompt_eval_count", "eval_count")
                                 if isinstance(packet.get(key), int)}
                    message = packet.get("message") or {}

                    delta = message.get("content") or ""
                    if delta:
                        stream_buf += delta
                        # Flush everything up to the first potential JSON tool-call start.
                        m = _JSON_START_RE.search(stream_buf)
                        if m is None:
                            to_flush = pending_safe + stream_buf
                            pending_safe = ""
                            if to_flush:
                                text_parts.append(to_flush)
                                _tf.feed(to_flush)
                            stream_buf = ""
                        else:
                            # Accumulate pre-JSON text in pending_safe instead of
                            # flushing it immediately — we need to decide whether
                            # it is a preamble for a real tool call first.
                            pending_safe += stream_buf[:m.start()]
                            stream_buf = stream_buf[m.start():]  # hold back candidate

                            # Try to parse the candidate right now so we can decide
                            # whether it is a real tool call or just a code dict.
                            try:
                                cand, cand_end = _JSON_DECODER.raw_decode(stream_buf)
                                cand_objs = cand if isinstance(cand, list) else [cand]
                                is_real = any(
                                    isinstance(o, dict) and o.get("name") in _VALID_TOOL_NAMES
                                    for o in cand_objs
                                )
                                if not is_real:
                                    # Hallucinated tool or code dict — flush pending_safe
                                    # unchanged, then the extracted content.
                                    if pending_safe:
                                        text_parts.append(pending_safe)
                                        _tf.feed(pending_safe)
                                    pending_safe = ""
                                    content_parts = [
                                        _content_from_obj(o) for o in cand_objs
                                        if isinstance(o, dict) and "name" in o
                                    ]
                                    chunk = "\n\n".join(p for p in content_parts if p)
                                    if chunk:
                                        text_parts.append(chunk)
                                        _tf.feed(chunk)
                                    stream_buf = stream_buf[cand_end:]
                                else:
                                    # Real tool call — strip any tool-call narration from
                                    # the held-back text and flush only the clean remainder.
                                    clean_pre = _strip_tool_narration(pending_safe)
                                    if clean_pre:
                                        text_parts.append(clean_pre)
                                        _tf.feed(clean_pre)
                                    pending_safe = ""
                                    # JSON stays in stream_buf; drain handles it.
                            except json.JSONDecodeError:
                                # Strict parse failed — try sanitized version in case
                                # Llama emitted unescaped newlines or trailing commas.
                                san_end = _find_json_end(stream_buf, 0)
                                if san_end != -1:
                                    try:
                                        san_obj = json.loads(_sanitize_json(stream_buf[:san_end]))
                                        san_objs = san_obj if isinstance(san_obj, list) else [san_obj]
                                        if any(isinstance(o, dict) and o.get("name") in _VALID_TOOL_NAMES
                                               for o in san_objs):
                                            # Dirty but real — strip narration and keep JSON buffered.
                                            clean_pre = _strip_tool_narration(pending_safe)
                                            if clean_pre:
                                                text_parts.append(clean_pre)
                                                _tf.feed(clean_pre)
                                            pending_safe = ""
                                        else:
                                            if pending_safe:
                                                text_parts.append(pending_safe)
                                                _tf.feed(pending_safe)
                                            pending_safe = ""
                                            parts = [_content_from_obj(o) for o in san_objs
                                                     if isinstance(o, dict) and "name" in o]
                                            chunk = "\n\n".join(p for p in parts if p)
                                            if chunk:
                                                text_parts.append(chunk)
                                                _tf.feed(chunk)
                                            stream_buf = stream_buf[san_end:]
                                    except json.JSONDecodeError:
                                        pass  # genuinely incomplete — fall through to cap

                                # Buffer cap: 16 KB covers the largest realistic tool calls
                                # (write_file with a full source file).  When exceeded,
                                # run the full extractor so we never dump raw JSON.
                                if len(stream_buf) > 16384:
                                    extra_tcs, clean_buf = _extract_json_tool_calls(pending_safe + stream_buf)
                                    pending_safe = ""
                                    for tc_dict in extra_tcs:
                                        fn = tc_dict.get("function") or {}
                                        args = fn.get("arguments") or {}
                                        tool_calls.append(ToolUseBlock(
                                            type="tool_use",
                                            id=tc_dict.get("id") or f"tool_{uuid.uuid4().hex[:8]}",
                                            name=fn.get("name", ""),
                                            input=args if isinstance(args, dict) else {},
                                        ))
                                    if clean_buf:
                                        text_parts.append(clean_buf)
                                        _tf.feed(clean_buf)
                                    stream_buf = ""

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

                        schema = next((schema for schema in tools if schema["name"] == fn.get("name")), None)
                        if schema and isinstance(args, dict) and all(
                            key in args for key in schema["input_schema"].get("required", [])
                        ):
                            # Ollama emitted a complete action. Close this generation before
                            # the model guesses subsequent actions without the tool result.
                            return ModelResponse(content=[tool_calls[-1]], stop_reason="tool_use", usage=usage)

            # Drain pending_safe + stream_buf: extract tool calls, flush the rest.
            to_drain = pending_safe + stream_buf
            if to_drain:
                extra_tcs, clean_buf = _extract_json_tool_calls(to_drain)
                for tc_dict in extra_tcs:
                    fn = tc_dict.get("function") or {}
                    args = fn.get("arguments") or {}
                    tool_calls.append(ToolUseBlock(
                        type="tool_use",
                        id=tc_dict.get("id") or f"tool_{uuid.uuid4().hex[:8]}",
                        name=fn.get("name", ""),
                        input=args if isinstance(args, dict) else {},
                    ))
                if extra_tcs:
                    clean_buf = _strip_tool_narration(clean_buf)
                if clean_buf:
                    text_parts.append(clean_buf)
                    _tf.feed(clean_buf)
            _tf.flush()
        else:
            response = await http_client.post(endpoint, json=payload)
            if response.status_code >= 400:
                raise httpx.HTTPStatusError(
                    f"Ollama request failed ({response.status_code}) at {endpoint}: {response.text}",
                    request=response.request,
                    response=response,
                )
            packet = response.json()
            usage = {key: int(packet[key]) for key in ("prompt_eval_count", "eval_count")
                     if isinstance(packet.get(key), int)}
            message = packet.get("message") or {}

            content = message.get("content") or ""

            # Fallback parser: extract all raw JSON tool calls the model may have emitted
            # as plain text (common with local models like Llama 3.1).
            if content:
                extra_tcs, content = _extract_json_tool_calls(content)
                if extra_tcs:
                    content = _strip_tool_narration(content)
                for tc_dict in extra_tcs:
                    fn = tc_dict.get("function") or {}
                    args = fn.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    tool_calls.append(ToolUseBlock(
                        type="tool_use",
                        id=tc_dict.get("id") or f"tool_{uuid.uuid4().hex[:8]}",
                        name=fn.get("name", ""),
                        input=args if isinstance(args, dict) else {},
                    ))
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

        return ModelResponse(content=blocks, stop_reason="tool_use" if tool_calls else "end_turn", usage=usage)

    retry_ms = 0.0
    for attempt, delay in enumerate(_RETRY_DELAYS, start=1):
        try:
            result = await _one_attempt()
            client.last_request_metrics["retry_ms"] = retry_ms
            client.last_request_metrics.update(result.usage)
            return result
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code not in retry_statuses:
                raise
            print(f"[retry] Attempt {attempt} failed - HTTP {code}. Retrying in {delay}s...", flush=True)
            await asyncio.sleep(delay)
            retry_ms += delay * 1000
        except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
            print(f"[retry] Attempt {attempt} failed - {type(exc).__name__}. Retrying in {delay}s...", flush=True)
            await asyncio.sleep(delay)
            retry_ms += delay * 1000

    result = await _one_attempt()
    client.last_request_metrics["retry_ms"] = retry_ms
    client.last_request_metrics.update(result.usage)
    return result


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
    return not _is_simple_greeting(text)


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
