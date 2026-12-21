import shutil

import chromadb
import pytest

import backup
from agent.chroma_runtime import prepare_chroma


@pytest.mark.chroma
@pytest.mark.parametrize("existing", [True, False])
def test_bad_final_path_is_quarantined(tmp_path, monkeypatch, existing):
    prepare_chroma()
    active, source = tmp_path / "active", tmp_path / "snapshot"
    monkeypatch.setattr(backup, "DB_PATH", str(active))
    monkeypatch.setattr(backup, "_list_backups", lambda: [str(source)])
    with chromadb.PersistentClient(path=str(source)) as client:
        client.create_collection("example").add(ids=["example"], embeddings=[[1., 0.]])
    if existing:
        shutil.copytree(source, active)
        (active / "previous").write_text("unchanged")
    real = backup._validate_database
    checked = []

    def fail_new_only(path):
        checked.append(path)
        if path == str(active) and not (active / "previous").exists():
            return False
        return real(path)

    monkeypatch.setattr(backup, "_validate_database", fail_new_only)
    assert backup.restore_backup() is False
    assert len(list(tmp_path.glob("active.failed-*"))) == 1
    assert active.exists() == existing
    assert checked.count(str(active)) == 1 + existing
    if existing:
        assert (active / "previous").read_text() == "unchanged"
        assert real(str(active))
