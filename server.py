"""
server.py â€” FastAPI WebSocket gateway for CodingAgent.

Start with:
    python server.py

Each WebSocket connection (/ws) gets its own dedicated CodingAgent instance.
Messages are exchanged as JSON.

  Client â†’ Server
  â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    {"message": "your task or reply here"}   â€” start a task or reply to needs_input
    {"command": "reset"}                     â€” clear agent history and active plan
    {"command": "memories"}                  — list shared project facts
    {"command": "edit_memory", "id": "...", "content": "..."} — edit a fact
    {"command": "forget_memory", "id": "..."} — delete a fact
    {"command": "correct", "correction": "..."} — correct the last answer
    {"command": "stats"}                     â€” request memory statistics

  Server â†’ Client  (streamed during execution)
  â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
    {"type": "text",        "content": "..."}
        Text delta from the model â€” arrives token by token while the API streams.

    {"type": "tool",        "name": "read_file", "success": true, "content": "..."}
        Tool execution result.  Extra keys (output/content/error/â€¦) are included
        only when present in the tool's return dict.

    {"type": "needs_input", "question": "..."}
        Agent paused via request_input.  Send {"message": "..."} to resume.

    {"type": "done",        "reason": "done"|"limit_reached", "response": "..."}
        Task finished normally.  'response' is empty when text was already streamed
        chunk-by-chunk (was_streamed=True), so the client should not re-render it.

    {"type": "error",       "reason": "circuit_breaker"|"exception"|"fatal",
                            "message": "..."|"response": "..."}
        Non-fatal errors (exception) keep the connection alive.
        circuit_breaker resets the agent automatically.
        fatal errors close the connection.

    {"type": "info",        "message": "..."}
        Informational message (e.g. after a reset command).

    {"type": "stats",       "data": {...}}
        Memory statistics (response to the "stats" command).
"""

import asyncio
from agent.runtime import trace, mark, storage_call
from agent.task_execution import execute_turn, input_event
from agent.operations import Operation, CancelledOperation, current
from agent.memory import PublicInputError, MemoryUnavailableError
import json
import logging
import hashlib
import secrets
import re
import time
import uuid
import weakref
import threading
from contextlib import asynccontextmanager
from hmac import compare_digest

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from agent.core import CodingAgent
from config import (
    ALLOW_MISSING_ORIGIN,
    local_host,
    CORS_ALLOWED_ORIGINS,

    MODEL_FAST,
    MODEL_SMART,
    OLLAMA_BASE_URL,
    OLLAMA_EMBED_MODEL,
    OLLAMA_OPTIONS,
    SERVER_HOST,
    SERVER_PORT,
    SERVER_RELOAD,
    WS_SHARED_TOKEN,
)
# â”€â”€ App setup â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€


# ── Startup warmup helpers ─────────────────────────────────────────────────────

def _warm_memory() -> None:
    from agent.core import _get_shared_memory
    m = _get_shared_memory()
    m.conversations.query(query_texts=["warmup"], n_results=1, include=[])


def _warm_tiktoken() -> None:
    try:
        import tiktoken
        tiktoken.get_encoding("cl100k_base")
    except Exception:
        pass


async def _warm_ollama():
    from agent.core import _get_http_client
    for model in dict.fromkeys((MODEL_FAST, MODEL_SMART)):
        response = await _get_http_client().post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json={"model": model, "messages": [{"role": "user", "content": "hi"}],
                  "stream": False, "keep_alive": "20m",
                  "options": {**OLLAMA_OPTIONS, "num_predict": 1}},
            timeout=30)
        response.raise_for_status()
        data = response.json()
        if not data.get("done") or not data.get("message", {}).get("content"):
            raise RuntimeError("Empty model probe")


async def _probe(application=None):
    try:
        async with asyncio.timeout(45):
            await storage_call(_warm_memory)
            async with _gpu_semaphore():
                await _warm_ollama()
        result = "ok"
    except Exception as exc:
        logger.warning("functional_probe_failed type=%s", type(exc).__name__)
        result = "failed"
    (application or app).state.probe = {"result": result, "checked_at": time.time()}


