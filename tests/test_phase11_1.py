import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from agent.operations import Operation, CancelledOperation, current
from agent.task_execution import TaskOutcome, execute_turn


@pytest.mark.parametrize("started,expected", [(False,"cancelled"),(True,"unknown")])
def test_cancel(started,expected):
    op = Operation("abc")
    op.start(float("inf"))
    if started:
        op.begin_commit()
    op.cancel()
    assert op.state == expected
    if started:
        op.committed()
        assert op.state == "committed"
    else:
        with pytest.raises(CancelledOperation):
            op.begin_commit()


def test_resume():
    async def run():
        agent = MagicMock()
        agent.run_task = AsyncMock(return_value=TaskOutcome("", "needs_input"))
        agent.continue_with = AsyncMock(return_value=TaskOutcome("ok","done"))
        op = Operation("abc")
        for resume, state in [(False, "pending"),(True,"committed")]:
            await execute_turn(agent,"msg",op,resume,float("inf"),None)
            assert op.state == state and agent.operation_id == "abc"
            assert current.get() is None
    asyncio.run(run())
