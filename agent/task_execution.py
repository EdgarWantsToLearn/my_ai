import asyncio
import ast
from agent.operations import current
import re
from dataclasses import dataclass, field
from agent.runtime import deadline, gpu

@dataclass
class TaskOutcome:
    response: str
    reason: str
    question: str = field(default="")
    was_streamed: bool = field(default=False)
    code_checks: list = field(default_factory=list)


def check_python(text, executed=()):
    """Compile without executing. Report each Python block independently."""
    reports = []
    sources = re.findall(r"```(?:python|py)\s*\n(.*?)```", text, re.S | re.I)
    if not sources and re.match(r"^(?:async )?(?:def|class) ", text):
        sources = [text]
    for source in sources:
        report = {"syntax": "invalid", "signatures": [], "execution": "not_evaluated",
                  "correctness": "not_evaluated"}
        report.update(compilation="not_attempted", functional_tests="not_run")
        if source.rstrip("\r\n") in executed:
            report["execution"] = "succeeded"
        try:
            module = ast.parse(source)
            report["syntax"] = "valid"
            report["compilation"] = "failed"
            compile(module, "<generated>", "exec")
            report["signatures"] = [f"{node.name}({ast.unparse(node.args)})"
                                    for node in module.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
            report["compilation"] = "passed"
        except (ValueError, SyntaxError, RecursionError) as exc:
            report["line"] = getattr(exc, "lineno", None)
        reports.append(report)
    return reports



async def execute_turn(agent, text, operation, resume, expires, semaphore, **callbacks):
    operation.start(expires)
    from agent.receipts import Receipts
    receipts = getattr(getattr(agent, "memory", None), "receipts", None)
    if isinstance(receipts, Receipts):
        operation.receipts = receipts
    token = current.set(operation)
    timeout_token = deadline.set(expires)
    gpu_token = gpu.set(semaphore)
    try:
        agent.operation_id = operation.key
        run = agent.continue_with if resume else agent.run_task
        outcome = await run(text, **callbacks)
        operation.finish({"needs_input": "pending", "done": "committed",
                          "cancelled": "cancelled"}.get(outcome.reason, "failed"))
        return outcome
    except asyncio.CancelledError:
        operation.cancel()
        raise
    except Exception:
        operation.finish("failed")
        raise
    finally:
        current.reset(token)
        gpu.reset(gpu_token)
        deadline.reset(timeout_token)


def input_event(outcome, request_id):
    return dict(type="needs_input", question=outcome.question, request_id=request_id)


class ConsoleTurns:
    """Keep the operation across prompts, without a deadline while typing."""

    def __init__(self):
        self.pending = None
        self.slot = asyncio.Semaphore(1)

    async def submit(self, agent, message, *, timeout=120, **callbacks):
        from time import perf_counter
        from uuid import uuid4
        from agent.operations import Operation
        resume = self.pending is not None
        operation = self.pending or Operation(uuid4().hex)
        self.pending = None
        try:
            async with asyncio.timeout(timeout):
                result = await execute_turn(agent, message, operation, resume,
                                            perf_counter()+timeout, self.slot, **callbacks)
        except BaseException:
            agent.reset()
            raise
        if result.reason == "needs_input":
            self.pending = operation
        return result
