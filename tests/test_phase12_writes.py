import pytest
import agent.tools as tools
from agent.core import preserves_addition
from test_main import AgentTestBase, _text_response


@pytest.mark.parametrize("updated,ok", [
    ("A\nA\nB\nC", True),
    ("A\nC\nA\nB", True),
    ("A\nB\nC\nD", False),
    ("B\nA\nA\nC", False),
    ("A\nA\nB", False),
])
def test_addition(updated, ok):
    assert preserves_addition("A\nA\nB", updated) is ok


def test_source_conflict(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    source = tmp_path / "guide.txt"
    source.write_text("before")
    manager = tools.SecurityManager()
    args = dict(path="result.md", content="before", _sources={str(source): "before"})
    ticket = manager.prepare_approval("write_file", "a", **args)["ticket"]
    source.write_text("after")
    assert not manager.resolve_approval(ticket, "a", True)["success"]
    assert not (tmp_path / "result.md").exists()


class TestStream(AgentTestBase):
    async def test_unproven(self):
        for msg, claim in [("Give an example", "I saved the file."),
                           ("Bonjour Gnosis, comment vas-tu ?", "J’ai lu a.txt.")]:
            chunks = []
            self.mock_api.side_effect = [_text_response(claim)]
            out = await self.agent.run_task(msg, on_text_chunk=chunks.append)
            assert out.reason == "limit_reached"
            assert claim not in "".join(chunks) + out.response
