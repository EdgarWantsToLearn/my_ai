import asyncio
from unittest.mock import AsyncMock, Mock
import pytest
from agent.task_execution import ConsoleTurns, TaskOutcome, input_event


def test_resume_and_terminal():
    async def check():
        turns = ConsoleTurns()
        agent = Mock()
        agent.run_task = AsyncMock(return_value=TaskOutcome("", "needs_input", "Approve?"))
        agent.continue_with = AsyncMock(return_value=TaskOutcome("", "cancelled"))
        event = input_event(await turns.submit(agent, "save"), "req")
        assert event == dict(type="needs_input", request_id="req", question="Approve?")
        pending = turns.pending
        await turns.submit(agent, "no")
        assert turns.pending is None and pending.state == "cancelled"
        assert agent.operation_id == pending.key
        agent.continue_with.assert_awaited_once_with("no")
    asyncio.run(check())


def test_timeout_resets():
    async def check():
        agent = Mock()
        agent.run_task = AsyncMock(side_effect=asyncio.sleep)
        with pytest.raises(TimeoutError):
            await ConsoleTurns().submit(agent, 2, timeout=.01)
        agent.reset.assert_called_once()
    asyncio.run(check())
