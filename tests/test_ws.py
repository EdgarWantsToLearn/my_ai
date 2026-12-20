"""
Manual websocket smoke test.

This file is intentionally not collected by pytest. Run it directly:

    python tests/test_ws.py
"""

import asyncio
import json

import websockets


async def main():
    uri = "ws://localhost:8001/ws"
    async with websockets.connect(
        uri,
        additional_headers={"Origin": "http://localhost:3000"},
    ) as websocket:
        await websocket.send(json.dumps({"message": "hi"}))
        while True:
            try:
                message = await websocket.recv()
                data = json.loads(message)
                print(f"Received: {data['type']}")
                if data["type"] in ("done", "error"):
                    print(f"Final data: {data}")
                    break
            except Exception as e:
                print(f"Error: {e}")
                break


if __name__ == "__main__":
    asyncio.run(main())
