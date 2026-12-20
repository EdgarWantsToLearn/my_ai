import agent.tools as t


def test_range(tmp_path, monkeypatch):
    monkeypatch.setattr(t, "PROJECT_ROOT", str(tmp_path))
    p = tmp_path/"large.py"
    raw = b"# abc\r\n"*16000 + b"def f():\r\n    return 1\r\n"
    p.write_bytes(raw)
    section = t.read_file("large.py", search="def f")
    assert section["matches"] == [16001]
    assert not t.read_file("../large.py", start="1")["success"]
    ticket = t.security.prepare_approval("write_file","A",path="large.py",content="def f():\n    return 2",_section=section)
    assert t.security.resolve_approval(ticket["ticket"],"A",True)["verified"]
    assert p.read_bytes() == raw.replace(b"return 1", b"return 2")
    assert not t.security.prepare_approval("write_file","A",path="large.py",content="x",_section=section)["success"]
