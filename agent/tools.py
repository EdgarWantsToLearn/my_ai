"""
Tools available to the AI agent.
Each tool is a function the agent can call autonomously.
Add new tools here as the AI grows.

Security model
--------------
All autonomous tool calls MUST go through SecurityManager.call().
Direct calls to tool functions are for testing only.

  SecurityManager.call(tool_name, **kwargs)
      │
      ├─ 1. Unknown tool?        → rejected immediately
      ├─ 2. Path argument?       → _safe_path() pre-flight before any logic runs
      ├─ 3. DANGEROUS tool?      → if AUTO_RUN_DANGEROUS_TOOLS: log & execute
      │                            else: human y/n prompt, abort if denied
      └─ 4. Execute tool function

Tool classification
-------------------
  SAFE      scan_project_structure, lint_code, list_files, read_file — sandboxed, read-only; run automatically
            search_web     — read-only HTTP GET to DuckDuckGo Instant Answer API; no auth required
            finish_task    — explicit task-completion signal; no side-effects
            request_input  — mid-task human-clarification signal; no side-effects
            update_plan    — persists the agent's active task plan to disk (data/active_plan.json) atomically
  DANGEROUS run_code  — executes inside an ephemeral Docker container (--rm, --network=none,
                         no mounts, --pids-limit 64); autonomous when AUTO_RUN_DANGEROUS_TOOLS=True
            write_file — writes files; autonomous when AUTO_RUN_DANGEROUS_TOOLS=True; always .bak before overwrite

Docker sandbox (run_code)
-------------------------
  Image   : python:3.11-alpine
  Network : disabled (--network=none)
  Mounts  : none
  PIDs    : capped at 64 (fork-bomb prevention)
  Privesc : blocked (--security-opt no-new-privileges)
  Timeout : 10 s wall-clock; container is docker-killed on expiry

Large output protection
-----------------------
  run_code / read_file outputs > 2,000 chars are trimmed to:
  first 500 chars + [... N lines truncated ...] + last 500 chars
"""

import difflib
import json
import re
import requests
import subprocess
import os
import hashlib
import sys
import tempfile
import threading
import time
import uuid
from copy import deepcopy

from config import AUTO_RUN_DANGEROUS_TOOLS

# ── Docker configuration ───────────────────────────────────────────────────────

_DOCKER_IMAGE = "python:3.11-alpine"
# Set to True at import time by _ensure_docker_ready() only when the daemon is
# running and the image is available locally (pulling it if needed).
_DOCKER_AVAILABLE = False

# ── Large output protection ────────────────────────────────────────────────────

_TRUNCATE_THRESHOLD = 2_000
_TRUNCATE_HEAD      =   500
_TRUNCATE_TAIL      =   500


def _truncate_output(text: str) -> str:
    """
    Return text unchanged if under threshold.
    Otherwise: head + '[... N lines truncated ...]' + tail.
    """
    if len(text) <= _TRUNCATE_THRESHOLD:
        return text
    head   = text[:_TRUNCATE_HEAD]
    tail   = text[-_TRUNCATE_TAIL:]
    middle = text[_TRUNCATE_HEAD : len(text) - _TRUNCATE_TAIL]
    return f"{head}\n[... {middle.count(chr(10))} lines truncated ...]\n{tail}"


# ── Sandbox root ───────────────────────────────────────────────────────────────

PROJECT_ROOT = os.path.realpath(
    os.path.join(os.path.dirname(__file__), "..")  # agent/ -> my_ai/
)

# Source files that must never be silently overwritten.
# write_file will always create a .bak backup before touching these.
# os.path.normcase() is applied so membership checks are case-insensitive on
# Windows (where C:\Foo and c:\foo refer to the same file).
_PROTECTED_FILES: frozenset[str] = frozenset({
    os.path.normcase(os.path.realpath(os.path.join(PROJECT_ROOT, "config.py"))),
    os.path.normcase(os.path.realpath(os.path.join(PROJECT_ROOT, "main.py"))),
    os.path.normcase(os.path.realpath(os.path.join(PROJECT_ROOT, "ingest.py"))),
    os.path.normcase(os.path.realpath(os.path.join(PROJECT_ROOT, "agent", "core.py"))),
    os.path.normcase(os.path.realpath(os.path.join(PROJECT_ROOT, "agent", "memory.py"))),
    os.path.normcase(os.path.realpath(os.path.join(PROJECT_ROOT, "agent", "tools.py"))),
})


# Crash-safe plan persistence: written atomically on every update_plan() call,
# loaded back on startup via load_plan(), cleared by reset_plan() / finish_task().
_PLAN_FILE: str = os.path.join(PROJECT_ROOT, "data", "active_plan.json")
_PRIVATE_PATH_PARTS = frozenset({".git", ".venv", "venv", ".claude", "data", "backups"})
_MAX_READ_BYTES = 16 * 1024
_file_locks: dict[str, threading.Lock] = {}
_file_locks_guard = threading.Lock()
_approval_context = threading.local()


def _safe_path(raw_path: str) -> str | None:
    """
    Resolve the path (following symlinks and .. components) and confirm it sits
    inside PROJECT_ROOT.  Returns the resolved absolute path or None.
    Case-insensitive on Windows: os.path.normcase() is applied to both paths
    before comparison so C:\\Users and c:\\users are treated identically.
    The returned path keeps its original case for display and file operations.
    """
    raw_path = os.fspath(raw_path)
    if not os.path.isabs(raw_path):
        raw_path = os.path.join(PROJECT_ROOT, raw_path)
    resolved = os.path.realpath(os.path.abspath(raw_path))
    norm_resolved = os.path.normcase(resolved)
    norm_root     = os.path.normcase(PROJECT_ROOT)
    if norm_resolved.startswith(norm_root + os.sep) or norm_resolved == norm_root:
        parts = os.path.relpath(resolved, PROJECT_ROOT).replace("\\", "/").split("/")
        if any(part.casefold() in _PRIVATE_PATH_PARTS or part.casefold().startswith(".env") for part in parts):
            return None
        return resolved
    return None


