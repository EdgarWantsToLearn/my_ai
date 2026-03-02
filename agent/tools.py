"""
Tools available to the AI agent.
Each tool is a function the agent can call autonomously.
Add new tools here as the AI grows.
"""

import subprocess
import os


def run_code(code: str, language: str = "python") -> dict:
    """
    Execute a code snippet and return stdout/stderr.
    Currently supports Python only.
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
        return {
            "success": result.returncode == 0,
            "output": result.stdout or result.stderr,
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "output": "Execution timed out (10s limit)."}
    except Exception as e:
        return {"success": False, "output": str(e)}


def read_file(path: str) -> dict:
    """Read a local file and return its content."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        return {"success": True, "content": content}
    except FileNotFoundError:
        return {"success": False, "content": f"File not found: {path}"}
    except Exception as e:
        return {"success": False, "content": str(e)}


def list_files(directory: str = ".") -> dict:
    """List files in a directory."""
    try:
        files = []
        for entry in os.scandir(directory):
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
