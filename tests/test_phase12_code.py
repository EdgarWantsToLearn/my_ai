from unittest.mock import patch

from agent.task_execution import check_python
import agent.tools as tools
from test_main import AgentTestBase, _text_response


def test_compile_separate():
    good, bad, invalid = check_python("```python\nraise Exception()\n```\n```py\nreturn 1\n```\n```py\ndef f(:\n```")
    assert good["compilation"] == "passed" and good["functional_tests"] == "not_run"
    assert good["execution"] == "not_evaluated"
    assert bad["syntax"] == "valid" and bad["compilation"] == "failed"
    assert invalid["syntax"] == "invalid" and invalid["compilation"] == "not_attempted"


def test_execution_evidence_matches_source():
    source = "def f(): return 42"
    assert check_python(source, {source})[0]["execution"] == "succeeded"
    assert check_python(source, {"print(42)"})[0]["execution"] == "not_evaluated"


def test_no_isolation(monkeypatch):
    monkeypatch.setattr(tools, "_DOCKER_AVAILABLE", False)
    with patch.object(tools.subprocess, "run") as process:
        assert not tools.run_code("raise Exception()")["success"]
        assert "run_code" not in {s["name"] for s in tools.available_tool_schemas()}
        process.assert_not_called()


class TestClaims(AgentTestBase):
    async def test_unverified_tests(self):
        chunks = []
        self.mock_api.return_value = _text_response("I ran this code. All tests passed.")
        out = await self.agent.run_task("Give Python code", on_text_chunk=chunks.append)
        assert not chunks and out.reason == "limit_reached"
