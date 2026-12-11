"""Integration checks for isolated memory storage (requires local Ollama embeddings)."""
import requests
import pytest
from config import OLLAMA_BASE_URL
from agent.memory import Memory

def _ollama_available():
    try:
        return requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=2).ok
    except requests.RequestException:
        return False


pytestmark = pytest.mark.skipif(not _ollama_available(), reason="Ollama embeddings unavailable")

def test_scope_and_restart(tmp_path):
    path = tmp_path / "db"
    memory = Memory(str(path))
    memory.save_exchange("private phrase", "ORCHID-268", session_id="A")
    assert "ORCHID-268" in " ".join(memory.search_conversations("private phrase", session_id="A"))
    assert memory.search_conversations("private phrase", session_id="B") == []
    again = Memory(str(path))
    assert again.search_conversations("private phrase", session_id="B") == []
    assert again.stats()["conversations"] == 1

def test_correction_replaces_old_fact_twice(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    memory.add_document("the deployment code for Veloria is COBALT-731", source="user_memory")
    memory.correct_user_fact("the deployment code for Veloria is now AMBER-942, replacing COBALT-731")
    memory.correct_user_fact("the deployment code for Veloria is now SILVER-513, replacing AMBER-942")
    assert [row["content"] for row in memory.list_user_facts()] == ["the deployment code for Veloria is SILVER-513"]
    corrections = memory.search_corrections("Veloria deployment code")
    assert len(corrections) == 1 and "SILVER-513" in corrections[0]
    assert "COBALT-731" not in " ".join(memory.search_knowledge("Veloria deployment code"))

def test_relevance_and_forget(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    memory.add_document("the server port is 8127", source="user_memory")
    fact = memory.list_user_facts()[0]
    assert fact["timestamp"]
    assert memory.search_knowledge("Quel est le port du serveur ?")
    assert memory.search_knowledge("What is the private phrase from session A?") == []
    memory.edit_user_fact(fact["id"], "the server port is 8128")
    assert "8128" in " ".join(memory.search_knowledge("server port"))
    assert memory.forget_user_fact(fact["id"])
    assert memory.list_user_facts() == []
    assert memory.search_knowledge("server port") == []
    assert memory.search_corrections("server port") == []


def test_private_correction_and_summary_stay_in_session(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    memory.save_correction("What is the badge for Orion?", "blue", "green", session_id="A")
    memory.summarize_old_exchange("User: The private badge for Orion is green.\nAssistant: Understood.", session_id="A")
    assert memory.search_corrections("Orion badge", session_id="A")
    assert memory.search_corrections("Orion badge", session_id="B") == []
    assert memory.search_knowledge("Orion private badge", session_id="A")
    assert memory.search_knowledge("Orion private badge", session_id="B") == []


def test_shared_fact_survives_private_summary_crowding(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    memory.add_document("the badge color for project Zephyr is turquoise", source="user_memory")
    for i in range(10):
        memory.summarize_old_exchange(
            f"User: What is the badge color for project Zephyr? Private session detail {i}.\n"
            f"Assistant: Session detail {i}.", session_id=f"private-{i}"
        )
    assert "turquoise" in " ".join(memory.search_knowledge("badge color for project Zephyr", session_id="other"))
