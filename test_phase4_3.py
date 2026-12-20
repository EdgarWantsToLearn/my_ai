from test_main import AgentTestBase, _tool_response

class TestScope(AgentTestBase):
    async def test_block_before_dispatch(self):
        for name,args in [("search_web",{"query":"x"}),("read_file",{"path":1})]:
            self.mock_api.return_value = _tool_response("id",name,args)
            result = await self.agent.run_task("Read note.txt")
            self.assertNotEqual(result.reason,"done")
            self.mock_security.call.assert_not_called()