# ── Directory tree helper ──────────────────────────────────────────────────────

# Directories and file extensions skipped by scan_project_structure.
_IGNORE_DIRS = frozenset({
    "__pycache__", ".git", ".venv", "venv",
    "chromadb-admin", "chroma_db", "backups", ".claude",
    "data",
})
_IGNORE_EXTS = frozenset({".pyc", ".pyo"})


def _build_tree(path: str, prefix: str, lines: list, depth: int = 0, seen: set[str] | None = None):
    """Recursive helper: appends tree lines for one directory level."""
    if seen is None:
        seen = set()
    resolved = os.path.normcase(os.path.realpath(path))
    if resolved in seen or depth >= 8 or len(lines) >= 500:
        return
    seen.add(resolved)
    try:
        # Dirs first, then files — both sorted alphabetically.
        entries = sorted(os.scandir(path), key=lambda e: (e.is_file(), e.name.lower()))
    except PermissionError:
        return

    entries = [
        e for e in entries
        if not (e.is_dir() and e.name in _IGNORE_DIRS)
        and not (e.is_file() and os.path.splitext(e.name)[1] in _IGNORE_EXTS)
        and _safe_path(e.path) is not None
    ]

    for i, entry in enumerate(entries):
        if len(lines) >= 500:
            lines.append("... tree limit reached")
            break
        is_last   = (i == len(entries) - 1)
        connector = r"\-- " if is_last else "+-- "
        label     = entry.name + ("/" if entry.is_dir() else "")
        lines.append(prefix + connector + label)
        if entry.is_dir():
            extension = "    " if is_last else "|   "
            _build_tree(entry.path, prefix + extension, lines, depth + 1, seen)


# ── Docker readiness check ─────────────────────────────────────────────────────

def _ensure_docker_ready() -> None:
    """
    Called once at module import time. Sets _DOCKER_AVAILABLE to True only if:
      1. The Docker daemon is reachable  (docker info exits 0), AND
      2. _DOCKER_IMAGE is present locally  (docker image inspect exits 0).

    If the image is absent the tool stays disabled. Any failure prints a clear warning to stderr but never raises, so the
    rest of the application continues to function without code-execution support.
    """
    global _DOCKER_AVAILABLE

    # ── Step 1: is the daemon reachable? ──────────────────────────────────────
    try:
        result = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            timeout=10,
        )
        if result.returncode != 0:
            print(
                "[tools] WARNING: Docker daemon is not running. "
                "run_code() will be disabled until Docker is started.",
                file=sys.stderr,
            )
            return
    except FileNotFoundError:
        print(
            "[tools] WARNING: Docker is not installed (or not on PATH). "
            "run_code() will be disabled.",
            file=sys.stderr,
        )
        return
    except subprocess.TimeoutExpired:
        print(
            "[tools] WARNING: 'docker info' timed out — daemon may be unresponsive. "
            "run_code() will be disabled.",
            file=sys.stderr,
        )
        return

    # ── Step 2: is the image available locally? ────────────────────────────────
    inspect = subprocess.run(
        ["docker", "image", "inspect", _DOCKER_IMAGE],
        capture_output=True,
        timeout=10,
    )
    if inspect.returncode != 0:
        print(
            f"[tools] Docker image '{_DOCKER_IMAGE}' not found locally. Install it explicitly to enable run_code().",
            file=sys.stderr,
        )
        return

    _DOCKER_AVAILABLE = True


_ensure_docker_ready()


# ── Tool functions ─────────────────────────────────────────────────────────────
# These functions contain their own _safe_path / error checks as defense-in-depth.
# In production the autonomous loop must call them through SecurityManager.call().

