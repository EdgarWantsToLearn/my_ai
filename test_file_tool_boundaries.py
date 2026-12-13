"""Boundary and atomicity checks for model accessible file tools."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import agent.tools as tools


def test_scanned_paths_can_be_read_from_any_cwd(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    (tmp_path / "sample.txt").write_text("hello", encoding="utf-8")
    monkeypatch.chdir(tmp_path.parent)
    assert tools.scan_project_structure()["tree"].startswith("./")
    assert tools.read_file("sample.txt") == {"success": True, "content": "hello"}


def test_write_reports_success_only_after_readback(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    result = tools.write_file("verified.txt", "exact bytes\n")
    assert result["success"] and result["verified"]
    assert (tmp_path / "verified.txt").read_bytes() == b"exact bytes\n"


def test_write_rejects_silent_corruption(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    replace = tools.os.replace
    target = tmp_path / "corrupt.txt"
    def corrupt_after_replace(source, destination):
        replace(source, destination)
        if str(destination) == str(target):
            target.write_bytes(b"corrupt")
    monkeypatch.setattr(tools.os, "replace", corrupt_after_replace)
    result = tools.write_file("corrupt.txt", "expected")
    assert not result["success"]
    assert "verification failed" in result["error"].lower()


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
