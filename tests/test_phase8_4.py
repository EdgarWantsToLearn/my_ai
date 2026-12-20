from test_memory_workflow import pytestmark
import backup
import sys
import time
import subprocess
from pathlib import Path
from agent.memory import Memory


def seed(active):
    subprocess.run([sys.executable, "-c", """
from agent.memory import Memory
import sys
m = Memory(sys.argv[1])
m.add_user_fact("Orion uses port 7101")
m.correct_user_fact("Orion uses port 9402, not 7101")
key = m.add_user_fact("Lyra uses port 7766")
assert m.forget_user_fact(key)
m.save_exchange("Private badge Vega", "Vega badge PX-225", "A")
m.save_correction("Vega color", "blue", "green", "A")
m.documents.publish("guide.txt", ["Nacre uses port 9347"])
""", str(active)], check=True, timeout=60)


def test_restore(tmp_path, monkeypatch):
    active = tmp_path/"db"
    seed(active)
    monkeypatch.setattr(backup, "DB_PATH", str(active))
    monkeypatch.setattr(backup, "BACKUP_DIR", str(tmp_path/"copies"))
    print(backup.create_backup())
    saved = Path(backup._list_backups()[0])
    index = next(saved.rglob("header.bin"))
    original = index.read_bytes()
    marker = active/"active.txt"
    marker.write_text("current")
    index.write_bytes(b"bad")
    assert backup.restore_backup() is False and marker.exists()
    index.write_bytes(original)
    if sys.platform=="win32":
        with (active/"chroma.sqlite3").open("rb") as locked:
            assert backup.restore_backup() is False
            assert locked.read(6)==b"SQLite" and marker.exists()
    start = time.monotonic()
    assert backup.restore_backup() and not marker.exists()
    print("restore seconds",time.monotonic()-start)
    m = Memory(str(active))
    assert [r["content"] for r in m.list_user_facts()]==["Orion uses port 9402"]
    assert m.search_conversations("Vega badge", session_id="A")
    assert not m.search_conversations("Vega badge", session_id="B")
    assert m.search_corrections("Vega color",session_id="A")
    assert "9347" in m.search_knowledge("Nacre port")[0]
