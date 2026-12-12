"""One-use, session-bound approval for sensitive backend tools."""
import threading
import time

import agent.tools as tools
from agent.tools import SecurityManager


def test_approval_is_single_use_and_bound_to_session_and_arguments():
    manager = SecurityManager()
    calls = []
    manager.register("danger_stub", lambda value: calls.append(value) or {"success": True}, dangerous=True)
    args = {"value": "original"}
    prepared = manager.prepare_approval("danger_stub", "session-A", **args)
    args["value"] = "changed"
    ticket = prepared["ticket"]
    assert not manager.resolve_approval(ticket, "session-B", True)["success"]
    assert manager.resolve_approval(ticket, "session-A", True)["success"]
    assert calls == ["original"]
    assert not manager.resolve_approval(ticket, "session-A", True)["success"]


def test_approval_denial_and_expiry_do_not_execute():
    manager = SecurityManager()
    calls = []
    manager.register("danger_stub", lambda: calls.append(True) or {"success": True}, dangerous=True)
    denied = manager.prepare_approval("danger_stub", "A")
    assert not manager.resolve_approval(denied["ticket"], "A", False)["success"]
    expired = manager.prepare_approval("danger_stub", "A")
    manager._approvals[expired["ticket"]]["expires"] = time.monotonic() - 1
    assert not manager.resolve_approval(expired["ticket"], "A", True)["success"]
    assert calls == []


def test_cancelled_approval_prevents_late_file_replace(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    path = tmp_path / "checklist.md"
    path.write_text("original", encoding="utf-8")
    manager = SecurityManager()
    prepared = manager.prepare_approval("write_file", "A", path=str(path), content="new")
    entered = threading.Event()
    release = threading.Event()
    original_replace = tools.os.replace

    def wait_on_backup(source, target):
        if str(target) == str(path) + ".bak":
            entered.set()
            release.wait(timeout=5)
        return original_replace(source, target)

    monkeypatch.setattr(tools.os, "replace", wait_on_backup)
    result = []
    worker = threading.Thread(target=lambda: result.append(manager.resolve_approval(prepared["ticket"], "A", True)))
    worker.start()
    assert entered.wait(timeout=5)
    manager.cancel_approval(prepared["ticket"], "A")
    release.set()
    worker.join(timeout=5)
    assert not result[0]["success"]
    assert path.read_text(encoding="utf-8") == "original"