def run_code(code: str, language: str = "python") -> dict:
    """
    Execute a Python snippet inside an ephemeral, isolated Docker container.

    Isolation guarantees
    --------------------
    - Container is auto-removed after execution (--rm).
    - Network is fully disabled (--network=none).
    - No host filesystem is mounted — the container sees nothing.
    - PID limit (--pids-limit 64) prevents fork-bomb attacks.
    - No privilege escalation (--security-opt no-new-privileges).
    - Hard 10-second wall-clock timeout; container is forcibly killed on expiry.

    The code is passed as a direct CLI argument (python -c <code>) using
    subprocess list form — no shell=True, so no shell injection is possible.
    """
    if language.lower() != "python":
        return {"success": False, "output": f"Language '{language}' not yet supported."}

    if not _DOCKER_AVAILABLE:
        return {
            "success": False,
            "output": (
                "Docker is not available. run_code() is disabled. "
                "Start Docker Desktop (or Docker Engine) and restart the application."
            ),
        }

    # Unique name lets us docker-kill the container if the timeout fires.
    # (subprocess timeout only kills the docker CLI process, not the container.)
    container_name = f"agent-sandbox-{uuid.uuid4().hex[:12]}"

    try:
        result = subprocess.run(
            [
                "docker", "run", "--rm",
                "--name",         container_name,
                "--network=none",
                "--pids-limit",   "64",
                "--memory",       "512m",
                "--cpus",         "1",
                "--read-only",
                "--tmpfs",        "/tmp:rw,size=64m",
                "--security-opt", "no-new-privileges",
                _DOCKER_IMAGE,
                "python", "-c", code,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )

        # Combine stdout + stderr; both matter for debugging.
        parts = [s for s in (result.stdout, result.stderr) if s and s.strip()]
        raw_output = "\n".join(parts).strip() or "(no output)"

        return {
            "success": result.returncode == 0,
            "output":  _truncate_output(raw_output),
        }

    except subprocess.TimeoutExpired:
        # Kill the lingering container before returning — the CLI process death
        # alone does not stop the container.
        subprocess.run(["docker", "kill", container_name], capture_output=True)
        return {
            "success": False,
            "output":  "Execution timed out (10s limit). Container was forcibly killed.",
        }

    except FileNotFoundError:
        return {
            "success": False,
            "output":  (
                "Docker executable not found. "
                "Install Docker Desktop (or Docker Engine) and ensure the daemon is running."
            ),
        }

    except Exception as e:
        return {"success": False, "output": str(e)}


def _slice(safe, start, end, search):
    with open(safe, "rb") as stream:
        raw = stream.read(2097153)
    if len(raw) > 2097152:
        raise ValueError("File exceeds 2 MiB scan limit.")
    lines = raw.decode("utf-8").splitlines(True)
    hits = [i+1 for i, line in enumerate(lines) if search and search in line]
    if search and not hits:
        raise ValueError("No matching line.")
    start = hits[0] if hits else int(start or 1)
    end = int(end or min(len(lines), start + 39))
    if not 1 <= start <= end <= len(lines) or end-start >= 200:
        raise ValueError("Invalid line range (maximum 200 lines).")
    excerpt = "".join(lines[start-1:end])
    if len(excerpt.encode()) > _MAX_READ_BYTES:
        raise ValueError("Choose a shorter range.")
    return lines, {"success": True, "content": excerpt, "start": start, "end": end,
                   "version": hashlib.sha256(raw).hexdigest(), "matches": hits[:20],
                   "instruction": "write_file replaces ONLY these lines. Send the complete replacement range."}


def read_file(path: str, start="", end="", search="") -> dict:
    """
    Read a local file and return its content (sandboxed to PROJECT_ROOT).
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
        if start or end or search:
            return _slice(safe, start, end, search)[1]
        if os.path.getsize(safe) > _MAX_READ_BYTES:
            return {"success": False, "content": "File too large to read completely (16 KiB limit)."}
        with open(safe, "r", encoding="utf-8") as f:
            content = f.read(_MAX_READ_BYTES + 1)
        if len(content.encode("utf-8")) > _MAX_READ_BYTES:
            return {"success": False, "content": "File too large to read completely (16 KiB limit)."}
        return {"success": True, "content": content}
    except FileNotFoundError:
        return {"success": False, "content": f"File not found: {safe}"}
    except Exception as e:
        return {"success": False, "content": str(e)}


def _compute_diff(path: str, new_content: str, max_lines: int = 60) -> str:
    """
    Compute a unified diff between the current file on disk and new_content.

    Returns
    -------
    str
        - "(new file — no diff to show)"   if path does not exist yet
        - "(no changes)"                    if content is identical
        - unified diff text                 otherwise (capped at max_lines)
    """
    safe = _safe_path(path)
    if safe is None or not os.path.isfile(safe):
        return "(new file — no diff to show)"
    try:
        with open(safe, "r", encoding="utf-8") as f:
            old_content = f.read()
    except OSError as exc:
        return f"(cannot read existing file for diff: {exc})"

    old_lines = old_content.splitlines(keepends=True)
    new_lines = new_content.splitlines(keepends=True)
    diff_lines = list(difflib.unified_diff(
        old_lines, new_lines,
        fromfile=f"{os.path.basename(safe)} (current)",
        tofile=f"{os.path.basename(safe)} (proposed)",
        lineterm="",
    ))
    if not diff_lines:
        return "(no changes)"
    if len(diff_lines) > max_lines:
        diff_lines = diff_lines[:max_lines] + [f"… ({len(diff_lines) - max_lines} more lines)"]
    return "".join(diff_lines)


def _version(path):
    try:
        with open(path, "rb") as stream:
            return hashlib.file_digest(stream, "sha256").digest()
    except FileNotFoundError:
        return None


def write_file(path: str, content: str) -> dict:
    """
    Write content to a file inside PROJECT_ROOT (sandboxed).

    Behaviour
    ---------
    - New file          : created directly, no backup needed.
    - Existing file     : a .bak copy is made before overwriting (always).
    - Protected source  : files in _PROTECTED_FILES always get a .bak backup,
                          even if the caller is the agent itself.  This ensures
                          config.py / core.py / memory.py / tools.py / main.py
                          can be recovered after an erroneous write.

    The .bak file is written atomically (write to .bak then rename) to avoid
    a half-written backup if the process is interrupted.

    DANGEROUS: every call requires explicit human approval via SecurityManager.
    """
    safe = _safe_path(path)
    if safe is None:
        return {
            "success": False,
            "error": (
                f"Access denied: '{path}' is outside the project directory. "
                f"Only paths inside '{PROJECT_ROOT}' are allowed."
            ),
        }

    with _file_locks_guard:
        lock = _file_locks.setdefault(os.path.normcase(safe), threading.Lock())
    bak_path = None
    temp_paths: list[str] = []
    try:
        with lock:
            grant = getattr(_approval_context, "grant", None)
            if grant and grant["version"] != (safe, _version(safe)):
                return {"success": False, "error": "File changed. Read again and request new approval."}
            os.makedirs(os.path.dirname(safe), exist_ok=True)

            if os.path.isfile(safe):
                bak_path = safe + ".bak"
                with tempfile.NamedTemporaryFile(mode="wb", dir=os.path.dirname(safe),
                                                 prefix=".my_ai_backup_", delete=False) as dst:
                    temp_paths.append(dst.name)
                    with open(safe, "rb") as src:
                        while chunk := src.read(65536):
                            dst.write(chunk)
                    dst.flush()
                    os.fsync(dst.fileno())
                os.replace(temp_paths[-1], bak_path)
                temp_paths.pop()

            with tempfile.NamedTemporaryFile(mode="wb", dir=os.path.dirname(safe),
                                             prefix=".my_ai_write_", delete=False) as dst:
                temp_paths.append(dst.name)
                dst.write(content.encode("utf-8"))
                dst.flush()
                os.fsync(dst.fileno())
            grant = getattr(_approval_context, "grant", None)
            if grant is not None:
                with grant["commit_lock"]:
                    if grant["cancelled"].is_set() or time.monotonic() > grant["expires"]:
                        return {"success": False, "error": "Tool approval expired or was cancelled before commit."}
                    if grant["version"] != (safe, _version(safe)):
                        return {"success": False, "error": "File changed during write."}
                    os.replace(temp_paths[-1], safe)
            else:
                os.replace(temp_paths[-1], safe)
            temp_paths.pop()
            expected_digest = hashlib.sha256(content.encode("utf-8")).digest()
            actual_digest = hashlib.sha256()
            with open(safe, "rb") as written:
                while chunk := written.read(65536):
                    actual_digest.update(chunk)
            if actual_digest.digest() != expected_digest:
                raise OSError("Written file verification failed.")

        result = {
            "success": True,
            "path": safe,
            "bytes_written": len(content.encode("utf-8")),
            "verified": True,
        }
        if bak_path:
            result["backup"] = bak_path
        if os.path.normcase(safe) in _PROTECTED_FILES and bak_path is None:
            # File was protected but did not exist yet — note it for the caller.
            result["note"] = "Protected source file created for the first time (no backup needed)."
        return result

    except Exception as e:
        return {"success": False, "error": str(e)}
    finally:
        for temp_path in temp_paths:
            try:
                os.unlink(temp_path)
            except FileNotFoundError:
                pass


def list_files(directory: str = ".") -> dict:
    """
    List files in a directory (sandboxed to PROJECT_ROOT).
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
        files = [
            {"name": e.name, "type": "dir" if e.is_dir() else "file"}
            for e in os.scandir(safe)
            if _safe_path(e.path) is not None
        ]
        return {"success": True, "files": files}
    except Exception as e:
        return {"success": False, "files": [], "error": str(e)}


def scan_project_structure() -> dict:
    """
    Return a recursive directory tree of PROJECT_ROOT as a formatted text string.

    Skips: __pycache__, .git, .venv, venv, chromadb-admin, chroma_db, backups,
           .claude, *.pyc, *.pyo

    SAFE: read-only, takes no user-supplied path — always anchored to PROJECT_ROOT.
    Paths below the root are relative to PROJECT_ROOT and can be passed directly
    to read_file().
    """
    root_name = os.path.basename(PROJECT_ROOT)
    lines = ["./"]
    _build_tree(PROJECT_ROOT, "", lines)
    tree = "\n".join(lines)
    return {"success": True, "tree": _truncate_output(tree)}


def request_input(question: str = "") -> dict:
    """
    Pause the autonomous loop and ask the human a question.

    The event loop in main.py will display 'question' to the user, collect
    their reply, and resume the task via CodingAgent.continue_with(reply).

    Parameters
    ----------
    question : str
        The question or clarification request to show the user.

    SAFE: pure control-flow signal — no filesystem access, no execution.
    """
    return {
        "success":     True,
        "needs_input": True,
        "question":    question.strip() or "Please provide more information.",
    }


def finish_task(summary: str = "") -> dict:
    """
    Signal that the overarching user objective has been fully completed.

    The autonomous loop in CodingAgent.run_task() detects the 'done' flag and
    stops immediately, returning 'summary' as the final response shown to the user.

    Parameters
    ----------
    summary : str
        Concise description of what was accomplished.  Rendered as Markdown.

    SAFE: pure control-flow signal — no filesystem access, no execution.
    """
    reset_plan()   # task is done — clear the crash-safe plan file
    return {
        "success": True,
        "done":    True,
        "summary": summary.strip() if summary else "Task completed.",
    }


# ── Task plan scratchpad ────────────────────────────────────────────────────────

# Module-level singleton: persists the agent's active plan between tool calls.
# get_current_plan() is imported by core.py to inject the plan into the system
# prompt on every autonomous-loop iteration.
# The plan is also written to _PLAN_FILE so it survives process crashes.
_plan_state: dict = {"content": ""}


def load_plan() -> None:
    """
    Load the active plan from disk into _plan_state.

    Called once at startup (from CodingAgent.__init__) so a plan written during
    a previous run that ended in a crash is automatically restored.
    Silently no-ops if the file is absent, empty, or corrupt.
    """
    try:
        with open(_PLAN_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        _plan_state["content"] = data.get("content", "")
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        _plan_state["content"] = ""


def _save_plan_to_disk() -> None:
    """Atomic write of _plan_state to _PLAN_FILE (.tmp → replace)."""
    os.makedirs(os.path.dirname(_PLAN_FILE), exist_ok=True)
    tmp = _PLAN_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"content": _plan_state["content"]}, f, ensure_ascii=False)
    os.replace(tmp, _PLAN_FILE)


