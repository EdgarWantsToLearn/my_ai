import asyncio
import threading
from contextlib import ExitStack
from types import SimpleNamespace
import server
from agent.runtime import storage_call
from scripts.ws_probe import collect
from test_server import FakeAgent, _make_client


def test_abandoned_workers_are_counted_until_done():
    async def run():
        gate = threading.Barrier(7)
        release = threading.Event()
        def slow():
            gate.wait(5)
            release.wait(5)
        tasks = [asyncio.create_task(storage_call(slow)) for _ in range(6)]
        try:
            await asyncio.to_thread(gate.wait, 5)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            entered = threading.Event()
            blocked = asyncio.create_task(storage_call(entered.set))
            await asyncio.sleep(.08)
            assert not entered.is_set()
        finally:
            release.set()
        await asyncio.wait_for(blocked, 2)
        assert entered.is_set()
    asyncio.run(run())


def test_global_capacity(monkeypatch):
    reached = threading.Event()
    release = threading.Event()
    class Busy(FakeAgent):
        count = 0

        async def run_task(self, *args, **kwargs):
            Busy.count += 1
            if Busy.count == 4:
                reached.set()
            while not release.is_set():
                await asyncio.sleep(.01)
            return SimpleNamespace(reason="done", response="ok", was_streamed=False)

    monkeypatch.setattr(server, "CodingAgent", Busy)
    monkeypatch.setattr(server, "ALLOW_MISSING_ORIGIN", True)
    with _make_client() as client, ExitStack() as stack:
        sockets = [stack.enter_context(client.websocket_connect("/ws")) for _ in range(5)]
        try:
            for i, ws in enumerate(sockets[:4]):
                ws.send_json(dict(message="busy", request_id=str(i)))
            assert reached.wait(4)
            sockets[4].send_json(dict(message="busy", request_id="limit"))
            assert collect(sockets[4], ["limit"], 2)[0][0]["reason"] == "overloaded"
        finally:
            release.set()
        for i, ws in enumerate(sockets[:4]):
            assert collect(ws, [str(i)], 3)[0][0]["type"] == "done"
        sockets[4].send_json(dict(message="retry", request_id="retry"))
        assert collect(sockets[4], ["retry"], 3)[0][0]["response"] == "ok"
