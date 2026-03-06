import asyncio
import json
import anthropic
from dataclasses import dataclass, field
from config import (
    ANTHROPIC_API_KEY, MODEL_SMART, MODEL_FAST, SYSTEM_PROMPT, AI_NAME,
    RAG_TOTAL_BUDGET, RAG_SYSTEM_RESERVE, RAG_MAX_PAST, RAG_FETCH_PAST,
    MAX_TOOL_CALLS, MAX_AUTONOMOUS_STEPS,
)
from agent.memory import Memory
from agent.tools import security, TOOL_SCHEMAS, get_current_plan, reset_plan, load_plan

# Exponential backoff delays in seconds (3 retries → 4 total attempts max).
_RETRY_DELAYS = (1, 2, 4)

# Slot-based context budget (tokens) — configured in config.py.
_TOTAL_BUDGET   = RAG_TOTAL_BUDGET    # tokens reserved for RAG memory block
_SYSTEM_RESERVE = RAG_SYSTEM_RESERVE  # Priority 1 — always held back for SYSTEM_PROMPT
_MAX_PAST       = RAG_MAX_PAST        # Priority 3 — max exchanges in active window
_FETCH_PAST     = RAG_FETCH_PAST      # fetched from ChromaDB before reranking
                                      # (_FETCH_PAST > _MAX_PAST so summarisation triggers)


@dataclass
class TaskOutcome:
    """
    Return value of run_task() and continue_with().

    reason values
    ─────────────
    "done"            finish_task was called, or the final response had no tool calls.
                      'response' is the text to display to the user.
    "needs_input"     request_input was called mid-task.
                      'question' holds the AI's question; call agent.continue_with(reply).
    "limit_reached"   MAX_TOOL_CALLS iterations exhausted; 'response' is the last AI text.
    "circuit_breaker" MAX_AUTONOMOUS_STEPS individual tool calls fired consecutively without
                      finish_task or request_input; the agent's history is cleared by main.py.

    was_streamed
    ────────────
    True  when 'response' was already printed to the terminal token-by-token via the
          on_text_chunk callback.  main.py must NOT re-print it in this case.
    False when 'response' was NOT streamed (e.g. finish_task summary, which comes from a
          tool argument rather than a text block).  main.py should Markdown-render it.
    """
    response:     str
    reason:       str          # "done" | "needs_input" | "limit_reached" | "circuit_breaker"
    question:     str  = field(default="")     # populated when reason == "needs_input"
    was_streamed: bool = field(default=False)  # True → text already printed, skip re-render