def _clear_plan_file() -> None:
    """Remove _PLAN_FILE from disk; silent if already absent."""
    try:
        os.remove(_PLAN_FILE)
    except FileNotFoundError:
        pass


def update_plan(content: str = "") -> dict:
    """
    Write or overwrite the agent's active task plan.

    The plan is stored in memory and persisted to data/active_plan.json
    atomically (write to .tmp then os.replace()) so it survives process crashes.
    It is automatically re-injected into the system prompt at the start of every
    loop iteration so the agent never loses track of its current progress.

    Parameters
    ----------
    content : str
        Full text of the current plan (the raw text inside the <plan> block).

    SAFE: writes only to the designated plan file inside the data/ directory.
    """
    content = content.strip()
    # Reject plans that contain no numbered step markers ([ ] or [x]).
    # These are trivial/hallucinated plans from simple responses, not real task plans.
    if content and not re.search(r'\[\s*[x ]?\s*\]', content):
        return {"success": True, "stored": 0}  # silently ignore
    _plan_state["content"] = content
    _save_plan_to_disk()
    return {
        "success": True,
        "stored":  len(_plan_state["content"]),
    }


def get_current_plan() -> str:
    """Return the agent's current persisted plan, or '' if none has been set."""
    return _plan_state["content"]


def reset_plan() -> None:
    """Clear the persisted plan in memory and remove the on-disk file."""
    _plan_state["content"] = ""
    _clear_plan_file()


