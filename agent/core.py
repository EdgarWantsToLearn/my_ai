import re
import time
import anthropic
from config import (
    ANTHROPIC_API_KEY, MODEL, SYSTEM_PROMPT, AI_NAME,
    RAG_TOTAL_BUDGET, RAG_SYSTEM_RESERVE, RAG_MAX_PAST, RAG_FETCH_PAST,
)
from agent.memory import Memory

# Exponential backoff delays in seconds (3 retries → 4 total attempts max).
_RETRY_DELAYS = (1, 2, 4)

# Slot-based context budget (tokens) — configured in config.py.
_TOTAL_BUDGET   = RAG_TOTAL_BUDGET    # tokens reserved for RAG memory block
_SYSTEM_RESERVE = RAG_SYSTEM_RESERVE  # Priority 1 — always held back for SYSTEM_PROMPT
_MAX_PAST       = RAG_MAX_PAST        # Priority 3 — max exchanges in active window
_FETCH_PAST     = RAG_FETCH_PAST      # fetched from ChromaDB before reranking
                                      # (_FETCH_PAST > _MAX_PAST so summarisation triggers)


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

        self.client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)
        self.history = []
        self.name = AI_NAME
        self.memory = Memory()
        self._last_user_message = ""
        self._last_ai_response = ""

    def chat(self, user_message: str) -> str:
        """Send a message and get a response, enriched with long-term memory."""

        # 1. Corrections first (highest priority — learned from past mistakes)
        corrections = self.memory.search_corrections(user_message, n=2)

        # 2. Then knowledge base and past conversations (fetch up to _MAX_PAST)
        knowledge_chunks = self.memory.search_knowledge(user_message, n=3)
        past_exchanges = self.memory.search_conversations(user_message, n=_FETCH_PAST)

        # 3. Prune context to stay under token budget
        corrections, knowledge_chunks, past_exchanges = _prune_context(
            corrections, knowledge_chunks, past_exchanges, memory=self.memory
        )

        # 4. Build context block (corrections injected at top)
        memory_context = _build_memory_context(corrections, knowledge_chunks, past_exchanges)

        enriched_message = user_message
        if memory_context:
            enriched_message = f"{memory_context}\n\n---\nUser question: {user_message}"

        # 5. Call the API (with automatic retry on transient errors)
        self.history.append({"role": "user", "content": enriched_message})
        response = _call_with_retry(
            self.client,
            model=MODEL,
            max_tokens=8096,
            system=SYSTEM_PROMPT,
            messages=self.history,
        )
        assistant_message = response.content[0].text

        # 6. Store last exchange (for feedback loop)
        self._last_user_message = user_message
        self._last_ai_response = assistant_message

        # 7. Save to memory
        self.memory.save_exchange(user_message, assistant_message)
        self.history.append({"role": "assistant", "content": assistant_message})

        return assistant_message

    def learn_correction(self, correct_answer: str):
        """Called when user corrects a wrong answer. Core of auto-learning."""
        self.memory.save_correction(
            question=self._last_user_message,
            wrong_answer=self._last_ai_response,
            correct_answer=correct_answer,
        )

    def learn_positive(self):
        """Called when user confirms an answer was correct. Reinforces good answers."""
        self.memory.save_positive_feedback(
            question=self._last_user_message,
            good_answer=self._last_ai_response,
        )
        # Elevate the conversation entry's utility_score to 5 so it outranks
        # casual chatter during future retrievals.
        self.memory.boost_last_exchange()

    def reset(self):
        """Clear short-term history (long-term memory kept on disk)."""
        self.history = []

    def get_history_length(self) -> int:
        return len(self.history) // 2

    def memory_stats(self) -> dict:
        return self.memory.stats()


# ── Helpers ────────────────────────────────────────────────────────────────────

