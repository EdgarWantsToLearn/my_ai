import json
import websocket

def on_message(ws, message):
    data = json.loads(message)
    print("Received:", data["type"])
    if data["type"] in ("done", "error"):
        print("Final:", data)
        ws.close()

def on_error(ws, error):
    print("Error:", error)

def on_close(ws, status_code, msg):
    print("Closed")

def on_open(ws):
    print("Opened, sending hi")
    ws.send(json.dumps({"message": "hi"}))

if __name__ == "__main__":
    websocket.enableTrace(True)
    ws = websocket.WebSocketApp("ws://localhost:8001/ws",
                              header=["Origin: http://localhost:3000"],
                              on_open=on_open,
                              on_message=on_message,
                              on_error=on_error,
                              on_close=on_close)
    ws.run_forever()
