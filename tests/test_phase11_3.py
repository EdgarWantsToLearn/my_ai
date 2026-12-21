from unittest.mock import patch
import pytest
from test_memory_workflow import pytestmark
from agent.memory import Memory


@pytest.mark.parametrize("operation", ["replace", "remove", "move"])
def test_cut_before_and_after_manifest(tmp_path, operation):
    path = str(tmp_path / "db")
    m = Memory(path)
    docs = m.documents
    docs.publish("old", ["Orion uses port 4301"])
    text = m.search_knowledge("Orion port")[0]
    m.save_exchange("Orion port", text, "A", refs=text.refs)
    m.save_correction("Orion port","0",text,"A",refs=text.refs)
    m.summarize_old_exchange(text, "A")

    def change():
        if operation == "remove":
            docs.remove("old")
        elif operation == "move":
            docs.publish("new",["Orion uses port 4302"],previous="old")
        else:
            docs.publish("old",["Orion uses port 4302"])

    with patch.object(docs,"_commit",side_effect=OSError()), pytest.raises(OSError):
        change()
    assert m.conversations.count() == m.corrections.count() == 1
    assert "4301" in m.search_conversations("Orion port",session_id="A")[0]
    with patch.object(m,"_invalidate_refs",side_effect=OSError()), pytest.raises(OSError):
        change()
    assert m.conversations.count() == 1
    assert not m.search_conversations("Orion port",session_id="A")
    assert not m.search_corrections("Orion port",session_id="A")
    assert "4301" not in str(m.search_knowledge("Orion port",session_id="A"))
    m.client.close()
    again = Memory(path)
    assert not again.conversations.count() and not again.corrections.count()
    assert again.knowledge.count() == int(operation != "remove")
    if operation != "remove":
        assert "4302" in again.search_knowledge("Orion port")[0]
