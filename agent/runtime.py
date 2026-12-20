"""Request-local timing. No prompt, output or tool arguments."""
from contextvars import ContextVar
from time import perf_counter

trace = ContextVar("trace", default=None)
gpu = ContextVar("gpu", default=None)
deadline = ContextVar("deadline", default=None)


def remaining(limit):
    end = deadline.get()
    return limit if end is None else max(0, min(limit, end - perf_counter()))


async def generate(operation):
    slot = gpu.get()
    if slot is None:
        return await operation()
    started = perf_counter()
    async with slot:
        wait = (perf_counter()-started)*1000
        record = trace.get()
        if record is not None:
            record["gpu_wait_ms"] = record.get("gpu_wait_ms", 0) + wait
        mark("gpu_acquired", wait_ms=round(wait, 2))
        return await operation()


def mark(event, **details):
    current = trace.get()
    if current is not None:
        current["events"].append(dict(event=event, ms=round((perf_counter()-current["start"])*1000, 2), **details))
