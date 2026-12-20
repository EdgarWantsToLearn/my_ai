from test_memory_workflow import pytestmark
from agent.memory import Memory
from ingest import _ingest_chunks


def test_exact_sources(tmp_path):
    m = Memory(str(tmp_path/'db'))
    text = "The internal deployment server uses port 7101"
    m.add_user_fact(text)
    m.summarize_old_exchange(text, "A")
    assert m.find_similar_chunk(text) is None
    original = m.list_user_facts()
    for name in ("alpha","beta"):
        assert _ingest_chunks([text], name, m)==(1,0)
    assert _ingest_chunks([text], "beta", m)==(0,1)
    changed = text.replace("7101","7102")
    assert _ingest_chunks([changed], "beta", m)==(1,0)
    for name,value in (("alpha",text),("beta",changed)):
        assert m.knowledge.get(where={"source":name})["documents"]==[value]
    assert original == m.list_user_facts()
    assert m.knowledge.count()==4
