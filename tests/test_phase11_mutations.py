import threading
from unittest.mock import patch

from fastapi.testclient import TestClient
from test_memory_workflow import pytestmark
import agent.core as core
from agent.memory import Memory
import server


def request(ws, key, **data):
    ws.send_json(dict(request_id=key, **data))
    while True:
        event = ws.receive_json()
        if event["type"] != "text":
            return event


def test_concurrent_replay_and_restart(tmp_path, monkeypatch):
    path = str(tmp_path / "db")
    m = Memory(path)
    monkeypatch.setattr(core, "_shared_memory", m)
    headers = {"origin": server.CORS_ALLOWED_ORIGINS[0], "x-agent-token": server.WS_SHARED_TOKEN}
    client = TestClient(server.app)
    payload = dict(message="Remember that Vega uses port 9801",operation_id="save")
    entered, finish = threading.Event(), threading.Event()
    real = m.add_user_fact
    def delay(*args, **kwargs):
        entered.set()
        assert finish.wait(10)
        return real(*args, **kwargs)
    with client.websocket_connect("/ws",headers=headers) as a, client.websocket_connect("/ws",headers=headers) as b:
        with patch.object(m,"add_user_fact",delay):
            a.send_json(dict(request_id="first", **payload))
            assert entered.wait(5)
            assert request(b,"second",**payload)["type"] == "error"
            finish.set()
            assert a.receive_json()["type"] == "text"
            assert a.receive_json()["operation_state"] == "committed"
        key, = m.list_user_facts()
        edit = dict(command="edit_memory",id=key["id"],content="Vega uses port 9802")
        assert request(a,"edit",**edit)["type"] == "memory_updated"
        assert request(b,"retry",operation_id="edit",**edit)["state"] == "committed"
        assert m.list_user_facts()[0]["content"] == edit["content"]
        assert request(b,"remove",command="forget_memory",id=key["id"])["removed"]
    m.client.close()
    monkeypatch.setattr(core, "_shared_memory", Memory(path))
    with client.websocket_connect("/ws",headers=headers) as w:
        assert request(w,"again",**payload)["operation_state"] == "committed"
        assert request(w,"check",command="operation_status",operation_id="remove")["result"]["removed"]
        assert not core._shared_memory.list_user_facts()
