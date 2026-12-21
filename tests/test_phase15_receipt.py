from agent.core import literal_append
from test_main import AgentTestBase, _tool_response


def test_literal_append():
    assert literal_append('Read a.md and append a line "new item".', 'x\r\nx\r\n') == 'x\r\nx\r\nnew item\r\n'
    assert literal_append('Read x.txt and append line Y', 'X') == 'X\nY'
    assert literal_append('Read x.txt and append line Y then summarize', 'X') is None


class TestReceipt(AgentTestBase):
    async def test_confirmation_does_not_wait_for_generation(self):
        self.mock_security.interactive_confirmation = False
        self.mock_security.call.return_value = dict(success=True, content="x\nx\n")
        self.mock_security.prepare_approval.return_value = dict(success=True, ticket="ticket", question="ok?")
        self.mock_security.resolve_approval.return_value = dict(success=True, verified=True, path="a.md")
        self.mock_api.return_value = _tool_response("r", "read_file", {"path": "a.md"})
        first = await self.agent.run_task("Read a.md and append the line Z at the end.")
        assert first.reason == "needs_input"
        assert self.mock_security.prepare_approval.call_args.kwargs["content"] == "x\nx\nZ\n"
        final = await self.agent.continue_with("yes")
        assert final.reason == "done" and "a.md" in final.response
        assert self.mock_api.call_count == 1


def test_copy_with_followup_needs_model():
    from agent.core import copy_only
    assert copy_only("Read a.md and create b.md with original text.")
    assert not copy_only("Read a.md and create b.md with original text and explain it.")
    assert not copy_only("Read a.md and create b.md. Then summarize it.")
