from test_server import SlowResetAgent, _make_client
import server


def test_pending_reset(monkeypatch):
    monkeypatch.setattr(server, "CodingAgent", SlowResetAgent)
    monkeypatch.setattr(server, "ALLOW_MISSING_ORIGIN", True)
    with _make_client().websocket_connect("/ws") as ws:
        for i in ("active","waiting"):
            ws.send_json(dict(message="slow",request_id=i))
        ws.send_json(dict(command="reset",request_id="reset"))
        assert {ws.receive_json()["request_id"] for _ in range(3)} == {"active","waiting","reset"}
