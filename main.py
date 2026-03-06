"""
Entry point — run this to talk to your AI.
Usage: python main.py
"""

import asyncio
import os
import anthropic
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt
from agent.core import CodingAgent
from agent.memory import Memory
from config import AI_NAME, MAX_AUTONOMOUS_STEPS
from ingest import ingest_file, ingest_url, _SUPPORTED_EXTS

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


async def ask_feedback(agent: CodingAgent):
    """Ask user if the answer was correct. Core of auto-learning."""
    try:
        feedback = (await asyncio.to_thread(
            Prompt.ask,
            "[dim]Was this correct? [Enter=yes / n=wrong / type a correction][/dim]",
            default="",
        )).strip()

        if feedback == "":
            await agent.learn_positive()
            console.print("[dim]Noted as correct.[/dim]")
        elif feedback.lower() == "n":
            console.print("[dim]Noted as wrong. Type the correct answer next.[/dim]")
        else:
            await agent.learn_correction(feedback)
            console.print("[dim]Correction saved. I will remember this.[/dim]")
    except (KeyboardInterrupt, EOFError, asyncio.CancelledError):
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
            if os.path.splitext(f)[1].lower() in _SUPPORTED_EXTS
        ]
        if not files:
            console.print(f"[yellow]No supported files found in {target}[/yellow]")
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


def _stream_chunk(chunk: str) -> None:
    """
    Print one streaming text delta to the terminal as it arrives.

    markup=False  — prevents Rich from interpreting [...] as markup tags,
                    which is critical because code output regularly contains
                    square brackets (list literals, ANSI escapes, log lines…).
    highlight=False — suppresses Rich's automatic syntax colouring so raw
                      text is printed without any extra processing overhead.
    end=""        — no newline; deltas arrive mid-sentence and must be joined.
    """
    console.print(chunk, end="", markup=False, highlight=False)


def _render_tool_result(tool_name: str, result: dict) -> None:
    """Render a single tool result as a Rich Panel."""
    text = (
        result.get("output")      # run_code
        or result.get("content")  # read_file
        or result.get("tree")     # scan_project_structure
        or result.get("summary")  # finish_task
        or result.get("error")    # any failure
        or ""
    )
    if isinstance(result.get("files"), list):
        text = "\n".join(
            f"{'[DIR] ' if f['type'] == 'dir' else ''}{f['name']}"
            for f in result["files"]
        )
    text    = text.strip()
    success = result.get("success", True)
    border  = "green" if success else "red"
    title   = f"[{tool_name}]" + ("" if success else " ✗ failed")
    if text:
        console.print(Panel(text, title=title, border_style=border))
    else:
        console.print(f"[dim][{tool_name}] → {'ok' if success else 'failed'}[/dim]")


