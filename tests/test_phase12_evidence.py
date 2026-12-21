from test_main import AgentTestBase, _text_response, _tool_response


class TestEvidence(AgentTestBase):
    async def reply(self, msg, result=None, text="I read 9999.", path="a.txt"):
        responses = []
        if result:
            responses.append(_tool_response("r", "read_file", {"path": path}))
            self.mock_security.call.return_value = result
        self.mock_api.side_effect = responses + [_text_response(text)]
        chunks = []
        outcome = await self.agent.run_task(msg, on_text_chunk=chunks.append)
        assert "9999" not in outcome.response + "".join(chunks)
        return outcome

    async def test_no_call(self):
        assert (await self.reply("Read a.txt")).reason == "limit_reached"

    async def test_wrong_path(self):
        await self.reply("Lis a.txt", {"success": True, "content": "9999"}, path="other.txt")

    async def test_absent(self):
        out = await self.reply("Read a.txt", {"success": False, "content": "File not found"})
        assert "not found" in out.response

    async def test_partial(self):
        await self.reply("Lis a.txt en entier", dict(success=True, version="v", start=1, end=2, content="x"))

    async def test_lines(self):
        out = await self.reply("Read lines 3-4 of a.txt", dict(success=True, version="v", start=3, end=4, content="X"), "X")
        assert out.response == "X"

    async def test_wrong_range(self):
        await self.reply("Lis les lignes 3 à 5 de a.txt", dict(success=True, version="v", start=3, end=4, content="X"))

    async def test_fake_value(self):
        await self.reply("Lis a.txt et donne un exemple JSON", dict(success=True, content="7711"), '{"x":9999}')

    async def test_bad_json(self):
        out = await self.reply("Read a.txt as JSON", dict(success=True, content="7711"), "value 7711")
        assert out.reason == "limit_reached"
