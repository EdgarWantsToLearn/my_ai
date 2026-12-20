from test_memory_workflow import pytestmark
from agent.memory import Memory
import ingest
import pytest


def test_publish(tmp_path, monkeypatch):
    m = Memory(str(tmp_path/'db'))
    p = tmp_path/'old.txt'
    monkeypatch.setattr(ingest, "_chunk_text", str.splitlines)
    p.write_text("\n".join(f"Orion port {i}" for i in range(10)))
    assert ingest.ingest_file(str(p),m)
    assert m.knowledge.count()==10
    p.write_text("Zeta port 8091\nZeta red\nZeta blue")
    with monkeypatch.context() as mp:
        mp.setattr(m.documents,"_commit",lambda _: (_ for _ in ()).throw(OSError()))
        assert not ingest.ingest_file(str(p),m)
    m = Memory(str(tmp_path/'db'))
    assert m.search_knowledge("Orion port 9")
    assert not m.search_knowledge("Zeta port 8091")
    refs = m.search_knowledge("Orion port 9")[0].refs
    assert refs
    m.save_exchange("Orion?", "9", refs=refs)
    with monkeypatch.context() as mp:
        mp.setattr(m.knowledge, "upsert", lambda **kw: pytest.fail("re-embedded verified batch"))
        assert ingest.ingest_file(str(p),m)
    assert m.knowledge.count()==3
    assert not m.conversations.count()
    with pytest.raises(ValueError, match="Memory changed"):
        m.save_exchange("Orion?", "9", refs=refs)
    q=p.rename(tmp_path/'new.txt')
    assert ingest.ingest_file(str(q),m,previous=str(p))
    assert m.knowledge.count()==3
    m.documents.remove(str(q))
    assert not m.knowledge.count()
    assert not m.search_knowledge("Zeta port 8091")