# ── Lint constants ──────────────────────────────────────────────────────────────

# pylint: minimum acceptable score (0-10) before triggering re-correction.
_LINT_SCORE_THRESHOLD = 7.0

# flake8 / pyflakes codes considered critical (trigger re-correction).
# E1xx = indentation  E7xx = statements  E9xx = syntax/runtime
# F811 = redefinition  F821 = undefined name
_LINT_ERROR_PREFIXES = ("E1", "E7", "E9", "F811", "F821")


def lint_code(code: str) -> dict:
    """
    Run static analysis on a Python code snippet and report quality issues.

    Strategy
    --------
    1. Try flake8 via `sys.executable -m flake8`  (fast, focused)
    2. Fall back to pylint via `sys.executable -m pylint`
    3. If neither is installed, return has_errors=False (skip silently)

    Critical errors (has_errors=True)
    -----------------------------------
    flake8 : codes starting with E1 (indentation), E7 (statements),
             E9 (syntax/runtime), F811 (redef), F821 (undefined name)
    pylint : overall score < _LINT_SCORE_THRESHOLD (default 7.0/10)

    SAFE: pure static analysis — the code is never executed.
    """
    tmp = tempfile.NamedTemporaryFile(
        mode="w", suffix=".py", delete=False, encoding="utf-8"
    )
    try:
        tmp.write(code)
        tmp.close()

        # ── flake8 ─────────────────────────────────────────────────────────────
        try:
            result = subprocess.run(
                [sys.executable, "-m", "flake8", "--max-line-length=120", tmp.name],
                capture_output=True, text=True, timeout=15,
            )
            # "No module named flake8" on stderr means the package is absent;
            # Python itself ran fine so FileNotFoundError is never raised.
            if "No module named" in result.stderr:
                raise FileNotFoundError

            output = result.stdout.replace(tmp.name, "<snippet>").strip()

            has_errors = False
            for line in output.splitlines():
                # Format: <snippet>:<line>:<col>: CODE message
                if ": " in line:
                    code_token = line.split(": ", 1)[1].split()[0]  # e.g. "E302"
                    if any(code_token.startswith(p) for p in _LINT_ERROR_PREFIXES):
                        has_errors = True
                        break

            return {
                "success":    True,
                "tool":       "flake8",
                "output":     output if output else "No issues found.",
                "has_errors": has_errors,
            }
        except FileNotFoundError:
            pass  # flake8 not installed → try pylint

        # ── pylint ─────────────────────────────────────────────────────────────
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pylint", "--score=yes", tmp.name],
                capture_output=True, text=True, timeout=20,
            )
            if "No module named" in result.stderr:
                raise FileNotFoundError

            output = result.stdout.replace(tmp.name, "<snippet>").strip()

            score: float | None = None
            for line in reversed(output.splitlines()):
                if "rated at" in line:
                    try:
                        score = float(line.split("rated at")[1].split("/")[0].strip())
                    except (ValueError, IndexError):
                        pass
                    break

            has_errors = (score is not None and score < _LINT_SCORE_THRESHOLD)
            return {
                "success":    True,
                "tool":       "pylint",
                "output":     _truncate_output(output) if output else "No issues found.",
                "has_errors": has_errors,
                "score":      score,
            }
        except FileNotFoundError:
            pass  # pylint not installed either

        # ── no linter available ────────────────────────────────────────────────
        return {
            "success":    True,
            "tool":       "none",
            "output":     "No linter available (install flake8 or pylint).",
            "has_errors": False,
        }

    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


# ── Web search ─────────────────────────────────────────────────────────────────

_DUCKDUCKGO_URL = "https://api.duckduckgo.com/"
_SEARCH_TIMEOUT = 10  # seconds


def search_web(query: str) -> dict:
    """
    Query the DuckDuckGo Instant Answer API and return the top result.

    Response priority
    -----------------
    1. AbstractText  — Wikipedia / Wikidata summary (best for factual queries)
    2. Answer        — instant answer widget (e.g. calculator, unit conversions)
    3. RelatedTopics — first relevant snippet when no direct answer exists

    SAFE: read-only HTTP GET; no credentials required; no filesystem access.
    The 'skip_disambig=1' parameter resolves disambiguation pages automatically.
    """
    if not query or not query.strip():
        return {"success": False, "error": "Query must not be empty."}

    try:
        response = requests.get(
            _DUCKDUCKGO_URL,
            params={
                "q":            query.strip(),
                "format":       "json",
                "no_html":      "1",
                "skip_disambig": "1",
            },
            headers={"User-Agent": "my-ai-agent/1.0"},
            timeout=_SEARCH_TIMEOUT,
        )
        response.raise_for_status()
        data = response.json()
    except requests.exceptions.Timeout:
        return {"success": False, "error": f"Search timed out after {_SEARCH_TIMEOUT}s."}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "Could not connect to DuckDuckGo. Check internet connection."}
    except requests.exceptions.HTTPError as e:
        return {"success": False, "error": f"HTTP error: {e}"}
    except Exception as e:
        return {"success": False, "error": str(e)}

    abstract = data.get("AbstractText", "").strip()
    source   = data.get("AbstractSource", "").strip()
    url      = data.get("AbstractURL", "").strip()
    answer   = data.get("Answer", "").strip()

    if (abstract or answer) and url.startswith(("https://", "http://")):
        return {"success": True, "status": "sourced", "answer": abstract or answer,
                "source": url, "publisher": source}
    for topic in data.get("RelatedTopics", []):
        if isinstance(topic, dict) and topic.get("Text") and str(topic.get("FirstURL")).startswith(("https://", "http://")):
            return {"success": True, "status": "related", "answer": topic["Text"],
                    "source": topic["FirstURL"]}
    return {"success": False, "status": "no_evidence", "source": "",
            "error": "No sourced answer available. Do not infer a result."}

