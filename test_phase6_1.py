import asyncio
from agent.runtime import trace, mark
from time import perf_counter


def test_trace_isolation():
    async def request(n):
        trace.set(dict(start=perf_counter(), events=[]))
        await asyncio.sleep(0)
        mark("attempt", context=n)
        return trace.get()["events"]

    async def run():
        a,b = await asyncio.gather(request(1), request(2))
        assert [x["context"] for x in a+b] == [1,2]
    asyncio.run(run())
