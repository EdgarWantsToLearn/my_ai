import os
from unittest.mock import patch
from test_memory_workflow import pytestmark
import ingest
from agent.memory import Memory


def test_folder_reuse_and_conflict(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    m = Memory(str(tmp_path / "db"))
    p = tmp_path / "docs" / "note.txt"
    p.parent.mkdir()
    p.write_text("Orion port 1111\nAtlas port 9999")
    monkeypatch.setattr(ingest, "_chunk_text", str.splitlines)
    assert ingest._ingest_folder_with_reader("docs", m) == 0
    with patch.object(m.knowledge, "upsert", wraps=m.knowledge.upsert) as write:
        assert ingest.ingest_file(str(p), m)
        write.assert_not_called()
        p.write_text("Orion port 2222\nAtlas port 9999")
        assert ingest._ingest_folder_with_reader("docs", m) == 0
        assert [x.kwargs["documents"] for x in write.call_args_list if "embeddings" not in x.kwargs] == [["Orion port 2222"]]
    old = m.documents.active()
    p.write_text("Orion port 3333")
    def race(text):
        stat = p.stat()
        p.write_text("Orion port 4444")
        os.utime(p, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        return [text]
    monkeypatch.setattr(ingest, "_chunk_text", race)
    assert ingest._ingest_folder_with_reader("docs", m) == 1
    assert old == m.documents.active()
    assert "2222" in str(m.search_knowledge("Orion port"))
    monkeypatch.setattr(ingest, "_MAX_BUFFER", 2)
    assert not ingest.ingest_file(str(p), m)
    assert old == m.documents.active()
    m.client.close()


def test_json_invalid_empty_and_boundary(tmp_path):
    p = tmp_path / "records.json"
    m = Memory(str(tmp_path / "db"))
    try:
        p.write_text('[{"project":"Altair","port":7621}]')
        assert ingest.ingest_file(str(p), m)
        old = m.documents.active()
        for broken in ("[,]", "[]extra", "[1,]", "[1 2]", "{"):
            p.write_text(broken)
            assert not ingest.ingest_file(str(p), m)
            assert m.documents.active() == old
        p.write_text("[" + " " * 65534 + "1234]")
        assert list(ingest._iter_json_ingest_payloads(p)) == ["1234"]
        p.write_text("[]")
        assert ingest.ingest_file(str(p), m)
        assert not m.knowledge.count()
    finally:
        m.client.close()
