from test_memory_workflow import pytestmark
from agent.memory import Memory, PublicInputError
import pytest


def test_sources(tmp_path):
    path = str(tmp_path / "db")
    m = Memory(path)
    key = m.add_user_fact("Orion uses port 8172")
    doc = m.search_knowledge("Orion uses port 8172")[0]
    m.save_exchange("Orion", doc, "B", refs=doc.refs)
    m.save_exchange("Other", "safe", "B")
    m.summarize_old_exchange(doc, "B")
    assert m.knowledge.count() == 2
    m.save_correction("Orion", "old", "new", "B", refs=doc.refs)
    assert m.forget_user_fact(key)
    assert not m.corrections.count()
    with pytest.raises(PublicInputError):
        m.save_exchange("Orion", "stale", "B", refs=doc.refs)
    again = Memory(path)
    assert again.knowledge.count() == 0
    assert again.conversations.get()["documents"] == ["User: Other\nAssistant: safe"]
