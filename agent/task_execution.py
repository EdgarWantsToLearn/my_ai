import asyncio
import ast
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


def check_python(text):
    """Compile without executing. Report each Python block independently."""
    reports = []
    for source in re.findall(r"```(?:python|py)\s*\n(.*?)```", text, re.S | re.I):
        report = {"syntax": "invalid", "signatures": [], "execution": "not_evaluated",
                  "correctness": "not_evaluated"}
        try:
            module = ast.parse(source)
            compile(module, "<generated>", "exec")
            report["signatures"] = [f"{node.name}({ast.unparse(node.args)})"
                                    for node in module.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
            report["syntax"] = "valid"
        except (ValueError, SyntaxError, RecursionError) as exc:
            report["line"] = getattr(exc, "lineno", None)
        reports.append(report)
    return reports



async def execute_turn(agent, text, request_id, resume, expires, semaphore, **callbacks):
    timeout_token = deadline.set(expires)
    gpu_token = gpu.set(semaphore)
    try:
        if resume:
            return await agent.continue_with(text, **callbacks)
        agent.operation_id = request_id
        return await agent.run_task(text, **callbacks)
    finally:
        gpu.reset(gpu_token)
        deadline.reset(timeout_token)
