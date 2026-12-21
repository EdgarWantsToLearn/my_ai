import os
from pathlib import Path
import subprocess
import sys
import pytest
import agent.tools as tools


def prepare(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    p = tmp_path / "note.txt"
    bak = tmp_path / "note.txt.bak"
    p.write_bytes(b"old\r\n")
    bak.write_bytes(b"earlier")
    return p, bak


def test_backup_survives_failed_commit(tmp_path,monkeypatch):
    p,bak = prepare(tmp_path,monkeypatch)
    replace = os.replace
    def fail(src,dst):
        if Path(dst) == p:
            raise OSError("no space")
        replace(src,dst)
    monkeypatch.setattr(os,"replace",fail)
    assert not tools.write_file("note.txt","new")["success"]
    assert p.read_bytes() == b"old\r\n" and bak.read_bytes() == b"earlier"


@pytest.mark.parametrize("cut", ["note.txt.bak","note.txt"])
def test_crash_reopen(tmp_path,monkeypatch,cut):
    p,bak = prepare(tmp_path,monkeypatch)
    code = """
import os, sys
import agent.tools as t
t.PROJECT_ROOT = sys.argv[1]
replace = os.replace
def stop(src,dst):
    replace(src,dst)
    if os.path.basename(dst) == sys.argv[2]:
        os._exit(73)
os.replace = stop
t.write_file("note.txt","new")
"""
    result = subprocess.run([sys.executable,"-c",code,str(tmp_path),cut],timeout=30)
    assert result.returncode == 73
    assert tools.read_file("note.txt")["success"]
    assert (p.read_bytes(),bak.read_bytes()) == ((b"old\r\n",b"earlier") if cut.endswith("bak")
                                               else (b"new",b"old\r\n"))
    assert set(tmp_path.iterdir()) == {p,bak}


@pytest.mark.parametrize("after", [False, True])
def test_cancel_during_replace(tmp_path, monkeypatch, after):
    from agent.operations import Operation, current
    from agent.receipts import Receipts

    path, backup = prepare(tmp_path, monkeypatch)
    op = Operation("publish")
    op.receipts = Receipts(tmp_path)
    op.start(float("inf"))
    replace = os.replace
    states = []

    def disconnect(src, dst):
        replace(src, dst)
        if Path(dst) == (path if after else backup) and not states:
            op.cancel()
            states.append(op.receipts.status(op.key)["state"])

    monkeypatch.setattr(os, "replace", disconnect)
    token = current.set(op)
    try:
        assert tools.write_file("note.txt", "new")["success"] is after
    finally:
        current.reset(token)
    assert states == ["unknown"]
    assert Receipts(tmp_path).status(op.key)["state"] == ("committed" if after else "cancelled")
    assert (path.read_bytes(), backup.read_bytes()) == (
        (b"new", b"old\r\n") if after else (b"old\r\n", b"earlier")
    )


def test_backup_changed_since_approval(tmp_path, monkeypatch):
    path, backup = prepare(tmp_path, monkeypatch)
    security = tools.SecurityManager()
    grant = security.prepare_approval("write_file", "A", path=str(path), content="new")
    backup.write_bytes(b"external")
    assert not security.resolve_approval(grant["ticket"], "A", True)["success"]
    assert path.read_bytes() == b"old\r\n"
    assert backup.read_bytes() == b"external"
