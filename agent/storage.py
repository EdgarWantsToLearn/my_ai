import asyncio


async def store_project_fact(memory, intent, operation=None):
    if intent.action == "remember":
        await asyncio.to_thread(memory.add_user_fact, intent.content,
                                **({"operation_id": operation} if operation else {}))
        return f"Saved project memory: {intent.content}"
    corrected = await asyncio.to_thread(memory.correct_user_fact, intent.content)
    return f"Updated project memory: {corrected}"
