import pytest
import agent.tools as tools
from agent.core import _file_action_steps, PathChoice


def test_targets(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "PROJECT_ROOT", str(tmp_path))
    (tmp_path/"mes notes.txt").touch()
    assert "mes notes.txt" in _file_action_steps("Lis mes notes.txt")[0]
    for folder in ("été", "b"):
        (tmp_path/folder).mkdir()
        (tmp_path/folder/"x.rs").touch()
    assert "été/x.rs" in _file_action_steps(r"Lis été\x.rs")[0]
    with pytest.raises(PathChoice):
        _file_action_steps("Modify x.rs")