@asynccontextmanager
async def lifespan(app: FastAPI):
    from agent.tools import TOOL_SCHEMAS, available_tool_schemas
    enabled = {s["name"] for s in available_tool_schemas()}
    app.state.disabled_tools = sorted(s["name"] for s in TOOL_SCHEMAS if s["name"] not in enabled)
    app.state.sessions = {}
    app.state.stopping = False
    app.state.probe = {"result": "starting", "checked_at": None}
    app.state.probe_task = asyncio.create_task(_probe(app))
    encoder = asyncio.create_task(asyncio.to_thread(_warm_tiktoken))
    try:
        yield
    finally:
        from agent.core import close_http_client
        app.state.stopping = True
        sessions = list(app.state.sessions.items())
        tasks = [app.state.probe_task, encoder, *(task for task, _ in sessions)]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        async def shutdown_socket(socket):
            try:
                await asyncio.wait_for(socket.close(code=1012, reason="Service restarting"), 1)
            except Exception:
                logger.debug("Session already closed")
        await asyncio.gather(*(shutdown_socket(socket) for _, socket in sessions))
        del app.state.sessions
        del app.state.probe
        del app.state.probe_task
        await close_http_client()


app = FastAPI(title="AI Agent WebSocket API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Sentinel value used to signal the queue drainer to stop.
# Never serialised; only compared by identity.
_STOP = object()
_MAX_WS_RECV_FRAMES = 32
_MAX_PENDING_FRAMES = 100
_active_requests = threading.BoundedSemaphore(4)
_MAX_INPUT_CHARS = 16_384
_MAX_OUTPUT_BYTES = 64 * 1024
_MAX_OUTPUT_FRAMES = 128
_REQUEST_TIMEOUT_SECONDS = 120.0
_gpu_semaphores: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_gpu_semaphores_lock = threading.Lock()
_KNOWN_COMMANDS = frozenset({"reset", "correct", "memories", "edit_memory", "forget_memory", "operation_status", "stats", "interrupt"})

logger = logging.getLogger("ai_agent.server")
_log_key = secrets.token_bytes(32)


def log_id(value):
    """Correlate events within this process without retaining client IDs."""
    return hashlib.blake2s(str(value).encode(), key=_log_key, digest_size=12).hexdigest()



def _gpu_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    with _gpu_semaphores_lock:
        if loop not in _gpu_semaphores:
            _gpu_semaphores[loop] = asyncio.Semaphore(1)
        return _gpu_semaphores[loop]


def mutate_fact(memory, command, key, content):
    editing = command == "edit_memory"
    def write():
        return memory.edit_user_fact(key, content) if editing else memory.forget_user_fact(key)

    result, replay = memory.receipts.perform(
        command, [key, content] if editing else [key], write,
        lambda value: {"id": key} if editing else {"removed": value})
    if replay:
        return dict(type="operation_status", state="committed", result=result)
    if editing:
        return dict(type="memory_updated", data=result)
    return dict(type="memory_forgotten", removed=result)


async def memory_command(agent, frame, key):
    command = frame["command"]
    try:
        if command == "memories":
            return dict(type=command, data=await storage_call(agent.memory.list_user_facts))
        if command == "stats":
            return dict(type=command, data=await agent.memory_stats())
        if command == "operation_status":
            return dict(type=command, **await storage_call(agent.memory.receipts.status, key))
        if command == "correct":
            await agent.learn_correction(frame["correction"].strip())
            return dict(type="info", message="Correction saved.")
        return await storage_call(mutate_fact, agent.memory, command, frame["id"], frame.get("content", ""))
    except (PublicInputError, CancelledOperation, MemoryUnavailableError):
        raise
    except Exception as exc:
        logger.warning("memory_command_failed command=%s type=%s", command, type(exc).__name__)
        raise MemoryUnavailableError() from exc


def _decode_client_frame(raw: str) -> tuple[dict, str | None]:
    """Validate the outer WebSocket frame before any field access."""
    if len(raw) > _MAX_INPUT_CHARS:
        return {"request_id": uuid.uuid4().hex}, "Frame too large."
    try:
        frame = json.loads(raw)
    except json.JSONDecodeError:
        frame = {"message": raw}
    if not isinstance(frame, dict):
        return {"request_id": uuid.uuid4().hex}, "Expected a JSON object."
    request_id = frame.get("request_id")
    if request_id is None:
        request_id = uuid.uuid4().hex
    elif not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request_id):
        return {"request_id": uuid.uuid4().hex}, "Invalid request_id."
    frame["request_id"] = request_id
    key = frame.get("operation_id", request_id)
    if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key):
        return frame, "Invalid operation_id."
    command = frame.get("command")
    message = frame.get("message")
    if command is not None:
        if not isinstance(command, str) or command not in _KNOWN_COMMANDS or message is not None:
            return frame, "Invalid command frame."
        if command in {"correct", "edit_memory", "forget_memory"}:
            required = {"correct": ("correction",), "edit_memory": ("id", "content"),
                        "forget_memory": ("id",)}[command]
            if any(not isinstance(frame.get(key), str) or not frame[key].strip() for key in required):
                return frame, "Missing or invalid command field."
    elif not isinstance(message, str) or not message.strip():
        return frame, "A non-empty message is required."
    return frame, None


