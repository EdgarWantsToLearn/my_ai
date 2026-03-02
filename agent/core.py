import anthropic
from config import ANTHROPIC_API_KEY, MODEL, SYSTEM_PROMPT, AI_NAME
from agent.memory import Memory


class CodingAgent:
    """
    The core AI agent.
    - Short-term memory  : conversation history for current session
    - Long-term memory   : ChromaDB (conversations + knowledge)
    - Corrections        : user-validated fixes, searched first (highest priority)
    """

    def __init__(self):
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

        # 2. Then knowledge base and past conversations
        knowledge_chunks = self.memory.search_knowledge(user_message, n=3)
        past_exchanges = self.memory.search_conversations(user_message, n=2)

        # 3. Build context block (corrections injected at top)
        memory_context = _build_memory_context(corrections, knowledge_chunks, past_exchanges)

        enriched_message = user_message
        if memory_context:
            enriched_message = f"{memory_context}\n\n---\nUser question: {user_message}"

        # 4. Call the API
        self.history.append({"role": "user", "content": enriched_message})
        response = self.client.messages.create(
            model=MODEL,
            max_tokens=8096,
            system=SYSTEM_PROMPT,
            messages=self.history,
        )
        assistant_message = response.content[0].text

        # 5. Store last exchange (for feedback loop)
        self._last_user_message = user_message
        self._last_ai_response = assistant_message

        # 6. Save to memory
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

    def reset(self):
        """Clear short-term history (long-term memory kept on disk)."""
        self.history = []

    def get_history_length(self) -> int:
        return len(self.history) // 2

    def memory_stats(self) -> dict:
        return self.memory.stats()


# ── Helpers ────────────────────────────────────────────────────────────────────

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
