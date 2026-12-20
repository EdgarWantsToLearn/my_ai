from test_main import AgentTestBase, _text_response

class TestReset(AgentTestBase):
    async def test_feedback(self):
        self.mock_api.return_value = _text_response("5")
        await self.agent.run_task("What is 2+3?")
        await self.agent.learn_correction("five")
        self.agent.reset()
        with self.assertRaises(ValueError):
            await self.agent.learn_correction("six")
        self.mock_memory.save_correction.assert_called_once()
