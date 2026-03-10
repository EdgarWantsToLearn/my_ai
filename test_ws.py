import asyncio
import websockets
import json

async def test():
    uri = "ws://localhost:8000/ws"
    async with websockets.connect(uri, extra_headers={"Origin": "http://localhost:3000"}) as websocket:
        await websocket.send(json.dumps({"message": "hi"}))
        while True:
            try:
                message = await websocket.recv()
                data = json.loads(message)
                print(f"Received: {data['type']}")
                if data['type'] in ('done', 'error'):
                    print(f"Final data: {data}")
                    break
            except Exception as e:
                print(f"Error: {e}")
                break

asyncio.run(test())
