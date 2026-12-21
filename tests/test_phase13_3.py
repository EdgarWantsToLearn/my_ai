from datetime import datetime, timedelta
from unittest.mock import patch
import pytest
import clear_memory
from agent.memory import Memory, PublicInputError
from test_main import AgentTestBase, _text_response, _tool_response


class TestFollowup(AgentTestBase):
    async def test_resume_then_feedback(self):
        agent = self.agent
        self.mock_api.side_effect = [_tool_response("r", "request_input", {"question": "format?"}),
                                     _text_response("1234")]
        self.mock_security.call.return_value = {"success": True, "needs_input": True, "question": "format?"}
        refs = {"ref_prior": "v1"}
        agent.history = [{"role": "user", "content": "previous", "refs": refs}]
        assert (await agent.run_task("Repeat that")).reason == "needs_input"
        assert (await agent.continue_with("number only")).response == "1234"
        assert self.mock_memory.save_exchange.call_args.kwargs["refs"] == refs
        await agent.learn_correction("1235")
        assert self.mock_memory.save_correction.call_args.kwargs["refs"] == refs
        self.mock_memory.revision = 8
        with pytest.raises(PublicInputError):
            await agent.learn_correction("stale")


def test_paged_cleanup(tmp_path):
    m = Memory(str(tmp_path / "db"))
    col = m.conversations
    now = datetime.now()
    rows = 1011
    col.add(ids=[str(i) for i in range(rows)], embeddings=[[1.0, 0.0]] * rows,
            metadatas=[dict(session="A", timestamp=(now + timedelta(days=1 if i % 3 == 0 else -1)).isoformat())
                       for i in range(rows)])
    with patch.object(col, "delete", wraps=col.delete) as delete:
        assert m.purge_private(now) == 674
        delete.assert_not_called()
        assert m.purge_private(now, confirm=True) == 674
        assert all(len(call.kwargs["ids"]) <= 500 for call in delete.call_args_list)
    assert col.count() == 337
    assert clear_memory.clear_conversations(m.client, preview=True) == 337
    assert col.count() == 337
    assert clear_memory.clear_conversations(m.client) == 337
    assert col.count() == 0
    m.client.close()
