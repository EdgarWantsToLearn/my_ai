from unittest.mock import MagicMock
from agent.memory import Memory, _relevant_results
from test_main import AgentTestBase, _text_response
from scripts.memory_benchmark import fragments, CASES


def test_compound_names_and_multiple_subjects():
    rows = dict(documents=[["Mercury London uses port 5001", "Mercury Dublin uses port 5002"]],
                distances=[[0.1, 0.1]], metadatas=[[{}, {}]])
    assert not _relevant_results("Quel port utilise Mercury Lisbon ?", rows)[0]
    assert _relevant_results("What port does Mercury Dublin use?", rows)[0] == [rows["documents"][0][1]]
    assert len(_relevant_results("Compare Mercury Dublin and Mercury London", rows)[0]) == 2


def test_named_retry_keeps_distance_gate():
    store = MagicMock()
    def row(text, distance):
        return dict(documents=[[text]], distances=[[distance]], metadatas=[[{}]])
    for distance, expected in [(0.1, ["Linden service"]), (1.8, [])]:
        store.documents.query.side_effect = [row("other", 0.1), row("Linden service", distance)]
        assert Memory.search_knowledge(store, "What port does Linden use?") == expected
        assert store.documents.query.call_args.kwargs["where_document"] == {"$contains": "Linden"}


def test_sizes_and_labels():
    for size in (100, 1000, 10000):
        assert sum(1 for _ in fragments(size)) + 1 == size
    assert sum(value is None for _, value in CASES) == 4


class TestUnknown(AgentTestBase):
    async def test_no_guess_leaks(self):
        chunks = []
        self.mock_api.return_value = _text_response("4444")
        out = await self.agent.run_task(
            "Quel port utilise la passerelle ? Si tu ne sais pas, réponds INCONNU.",
            on_text_chunk=chunks.append)
        assert chunks == ["INCONNU"] and out.response == "INCONNU"
        assert "4444" not in str(self.agent.history)