def _is_origin_allowed(origin, request_host=None):
    if origin is None:
        return ALLOW_MISSING_ORIGIN and local_host(SERVER_HOST)
    return origin in CORS_ALLOWED_ORIGINS


# â”€â”€ Health check â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


def _memory_ready() -> bool:
    from agent.core import _get_shared_memory
    memory = _get_shared_memory()
    memory.client.heartbeat()
    memory.conversations.count()
    memory.knowledge.count()
    memory.corrections.count()
    return True


@app.get("/ready")
async def ready() -> JSONResponse:
    """Report dependency health without exposing stored content or credentials."""
    from agent.core import _get_http_client
    state = {"memory": "unavailable", "ollama": "unavailable", "models": "unavailable"}
    try:
        await asyncio.wait_for(storage_call(_memory_ready), timeout=3)
        state["memory"] = "ok"
    except Exception:
        pass
    try:
        response = await _get_http_client().get(f"{OLLAMA_BASE_URL}/api/tags", timeout=3)
        response.raise_for_status()
        state["ollama"] = "ok"
        installed = {item["name"] for item in response.json().get("models", [])}
        installed |= {name.removesuffix(":latest") for name in installed}
        if {MODEL_SMART, MODEL_FAST, OLLAMA_EMBED_MODEL} <= installed:
            state["models"] = "ok"
        else:
            state["models"] = "missing"
    except Exception:
        pass
    healthy = all(value == "ok" for value in state.values())
    probe = getattr(app.state, "probe", None)
    status = "ready" if healthy else "unavailable" if state["ollama"] != "ok" else "degraded"
    if probe and getattr(app.state, "stopping", False):
        status = "stopping"
    elif probe:
        if probe["result"] == "starting":
            status = "starting"
        elif not healthy:
            app.state.probe = dict(probe, result="failed")
        else:
            if probe["result"] != "ok":
                status = "degraded"
            ttl = 10 if status == "degraded" else 300
            if time.time() - probe["checked_at"] >= ttl and app.state.probe_task.done():
                app.state.probe_task = asyncio.create_task(_probe())
    return JSONResponse(status_code=200 if status == "ready" else 503,
                        content={"status": status, "dependencies": state, "functional": probe,
                                 "disabled_tools": getattr(app.state, "disabled_tools", [])})


# â”€â”€ WebSocket endpoint â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    state = websocket.app.state
    sessions = getattr(state, "sessions", None)
    if sessions is not None and state.stopping:
        await websocket.close(code=1012, reason="Service restarting")
        return
    task = asyncio.current_task()
    if sessions is not None:
        sessions[task] = websocket
    try:
        await _session(websocket)
    finally:
        if sessions is not None:
            sessions.pop(task, None)


