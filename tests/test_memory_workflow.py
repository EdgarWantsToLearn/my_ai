"""Integration checks for isolated memory storage (requires local Ollama embeddings)."""
import requests
import pytest
from concurrent.futures import ThreadPoolExecutor
from config import OLLAMA_BASE_URL
from agent.memory import Memory, MemoryUnavailableError

def _ollama_available():
    try:
        return requests.get(f"{OLLAMA_BASE_URL}/api/tags", timeout=2).ok
    except requests.RequestException:
        return False


pytestmark = [pytest.mark.ollama, pytest.mark.skipif(not _ollama_available(), reason="Ollama embeddings unavailable")]


def test_natural_correction_replaces_matching_uses_fact(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    memory.add_user_fact("project Bench97 uses port 7097")
    assert memory.correct_user_fact("project Bench97 uses port 8097, not 7097") == "project Bench97 uses port 8097"
    assert [row["content"] for row in memory.list_user_facts()] == ["project Bench97 uses port 8097"]


def test_correction_selects_fact_by_previous_value(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    memory.add_user_fact("project Bench97 uses port 7097")
    memory.add_user_fact("project Bench97 uses region west")
    memory.correct_user_fact("project Bench97 uses port 8097, not 7097")
    assert {row["content"] for row in memory.list_user_facts()} == {
        "project Bench97 uses port 8097", "project Bench97 uses region west",
    }


def test_replayed_chunks_are_idempotent_in_chroma(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    memory.add_chunks(["first record", "second record"], "sample.json", [0, 1])
    memory.add_chunks(["first record", "second record"], "sample.json", [0, 1])
    assert memory.knowledge.count() == 2
    stored = memory.knowledge.get(include=["documents"])
    assert sorted(stored["documents"]) == ["first record", "second record"]
    memory.add_chunks(["updated first record"], "sample.json", [0])
    assert memory.knowledge.count() == 2
    assert "updated first record" in memory.knowledge.get(include=["documents"])["documents"]


def test_private_correction_is_ranked_within_its_session(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    documents = [f"Question: Project Vega port?\nCorrect answer: {8000 + i}"
                 for i in range(25)]
    documents.append("Question: Project Vega port?\nCorrect answer: 9000")
    memory.corrections.add(
        ids=[f"correction-{i}" for i in range(26)],
        documents=documents,
        metadatas=[{"question": "Project Vega port?", "scope": "session",
                    "session": f"other-{i}", "timestamp": "2026-01-01T00:00:00"}
                   for i in range(25)] + [{"question": "Project Vega port?", "scope": "session",
                                          "session": "A", "timestamp": "2026-01-02T00:00:00"}],
    )
    assert "9000" in " ".join(memory.search_corrections("Project Vega port?", n=1, session_id="A"))
    assert memory.search_corrections("Project Vega port?", n=1, session_id="B") == []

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


def test_correction_preserves_version_and_requires_existing_target(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    memory.add_user_fact("the release is 1.0")
    assert memory.correct_user_fact("the release is now 2.3.4, replacing 1.0") == "the release is 2.3.4"
    assert [row["content"] for row in memory.list_user_facts()] == ["the release is 2.3.4"]
    with pytest.raises(ValueError):
        memory.correct_user_fact("the unknown version is now 9.0")
    assert [row["content"] for row in memory.list_user_facts()] == ["the release is 2.3.4"]


def test_failed_correction_keeps_one_active_value(tmp_path, monkeypatch):
    memory = Memory(str(tmp_path / "db"))
    original_id = memory.add_user_fact("the release is 1.0")
    monkeypatch.setattr(memory.knowledge, "update", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        memory.correct_user_fact("the release is now 2.3.4, replacing 1.0")
    assert [(row['id'], row['content']) for row in memory.list_user_facts()] == [(original_id, 'the release is 1.0')]


def test_unverified_save_and_correction_are_not_confirmed(tmp_path, monkeypatch):
    memory = Memory(str(tmp_path / "db"))
    original_get = memory.knowledge.get
    monkeypatch.setattr(memory.knowledge, "get", lambda *a, **k: {"ids": [], "documents": []})
    with pytest.raises(MemoryUnavailableError, match="verified"):
        memory.add_user_fact("project Other uses port 7000")
    monkeypatch.setattr(memory.knowledge, "get", original_get)
    memory.add_user_fact("project Bench uses port 7000")
    monkeypatch.setattr(memory.knowledge, "update", lambda *a, **k: None)
    with pytest.raises(MemoryUnavailableError, match="verified"):
        memory.correct_user_fact("project Bench uses port 8000, not 7000")
    assert [row["content"] for row in memory.list_user_facts()].count("project Bench uses port 7000") == 1


def test_ambiguous_and_contradictory_corrections_preserve_facts(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    memory.add_user_fact("project Bench uses port 7000")
    memory.add_user_fact("project Bench uses port 7001")
    before = [(row["id"], row["content"]) for row in memory.list_user_facts()]
    with pytest.raises(ValueError, match="No project fact"):
        memory.correct_user_fact("project Bench uses port 8000, not 700")
    with pytest.raises(ValueError, match="No project fact"):
        memory.correct_user_fact("project Bench uses port 8000, not 9000")
    assert [(row["id"], row["content"]) for row in memory.list_user_facts()] == before


def test_concurrent_corrections_do_not_create_two_values(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    fact_id = memory.add_user_fact("the release is 1.0")
    statements = ["the release is now 2.0, replacing 1.0", "the release is now 3.0, replacing 1.0"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(memory.correct_user_fact, statement) for statement in statements]
        results = []
        for future in futures:
            try:
                results.append(future.result())
            except ValueError:
                pass
    assert len(results) == 1
    assert [(row['id'], row['content']) for row in memory.list_user_facts()] == [(fact_id, results[0])]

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


def test_forget_preserves_unrelated_conversations_and_corrections(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    memory.save_exchange("What pets do you like?", "I like cats", session_id="B")
    unrelated_id = memory.save_correction("I like cats", "no", "yes")
    memory.add_document("cat", source="user_memory")
    fact_id = memory.list_user_facts()[0]["id"]
    memory.edit_user_fact(fact_id, "cat is playful")
    assert memory.forget_user_fact(fact_id)
    assert memory.conversations.get(where={"session": "B"})["ids"]
    assert unrelated_id in memory.corrections.get()["ids"]
    assert memory.corrections.get(where={"fact_id": fact_id})["ids"] == []


def test_forget_removes_only_linked_exchange(tmp_path):
    memory = Memory(str(tmp_path / "db"))
    fact_id = memory.add_user_fact("the secret marker is VIOLET-901")
    memory.save_exchange("Remember VIOLET-901", "Stored.", "A", fact_id=fact_id)
    memory.save_exchange("Unrelated question", "Unrelated answer", "A")
    assert memory.forget_user_fact(fact_id)
    rows = memory.conversations.get(where={"session": "A"}, include=["documents"])
    assert rows["documents"] == ["User: Unrelated question\nAssistant: Unrelated answer"]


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
