"""
Entry point — run this to talk to your AI.
Usage: python main.py
"""

import anthropic
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt
from agent.core import CodingAgent
from config import AI_NAME

console = Console()


def print_welcome():
    console.print(Panel(
        f"[bold cyan]{AI_NAME}[/bold cyan] — Your personal coding AI\n"
        "[dim]Commands: 'reset' | 'stats' | 'exit'[/dim]",
        border_style="cyan",
    ))


def ask_feedback(agent: CodingAgent):
    """Ask user if the answer was correct. Core of auto-learning."""
    try:
        feedback = Prompt.ask(
            "[dim]Was this correct? [Enter=yes / n=wrong / type a correction][/dim]",
            default=""
        ).strip()

        if feedback == "":
            agent.learn_positive()
            console.print("[dim]Noted as correct.[/dim]")
        elif feedback.lower() == "n":
            console.print("[dim]Noted as wrong. Type the correct answer next.[/dim]")
        else:
            agent.learn_correction(feedback)
            console.print("[dim]Correction saved. I will remember this.[/dim]")
    except (KeyboardInterrupt, EOFError):
        pass


def main():
    print_welcome()
    agent = CodingAgent()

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
            agent.reset()
            console.print("[dim]Session cleared. Long-term memory kept.[/dim]")
            continue

        if user_input.lower() == "stats":
            stats = agent.memory_stats()
            console.print(f"[dim]Conversations: {stats['conversations']} | Knowledge: {stats['knowledge_chunks']} | Corrections: {stats['corrections']}[/dim]")
            continue

        console.print(f"\n[bold cyan]{AI_NAME}[/bold cyan]")
        try:
            response = agent.chat(user_input)
            console.print(Markdown(response))
            console.print(f"[dim]({agent.get_history_length()} exchanges this session)[/dim]")
            ask_feedback(agent)
        except anthropic.AuthenticationError:
            console.print("[bold red]Authentication failed.[/bold red] Check your ANTHROPIC_API_KEY in .env")
        except anthropic.RateLimitError:
            console.print("[bold red]Rate limit exhausted after all retries.[/bold red] Wait a moment and try again.")
        except anthropic.InternalServerError as e:
            console.print(f"[bold red]Anthropic server error ({e.status_code}) after all retries.[/bold red] Try again shortly.")
        except anthropic.APIConnectionError:
            console.print("[bold red]Connection failed after all retries.[/bold red] Check your internet connection.")
        except Exception as e:
            console.print(f"[bold red]Unexpected error:[/bold red] {e}")


if __name__ == "__main__":
    main()
