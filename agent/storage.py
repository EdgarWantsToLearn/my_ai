from agent.runtime import storage_call


async def store_project_fact(memory, intent, operation=None):
    from agent.operations import current
    adding = intent.action == "remember"

    def write():
        if adding:
            return memory.add_user_fact(intent.content, **({"operation_id": operation} if operation else {}))
        return memory.correct_user_fact(intent.content)

    if current.get() is None:
        value = await storage_call(write)
    else:
        value, replay = await storage_call(
            memory.receipts.perform, intent.action, intent.content, write,
            lambda result: {"id": result} if adding else {"updated": True})
        if replay:
            return "Operation already committed. No change was made."
    if adding:
        return f"Saved project memory: {intent.content}"
    return f"Updated project memory: {value}"
