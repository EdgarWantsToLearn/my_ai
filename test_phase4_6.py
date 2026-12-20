import asyncio
from unittest.mock import patch
import httpx
import pytest
import agent.core as core


@pytest.mark.parametrize("line", ['{"message":{"content":"partial"},"done":false}', '{"error":"private"}', '{"done":true}', 'broken'])
def test_invalid_stream(line):
    async def check():
        transport = httpx.MockTransport(lambda req: httpx.Response(200, text=line))
        async with httpx.AsyncClient(transport=transport) as client:
            with patch.object(core, "_get_http_client", return_value=client):
                with pytest.raises((RuntimeError, ValueError)):
                    await core._call_with_retry(core.OllamaClient("http://local"), model="test", on_text_chunk=lambda _: None)
    asyncio.run(check())
