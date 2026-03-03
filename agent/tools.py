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
      ├─ 3. DANGEROUS tool?      → human y/n prompt, abort if denied
      └─ 4. Execute tool function

Tool classification
-------------------
  SAFE      scan_project_structure, lint_code, list_files, read_file — sandboxed, read-only; run automatically
  DANGEROUS run_code               — executes arbitrary code; always needs approval

Large output protection
-----------------------
  run_code / read_file outputs > 2,000 chars are trimmed to:
  first 500 chars + [... N lines truncated ...] + last 500 chars
"""

import subprocess
import os
import sys
import tempfile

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
_PROTECTED_FILES: frozenset[str] = frozenset({
    os.path.realpath(os.path.join(PROJECT_ROOT, "config.py")),
    os.path.realpath(os.path.join(PROJECT_ROOT, "main.py")),
    os.path.realpath(os.path.join(PROJECT_ROOT, "ingest.py")),
    os.path.realpath(os.path.join(PROJECT_ROOT, "agent", "core.py")),
    os.path.realpath(os.path.join(PROJECT_ROOT, "agent", "memory.py")),
    os.path.realpath(os.path.join(PROJECT_ROOT, "agent", "tools.py")),
})


def _safe_path(raw_path: str) -> str | None:
    """
    Resolve the path (following symlinks and .. components) and confirm it sits
    inside PROJECT_ROOT.  Returns the resolved absolute path or None.
    """
    resolved = os.path.realpath(os.path.abspath(raw_path))
    if resolved.startswith(PROJECT_ROOT + os.sep) or resolved == PROJECT_ROOT:
        return resolved
    return None


# ── Directory tree helper ──────────────────────────────────────────────────────

# Directories and file extensions skipped by scan_project_structure.
_IGNORE_DIRS = frozenset({
    "__pycache__", ".git", ".venv", "venv",
    "chromadb-admin", "chroma_db", "backups", ".claude",
})
_IGNORE_EXTS = frozenset({".pyc", ".pyo"})


def _build_tree(path: str, prefix: str, lines: list):
    """Recursive helper: appends tree lines for one directory level."""
    try:
        # Dirs first, then files — both sorted alphabetically.
        entries = sorted(os.scandir(path), key=lambda e: (e.is_file(), e.name.lower()))
    except PermissionError:
        return

    entries = [
        e for e in entries
        if not (e.is_dir() and e.name in _IGNORE_DIRS)
        and not (e.is_file() and os.path.splitext(e.name)[1] in _IGNORE_EXTS)
    ]

    for i, entry in enumerate(entries):
        is_last   = (i == len(entries) - 1)
        connector = r"\-- " if is_last else "+-- "
        label     = entry.name + ("/" if entry.is_dir() else "")
        lines.append(prefix + connector + label)
        if entry.is_dir():
            extension = "    " if is_last else "|   "
            _build_tree(entry.path, prefix + extension, lines)


# ── Tool functions ─────────────────────────────────────────────────────────────
# These functions contain their own _safe_path / error checks as defense-in-depth.
# In production the autonomous loop must call them through SecurityManager.call().

def run_code(code: str, language: str = "python") -> dict:
    """
    Execute a Python snippet and return stdout/stderr.

    Security is enforced by SecurityManager (human approval + timeout).
    Direct calls bypass the human-in-the-loop prompt — for testing only.
    """
    if language.lower() != "python":
        return {"success": False, "output": f"Language '{language}' not yet supported."}

    try:
        result = subprocess.run(
            ["python", "-c", code],
            capture_output=True,
            text=True,
            timeout=10,
        )
        raw_output = result.stdout or result.stderr
        return {
            "success": result.returncode == 0,
            "output": _truncate_output(raw_output),
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "output": "Execution timed out (10s limit). The process was killed."}
    except Exception as e:
        return {"success": False, "output": str(e)}


def read_file(path: str) -> dict:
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
        with open(safe, "r", encoding="utf-8") as f:
            content = f.read()
        return {"success": True, "content": _truncate_output(content)}
    except FileNotFoundError:
        return {"success": False, "content": f"File not found: {safe}"}
    except Exception as e:
        return {"success": False, "content": str(e)}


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

    bak_path = None
    try:
        os.makedirs(os.path.dirname(safe), exist_ok=True)

        # ── Backup existing file ───────────────────────────────────────────────
        if os.path.isfile(safe):
            bak_path = safe + ".bak"
            # Write to a temp name first, then rename — atomic on most OSes.
            tmp_bak = bak_path + ".tmp"
            with open(safe, "r", encoding="utf-8") as src, \
                 open(tmp_bak, "w", encoding="utf-8") as dst:
                dst.write(src.read())
            os.replace(tmp_bak, bak_path)

        # ── Write new content ──────────────────────────────────────────────────
        with open(safe, "w", encoding="utf-8") as f:
            f.write(content)

        result = {
            "success": True,
            "path": safe,
            "bytes_written": len(content.encode("utf-8")),
        }
        if bak_path:
            result["backup"] = bak_path
        if safe in _PROTECTED_FILES and bak_path is None:
            # File was protected but did not exist yet — note it for the caller.
            result["note"] = "Protected source file created for the first time (no backup needed)."
        return result

    except Exception as e:
        return {"success": False, "error": str(e)}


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
    Use this before read_file() to locate the exact path of any file.
    """
    root_name = os.path.basename(PROJECT_ROOT)
    lines = [root_name + "/"]
    _build_tree(PROJECT_ROOT, "", lines)
    tree = "\n".join(lines)
    return {"success": True, "tree": _truncate_output(tree)}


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


# ── SecurityManager ────────────────────────────────────────────────────────────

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
    3. DANGEROUS tool       → print args, ask user y/n; abort if denied
    4. Execute tool fn      → return its result dict

    Classification
    ──────────────
    SAFE      — auto-run, no prompt
    DANGEROUS — human approval required every time, no exceptions
    """

    # Auto-run without asking the user.
    SAFE: frozenset[str] = frozenset({"scan_project_structure", "lint_code", "list_files", "read_file"})

    # Must receive explicit y/yes before executing.
    DANGEROUS: frozenset[str] = frozenset({"run_code", "write_file"})

    # Which kwargs carry file-system paths (pre-flight sandbox check).
    _PATH_ARGS: dict[str, list[str]] = {
        "read_file":   ["path"],
        "list_files":  ["directory"],
        "write_file":  ["path"],
    }

    def __init__(self):
        self._registry: dict[str, object] = {
            "scan_project_structure": scan_project_structure,
            "lint_code":              lint_code,
            "run_code":               run_code,
            "read_file":              read_file,
            "list_files":             list_files,
            "write_file":             write_file,
        }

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

        # Gate 3 — human-in-the-loop for dangerous tools
        if tool_name in self.DANGEROUS:
            if not self._confirm(tool_name, kwargs):
                return {"success": False, "error": "Execution denied by user."}

        # Gate 4 — execute
        try:
            return self._registry[tool_name](**kwargs)
        except Exception as e:
            return {"success": False, "error": f"Tool raised an unexpected error: {e}"}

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

    def _confirm(self, tool_name: str, kwargs: dict) -> bool:
        """
        Print the tool name and its arguments, then ask for y/n approval.
        For run_code, the code block is displayed verbatim for easy review.
        """
        separator = "─" * 60
        print(f"\n[SecurityManager] DANGEROUS tool requested: '{tool_name}'")
        print(separator)

        if tool_name == "run_code":
            lang = kwargs.get("language", "python")
            code = kwargs.get("code", "")
            print(f"Language : {lang}")
            print(code)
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
}
