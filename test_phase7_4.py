from test_main import AgentTestBase, _text_response


class TestContext(AgentTestBase):
    async def test_history(self):
        self.mock_api.return_value = _text_response("ok")
        for i in range(30):
            await self.agent.run_task(f"Question {i}")
        assert len(self.agent.history) <= 18
        assert self.agent.history[0]["role"] == "user"
        assert self.agent.history[-2]["content"] == "Question 29"
        self.agent.history.extend([{"role":"user","content":"read file"},
                                   {"role":"user","content":[{"type":"tool_result","content":"word "*3000}]}])
        self.agent._trim_history()
        assert self.agent.history == []
