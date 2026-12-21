"""Request-local timing. No prompt, output or tool arguments."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, copy_context
import threading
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

# Four active requests can each issue three simultaneous retrievals.
# Bound native work independently from the lifetime of the waiting coroutine.
_STORAGE_LIMIT = 6
_workers = ThreadPoolExecutor(_STORAGE_LIMIT, thread_name_prefix="gnosis-storage")
_slots = threading.BoundedSemaphore(_STORAGE_LIMIT)


async def storage_call(fn, *args, **kwargs):
    from agent.memory import MemoryUnavailableError
    start = perf_counter()
    until = start + remaining(5)
    while not _slots.acquire(blocking=False):
        if perf_counter() >= until:
            raise MemoryUnavailableError("Storage capacity unavailable")
        await asyncio.sleep(.01)
    mark("storage_acquired", wait_ms=round((perf_counter()-start)*1000, 2))
    try:
        job = _workers.submit(copy_context().run, fn, *args, **kwargs)
    except BaseException:
        _slots.release()
        raise
    job.add_done_callback(lambda _: _slots.release())
    try:
        return await asyncio.wrap_future(job)
    finally:
        mark("storage_end", elapsed_ms=round((perf_counter()-start)*1000, 2),
             unfinished=not job.done())
