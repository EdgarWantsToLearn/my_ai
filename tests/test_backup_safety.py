from unittest.mock import patch
import subprocess
import sys
from pathlib import Path

import backup


def test_invalid_backup_preserves_active_database(tmp_path):
    active = tmp_path / "chroma_db"
    source = tmp_path / "backup_invalid"
    active.mkdir()
    source.mkdir()
    (active / "marker.txt").write_text("active", encoding="utf-8")
    (source / "marker.txt").write_text("incomplete", encoding="utf-8")

    with patch.object(backup, "DB_PATH", str(active)), \
         patch.object(backup, "_list_backups", return_value=[str(source)]):
        backup.restore_backup()

    assert (active / "marker.txt").read_text(encoding="utf-8") == "active"


def test_backup_restore_preserves_collection_and_search(tmp_path):
    active = tmp_path / "chroma_db"
    backups = tmp_path / "backups"
    create = (
        "import chromadb,sys; from chromadb.config import Settings; "
        "c=chromadb.PersistentClient(path=sys.argv[1],settings=Settings(anonymized_telemetry=False)); "
        "c.get_or_create_collection('example').add(ids=['fact-1'],"
        "documents=['The checklist has three steps.'],embeddings=[[1.0,0.0]])"
    )
    subprocess.run([sys.executable, "-c", create, str(active)], check=True)

    with patch.object(backup, "DB_PATH", str(active)), patch.object(backup, "BACKUP_DIR", str(backups)):
        backup.create_backup()
        assert len(backup._list_backups()) == 1
        copied_sqlite = Path(backup._list_backups()[0]) / "chroma.sqlite3"
        original = copied_sqlite.read_bytes()
        copied_sqlite.write_bytes(original + b"incomplete")
        assert backup.restore_backup() is False
        assert active.exists()
        copied_sqlite.write_bytes(original)
        assert backup.restore_backup()

    query = (
        "import chromadb,sys; from chromadb.config import Settings; "
        "c=chromadb.PersistentClient(path=sys.argv[1],settings=Settings(anonymized_telemetry=False)); "
        "x=c.get_collection('example'); "
        "assert x.count()==1; "
        "assert x.query(query_embeddings=[[1.0,0.0]],n_results=1)['documents'][0]"
        "==['The checklist has three steps.']"
    )
    subprocess.run([sys.executable, "-c", query, str(active)], check=True)
