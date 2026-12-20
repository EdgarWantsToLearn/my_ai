import asyncio
from agent.runtime import generate, gpu


def test_fifo():
    async def run():
        gpu.set(asyncio.Semaphore(1))
        order = []
        async def task(i):
            order.append(i)
            await asyncio.sleep(.01)
            order.append(i)
        await asyncio.gather(*(generate(lambda i=i: task(i)) for i in range(4)))
        assert order == [0,0,1,1,2,2,3,3]
    asyncio.run(run())
