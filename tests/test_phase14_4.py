import asyncio
from unittest.mock import patch
from fastapi import FastAPI
import server
from test_server import FakeAgent


def test_shutdown_cancels_active_turn_before_client_close():
    async def run():
        app = FastAPI()
        started = asyncio.Event()
        stopped = asyncio.Event()
        class Agent(FakeAgent):
            async def run_task(self, *args, **kwargs):
                started.set()
                try:
                    await asyncio.sleep(10)
                finally:
                    stopped.set()

        class Socket:
            headers = {"origin": server.CORS_ALLOWED_ORIGINS[0], "x-agent-token": server.WS_SHARED_TOKEN}
            scope = {"scheme": "ws"}
            query_params = {}
            sent = False
            closed = None

            async def accept(self):
                pass

            async def receive_text(self):
                if not self.sent:
                    self.sent = True
                    return '{"request_id":"active","message":"wait"}'
                await asyncio.sleep(10)

            async def close(self, code, reason=""):
                self.closed = code

        sock = Socket()
        sock.app = app
        async def close():
            assert stopped.is_set()
        with patch.object(server, "CodingAgent", Agent), patch.object(server, "_warm_memory"), \
                patch.object(server, "_warm_ollama"), patch("agent.core.close_http_client", close):
            async with server.lifespan(app):
                task = asyncio.create_task(server.websocket_endpoint(sock))
                await asyncio.wait_for(started.wait(), 2)
            assert task.done() and sock.closed == 1012
    asyncio.run(run())
