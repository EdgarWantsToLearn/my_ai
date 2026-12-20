from test_main import AgentTestBase, _text_response, _tool_response

class TestReceipt(AgentTestBase):
    async def test_no_write(self):
        for response in [_text_response("Created"), _tool_response("end","finish_task",{"summary":"Created"})]:
            self.mock_api.return_value = response
            self.mock_security.call.return_value = {"success":True,"done":True,"summary":"Created"}
            chunks = []
            outcome = await self.agent.run_task("Create absent.md", on_text_chunk=chunks.append)
            self.assertNotEqual(outcome.reason,"done")
            self.assertEqual(chunks,[])
