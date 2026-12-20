import asyncio
from unittest.mock import patch, MagicMock, AsyncMock
import agent.core as core


def test_isolated_metrics():
    async def run():
        memory = MagicMock(revision=0)
        memory.search_corrections.return_value = memory.search_knowledge.return_value = memory.search_conversations.return_value = []
        response = core.ModelResponse([core.TextBlock("text", "5")], "end_turn")
        with patch.object(core, "_shared_memory", memory), patch.object(core, "_call_with_retry", AsyncMock(return_value=response)):
            a, b = core.CodingAgent(), core.CodingAgent()
            await a.run_task("What is 2+3?")
            assert a.get_last_timings()["generation_calls"] == 1
            await asyncio.gather(a.run_task("Remember that Zeta is red"), b.run_task("What is 2+3?"))
            assert a.get_last_timings()["generation_calls"] == 0
            assert "model_first" not in a.get_last_timings()
            assert b.get_last_timings()["generation_calls"] == 1
    asyncio.run(run())
