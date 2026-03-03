"""
Entry point — run this to talk to your AI.
Usage: python main.py
"""

import os
import anthropic
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt
from agent.core import CodingAgent, extract_python_code
from agent.tools import security
from agent.memory import Memory
from config import AI_NAME
from ingest import ingest_file, ingest_url

# Max number of times the agent may auto-correct its own failing code
# before the error is surfaced to the user.
_MAX_AUTOFIX = 2

# Number of results to show when searching for chunks to forget.
_FORGET_SHOW = 5

console = Console()


def print_welcome():
    console.print(Panel(
        f"[bold cyan]{AI_NAME}[/bold cyan] — Your personal coding AI\n"
        "[dim]Commands: 'reset' | 'stats' | 'exit'\n"
        "Slash commands: '/learn <path|url>' | '/forget <keyword>'[/dim]",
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


def handle_learn(arg: str, memory: Memory):
    """
    /learn <path|url>
    Ingest a file, folder, or URL into the knowledge base without leaving the chat.
    """
    if not arg:
        console.print("[yellow]Usage: /learn <file|folder|url>[/yellow]")
        return

    target = arg.strip()

    if target.startswith("http://") or target.startswith("https://"):
        ingest_url(target, memory)
    elif os.path.isdir(target):
        files = [
            os.path.join(target, f)
            for f in os.listdir(target)
            if f.endswith(".txt") or f.endswith(".pdf")
        ]
        if not files:
            console.print(f"[yellow]No .txt or .pdf files found in {target}[/yellow]")
            return
        for path in sorted(files):
            ingest_file(path, memory)
    elif os.path.isfile(target):
        ingest_file(target, memory)
    else:
        console.print(f"[red]Not found:[/red] {target}")
        return

    stats = memory.stats()
    console.print(
        f"[dim]Memory: {stats['conversations']} conversations | "
        f"{stats['knowledge_chunks']} knowledge chunks | "
        f"{stats['corrections']} corrections[/dim]"
    )


def handle_forget(keyword: str, memory: Memory):
    """
    /forget <keyword>
    Search corrections + knowledge collections for keyword, confirm, then delete.
    """
    if not keyword:
        console.print("[yellow]Usage: /forget <keyword>[/yellow]")
        return

    keyword = keyword.strip()
    to_delete: dict[str, list[str]] = {"knowledge": [], "corrections": []}

    # ── Search knowledge ──────────────────────────────────────────────────────
    k_count = memory.knowledge.count()
    if k_count > 0:
        k_results = memory.knowledge.query(
            query_texts=[keyword],
            n_results=min(_FORGET_SHOW, k_count),
            include=["documents"],
        )
        k_ids  = k_results["ids"][0]   if k_results["ids"]   else []
        k_docs = k_results["documents"][0] if k_results["documents"] else []
        if k_ids:
            console.print(f"\n[bold]Knowledge matches for '[cyan]{keyword}[/cyan]':[/bold]")
            for i, (doc_id, doc) in enumerate(zip(k_ids, k_docs), 1):
                preview = doc[:120].replace("\n", " ")
                console.print(f"  [{i}] [dim]{preview}…[/dim]")
            to_delete["knowledge"] = k_ids

    # ── Search corrections ────────────────────────────────────────────────────
    c_count = memory.corrections.count()
    if c_count > 0:
        c_results = memory.corrections.query(
            query_texts=[keyword],
            n_results=min(_FORGET_SHOW, c_count),
            include=["documents"],
        )
        c_ids  = c_results["ids"][0]   if c_results["ids"]   else []
        c_docs = c_results["documents"][0] if c_results["documents"] else []
        if c_ids:
            console.print(f"\n[bold]Correction matches for '[cyan]{keyword}[/cyan]':[/bold]")
            for i, (doc_id, doc) in enumerate(zip(c_ids, c_docs), 1):
                preview = doc[:120].replace("\n", " ")
                console.print(f"  [{i}] [dim]{preview}…[/dim]")
            to_delete["corrections"] = c_ids

    total = len(to_delete["knowledge"]) + len(to_delete["corrections"])
    if total == 0:
        console.print(f"[dim]No entries found matching '{keyword}'.[/dim]")
        return

    console.print(f"\n[yellow]{total} entries found.[/yellow]")
    try:
        answer = Prompt.ask(
            "[bold red]Delete all shown entries?[/bold red] [y/N]",
            default="n",
        ).strip().lower()
    except (KeyboardInterrupt, EOFError):
        console.print("\n[dim]Cancelled.[/dim]")
        return

    if answer not in ("y", "yes"):
        console.print("[dim]Cancelled — nothing deleted.[/dim]")
        return

    if to_delete["knowledge"]:
        memory.knowledge.delete(ids=to_delete["knowledge"])
    if to_delete["corrections"]:
        memory.corrections.delete(ids=to_delete["corrections"])

    console.print(f"[green]Deleted {total} entries matching '{keyword}'.[/green]")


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

        if user_input.startswith("/learn"):
            handle_learn(user_input[len("/learn"):].strip(), agent.memory)
            continue

        if user_input.startswith("/forget"):
            handle_forget(user_input[len("/forget"):].strip(), agent.memory)
            continue

        console.print(f"\n[bold cyan]{AI_NAME}[/bold cyan]")
        try:
            response = agent.chat(user_input)
            console.print(Markdown(response))
            console.print(f"[dim]({agent.get_history_length()} exchanges this session)[/dim]")

            # ── Auto-correction loop ────────────────────────────────────────
            # For each attempt:
            #   1. Run the code via SecurityManager (requires user y/n).
            #   2. If execution fails  → feed stderr to agent → retry.
            #   3. If execution passes → lint the code (SAFE, auto-run).
            #   4. If lint has errors  → feed issues to agent → retry.
            #   5. If lint passes      → done, break.
            # Counter is shared across both error types (max _MAX_AUTOFIX total).
            code = extract_python_code(response)
            for attempt in range(1, _MAX_AUTOFIX + 1):
                if code is None:
                    break  # agent stopped providing code

                # ── Step 1: Execute ─────────────────────────────────────────
                run_result = security.call("run_code", code=code)

                if "denied by user" in run_result.get("error", ""):
                    break  # user said N — exit silently

                if not run_result.get("success"):
                    error = run_result.get("output") or run_result.get("error", "Unknown error")
                    if attempt == _MAX_AUTOFIX:
                        console.print(
                            f"[red]Auto-correction: max attempts ({_MAX_AUTOFIX}) reached.[/red]\n"
                            f"[dim]{error}[/dim]"
                        )
                        break
                    console.print(
                        f"[yellow]Execution error (attempt {attempt}/{_MAX_AUTOFIX}) — "
                        "asking the agent to self-correct…[/yellow]"
                    )
                    response = agent.chat(
                        f"The code failed with this error:\n```\n{error}\n```\nPlease fix it."
                    )
                    console.print(Markdown(response))
                    console.print(f"[dim]({agent.get_history_length()} exchanges this session)[/dim]")
                    code = extract_python_code(response)
                    continue

                # ── Step 2: Display output ──────────────────────────────────
                exec_output = run_result.get("output", "").strip()
                if exec_output:
                    console.print(Panel(exec_output, title="Output", border_style="green"))

                # ── Step 3: Lint ────────────────────────────────────────────
                lint_result = security.call("lint_code", code=code)

                if not lint_result.get("has_errors"):
                    break  # execution OK + lint OK — done

                lint_output = lint_result.get("output", "")
                lint_tool   = lint_result.get("tool", "linter")
                if attempt == _MAX_AUTOFIX:
                    console.print(
                        f"[red]Lint ({lint_tool}): max attempts ({_MAX_AUTOFIX}) reached.[/red]\n"
                        f"[dim]{lint_output}[/dim]"
                    )
                    break
                console.print(
                    f"[yellow]Code runs but has quality issues ({lint_tool}, "
                    f"attempt {attempt}/{_MAX_AUTOFIX}) — asking the agent to fix…[/yellow]"
                )
                console.print(Panel(lint_output, title=f"Lint issues ({lint_tool})", border_style="yellow"))
                response = agent.chat(
                    f"Your code runs but the linter ({lint_tool}) reported these issues:\n"
                    f"```\n{lint_output}\n```\nPlease fix the quality issues."
                )
                console.print(Markdown(response))
                console.print(f"[dim]({agent.get_history_length()} exchanges this session)[/dim]")
                code = extract_python_code(response)
            # ── End auto-correction loop ────────────────────────────────────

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
