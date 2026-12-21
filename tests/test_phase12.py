import pytest
import agent.tools as tools
from agent.tool_policy import _file_action_steps, _tool_schemas_for_request, answer_format


@pytest.mark.parametrize("message,source,target,fmt", [
    ("Donne un exemple JSON", "", "", "json"),
    ("Give a JSON example", "", "", "json"),
    ("Lis a.txt et donne un exemple JSON avec sa valeur.", "a.txt", "", "json"),
    ("Write a JSON example based on a.txt", "a.txt", "", "json"),
    ("Write a Python function using a.txt", "a.txt", "", "python"),
    ("Lis a.txt et crée b.md", "a.txt", "b.md", "text"),
    ("Create b.md from a.txt", "a.txt", "b.md", "text"),
    ("Compare a.txt and b.txt", "a.txt b.txt", "", "text"),
])
def test_intent(tmp_path, monkeypatch, message, source, target, fmt):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    writes, reads = {}, set()
    _file_action_steps(message, writes, reads)
    assert reads == {str(tmp_path / x) for x in source.split()}
    assert set(writes) == {str(tmp_path / x) for x in target.split()}
    names = {s["name"] for s in _tool_schemas_for_request(message)}
    assert ("read_file" in names) == bool(source)
    assert ("write_file" in names) == bool(target)
    assert answer_format(message) == fmt
