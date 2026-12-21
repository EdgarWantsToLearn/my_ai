import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import patch

import chromadb
import pytest

import backup
from agent.chroma_runtime import prepare_chroma
from agent.memory import Memory


def configure(tmp_path, monkeypatch):
    active = tmp_path / "db"
    copies = tmp_path / "copies"
    monkeypatch.setattr(backup, "DB_PATH", str(active))
    monkeypatch.setattr(backup, "BACKUP_DIR", str(copies))
    return active, copies


def test_exit_codes_and_no_space(tmp_path, monkeypatch):
    active, copies = configure(tmp_path, monkeypatch)
    assert backup.main([]) == 1
    assert backup.main(["restore"]) == 1
    with pytest.raises(SystemExit) as exc:
        backup.main(["restore", "invalid"])
    assert exc.value.code == 2
    active.mkdir()
    (active / "marker").write_text("current")
    snapshot = copies / "backup_001"
    snapshot.mkdir(parents=True)
    (snapshot / "file").write_text("data")
    with patch.object(backup.shutil, "disk_usage", return_value=SimpleNamespace(free=0)):
        assert backup.main(["backup"]) == 1
        assert backup.main(["restore"]) == 1
    with patch.object(backup.shutil, "copytree", side_effect=OSError("disk full")):
        assert backup.main(["restore"]) == 1
    assert (active / "marker").read_text() == "current"
    assert not Path(backup._journal()).exists()


@pytest.mark.chroma
@pytest.mark.parametrize("cut", [1, 2])
def test_process_killed_during_switch(tmp_path, monkeypatch, cut):
    active, copies = configure(tmp_path, monkeypatch)
    prepare_chroma()
    with chromadb.PersistentClient(path=str(active)) as db:
        db.create_collection("example").add(ids=["example"], embeddings=[[1., 0.]])
    assert backup.main(["backup"]) == 0
    (active / "previous").write_text("current")
    child = """
import os, sys, backup
backup.DB_PATH, backup.BACKUP_DIR = sys.argv[1:3]
replace = os.replace
def switch(src, dst):
    replace(src, dst)
    if (src == backup.DB_PATH and sys.argv[3] == '1') or (dst == backup.DB_PATH and sys.argv[3] == '2'):
        os._exit(73)
os.replace = switch
backup.restore_backup()
"""
    result = subprocess.run([sys.executable, "-c", child, str(active), str(copies), str(cut)],
                            cwd=Path(backup.__file__).parent, timeout=90)
    assert result.returncode == 73
    assert active.exists() == (cut == 2)
    with pytest.raises(RuntimeError, match="pending"):
        Memory(str(active))
    assert backup.main(["backup"]) == 1
    assert backup.main(["recover"]) == 0
    assert backup.main(["recover"]) == 0
    assert (active / "previous").read_text() == "current"
    assert not os.path.exists(backup._journal())
    with chromadb.PersistentClient(path=str(active)) as db:
        assert db.get_collection("example").count() == 1
