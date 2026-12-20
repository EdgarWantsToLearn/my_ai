from test_main import AgentTestBase, _text_response

class TestRevision(AgentTestBase):
    async def test_preserve(self):
        agent = self.agent
        sid = agent.session_id
        agent.history = [dict(role="user",content="private ticket",refs={}),
                         dict(role="assistant",content="obsolete",refs={"ref_X":"old"})]
        self.mock_memory.revision = 3
        self.mock_memory.list_user_facts.return_value = [{"id":"X","timestamp":"new"}]
        self.mock_api.return_value = _text_response("ok")
        await agent.run_task("What ticket?")
        self.assertEqual(agent.session_id,sid)
        self.assertIn("private ticket", str(agent.history))
        self.assertNotIn("obsolete", str(agent.history))
