import asyncio
from unittest.mock import MagicMock, patch
from agent.core import CodingAgent


def test_project_writes_once_without_generation():
    async def run():
        memory = MagicMock()
        memory.correct_user_fact.return_value = "Orion uses port 9102"
        with patch("agent.core._get_shared_memory", return_value=memory):
            agent = CodingAgent()
            chunks = []
            for request, prefix in [("Remember that Orion uses port 9101", "Saved"),
                                    ("Correction: Orion uses port 9102, not 9101", "Updated")]:
                outcome = await agent.run_task(request, on_text_chunk=chunks.append)
                assert outcome.reason == "done" and chunks[-1] == outcome.response
                assert outcome.response.startswith(prefix)
            assert len(chunks) == 2
            memory.add_user_fact.assert_called_once_with("Orion uses port 9101")
            memory.correct_user_fact.assert_called_once()
            memory.save_exchange.assert_not_called()
    asyncio.run(run())


def test_large_tree_requires_a_relative_path(tmp_path, monkeypatch):
    import pytest
    from agent import tool_policy as policy
    from agent.memory import PublicInputError
    monkeypatch.setattr(policy.agent_tools, "PROJECT_ROOT", str(tmp_path))
    with patch.object(policy.os, "walk", return_value=[(str(tmp_path), [], [])] * 501):
        with pytest.raises(PublicInputError, match="relative path"):
            list(policy._paths("missing.txt", True))
