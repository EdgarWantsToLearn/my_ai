"""Bound the entire exchange independently of the server. Discard sockets after a timeout."""
from concurrent.futures import Future
import threading
import time
import uuid

TERMINAL = {"done", "error", "needs_input", "info", "stats", "memories",
            "operation_status", "memory_updated", "memory_forgotten"}


class ClientDeadline(TimeoutError):
    def __init__(self, expected, events):
        super().__init__(f"WebSocket client deadline exceeded for {sorted(expected)}")
        self.events = list(events)


def collect(ws, ids, timeout=130, *, barrier=False):
    expected = set(ids)
    if not expected or len(expected) != len(ids):
        raise ValueError("Expected distinct request IDs")
    result = Future()
    started = time.monotonic()
    events = []

    def read():
        pending = expected.copy()
        marker = None
        try:
            while pending:
                event = ws.receive_json()
                key = event.get("request_id")
                if key not in pending:
                    raise AssertionError(f"Unexpected or already completed request {key}")
                if key != marker:
                    events.append((event, time.monotonic() - started))
                if event["type"] in TERMINAL:
                    pending.remove(key)
                    if barrier and not pending and marker is None:
                        marker = uuid.uuid4().hex
                        pending.add(marker)
                        ws.send_json(dict(command="stats", request_id=marker))
            result.set_result(events)
        except Exception as exc:
            result.set_exception(exc)

    threading.Thread(target=read, daemon=True).start()
    try:
        return result.result(timeout)
    except TimeoutError as exc:
        raise ClientDeadline(expected, events) from exc
