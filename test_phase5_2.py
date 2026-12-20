from test_memory_workflow import pytestmark
from agent.memory import Memory, MemoryUnavailableError
import pytest


def test_recovery(tmp_path, monkeypatch):
    path = str(tmp_path / "db")
    m = Memory(path)
    with monkeypatch.context() as mp:
        mp.setattr(m, "_verify_fact", lambda *args: (_ for _ in ()).throw(OSError()))
        with pytest.raises(OSError):
            m.add_user_fact("Orion is red", "op")
    m = Memory(path)
    key = m.add_user_fact("Orion is red", "op")
    assert len(m.list_user_facts()) == 1
    m.save_exchange("Orion", "red", "A", key)
    with monkeypatch.context() as mp:
        mp.setattr(m.conversations, "delete", lambda **kw: None)
        with pytest.raises(MemoryUnavailableError):
            m.forget_user_fact(key)
    assert Memory(path).forget_user_fact(key)
    assert not m.list_user_facts()
