from test_memory_workflow import pytestmark
import ingest
from agent.memory import Memory


def test_identity_and_states(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    m = Memory(str(tmp_path / "db"))
    p = tmp_path / "docs" / "note.txt"
    p.parent.mkdir()
    p.write_text("Orion uses port 1111")
    assert ingest.ingest_file("docs/note.txt", m)
    first = m.documents.active()
    assert ingest.ingest_file(str(p), m)
    assert m.documents.active() == first
    p.write_bytes(b"\xff")
    assert not ingest.ingest_file(str(p), m)
    p.unlink()
    assert not ingest.ingest_file(str(p), m)
    assert m.documents.active() == first
    p.write_text("")
    assert ingest.ingest_file(str(p), m)
    assert not m.knowledge.count()
    assert m.documents.active()[ingest.source_id(p)]["generation"] != "removed"
    p.rename("new.txt")
    assert ingest.ingest_file("new.txt", m, previous="docs/note.txt")
    m.documents.remove(ingest.source_id("new.txt"))
    assert all(v["generation"] == "removed" for v in m.documents.active().values())
    m.client.close()


def test_preview(tmp_path):
    a = str(tmp_path / "docs/note.txt")
    b = str(tmp_path / "docs/docs/note.txt")
    versions = {k: {"count": 1} for k in (a, b, str(tmp_path / "other/note.txt"))}
    assert ingest.duplicate_preview(versions) == [[a, b]]
    assert len(versions) == 3
