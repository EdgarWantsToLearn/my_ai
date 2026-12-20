from test_memory_workflow import pytestmark
from agent.memory import Memory
from datetime import datetime
import pytest


def test_private_rating_and_purge(tmp_path):
    m = Memory(str(tmp_path/'db'))
    a = m.save_exchange("private", "blue", "A")
    b = m.save_exchange("private", "red", "B")
    with pytest.raises(ValueError):
        m.rate_exchange(a, "B")
    m.rate_exchange(a, "A")
    assert m.conversations.get(ids=[a])["metadatas"][0]["utility_score"] == 5
    assert m.conversations.get(ids=[b])["metadatas"][0]["utility_score"] == 1
    assert m.knowledge.count() == 0
    m.add_user_fact("Orion is green")
    m.save_correction("a","b","c","A")
    m.summarize_old_exchange("User: ticket", "A")
    now = datetime.now()
    assert m.purge_private(now) == 4
    assert m.conversations.count() == 2
    assert m.purge_private(now, confirm=True) == 4
    assert m.knowledge.count() == 1 and not m.conversations.count() and not m.corrections.count()
