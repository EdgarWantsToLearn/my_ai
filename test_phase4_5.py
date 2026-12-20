import agent.tools as tools
import pytest

@pytest.mark.parametrize("exists",[True,False])
def test_conflict(tmp_path,monkeypatch,exists):
    monkeypatch.setattr(tools,"PROJECT_ROOT",str(tmp_path))
    p = tmp_path/"x.txt"
    if exists:
        p.write_text("before")
    manager = tools.SecurityManager()
    args = dict(path=str(p),content="mine")
    first = manager.prepare_approval("write_file","A",**args)
    second = manager.prepare_approval("write_file","B",path=str(p),content="other")
    assert manager.resolve_approval(second["ticket"],"B",True)["success"]
    assert not manager.resolve_approval(first["ticket"],"A",True)["success"]
    assert p.read_text()=="other"