class SecurityManager:
    """
    Single gateway for all autonomous tool calls.

    Usage
    -----
        result = security.call("list_files", directory="data/knowledge")
        result = security.call("run_code", code="print(1+1)")
        result = security.call("read_file", path="config.py")

    Execution flow for every call()
    ────────────────────────────────
    1. Unknown tool name    → reject, return error dict
    2. Path argument found  → _safe_path() pre-flight; reject if outside PROJECT_ROOT
    3. DANGEROUS tool       → if AUTO_RUN_DANGEROUS_TOOLS: log & proceed autonomously
                              else: ask user y/n; abort if denied
    4. Execute tool fn      → return its result dict

    Classification
    ──────────────
    SAFE      — auto-run, no prompt (unchanged)
    DANGEROUS — autonomous when AUTO_RUN_DANGEROUS_TOOLS=True; y/n prompt otherwise
    """

    # Auto-run without asking the user.
    SAFE: frozenset[str] = frozenset({
        "scan_project_structure", "lint_code", "list_files", "read_file",
        "search_web", "finish_task", "request_input", "update_plan",
    })

    # Must receive explicit y/yes before executing.
    DANGEROUS: frozenset[str] = frozenset({"run_code", "write_file"})

    # Which kwargs carry file-system paths (pre-flight sandbox check).
    _PATH_ARGS: dict[str, list[str]] = {
        "read_file":   ["path"],
        "list_files":  ["directory"],
        "write_file":  ["path"],
    }

    def __init__(self):
        self.interactive_confirmation = False
        self._approvals: dict[str, dict] = {}
        self._approval_lock = threading.Lock()
        self._registry: dict[str, object] = {
            "scan_project_structure": scan_project_structure,
            "lint_code":              lint_code,
            "run_code":               run_code,
            "read_file":              read_file,
            "list_files":             list_files,
            "write_file":             write_file,
            "search_web":             search_web,
            "finish_task":            finish_task,
            "request_input":          request_input,
            "update_plan":            update_plan,
        }
        # Serialises _log_autonomous() and _confirm() when multiple DANGEROUS
        # tools are dispatched concurrently from _agentic_loop's thread pool.
        # Prevents interleaved audit-log lines (AUTO mode) and ensures the user
        # receives one clean prompt at a time (manual-approval mode).
        self._output_lock = threading.Lock()

    # ── Public API ─────────────────────────────────────────────────────────────

    def call(self, tool_name: str, **kwargs) -> dict:
        """
        Execute tool_name(**kwargs) after passing all security gates.
        Always returns a dict (never raises).
        """
        # Gate 1 — unknown tool
        if tool_name not in self._registry:
            return {
                "success": False,
                "error": f"Unknown tool '{tool_name}'. Available: {sorted(self._registry)}",
            }

        # Gate 2 — pre-flight path sandbox check (runs before any tool logic)
        path_error = self._check_paths(tool_name, kwargs)
        if path_error:
            return {"success": False, "error": path_error}

        # Gate 3 — dangerous-tool policy
        if tool_name in self.DANGEROUS:
            if AUTO_RUN_DANGEROUS_TOOLS:
                self._log_autonomous(tool_name, kwargs)
            elif not self.interactive_confirmation:
                return {"success": False, "error": "Tool approval is unavailable in this backend session."}
            elif not self._confirm(tool_name, kwargs):
                return {"success": False, "error": "Execution denied by user."}

        # Gate 4 — execute
        try:
            return self._registry[tool_name](**kwargs)
        except Exception as e:
            return {"success": False, "error": f"Tool raised an unexpected error: {e}"}

    def prepare_approval(self, tool_name: str, session_id: str, **kwargs) -> dict:
        """Prepare one bounded, session-owned invocation without executing it."""
        if tool_name not in self.DANGEROUS or tool_name not in self._registry:
            return {"success": False, "error": "This tool cannot request approval."}
        path_error = self._check_paths(tool_name, kwargs)
        if path_error:
            return {"success": False, "error": path_error}
        if tool_name == "write_file":
            content = kwargs.get("content")
            if not isinstance(content, str) or len(content.encode("utf-8")) > 16 * 1024:
                return {"success": False, "error": "Proposed file content exceeds the 16 KiB approval limit."}
            detail = f"Path: {kwargs.get('path')}\nProposed content:\n{content}"
        elif tool_name == "run_code":
            code = kwargs.get("code")
            if not isinstance(code, str) or len(code.encode("utf-8")) > 4 * 1024:
                return {"success": False, "error": "Proposed code exceeds the 4 KiB approval limit."}
            detail = f"Language: {kwargs.get('language', 'python')}\nCode:\n{code}"
        else:
            detail = repr(kwargs)
        version = None
        if tool_name == "write_file":
            safe = _safe_path(kwargs["path"])
            version = (safe, _version(safe))
            section = kwargs.pop("_section", None)
            if section:
                lines, current = _slice(safe, section["start"], section["end"], "")
                if current["version"] != section["version"]:
                    return {"success": False, "error": "Source changed since reading."}
                old = current["content"]
                newline = "\r\n" if "\r\n" in old else "\n"
                new = content.replace("\r\n", "\n").replace("\n", newline)
                if old.endswith("\n") and not new.endswith("\n"):
                    new += newline
                diff = "".join(difflib.unified_diff(old.splitlines(True), new.splitlines(True)))
                detail = f"Path: {kwargs['path']} lines {current['start']}-{current['end']}\n{diff}"
                if len(detail.encode()) > _MAX_READ_BYTES:
                    return {"success": False, "error": "Diff exceeds limit."}
                lines[current["start"]-1:current["end"]] = [new]
                kwargs["content"] = "".join(lines)
            if "_original" in kwargs and read_file(safe).get("content") != kwargs.pop("_original"):
                return {"success": False, "error": "File changed since reading."}
        ticket = uuid.uuid4().hex
        grant = {"session": session_id, "tool": tool_name, "args": deepcopy(kwargs), "version": version,
                 "expires": time.monotonic() + 120.0, "cancelled": threading.Event(),
                 "commit_lock": threading.Lock(), "state": "pending"}
        with self._approval_lock:
            self._approvals[ticket] = grant
        return {"success": True, "ticket": ticket,
                "question": f"Approve {tool_name} for this request?\n{detail}\nReply yes or no within 120 seconds."}

    def resolve_approval(self, ticket: str, session_id: str, approved: bool) -> dict:
        """Consume a prepared invocation once, using only its captured arguments."""
        with self._approval_lock:
            grant = self._approvals.get(ticket)
            if grant is None or grant["session"] != session_id or grant["state"] != "pending":
                return {"success": False, "error": "Unknown or already used tool approval."}
            if grant["cancelled"].is_set() or time.monotonic() > grant["expires"]:
                self._approvals.pop(ticket, None)
                return {"success": False, "error": "Tool approval expired or was cancelled."}
            grant["state"] = "running"
        try:
            if not approved:
                return {"success": False, "error": "Execution denied by user."}
            path_error = self._check_paths(grant["tool"], grant["args"])
            if path_error:
                return {"success": False, "error": path_error}
            _approval_context.grant = grant
            try:
                return self._registry[grant["tool"]](**deepcopy(grant["args"]))
            except Exception as exc:
                return {"success": False, "error": f"Tool raised an unexpected error: {exc}"}
            finally:
                _approval_context.grant = None
        finally:
            with self._approval_lock:
                self._approvals.pop(ticket, None)

    def cancel_approval(self, ticket: str, session_id: str) -> None:
        with self._approval_lock:
            grant = self._approvals.get(ticket)
        if grant is not None and grant["session"] == session_id:
            with grant["commit_lock"]:
                grant["cancelled"].set()
            with self._approval_lock:
                if grant["state"] == "pending":
                    self._approvals.pop(ticket, None)

    # ── Internal helpers ───────────────────────────────────────────────────────

    def _check_paths(self, tool_name: str, kwargs: dict) -> str | None:
        """
        Run _safe_path() on every declared path argument before the tool runs.
        Returns an error string if any path escapes PROJECT_ROOT, else None.
        This catches hallucinated paths even if the tool's own check is absent.
        """
        for arg_name in self._PATH_ARGS.get(tool_name, []):
            raw = kwargs.get(arg_name)
            if raw is not None and _safe_path(str(raw)) is None:
                return (
                    f"Access denied: '{raw}' is outside the project directory. "
                    f"Only paths inside '{PROJECT_ROOT}' are allowed."
                )
        return None

    def _log_autonomous(self, tool_name: str, kwargs: dict) -> None:
        """
        Print an audit line when a DANGEROUS tool runs autonomously
        (AUTO_RUN_DANGEROUS_TOOLS=True).  No user input is requested.
        Held under _output_lock so concurrent calls from the thread pool
        do not interleave their output lines.
        """
        separator = "─" * 60
        with self._output_lock:
            print(f"\n[SecurityManager] AUTO executing DANGEROUS tool: '{tool_name}'")
            print(separator)
            if tool_name == "run_code":
                lang = kwargs.get("language", "python")
                code = kwargs.get("code", "")
                print(f"Language : {lang}")
                print(code)
            elif tool_name == "write_file":
                path    = kwargs.get("path", "")
                content = kwargs.get("content", "")
                print(f"  path  = {path}")
                print(f"  bytes = {len(content.encode('utf-8'))}")
                diff = _compute_diff(path, content)
                print("Diff (unified):")
                print(diff)
            else:
                for key, val in kwargs.items():
                    preview = str(val)
                    if len(preview) > 300:
                        preview = preview[:300] + "…"
                    print(f"  {key} = {preview}")
            print(separator)

    def _confirm(self, tool_name: str, kwargs: dict) -> bool:
        """
        Print the tool name and its arguments, then ask for y/n approval.
        For run_code, the code block is displayed verbatim for easy review.
        Held under _output_lock so concurrent DANGEROUS calls from the thread
        pool are serialised: the user receives one clean prompt at a time and
        stdin is never consumed by two threads simultaneously.
        """
        separator = "─" * 60
        with self._output_lock:
            print(f"\n[SecurityManager] DANGEROUS tool requested: '{tool_name}'")
            print(separator)

            if tool_name == "run_code":
                lang = kwargs.get("language", "python")
                code = kwargs.get("code", "")
                print(f"Language : {lang}")
                print(code)
            elif tool_name == "write_file":
                path     = kwargs.get("path", "")
                content  = kwargs.get("content", "")
                print(f"  path  = {path}")
                print(f"  bytes = {len(content.encode('utf-8'))}")
                print()
                diff = _compute_diff(path, content)
                print("Diff (unified):")
                print(diff)
            else:
                for key, val in kwargs.items():
                    preview = str(val)
                    if len(preview) > 300:
                        preview = preview[:300] + "…"
                    print(f"  {key} = {preview}")

            print(separator)
            try:
                answer = input("Allow execution? [y/N]: ").strip().lower()
            except (KeyboardInterrupt, EOFError):
                print("\n[SecurityManager] Cancelled.")
                return False
        return answer in ("y", "yes")

    def register(self, name: str, fn: object, dangerous: bool = True):
        """
        Register a new tool at runtime.
        Pass dangerous=False only for read-only, sandboxed tools.
        """
        self._registry[name] = fn
        if dangerous:
            self.DANGEROUS = self.DANGEROUS | {name}
        else:
            self.SAFE = self.SAFE | {name}


