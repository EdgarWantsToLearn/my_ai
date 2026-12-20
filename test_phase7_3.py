from test_main import AgentTestBase, _tool_response, _text_response


class TestProgress(AgentTestBase):
    async def test_cycle(self):
        self.mock_api.side_effect = [_tool_response(str(i),"read_file",{"path":p}) for i,p in enumerate(["x.txt","y.txt","x.txt"])]
        self.mock_security.call.return_value = {"success":True,"content":"ok"}
        result = await self.agent.run_task("Inspect the files")
        assert result.reason == "limit_reached"
        assert self.mock_security.call.call_count == 2

    async def test_missing(self):
        self.mock_api.side_effect = [_tool_response("1","read_file",{"path":"x.txt"}),
            _tool_response("2","write_file",{"path":"z.txt","content":"bad"}), _text_response("done")]
        self.mock_security.call.side_effect = lambda name,path: {"success":path=="y.txt","content":"ok"}
        result = await self.agent.run_task("Read x.txt and y.txt then create z.txt")
        assert result.reason == "limit_reached"
        assert self.mock_security.call.call_count == 2