class CodingAgent:
    """
    The core AI agent.
    - Short-term memory  : conversation history for current session
    - Long-term memory   : ChromaDB (conversations + knowledge)
    - Corrections        : user-validated fixes, searched first (highest priority)
    """

    def __init__(self):
        # ── Invariant check: summarisation requires FETCH_PAST > MAX_PAST ──────
        # _prune_context summarises past[_MAX_PAST:].  If _FETCH_PAST <= _MAX_PAST
        # that slice is always empty → summarize_old_exchange() is never called →
        # long-term memory silently stops compressing.  This check uses a plain
        # if/raise (not assert) so it cannot be disabled with python -O.
        if _FETCH_PAST <= _MAX_PAST:
            raise ValueError(
                f"Config error in config.py: "
                f"RAG_FETCH_PAST ({_FETCH_PAST}) must be strictly greater than "
                f"RAG_MAX_PAST ({_MAX_PAST}). "
                f"Auto-summarisation requires past[_MAX_PAST:] to be non-empty. "
                f"Fix: set RAG_FETCH_PAST > {_MAX_PAST}."
            )

        self.client = anthropic.AsyncAnthropic(api_key=ANTHROPIC_API_KEY)
        self.history = []
        self.name = AI_NAME
        self.memory = Memory()
        load_plan()   # restore any plan that survived a crash
        self._last_user_message = ""
        self._last_ai_response = ""
        # Tool outputs buffered when request_input pauses the loop.
        # continue_with() drains this buffer before injecting the human reply.
        self._pending_tool_outputs: list[dict] = []
        # Circuit-breaker counter: total individual tool_use blocks executed since
        # the last time a human gained control.  Reset in run_task / continue_with.
        self._autonomous_steps: int = 0
        # Streaming callback: called with each text delta as it arrives from the API.
        # Set by run_task() / continue_with(); read by chat() and _continue().
        self._on_text_chunk = None

    async def chat(self, user_message: str) -> anthropic.types.Message:
        """Send a message and get a response, enriched with long-term memory."""

        # 1-2. All three ChromaDB searches are independent — run concurrently.
        corrections, knowledge_chunks, past_exchanges = await asyncio.gather(
            asyncio.to_thread(self.memory.search_corrections, user_message, n=2),
            asyncio.to_thread(self.memory.search_knowledge, user_message, n=3),
            asyncio.to_thread(self.memory.search_conversations, user_message, n=_FETCH_PAST),
        )

        # 3. Prune context to stay under token budget.
        # _prune_context is now async: it counts tokens via the native API
        # (all items concurrently) and wraps the blocking summarize_old_exchange
        # ChromaDB calls in asyncio.to_thread() internally.
        corrections, knowledge_chunks, past_exchanges = await _prune_context(
            corrections, knowledge_chunks, past_exchanges,
            memory=self.memory,
            client=self.client,
        )

        # 4. Build context block (corrections injected at top)
        memory_context = _build_memory_context(corrections, knowledge_chunks, past_exchanges)

        enriched_message = user_message
        if memory_context:
            enriched_message = f"{memory_context}\n\n---\nUser question: {user_message}"

        # 5. Call the API (with automatic retry on transient errors)
        self.history.append({"role": "user", "content": enriched_message})
        response = await _call_with_retry(
            self.client,
            on_text_chunk=self._on_text_chunk,
            model=MODEL_SMART,
            max_tokens=8096,
            system=self._build_system_prompt(),
            messages=self.history,
            tools=TOOL_SCHEMAS,
        )

        # 6. Extract text content for memory and feedback
        text_content = _extract_text(response)
        self._last_user_message = user_message
        self._last_ai_response = text_content

        # 7. Save to memory.
        # If the model responded with text, save that directly.
        # If it responded with only tool_use blocks (no text), save a lightweight
        # stub listing the tools called — ensures the task is always captured in
        # the conversation collection for future RAG retrieval.
        if text_content:
            await asyncio.to_thread(self.memory.save_exchange, user_message, text_content)
        else:
            tools_called = [b.name for b in response.content if b.type == "tool_use"]
            if tools_called:
                await asyncio.to_thread(
                    self.memory.save_exchange,
                    user_message,
                    f"[Agent responded with tool calls: {', '.join(tools_called)}]",
                )

        # 8. Store native content blocks (may include tool_use blocks)
        self.history.append({"role": "assistant", "content": response.content})

        return response

    async def learn_correction(self, correct_answer: str):
        """Called when user corrects a wrong answer. Core of auto-learning."""
        await asyncio.to_thread(
            self.memory.save_correction,
            question=self._last_user_message,
            wrong_answer=self._last_ai_response,
            correct_answer=correct_answer,
        )

    async def learn_positive(self):
        """Called when user confirms an answer was correct. Reinforces good answers."""
        await asyncio.to_thread(
            self.memory.save_positive_feedback,
            question=self._last_user_message,
            good_answer=self._last_ai_response,
        )
        # Elevate the conversation entry's utility_score to 5 so it outranks
        # casual chatter during future retrievals.
        await asyncio.to_thread(self.memory.boost_last_exchange)

    def reset(self):
        """Clear short-term history and active plan (long-term memory kept on disk)."""
        self.history = []
        reset_plan()

    def _build_system_prompt(self) -> str:
        """
        Return the effective system prompt for this iteration.

        If the agent has called update_plan() at least once, the persisted plan
        is appended under '## Active task plan' so the model always has its
        current progress in view — even after many tool-call iterations.
        """
        plan = get_current_plan()
        if not plan:
            return SYSTEM_PROMPT
        return SYSTEM_PROMPT + f"\n\n## Active task plan\n{plan}"

    # ── Autonomous execution loop ───────────────────────────────────────────────

    async def _continue(self) -> anthropic.types.Message:
        """
        One more API call using the current history — no RAG, no memory save.
        Used by _agentic_loop() between tool-call iterations.
        """
        response = await _call_with_retry(
            self.client,
            on_text_chunk=self._on_text_chunk,
            model=MODEL_FAST,
            max_tokens=8096,
            system=self._build_system_prompt(),
            messages=self.history,
            tools=TOOL_SCHEMAS,
        )
        self._last_ai_response = _extract_text(response)
        self.history.append({"role": "assistant", "content": response.content})
        return response

    async def _agentic_loop(
        self, first_response: anthropic.types.Message, on_tool_result
    ) -> TaskOutcome:
        """
        Core event loop shared by run_task() and continue_with().

        Iterates: detect tool_use → execute → inject tool_result blocks → _continue().
        Stops at one of four conditions:

          "done"            stop_reason != "tool_use", or finish_task was called.
          "needs_input"     request_input was called.  tool_result dicts are stored in
                            self._pending_tool_outputs; call continue_with() to resume.
          "limit_reached"   MAX_TOOL_CALLS iterations exhausted.
          "circuit_breaker" MAX_AUTONOMOUS_STEPS individual tool calls fired without
                            finish_task or request_input returning control to the user.
        """
        response = first_response

        for iteration in range(1, MAX_TOOL_CALLS + 1):
            if response.stop_reason != "tool_use":
                return TaskOutcome(
                    response=_extract_text(response),
                    reason="done",
                    was_streamed=True,
                )

            tool_use_blocks = [b for b in response.content if b.type == "tool_use"]

            # ── Circuit breaker ────────────────────────────────────────────────
            # Count individual tool calls (not iterations) so parallel tool-use
            # blocks each consume budget.  Check BEFORE executing so we never
            # run tools we weren't budgeted for.
            self._autonomous_steps += len(tool_use_blocks)
            if self._autonomous_steps > MAX_AUTONOMOUS_STEPS:
                return TaskOutcome(
                    response=_extract_text(response),
                    reason="circuit_breaker",
                    was_streamed=True,
                )

            # ── Execute all tool calls concurrently ────────────────────────────
            # Blocks from a single response are independent by construction —
            # the model cannot chain tool calls within one turn — so they run
            # in parallel.  security.call() is the sole entry point for every
            # invocation; its 4-gate pipeline (unknown-tool, path-sandbox,
            # dangerous-policy, execute) is preserved per call.
            #
            # Each _run_tool coroutine offloads the blocking security.call() to
            # a thread pool via asyncio.to_thread(), then fires on_tool_result
            # back in the event-loop thread (no cross-thread UI calls).
            # asyncio.gather() runs all coroutines concurrently and returns
            # (tool_use_id, result) pairs; results are then re-assembled in the
            # original block order because the Anthropic API requires tool_result
            # ids to match their tool_use counterparts positionally.
            async def _run_tool(block) -> tuple[str, dict]:
                result = await asyncio.to_thread(
                    security.call, block.name, **dict(block.input)
                )
                if on_tool_result is not None:
                    on_tool_result(block.name, result)
                return block.id, result

            pairs = await asyncio.gather(*(_run_tool(b) for b in tool_use_blocks))
            results_by_id: dict[str, dict] = dict(pairs)

            # Re-assemble in original block order; detect control-flow signals.
            tool_results:   list[dict] = []
            finish_summary: str | None = None
            input_question: str | None = None

            for block in tool_use_blocks:
                result = results_by_id[block.id]
                tool_results.append({
                    "type":        "tool_result",
                    "tool_use_id": block.id,
                    "content":     json.dumps(result, ensure_ascii=False),
                    "is_error":    not result.get("success", True),
                })
                # finish_task wins over request_input when both appear in one batch.
                if result.get("done"):
                    finish_summary = result.get("summary", "Task completed.")
                elif result.get("needs_input") and finish_summary is None:
                    input_question = result.get("question", "Please provide more information.")

            # request_input: buffer tool_results so continue_with() can combine them
            # with the human reply in one user turn (preserves user/assistant alternation).
            if input_question is not None:
                self._pending_tool_outputs = tool_results
                return TaskOutcome(
                    response=_extract_text(response),
                    reason="needs_input",
                    question=input_question,
                    was_streamed=True,
                )

            # Inject all tool_result blocks as one user turn.
            self.history.append({"role": "user", "content": tool_results})

            if finish_summary is not None:
                return TaskOutcome(response=finish_summary, reason="done")

            if iteration == MAX_TOOL_CALLS:
                print(
                    f"\n[agentic loop] Reached max tool calls ({MAX_TOOL_CALLS}). "
                    "Stopping and returning current response.",
                    flush=True,
                )
                return TaskOutcome(
                    response=_extract_text(response),
                    reason="limit_reached",
                    was_streamed=True,
                )

            response = await self._continue()

        # Unreachable — every loop iteration returns explicitly.
        return TaskOutcome(
            response=_extract_text(response),
            reason="limit_reached",
            was_streamed=True,
        )

    async def run_task(self, user_message: str, on_tool_result=None, on_text_chunk=None) -> TaskOutcome:
        """
        Start a new task.

        Makes one RAG-enriched API call via chat(), then hands control to
        _agentic_loop() which runs autonomously until a stop condition fires.

        on_text_chunk(delta: str) — called with each streamed text delta as it
        arrives from the API.  When provided, every API call (chat + _continue)
        streams text live; the final Message is still returned as normal so all
        history/memory handling is unchanged.

        Returns a TaskOutcome describing why execution paused:
          "done"            → show response, ask feedback, wait for next task
          "needs_input"     → show question, collect reply, call continue_with()
          "limit_reached"   → show response, ask feedback, wait for next task
          "circuit_breaker" → print error, reset agent, wait for next task
        """
        self._pending_tool_outputs = []   # clear any stale state from a previous task
        self._autonomous_steps     = 0    # new task → fresh circuit-breaker budget
        self._on_text_chunk        = on_text_chunk
        response = await self.chat(user_message)
        return await self._agentic_loop(response, on_tool_result)

    async def continue_with(self, user_reply: str, on_tool_result=None, on_text_chunk=None) -> TaskOutcome:
        """
        Resume a task that paused via request_input.

        Combines the buffered tool_result dicts (from the request_input call) with
        the human's reply text block in a single user turn — keeping history
        alternation valid — then re-enters _agentic_loop().

        The circuit-breaker counter is reset here because the human has just
        intervened, so "consecutive autonomous tool calls" starts fresh.
        """
        combined: list[dict] = self._pending_tool_outputs + [
            {"type": "text", "text": f"Human reply: {user_reply}"}
        ]
        self._pending_tool_outputs = []
        self._autonomous_steps     = 0   # human intervened → reset consecutive count
        self._on_text_chunk        = on_text_chunk
        self.history.append({"role": "user", "content": combined})
        response = await self._continue()
        return await self._agentic_loop(response, on_tool_result)

    def get_history_length(self) -> int:
        return len(self.history) // 2

    async def memory_stats(self) -> dict:
        return await asyncio.to_thread(self.memory.stats)