def _call_with_retry(client: anthropic.Anthropic, **kwargs):
    """
    Call client.messages.create(**kwargs) with exponential backoff.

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

    for attempt, delay in enumerate(_RETRY_DELAYS, start=1):
        try:
            return client.messages.create(**kwargs)
        except _retryable as exc:
            if isinstance(exc, anthropic.RateLimitError):
                label = "rate-limited (429)"
            elif isinstance(exc, anthropic.InternalServerError):
                label = f"server error ({exc.status_code})"
            else:
                label = "connection error"
            print(f"[retry] Attempt {attempt} failed — {label}. Retrying in {delay}s…", flush=True)
            time.sleep(delay)

    # Final attempt — if this raises, the exception propagates to the caller.
    return client.messages.create(**kwargs)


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


def _count_tokens(text: str) -> int:
    """
    Count tokens using tiktoken (cl100k_base ≈ Claude's tokeniser).
    Falls back to len(text) // 3 if tiktoken is not installed (conservative
    estimate — Python averages ~3.2 chars/token; // 4 under-estimates by ~20%).
    """
    enc = _get_encoder()
    if enc is not None:
        return len(enc.encode(text))
    # Fallback when tiktoken is absent.
    # Python code averages ~3.2 chars/token; using // 3 slightly over-estimates
    # (safer than // 4 which under-estimates by ~20% and can cause API 400 errors).
    return max(1, len(text) // 3)


# ── Slot-based context pruner ──────────────────────────────────────────────────

def _prune_context(
    corrections: list,
    knowledge: list,
    past: list,
    max_tokens: int = _TOTAL_BUDGET,
    memory=None,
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

    memory (optional): Memory instance.  When provided, every exchange that
    falls beyond the _MAX_PAST hard cap is condensed by
    memory.summarize_old_exchange() and stored in the knowledge collection
    (source='summary') so its semantic content remains retrievable.
    """
    available = max_tokens - _SYSTEM_RESERVE   # e.g. 3,500 usable tokens

    # ── Priority 2: Corrections — always kept in full ──────────────────────────
    kept_corrections = list(corrections)
    used = sum(_count_tokens(t) for t in kept_corrections)

    # ── Priority 3: Conversations — newest-first, cap at _MAX_PAST ─────────────
    # past[] is recency-biased (newest / most relevant first after reranking).
    # Iterating front-to-back naturally keeps the freshest exchanges and drops
    # the oldest ones once the budget is exhausted.
    kept_past = []
    for entry in past[:_MAX_PAST]:
        cost = _count_tokens(entry)
        if used + cost <= available:
            kept_past.append(entry)
            used += cost
        else:
            break  # older entries dropped; contiguous recent history preserved

    # ── Summarise exchanges beyond the hard cap ─────────────────────────────────
    # past[_MAX_PAST:] are exchanges that will never fit in the active window.
    # Compress each one into a short digest saved to the knowledge collection so
    # their content stays semantically searchable in future turns.
    if memory is not None:
        for dropped in past[_MAX_PAST:]:
            memory.summarize_old_exchange(dropped)

    # ── Priority 4: Knowledge — fill whatever budget remains ───────────────────
    kept_knowledge = []
    for chunk in knowledge:
        cost = _count_tokens(chunk)
        if used + cost <= available:
            kept_knowledge.append(chunk)
            used += cost
        else:
            break  # chunks are ranked by relevance; stop at first that won't fit

    return kept_corrections, kept_knowledge, kept_past


def _build_memory_context(corrections: list, knowledge: list, past: list) -> str:
    parts = []

    if corrections:
        parts.append(
            "### CORRECTIONS (highest priority — apply these first)\n"
            + "\n---\n".join(corrections)
        )
    if knowledge:
        parts.append("### Relevant knowledge\n" + "\n---\n".join(knowledge))
    if past:
        parts.append("### Relevant past exchanges\n" + "\n---\n".join(past))

    return "\n\n".join(parts)


def extract_python_code(text: str) -> str | None:
    """
    Extract the first ```python ... ``` block from a markdown response.
    Returns the code as a string, or None if no block is found.
    """
    match = re.search(r"```python\s*\n(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return None