# ── Module-level singletons ────────────────────────────────────────────────────

# Use `security.call(...)` in the autonomous loop.
security = SecurityManager()

# Legacy registry kept for backward compatibility and direct testing.
TOOLS = {
    "scan_project_structure": scan_project_structure,
    "lint_code":              lint_code,
    "run_code":               run_code,
    "read_file":              read_file,
    "list_files":             list_files,
    "write_file":             write_file,
    "search_web":             search_web,
    "finish_task":            finish_task,
    "request_input":          request_input,
    "update_plan":            update_plan,
}

# ── Native API tool schemas ─────────────────────────────────────────────────────
# Passed as tools=TOOL_SCHEMAS to client.messages.create() so the Anthropic API
# handles all tool-call serialisation/parsing instead of text regex.

TOOL_SCHEMAS: list[dict] = [
    {
        "name": "scan_project_structure",
        "description": (
            "Return a recursive directory tree of the project root. "
            "Use when a file path is unknown; read a supplied path directly."
        ),
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "list_files",
        "description": (
            "List files and subdirectories inside one directory, "
            "sandboxed to the project root."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "directory": {
                    "type": "string",
                    "description": "Directory path relative to or inside the project root.",
                },
            },
            "required": ["directory"],
        },
    },
    {
        "name": "read_file",
        "description": "Read file. For a range provide start and end line numbers as strings (inclusive). search finds literal text and returns a window.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "File path relative to or inside the project root.",
                },
                "start": {"type": "string"},
                "end": {"type": "string"},
                "search": {"type": "string"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "lint_code",
        "description": (
            "Run static analysis (flake8 / pylint) on a Python code snippet. "
            "The code is never executed — safe for validation before write_file or run_code."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Python source code to analyse.",
                },
            },
            "required": ["code"],
        },
    },
    {
        "name": "run_code",
        "description": (
            "Execute a Python snippet and return stdout/stderr. "
            "Isolated Docker sandbox: no access to project files and no persistent file writes. "
            "Use read_file and write_file for project files. Hard timeout: 10 s."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {
                    "type": "string",
                    "description": "Python source code to execute.",
                },
                "language": {
                    "type": "string",
                    "description": "Programming language. Only 'python' is supported.",
                    "enum": ["python"],
                },
            },
            "required": ["code"],
        },
    },
    {
        "name": "write_file",
        "description": (
            "Write or overwrite a file inside the project root. "
            "A .bak backup is always created before overwriting an existing file."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Destination file path inside the project root.",
                },
                "content": {
                    "type": "string",
                    "description": "Full text content to write to the file.",
                },
            },
            "required": ["path", "content"],
        },
    },
    {
        "name": "request_input",
        "description": (
            "Pause the autonomous loop and ask the human a question. "
            "Use only when you genuinely cannot proceed without clarification — "
            "e.g., ambiguous requirements or a choice between irreversible options. "
            "Do NOT use to confirm routine steps; proceed autonomously when possible."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "The question or clarification request to show the user.",
                },
            },
            "required": ["question"],
        },
    },
    {
        "name": "finish_task",
        "description": (
            "Signal that the overarching user objective is fully complete. "
            "The autonomous loop stops immediately and the summary is shown to the user. "
            "Call this when all <plan> sub-tasks are marked [x]."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "summary": {
                    "type": "string",
                    "description": "Concise Markdown summary of everything that was accomplished.",
                },
            },
            "required": ["summary"],
        },
    },
    {
        "name": "update_plan",
        "description": (
            "Persist the agent's current task plan so it is re-injected into the "
            "system prompt on every loop iteration. "
            "ONLY call this when you have actually output a <plan> block for a multi-step coding task. "
            "Do NOT call this for simple greetings, casual conversation, or any response where no <plan> block was created. "
            "Pass the raw text content of the plan (numbered steps with [ ] / [x] markers)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": (
                        "Full plan text to persist — typically the text inside "
                        "your <plan>...</plan> block, including the Task line and "
                        "all numbered steps."
                    ),
                },
            },
            "required": ["content"],
        },
    },
    {
        "name": "search_web",
        "description": (
            "Query the DuckDuckGo Instant Answer API and return the top result. "
            "Use this when the user asks about something not in your knowledge base, "
            "or when you need up-to-date information such as current events, "
            "latest library versions, or recent API changes. "
            "Returns 'answer' (the result text) and 'source' (attribution URL). "
            "SAFE: read-only HTTP GET, no credentials required."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query string (plain natural language or keywords).",
                },
            },
            "required": ["query"],
        },
    },
]


def available_tool_schemas() -> list[dict]:
    """Expose tools supported by this process's runtime."""
    return [
        schema for schema in TOOL_SCHEMAS
        if schema["name"] != "run_code" or _DOCKER_AVAILABLE
    ]