# ── Helpers ────────────────────────────────────────────────────────────────────

async def _call_with_retry(client: anthropic.AsyncAnthropic, on_text_chunk=None, **kwargs):
    """
    Call the Anthropic API with exponential backoff retry.

    When on_text_chunk is provided, uses client.messages.stream() so each text
    delta is forwarded to on_text_chunk(delta) as it arrives.  The final
    anthropic.types.Message (identical in shape to messages.create()) is returned
    once the stream finishes — all callers work unchanged.

    When on_text_chunk is None, falls back to client.messages.create().

    Tool-use blocks are handled transparently by the SDK: text_stream yields only
    text deltas; tool_use content blocks are collected internally and appear in
    get_final_message().content exactly as in a non-streaming response.

    Retries on:
      - 429 RateLimitError      — API quota temporarily exhausted
      - 5xx InternalServerError — Anthropic server-side fault
      - APIConnectionError      — network drop / timeout

    Raises immediately (no retry) on:
      - AuthenticationError     — bad API key, retrying won't help
      - BadRequestError         — malformed payload, retrying won't help
    """
    _retryable = (
        anthropic.RateLimitError,
        anthropic.InternalServerError,
        anthropic.APIConnectionError,
    )

    async def _one_attempt() -> anthropic.types.Message:
        if on_text_chunk is not None:
            async with client.messages.stream(**kwargs) as stream:
                async for delta in stream.text_stream:
                    on_text_chunk(delta)
                return await stream.get_final_message()
        return await client.messages.create(**kwargs)

    for attempt, delay in enumerate(_RETRY_DELAYS, start=1):
        try:
            return await _one_attempt()
        except _retryable as exc:
            if isinstance(exc, anthropic.RateLimitError):
                label = "rate-limited (429)"
            elif isinstance(exc, anthropic.InternalServerError):
                label = f"server error ({exc.status_code})"
            else:
                label = "connection error"
            print(f"[retry] Attempt {attempt} failed — {label}. Retrying in {delay}s…", flush=True)
            await asyncio.sleep(delay)

    # Final attempt — if this raises, the exception propagates to the caller.
    return await _one_attempt()