async def _session(websocket: WebSocket) -> None:
    """
    One CodingAgent per connection.  Keeps the WebSocket open for multi-turn
    conversations; the client sends new messages after each "done" or
    "needs_input" event.
    """
    origin = websocket.headers.get("origin")
    request_host = websocket.headers.get("host")
    if not _is_origin_allowed(origin, request_host):
        logger.warning("ws_rejected invalid_origin")
        await websocket.close(code=1008, reason="Origin not allowed")
        return

    expected_token = WS_SHARED_TOKEN
    supplied_token = websocket.headers.get("x-agent-token", "")
    network = not local_host(SERVER_HOST)
    if (websocket.query_params.get("token") is not None
            or (network and (websocket.scope.get("scheme") != "wss" or not expected_token))
            or (expected_token and not compare_digest(supplied_token.encode(), expected_token.encode()))):
        logger.warning("ws_rejected invalid_token_or_transport")
        await websocket.close(code=1008, reason="Invalid authentication token")
        return

    await websocket.accept()
    logger.info("ws_connected")
    try:
        agent = await asyncio.wait_for(storage_call(CodingAgent), timeout=15)
    except Exception as exc:
        logger.warning("session_start_failed type=%s", type(exc).__name__)
        await websocket.close(code=1013, reason="Backend temporarily unavailable")
        return
    needs_input: bool = False   # True while agent is paused via request_input
    paused_at = None
    pending_operation = None
    _pending: list[tuple[str, float]] = []

    # ── Single WebSocket reader ───────────────────────────────────────────────
    # One coroutine owns websocket.receive_text() for the lifetime of the
    # connection.  Everything else reads from ws_recv (an asyncio.Queue), so
    # cancelling a queue.get() is always safe and never races on the socket.
    ws_recv: asyncio.Queue[tuple[str, float] | None] = asyncio.Queue(maxsize=_MAX_WS_RECV_FRAMES)

    async def ws_reader() -> None:
        try:
            while True:
                await ws_recv.put((await websocket.receive_text(), time.perf_counter()))
        except WebSocketDisconnect:
            await ws_recv.put(None)   # sentinel: connection closed
        except Exception:
            await ws_recv.put(None)

    reader_task = asyncio.create_task(ws_reader())

    try:
        while True:
            raw = _pending.pop(0) if _pending else await ws_recv.get()
            if raw is None:
                break   # client disconnected (sentinel from ws_reader)

            # â”€â”€ Parse incoming frame â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            raw, received = raw
            frame, frame_error = _decode_client_frame(raw)
            logger.info("ws_received request_id=%s pending_ms=%.1f", log_id(frame["request_id"]), (time.perf_counter()-received)*1000)
            request_id = frame["request_id"]
            if frame_error:
                logger.warning("ws_request_rejected request_id=%s reason=invalid_frame", log_id(request_id))
                await websocket.send_text(json.dumps({"type": "error", "reason": "invalid_frame",
                                                      "message": frame_error, "request_id": request_id}))
                continue

            # â”€â”€ Handle commands â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€
            command = frame.get("command")

            if command == "reset":
                logger.info("ws_command_reset")
                agent.reset()
                needs_input = False
                await websocket.send_text(
                    json.dumps({"type": "info", "message": "Agent history and plan cleared.",
                                "request_id": request_id})
                )
                continue

            if command == "interrupt":
                await websocket.send_text(json.dumps({"type": "error", "reason": "not_running",
                                                      "message": "No active request to interrupt.",
                                                      "request_id": request_id}))
                continue

            if command in {"edit_memory", "forget_memory", "correct"} and needs_input:
                await websocket.send_json(dict(type="error", reason="pending_approval", request_id=request_id))
                continue

            user_text = frame.get("message", "").strip()
            if command or not needs_input:
                operation = Operation(frame.get("operation_id", request_id))
            else:
                operation = pending_operation
                if frame.get("operation_id", operation.key) != operation.key:
                    await websocket.send_json(dict(type="error", reason="wrong_operation", request_id=request_id))
                    continue
            queue: asyncio.Queue = asyncio.Queue(maxsize=_MAX_OUTPUT_FRAMES)
            drop_output = False
            output_overflow = False
            output_bytes = 0
            record = {"start": received, "events": [], "request_id": request_id}
            trace.set(record)
            mark("dequeued", human_ms=round((received-paused_at)*1000, 1) if needs_input and paused_at and received >= paused_at else None)
            if not command:
                paused_at = None
            queue_ms = 0.0
            request_status = "started"

            def enqueue_output(item: dict) -> None:
                nonlocal output_overflow, output_bytes
                encoded_size = len(json.dumps(item, ensure_ascii=False).encode("utf-8"))
                if output_overflow or output_bytes + encoded_size > _MAX_OUTPUT_BYTES or queue.full():
                    output_overflow = True
                    return
                output_bytes += encoded_size
                queue.put_nowait(item)

            # â”€â”€ Streaming callbacks (sync; always invoked from the event loop) â”€

            def on_text_chunk(delta: str) -> None:
                """Forward each streamed text delta to the client immediately."""
                if drop_output:
                    return
                enqueue_output({"type": "text", "content": delta, "request_id": request_id})

            def on_tool_result(name: str, result: dict) -> None:
                """Forward tool execution results to the client."""
                if drop_output:
                    return
                msg: dict = {
                    "type": "tool",
                    "name": name,
                    "success": result.get("success", True),
                    "request_id": request_id,
                }
                # Include well-known result fields when present; skip internal ones.
                for key in (
                    "output", "content", "error", "files", "tree",
                    "answer", "source", "status", "start", "end", "matches", "stored", "bytes_written", "verified", "backup",
                ):
                    if key in result:
                        msg[key] = result[key]
                logger.info("ws_tool_result request_id=%s name=%s success=%s", log_id(request_id), name, msg["success"])
                mark("tool_end", name=name, success=msg["success"])
                enqueue_output(msg)

            # â”€â”€ Agent coroutine â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

            async def run_agent() -> None:
                nonlocal needs_input, queue_ms, request_status, pending_operation
                admitted = _active_requests.acquire(blocking=False)
                try:
                    if not admitted:
                        request_status = "overloaded"
                        if command or not needs_input:
                            operation.cancel()
                        await queue.put(dict(type="error", reason=request_status, request_id=request_id,
                                             message="Backend at capacity. Retry later."))
                        return
                    if command:
                        operation.start(received + _REQUEST_TIMEOUT_SECONDS)
                        token = current.set(operation)
                        try:
                            result = await memory_command(agent, frame, operation.key)
                            operation.finish("committed")
                        except asyncio.CancelledError:
                            operation.cancel()
                            raise
                        except Exception:
                            operation.finish("failed")
                            raise
                        finally:
                            current.reset(token)
                        request_status = "done"
                        await queue.put(dict(request_id=request_id, operation_state=operation.state, **result))
                        return
                    outcome = await execute_turn(
                        agent, user_text, operation, needs_input,
                        received + _REQUEST_TIMEOUT_SECONDS, _gpu_semaphore(),
                        on_tool_result=on_tool_result, on_text_chunk=on_text_chunk,
                    )

                    if output_overflow:
                        request_status = "output_limit"
                        needs_input = False
                        agent.reset()
                        await queue.put({"type": "error", "reason": "output_limit",
                                         "message": "Response exceeded the output limit.",
                                         "request_id": request_id})
                        return

                    if outcome.reason == "needs_input":
                        request_status = "needs_input"
                        if drop_output:
                            return
                        pending_operation = operation
                        needs_input = True
                        await queue.put(input_event(outcome, request_id))

                    elif outcome.reason == "circuit_breaker":
                        request_status = "circuit_breaker"
                        if drop_output:
                            return
                        needs_input = False
                        agent.reset()   # clear history as main.py does
                        await queue.put({
                            "type": "error",
                            "reason": "circuit_breaker",
                            "request_id": request_id,
                            # response may be empty string if the agent had no text output
                            "response": outcome.response,
                            "message": (
                                "The agent exhausted its autonomous step budget. "
                                "History has been cleared â€” you may start a new task."
                            ),
                        })

                    else:
                        request_status = outcome.reason
                        # "done" or "limit_reached"
                        if drop_output:
                            return
                        needs_input = False
                        await queue.put({
                            "type": "done",
                            **({"code_checks": outcome.code_checks} if getattr(outcome, "code_checks", None) else {}),
                            "reason": outcome.reason,
                            "request_id": request_id,
                            # was_streamed=True â†’ text was already sent chunk-by-chunk;
                            # send an empty string so the client does not re-render it.
                            "response": outcome.response if not outcome.was_streamed else "",
                        })

                except CancelledOperation:
                    request_status = "timeout"
                    if not command:
                        needs_input = False
                    await queue.put(dict(type="error", reason="timeout", request_id=request_id,
                                         message="Operation expired before commit."))
                except MemoryUnavailableError:
                    request_status = "memory_unavailable"
                    if not command:
                        needs_input = False
                    await queue.put(dict(type="error", reason=request_status, request_id=request_id,
                                         message="Memory unavailable. Please retry."))
                except PublicInputError as exc:
                    request_status = "invalid_request"
                    if not command:
                        needs_input = False
                    await queue.put({
                        "type": "error",
                        "reason": "invalid_request",
                        "message": str(exc),
                        "request_id": request_id,
                    })

                except Exception as exc:
                    request_status = "exception"
                    logger.error("agent_exception type=%s", type(exc).__name__)
                    if not command:
                        needs_input = False
                    await queue.put({
                        "type": "error",
                        "reason": "exception",
                        "message": "Backend request failed. Check server logs.",
                        "request_id": request_id,
                    })

                finally:
                    if admitted:
                        _active_requests.release()
                    # Always signal the drainer so it can exit cleanly.
                    if not asyncio.current_task().cancelling():
                        await queue.put(_STOP)

            # â”€â”€ Queue drainer coroutine â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

            terminal_sent = False

            async def drain() -> None:
                nonlocal paused_at, terminal_sent
                first_text = True
                while True:
                    item = await queue.get()
                    if item is _STOP:
                        break
                    item["operation_id"] = operation.key
                    if item["type"] in {"done", "error", "needs_input"}:
                        item["operation_state"] = operation.state
                    await websocket.send_text(json.dumps(item, ensure_ascii=False))
                    if item["type"] not in {"text", "tool"}:
                        terminal_sent = True
                    if item["type"] == "needs_input":
                        paused_at = time.perf_counter()
                    if first_text and (item.get("response") or item["type"] == "text" and item.get("content")):
                        mark("first_sent")
                        first_text = False

            # ── Run agent+drain; poll ws_recv for interrupt commands ────────────────
            # ws_reader (above) is the sole consumer of the socket.  Here we only
            # touch the asyncio.Queue, so cancelling a wait_for(ws_recv.get()) is
            # always safe.  Non-interrupt frames go into _pending for the next turn.

            async def run_agent_and_drain() -> None:
                await asyncio.gather(run_agent(), drain())

            message_started = received
            if time.perf_counter() - received >= _REQUEST_TIMEOUT_SECONDS:
                await websocket.send_json(dict(type="error", reason="timeout", request_id=request_id,
                                               message="Request expired in queue."))
                trace.set(None)
                continue
            agent_task = asyncio.create_task(run_agent_and_drain())
            interrupted = False
            timed_out = False

            try:
                while not agent_task.done() and not terminal_sent:
                    if time.perf_counter() - message_started > _REQUEST_TIMEOUT_SECONDS:
                        timed_out = True
                        drop_output = True
                        agent_task.cancel()
                        try:
                            await agent_task
                        except (asyncio.CancelledError, Exception):
                            pass
                        if not command:
                            needs_input = False
                            agent.reset()
                        await websocket.send_text(json.dumps({"type": "error", "reason": "timeout",
                                                              "operation_id": operation.key,
                                                              "operation_state": operation.state,
                                                              "message": "Request timed out.",
                                                              "request_id": request_id}))
                        break
                    try:
                        # Safe to cancel: only touches the queue, not the socket.
                        left = _REQUEST_TIMEOUT_SECONDS - (time.perf_counter() - received)
                        raw2 = await asyncio.wait_for(ws_recv.get(), timeout=min(.05, left))
                    except asyncio.TimeoutError:
                        continue
                    if raw2 is not None and (agent_task.done() or terminal_sent):
                        _pending.append(raw2)
                        break
                    if raw2 is None:
                        # Client disconnected while agent was running.
                        agent_task.cancel()
                        try:
                            await agent_task
                        except (asyncio.CancelledError, Exception):
                            pass
                        raise WebSocketDisconnect()
                    raw2, received2 = raw2
                    f2, invalid = _decode_client_frame(raw2)
                    if invalid:
                        await websocket.send_json(dict(type="error", reason="invalid_frame",
                                                       message=invalid, request_id=f2["request_id"]))
                        continue
                    if f2.get("command") == "interrupt" and f2.get("target_id"):
                        target = f2["target_id"]
                        if target != request_id:
                            for index, (pending_raw, _) in enumerate(_pending):
                                queued, _ = _decode_client_frame(pending_raw)
                                if queued["request_id"] == target:
                                    _pending.pop(index)
                                    await websocket.send_json(dict(type="done", reason="interrupted",
                                                                   response="", request_id=target))
                                    await websocket.send_json(dict(type="info", message="Request interrupted.",
                                                                   request_id=f2["request_id"]))
                                    break
                            else:
                                await websocket.send_json(dict(type="error", reason="not_running",
                                                               request_id=f2.get("request_id")))
                            continue
                    if f2.get("command") == "reset":
                        request_status = "reset"
                        agent_task.cancel()
                        drop_output = True
                        try:
                            await agent_task
                        except (asyncio.CancelledError, Exception):
                            pass
                        needs_input = False
                        agent.reset()
                        for pending_raw, _ in _pending:
                            queued, _ = _decode_client_frame(pending_raw)
                            await websocket.send_json(dict(type="error", reason="reset",
                                                           request_id=queued["request_id"]))
                        _pending.clear()
                        try:
                            await websocket.send_text(
                                json.dumps({"type": "info", "message": "Agent reset.",
                                            "request_id": f2.get("request_id") or uuid.uuid4().hex})
                            )
                            await websocket.send_text(json.dumps({"type": "error", "reason": "reset",
                                                                  "message": "Request cancelled by reset.",
                                                                  "request_id": request_id}))
                        except Exception:
                            pass
                        break
                    if f2.get("command") == "interrupt":
                        request_status = "interrupted"
                        agent_task.cancel()
                        try:
                            await agent_task
                        except (asyncio.CancelledError, Exception):
                            pass
                        await websocket.send_json(dict(type="info", message="Request interrupted.",
                                                       request_id=f2["request_id"]))
                        interrupted = True
                        break
                    else:
                        if len(_pending) >= _MAX_PENDING_FRAMES:
                            rejected, _ = _decode_client_frame(raw2)
                            logger.warning("ws_request_rejected request_id=%s reason=overloaded", log_id(rejected["request_id"]))
                            await websocket.send_text(json.dumps({"type": "error", "reason": "overloaded",
                                                                  "message": "Request queue is full.",
                                                                  "request_id": rejected["request_id"]}))
                        else:
                            _pending.append((raw2, received2))
                if not interrupted and not timed_out and request_status != "reset":
                    await agent_task
            finally:
                if not agent_task.done():
                    agent_task.cancel()
                    try:
                        await agent_task
                    except (asyncio.CancelledError, Exception):
                        pass

            if interrupted:
                agent.reset()
                needs_input = False
                try:
                    await websocket.send_text(
                        json.dumps({"type": "done", "reason": "interrupted", "response": "",
                                    "operation_id": operation.key, "operation_state": operation.state,
                                    "request_id": request_id})
                    )
                except Exception:
                    pass

            if timed_out:
                request_status = "timeout"
                logger.warning("ws_request_timeout request_id=%s", log_id(request_id))

            timings = agent.get_last_timings() if not command and hasattr(agent, "get_last_timings") else {}
            queue_ms = record.get("gpu_wait_ms")
            mark("end", reason=request_status, retrieve_ms=timings.get("retrieve"), persist_ms=timings.get("persist"))
            logger.info("ws_trace %s", json.dumps(dict(record, request_id=log_id(request_id))))
            trace.set(None)
            logger.info(
                "ws_message_done request_id=%s status=%s elapsed_ms=%.1f queue_ms=%s route=%s generation_calls=%s "
                "retrieve_ms=%s model_ms=%s tool_ms=%s retry_ms=%s persist_ms=%s "
                "estimated_prompt_tokens=%s prompt_eval_count=%s truncated_messages=%s",
                log_id(request_id), request_status,
                (time.perf_counter() - message_started) * 1000.0,
                queue_ms, "resume" if timings.get("resume") else "model" if timings.get("generation_calls") else "direct",
                timings.get("generation_calls", 0), timings.get("retrieve", 0),
                timings.get("model_first", 0) + timings.get("model_continue", 0),
                timings.get("tools", 0), timings.get("retry_ms", 0),
                timings.get("persist", 0), timings.get("estimated_prompt_tokens", 0),
                timings.get("prompt_eval_count", 0), timings.get("truncated_messages", 0),
            )

    except WebSocketDisconnect:
        logger.info("ws_disconnected")

    except Exception as exc:
        # Unexpected server-side error: inform the client before the socket closes.
        logger.error("ws_fatal type=%s", type(exc).__name__)
        try:
            await websocket.send_text(
                json.dumps({"type": "error", "reason": "fatal",
                            "message": "Backend connection failed. Check server logs.",
                            "request_id": locals().get("request_id", uuid.uuid4().hex)})
            )
        except Exception:
            pass

    finally:
        agent.reset()
        background = tuple(getattr(agent, "_background_tasks", ()))
        for task in background:
            task.cancel()
        if background:
            await asyncio.gather(*background, return_exceptions=True)
        # Always clean up the reader task regardless of how we exited.
        reader_task.cancel()
        try:
            await reader_task
        except (asyncio.CancelledError, Exception):
            pass


# â”€â”€ Entry point â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€â”€

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host=SERVER_HOST, port=SERVER_PORT, reload=SERVER_RELOAD)