async def main():
    print_welcome()
    agent = CodingAgent()

    # ── Event-loop state ────────────────────────────────────────────────────────
    # pending_input : text to feed into run_task / continue_with on the next
    #                 iteration.  None means we must block for user input.
    # is_continuation : True while mid-task after a request_input pause — the
    #                   next user input resumes the task via continue_with()
    #                   rather than starting a fresh one via run_task().
    pending_input:   str | None = None
    is_continuation: bool       = False

    while True:

        # ── Acquire input (only blocks when we actually need it) ────────────────
        if pending_input is None:
            try:
                prompt = (
                    "\n[bold yellow]Reply[/bold yellow]"
                    if is_continuation
                    else "\n[bold green]You[/bold green]"
                )
                pending_input = (await asyncio.to_thread(Prompt.ask, prompt)).strip()
            except (KeyboardInterrupt, EOFError, asyncio.CancelledError):
                console.print("\n[dim]Goodbye.[/dim]")
                break

            if not pending_input:
                continue

            # Commands are only valid at the start of a fresh task.
            if not is_continuation:
                if pending_input.lower() == "exit":
                    console.print("[dim]Goodbye.[/dim]")
                    break

                if pending_input.lower() == "reset":
                    agent.reset()
                    is_continuation = False
                    console.print("[dim]Session cleared. Long-term memory kept.[/dim]")
                    pending_input = None
                    continue

                if pending_input.lower() == "stats":
                    stats = await agent.memory_stats()
                    console.print(
                        f"[dim]Conversations: {stats['conversations']} | "
                        f"Knowledge: {stats['knowledge_chunks']} | "
                        f"Corrections: {stats['corrections']}[/dim]"
                    )
                    pending_input = None
                    continue

                if pending_input.startswith("/learn"):
                    await asyncio.to_thread(
                        handle_learn, pending_input[len("/learn"):].strip(), agent.memory
                    )
                    pending_input = None
                    continue

                if pending_input.startswith("/forget"):
                    await asyncio.to_thread(
                        handle_forget, pending_input[len("/forget"):].strip(), agent.memory
                    )
                    pending_input = None
                    continue

        # ── Execute ─────────────────────────────────────────────────────────────
        console.print(f"\n[bold cyan]{AI_NAME}[/bold cyan]")
        try:
            if is_continuation:
                outcome = await agent.continue_with(
                    pending_input,
                    on_tool_result=_render_tool_result,
                    on_text_chunk=_stream_chunk,
                )
            else:
                outcome = await agent.run_task(
                    pending_input,
                    on_tool_result=_render_tool_result,
                    on_text_chunk=_stream_chunk,
                )

            pending_input   = None   # consumed
            is_continuation = False

            # End the streamed-text line before printing anything else.
            # (A no-op blank line when the model emitted only tool calls.)
            console.print()

            # Render the final response as Markdown only when it was NOT already
            # streamed token-by-token.  Currently this applies exclusively to
            # finish_task summaries, which arrive as a tool-argument string rather
            # than as text-stream deltas and therefore need explicit rendering.
            if not outcome.was_streamed:
                console.print(Markdown(outcome.response))

            if outcome.reason == "needs_input":
                # AI paused mid-task — show its question, then loop back to
                # collect the answer without asking feedback or resetting state.
                console.print(Panel(
                    outcome.question,
                    title="[yellow]Agent needs clarification[/yellow]",
                    border_style="yellow",
                ))
                is_continuation = True
                # pending_input stays None → top of loop will Prompt.ask()

            elif outcome.reason == "circuit_breaker":
                # Agent made MAX_AUTONOMOUS_STEPS tool calls without completing
                # the task or asking for input — it is stuck in a loop.
                # Clear short-term history so the next task starts clean.
                console.print(Panel(
                    f"Circuit Breaker Triggered: AI stuck in a loop.\n\n"
                    f"The agent executed {MAX_AUTONOMOUS_STEPS} consecutive tool calls "
                    f"without calling finish_task or request_input.\n"
                    f"Session history has been cleared. Please describe what to do next.",
                    title="[bold red]Circuit Breaker[/bold red]",
                    border_style="red",
                ))
                agent.reset()
                # is_continuation=False, pending_input=None → awaits fresh input

            else:
                # "done" or "limit_reached" — task complete.
                console.print(f"[dim]({agent.get_history_length()} exchanges this session)[/dim]")
                await ask_feedback(agent)
                # is_continuation=False, pending_input=None → asks for next task

        except (KeyboardInterrupt, asyncio.CancelledError):
            console.print("\n[dim]Interrupted.[/dim]")
            is_continuation = False
            pending_input   = None
        except anthropic.AuthenticationError:
            console.print("[bold red]Authentication failed.[/bold red] Check your ANTHROPIC_API_KEY in .env")
            is_continuation = False
            pending_input   = None
        except anthropic.RateLimitError:
            console.print("[bold red]Rate limit exhausted after all retries.[/bold red] Wait a moment and try again.")
            is_continuation = False
            pending_input   = None
        except anthropic.InternalServerError as e:
            console.print(f"[bold red]Anthropic server error ({e.status_code}) after all retries.[/bold red] Try again shortly.")
            is_continuation = False
            pending_input   = None
        except anthropic.APIConnectionError:
            console.print("[bold red]Connection failed after all retries.[/bold red] Check your internet connection.")
            is_continuation = False
            pending_input   = None
        except Exception as e:
            console.print(f"[bold red]Unexpected error:[/bold red] {e}")
            is_continuation = False
            pending_input   = None


if __name__ == "__main__":
    asyncio.run(main())
