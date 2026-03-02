"""
Mock mode — test the full AI experience without an API key.
Simulates real responses and tests memory + feedback loop.
Usage: python test_main.py
"""

import re
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt
from agent.memory import Memory
from config import AI_NAME

console = Console()

MOCK_RESPONSES = [
    # ── Casual conversation ──────────────────────────────────────────────────
    ("how are you|how are ya|how r u|how's it|how is it|ça va|comment vas",
     "Doing great, thanks for asking! I'm your coding AI — ready to help with any code, bug, or technical question."),
    ("what('s| is) your name|who are you|introduce yourself",
     "I'm DevBot, your personal coding AI. I specialize in Python, JavaScript, debugging, and software architecture. What are you working on?"),
    ("what can you do|help|capabilities|what do you know",
     "I can help you with:\n- Writing and reviewing code (Python, JS, SQL, and more)\n- Debugging errors and explaining root causes\n- Explaining concepts and best practices\n- Answering architecture and design questions\n\nJust ask!"),
    ("thank|thanks|merci|thx",
     "You're welcome! Let me know if you need anything else."),
    ("good morning|good evening|good afternoon|good night|bonsoir|bonjour",
     "Hey! Ready to code? What are we working on today?"),
    (r"\bok\b|okay|got it|understood|alright|cool|nice|great",
     "Got it. What's next?"),
    ("bye|goodbye|see you|ciao|au revoir",
     "Goodbye! Your progress has been saved to memory. See you next time."),
    (r"\byes\b|yeah|yep|yup|oui",
     "Great, let's do it. What do you need?"),
    (r"\bno\b|nope|\bnon\b",
     "No problem. What would you like to do instead?"),

    # ── Coding topics (more specific patterns first) ──────────────────────────
    ("hello|hi|hey|bonjour",     "Hello! I'm your coding AI in mock mode. Ask me anything!"),
    ("python.*(list|array)|list.*(python)",
     "```python\nmy_list = [1, 2, 3]\nmy_list.append(4)\nmy_list.reverse()\nsorted_list = sorted(my_list)\n```"),
    ("python",                   "```python\ndef greet(name):\n    return f'Hello, {name}!'\n```\nPython is great for AI and automation."),
    ("javascript|js",            "```javascript\nconst greet = (name) => `Hello, ${name}!`;\nconsole.log(greet('World'));\n```"),
    ("bug|error|fix|debug",      "To debug: check the error message, isolate the failing line, add print statements, then fix the root cause."),
    ("loop|for|while",           "```python\n# For loop\nfor i in range(10):\n    print(i)\n\n# While loop\nwhile condition:\n    do_something()\n```"),
    ("function|def|method",      "```python\ndef my_function(param1, param2):\n    \"\"\"Docstring explains what it does.\"\"\"\n    return param1 + param2\n```"),
    ("list|array",               "```python\nmy_list = [1, 2, 3]\nmy_list.append(4)\nmy_list.reverse()\nsorted_list = sorted(my_list)\n```"),
    ("database|db|chroma",       "ChromaDB stores your data as vectors locally. It enables semantic search — finding content by meaning, not just keywords."),
    ("memory",                   "Memory is working! Every exchange is saved to ChromaDB and retrieved automatically next time you ask something similar."),
    ("api|key|anthropic",        "Once you add your Anthropic API key to `.env`, the real AI activates. Everything else is already ready."),
    ("test",                     "Conversation loop: OK\nMemory saves to ChromaDB: OK\nFeedback loop: OK\nReady for real API key: OK"),
]


def mock_response(user_input: str) -> str:
    lower = user_input.lower()
    for pattern, response in MOCK_RESPONSES:
        if re.search(pattern, lower):
            return response
    return f'[Mock] You said: "{user_input}". In real mode, the AI would give a full answer. Add your API key to activate it!'


def ask_feedback(memory: Memory, question: str, answer: str):
    """Feedback loop — user validates or corrects the answer."""
    try:
        feedback = Prompt.ask(
            "[dim]Was this correct? [Enter=yes / n=wrong / type a correction][/dim]",
            default=""
        ).strip()

        if feedback == "":
            memory.save_positive_feedback(question, answer)
            console.print("[dim]Noted as correct.[/dim]")
        elif feedback.lower() == "n":
            console.print("[dim]Noted as wrong.[/dim]")
        else:
            memory.save_correction(question, answer, feedback)
            console.print("[dim]Correction saved. I will remember this.[/dim]")
    except (KeyboardInterrupt, EOFError):
        pass


def print_welcome():
    console.print(Panel(
        f"[bold yellow]{AI_NAME} - MOCK MODE[/bold yellow]\n"
        "[dim]No API key needed. Testing memory + feedback loop.[/dim]\n"
        "[dim]Commands: 'reset' | 'stats' | 'exit'[/dim]",
        border_style="yellow",
    ))


def main():
    print_welcome()
    memory = Memory()
    history_count = 0

    while True:
        try:
            user_input = Prompt.ask("\n[bold green]You[/bold green]").strip()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[dim]Goodbye.[/dim]")
            break

        if not user_input:
            continue

        if user_input.lower() == "exit":
            console.print("[dim]Goodbye.[/dim]")
            break

        if user_input.lower() == "reset":
            history_count = 0
            console.print("[dim]Session cleared. Long-term memory kept.[/dim]")
            continue

        if user_input.lower() == "stats":
            stats = memory.stats()
            console.print(
                f"[dim]Conversations: {stats['conversations']} | "
                f"Knowledge: {stats['knowledge_chunks']} | "
                f"Corrections: {stats['corrections']}[/dim]"
            )
            continue

        # Check corrections first (highest priority)
        corrections = memory.search_corrections(user_input, n=1)
        if corrections:
            console.print(f"[dim]Found {len(corrections)} relevant correction(s) in memory[/dim]")

        # Check past conversations
        past = memory.search_conversations(user_input, n=2)
        if past:
            console.print(f"[dim]Found {len(past)} relevant past exchange(s)[/dim]")

        response = mock_response(user_input)
        memory.save_exchange(user_input, response)
        history_count += 1

        console.print(f"\n[bold yellow]{AI_NAME} (mock)[/bold yellow]")
        console.print(Markdown(response))
        console.print(f"[dim]({history_count} this session | {memory.stats()['conversations']} total)[/dim]")

        ask_feedback(memory, user_input, response)


if __name__ == "__main__":
    main()
