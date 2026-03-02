"""
Tools available to the AI agent.
Each tool is a function the agent can call autonomously.
Add new tools here as the AI grows.

Security model
--------------
- read_file  : sandboxed to PROJECT_ROOT — cannot escape the my_ai/ folder
- run_code   : always asks human (y/n) before executing — human-in-the-loop
- list_files : sandboxed to PROJECT_ROOT (same as read_file)
"""

import subprocess
import os

# ── Sandbox root ───────────────────────────────────────────────────────────────
# All file-access tools are locked to this directory and its children.
PROJECT_ROOT = os.path.realpath(
    os.path.join(os.path.dirname(__file__), "..")  # agent/ -> my_ai/
)


# ── Sandbox helper ─────────────────────────────────────────────────────────────

def _safe_path(raw_path: str) -> str | None:
    """
    Resolve the path and verify it is inside PROJECT_ROOT.
    Returns the resolved absolute path if safe, None otherwise.
    """
    resolved = os.path.realpath(os.path.abspath(raw_path))
    if resolved.startswith(PROJECT_ROOT + os.sep) or resolved == PROJECT_ROOT:
        return resolved
    return None


# ── Human-in-the-loop confirmation ────────────────────────────────────────────

def _confirm_execution(code: str, language: str) -> bool:
    """
    Print the code to be executed and ask the user for explicit approval.
    Returns True only if the user types 'y' or 'yes'.
    """
    separator = "─" * 60
    print(f"\n[TOOL] run_code wants to execute the following {language} code:")
    print(separator)
    print(code)
    print(separator)
    try:
        answer = input("Allow execution? [y/N]: ").strip().lower()
    except (KeyboardInterrupt, EOFError):
        print("\n[TOOL] Execution cancelled.")
        return False
    return answer in ("y", "yes")


# ── Tools ──────────────────────────────────────────────────────────────────────

def run_code(code: str, language: str = "python") -> dict:
    """
    Execute a code snippet and return stdout/stderr.

    Security layers:
    1. Human-in-the-loop: user must approve before anything runs.
    2. Timeout: hard-killed after 10 seconds.
    3. Only Python is supported for now.
    """
    if language.lower() != "python":
        return {"success": False, "output": f"Language '{language}' not yet supported."}

    if not _confirm_execution(code, language):
        return {"success": False, "output": "Execution denied by user."}

    try:
        result = subprocess.run(
            ["python", "-c", code],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return {
            "success": result.returncode == 0,
            "output": result.stdout or result.stderr,
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "output": "Execution timed out (10s limit). The process was killed."}
    except Exception as e:
        return {"success": False, "output": str(e)}


def read_file(path: str) -> dict:
    """
    Read a local file and return its content.

    Security layer: path must resolve to inside PROJECT_ROOT (my_ai/).
    Symlinks, .. traversal, and absolute paths outside the project are blocked.
    """
    safe = _safe_path(path)
    if safe is None:
        return {
            "success": False,
            "content": (
                f"Access denied: '{path}' is outside the project directory. "
                f"Only paths inside '{PROJECT_ROOT}' are allowed."
            ),
        }

    try:
        with open(safe, "r", encoding="utf-8") as f:
            content = f.read()
        return {"success": True, "content": content}
    except FileNotFoundError:
        return {"success": False, "content": f"File not found: {safe}"}
    except Exception as e:
        return {"success": False, "content": str(e)}


def list_files(directory: str = ".") -> dict:
    """
    List files in a directory.

    Security layer: directory must resolve to inside PROJECT_ROOT (my_ai/).
    """
    safe = _safe_path(directory)
    if safe is None:
        return {
            "success": False,
            "files": [],
            "error": (
                f"Access denied: '{directory}' is outside the project directory. "
                f"Only paths inside '{PROJECT_ROOT}' are allowed."
            ),
        }

    try:
        files = []
        for entry in os.scandir(safe):
            files.append({
                "name": entry.name,
                "type": "dir" if entry.is_dir() else "file",
            })
        return {"success": True, "files": files}
    except Exception as e:
        return {"success": False, "files": [], "error": str(e)}


# Registry: maps tool names to functions (used later for autonomous tool calling)
TOOLS = {
    "run_code": run_code,
    "read_file": read_file,
    "list_files": list_files,
}
