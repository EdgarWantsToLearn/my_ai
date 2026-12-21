from scripts.quality import record, snapshot


def test_order_and_timing(tmp_path):
    events = [({"type": "tool", "name": "read_file", "success": True}, .1),
              ({"type": "text", "content": "42"}, .2), ({"type": "done"}, .3)]
    result = record("one", {}, events, [], .01)
    assert result["first_ms"] == 210 and result["total_ms"] == 310
    assert result["answer"] == "42" and len(result["events"]) == 3
    assert record("two", {}, [({"type": "error"}, .3)], [])["first_ms"] is None


def test_bytes(tmp_path):
    class Empty:
        def list_user_facts(self):
            return []
    p = tmp_path / "example.txt"
    p.write_bytes(b"hello\r\n")
    first = snapshot(tmp_path, Empty())
    p.write_bytes(b"hello\n")
    assert snapshot(tmp_path, Empty()) != first