# ── Token counting ─────────────────────────────────────────────────────────────

_tiktoken_encoder = None  # lazy-loaded on first use


def _get_encoder():
    """Return a cached tiktoken encoder, or None if tiktoken is not installed."""
    global _tiktoken_encoder
    if _tiktoken_encoder is None:
        try:
            import tiktoken
            # cl100k_base is Claude's BPE tokeniser family — accurate within ~2%.
            _tiktoken_encoder = tiktoken.get_encoding("cl100k_base")
        except ImportError:
            pass  # falls back to character estimate
    return _tiktoken_encoder


def _count_tokens_tiktoken(text: str) -> int:
    """
    Offline token estimate using tiktoken (cl100k_base ≈ Claude's tokeniser).
    Falls back to len(text) // 3 if tiktoken is not installed (conservative
    estimate — Python averages ~3.2 chars/token; // 4 under-estimates by ~20%).
    Used as a fallback when the native API count fails.
    """
    enc = _get_encoder()
    if enc is not None:
        return len(enc.encode(text))
    # Fallback when tiktoken is absent.
    # Python code averages ~3.2 chars/token; using // 3 slightly over-estimates
    # (safer than // 4 which under-estimates by ~20% and can cause API 400 errors).
    return max(1, len(text) // 3)


async def _count_tokens_native(text: str, client: anthropic.AsyncAnthropic) -> int:
    """
    Count tokens via Anthropic's native count_tokens API.

    Wraps the text in a single user message so the API returns the exact token
    count Claude would charge for that content.  Falls back to tiktoken (then
    the character estimate) if the API call fails for any reason — network error,
    SDK version that predates the endpoint, or transient server fault.
    """
    try:
        result = await client.messages.count_tokens(
            model=MODEL_SMART,
            messages=[{"role": "user", "content": text}],
        )
        return result.input_tokens
    except Exception:
        return _count_tokens_tiktoken(text)


# ── Slot-based context pruner ──────────────────────────────────────────────────

async def _prune_context(
    corrections: list,
    knowledge: list,
    past: list,
    max_tokens: int = _TOTAL_BUDGET,
    memory=None,
    client: anthropic.AsyncAnthropic | None = None,
) -> tuple[list, list, list]:
    """
    Slot-based context window manager.

    Priority  Slot        Tokens      Policy
    ────────  ──────────  ──────────  ──────────────────────────────────────────
    1         System      500         Reserved for SYSTEM_PROMPT (not built here)
    2         Fixes       remainder   ALL corrections kept — never dropped
    3         Chat        ≤ _MAX_PAST Newest exchanges first; oldest pruned first
    4         Docs        remainder   Knowledge chunks fill leftover budget

    If budget is tight, Priority 4 (knowledge) is dropped first, then the
    oldest Priority 3 exchanges, while Priority 2 (corrections) is always kept.

    client (optional): AsyncAnthropic instance.  When provided, token counts are
    obtained from the native Anthropic count_tokens API (exact) with all items
    counted concurrently via asyncio.gather() before the selection pass.
    Falls back to tiktoken (then char estimate) if any individual count fails.

    memory (optional): Memory instance.  When provided, every exchange that
    falls beyond the _MAX_PAST hard cap is condensed by
    memory.summarize_old_exchange() and stored in the knowledge collection
    (source='summary') so its semantic content remains retrievable.
    """
    available = max_tokens - _SYSTEM_RESERVE   # e.g. 3,500 usable tokens

    # ── Count all tokens upfront, concurrently ─────────────────────────────────
    # Flat list lets us fire one asyncio.gather() for everything instead of
    # making sequential API calls inside the budget loops below.
    all_texts = list(corrections) + list(knowledge) + list(past)
    if all_texts:
        if client is not None:
            raw_counts = list(await asyncio.gather(
                *(_count_tokens_native(t, client) for t in all_texts)
            ))
        else:
            raw_counts = [_count_tokens_tiktoken(t) for t in all_texts]
    else:
        raw_counts = []

    n_corr = len(corrections)
    n_know = len(knowledge)
    corr_costs = raw_counts[:n_corr]
    know_costs = raw_counts[n_corr:n_corr + n_know]
    past_costs = raw_counts[n_corr + n_know:]

    # ── Priority 2: Corrections — always kept in full ──────────────────────────
    kept_corrections = list(corrections)
    used = sum(corr_costs)

    # ── Priority 3: Conversations — newest-first, cap at _MAX_PAST ─────────────
    # past[] is recency-biased (newest / most relevant first after reranking).
    # Iterating front-to-back naturally keeps the freshest exchanges and drops
    # the oldest ones once the budget is exhausted.
    kept_past = []
    for entry, cost in zip(past[:_MAX_PAST], past_costs[:_MAX_PAST]):
        if used + cost <= available:
            kept_past.append(entry)
            used += cost
        else:
            break  # older entries dropped; contiguous recent history preserved

    # ── Summarise exchanges beyond the hard cap ─────────────────────────────────
    # past[_MAX_PAST:] are exchanges that will never fit in the active window.
    # Compress each one into a short digest saved to the knowledge collection so
    # their content stays semantically searchable in future turns.
    if memory is not None and len(past) > _MAX_PAST:
        await asyncio.gather(*(
            asyncio.to_thread(memory.summarize_old_exchange, dropped)
            for dropped in past[_MAX_PAST:]
        ))

    # ── Priority 4: Knowledge — fill whatever budget remains ───────────────────
    kept_knowledge = []
    for chunk, cost in zip(knowledge, know_costs):
        if used + cost <= available:
            kept_knowledge.append(chunk)
            used += cost
        else:
            break  # chunks are ranked by relevance; stop at first that won't fit

    return kept_corrections, kept_knowledge, kept_past


def _build_memory_context(corrections: list, knowledge: list, past: list) -> str:
    parts = []

    if corrections:
        wrapped = "\n---\n".join(
            f"<retrieved_correction>\n{c}\n</retrieved_correction>" for c in corrections
        )
        parts.append(
            "### CORRECTIONS (highest priority — apply these first)\n" + wrapped
        )
    if knowledge:
        wrapped = "\n---\n".join(
            f"<retrieved_knowledge>\n{k}\n</retrieved_knowledge>" for k in knowledge
        )
        parts.append("### Relevant knowledge\n" + wrapped)
    if past:
        wrapped = "\n---\n".join(
            f"<retrieved_past_exchange>\n{p}\n</retrieved_past_exchange>" for p in past
        )
        parts.append("### Relevant past exchanges\n" + wrapped)

    return "\n\n".join(parts)


def _extract_text(response: anthropic.types.Message) -> str:
    """Join all text blocks from a native API response into a single string."""
    return "\n".join(
        block.text for block in response.content if block.type == "text"
    ).strip()
