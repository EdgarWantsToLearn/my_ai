from test_main import AgentTestBase, _text_response


class TestFollowupRead(AgentTestBase):
    async def test_stale_answer_is_not_published(self):
        chunks = []
        self.mock_api.side_effect = [_text_response("old"), _text_response("old"), _text_response("fresh")]
        self.mock_security.call.return_value = {"success": True, "content": "fresh"}
        await self.agent.run_task("What was printed last time?")
        await self.agent.run_task("Read entry.txt again", on_text_chunk=chunks.append)
        self.mock_security.call.assert_called_once_with("read_file", path="entry.txt")
        assert chunks == ["fresh"]
