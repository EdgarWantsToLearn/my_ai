"""Boundary and atomicity checks for model accessible file tools."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import agent.tools as tools


def test_internal_data_and_secrets_are_inaccessible(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    (tmp_path / ".env").write_text("SECRET=hidden", encoding="utf-8")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "chroma.sqlite3").write_text("private", encoding="utf-8")
    assert not tools.read_file(str(tmp_path / ".env"))["success"]
    assert not tools.read_file(str(tmp_path / "data" / "chroma.sqlite3"))["success"]
    assert not tools.write_file(str(tmp_path / ".env"), "changed")["success"]
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "SECRET=hidden"


def test_large_read_is_rejected_before_loading(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    path = tmp_path / "large.txt"
    path.write_text("x" * (1024 * 1024 + 1), encoding="utf-8")
    result = tools.read_file(str(path))
    assert not result["success"]
    assert "too large" in result["content"].lower()


def test_failed_replace_preserves_original(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    path = tmp_path / "checklist.md"
    path.write_text("original", encoding="utf-8")
    replace = tools.os.replace
    def fail_target(source, target):
        if str(target) == str(path):
            raise OSError("injected replace failure")
        return replace(source, target)
    monkeypatch.setattr(tools.os, "replace", fail_target)
    assert not tools.write_file(str(path), "new")["success"]
    assert path.read_text(encoding="utf-8") == "original"


def test_two_writes_leave_complete_file(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    path = tmp_path / "checklist.md"
    path.write_text("original", encoding="utf-8")
    values = ["A" * 10000, "B" * 10000]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda value: tools.write_file(str(path), value), values))
    assert all(result["success"] for result in results)
    assert path.read_text(encoding="utf-8") in values
