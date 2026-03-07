"""
server.py — FastAPI WebSocket gateway for CodingAgent.

Start with:
    uvicorn server:app --reload

Each WebSocket connection (/ws) gets its own dedicated CodingAgent instance.
Messages are exchanged as JSON.

  Client → Server
  ─────────────────────────────────────────────────────────────────────────────
    {"message": "your task or reply here"}   — start a task or reply to needs_input
    {"command": "reset"}                     — clear agent history and active plan
    {"command": "stats"}                     — request memory statistics

  Server → Client  (streamed during execution)
  ─────────────────────────────────────────────────────────────────────────────
    {"type": "text",        "content": "..."}
        Text delta from the model — arrives token by token while the API streams.

    {"type": "tool",        "name": "read_file", "success": true, "content": "..."}
        Tool execution result.  Extra keys (output/content/error/…) are included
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
import json
import logging
import time

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from agent.core import CodingAgent
from config import CORS_ALLOWED_ORIGINS, SERVER_HOST, SERVER_PORT, SERVER_RELOAD, WS_SHARED_TOKEN

# ── App setup ──────────────────────────────────────────────────────────────────

app = FastAPI(title="AI Agent WebSocket API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Sentinel value used to signal the queue drainer to stop.
# Never serialised; only compared by identity.
_STOP = object()

logger = logging.getLogger("ai_agent.server")


def _is_origin_allowed(origin: str | None) -> bool:
    if origin is None:
        return True
    return origin in CORS_ALLOWED_ORIGINS


# ── Health check ───────────────────────────────────────────────────────────────

@app.get("/health")
async def health() -> dict:
    return {"status": "ok"}


# ── WebSocket endpoint ─────────────────────────────────────────────────────────

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    """
    One CodingAgent per connection.  Keeps the WebSocket open for multi-turn
    conversations; the client sends new messages after each "done" or
    "needs_input" event.
    """
    origin = websocket.headers.get("origin")
    if not _is_origin_allowed(origin):
        logger.warning("ws_rejected origin=%s", origin)
        await websocket.close(code=1008, reason="Origin not allowed")
        return

    expected_token = WS_SHARED_TOKEN
    supplied_token = websocket.headers.get("x-agent-token", "")
    if expected_token and supplied_token != expected_token:
        logger.warning("ws_rejected invalid_token origin=%s", origin)
        await websocket.close(code=1008, reason="Invalid authentication token")
        return

    await websocket.accept()
    logger.info("ws_connected origin=%s", origin)
    agent = CodingAgent()
    needs_input: bool = False   # True while agent is paused via request_input

    try:
        while True:
            raw = await websocket.receive_text()
            message_started = time.perf_counter()

            # ── Parse incoming frame ───────────────────────────────────────────
            try:
                frame = json.loads(raw)
            except json.JSONDecodeError:
                frame = {"message": raw}

            # ── Handle commands ────────────────────────────────────────────────
            command = frame.get("command")

            if command == "reset":
                logger.info("ws_command_reset")
                agent.reset()
                needs_input = False
                await websocket.send_text(
                    json.dumps({"type": "info", "message": "Agent history and plan cleared."})
                )
                continue

            if command == "stats":
                logger.info("ws_command_stats")
                stats = await agent.memory_stats()
                await websocket.send_text(json.dumps({"type": "stats", "data": stats}))
                continue

            # ── Handle user message ────────────────────────────────────────────
            user_text: str = frame.get("message", "").strip()
            if not user_text:
                continue

            # Per-message queue: decouples the sync callbacks (called inside the
            # agent's event-loop coroutines) from async websocket.send_text() calls.
            queue: asyncio.Queue = asyncio.Queue()

            # ── Streaming callbacks (sync; always invoked from the event loop) ─

            def on_text_chunk(delta: str) -> None:
                """Forward each streamed text delta to the client immediately."""
                queue.put_nowait({"type": "text", "content": delta})

            def on_tool_result(name: str, result: dict) -> None:
                """Forward tool execution results to the client."""
                msg: dict = {
                    "type": "tool",
                    "name": name,
                    "success": result.get("success", True),
                }
                # Include well-known result fields when present; skip internal ones.
                for key in (
                    "output", "content", "error", "files", "tree",
                    "answer", "source", "stored", "bytes_written", "backup",
                ):
                    if key in result:
                        msg[key] = result[key]
                logger.info("ws_tool_result name=%s success=%s", name, msg["success"])
                queue.put_nowait(msg)

            # ── Agent coroutine ────────────────────────────────────────────────

            async def run_agent() -> None:
                nonlocal needs_input
                try:
                    if needs_input:
                        outcome = await agent.continue_with(
                            user_text,
                            on_tool_result=on_tool_result,
                            on_text_chunk=on_text_chunk,
                        )
                    else:
                        outcome = await agent.run_task(
                            user_text,
                            on_tool_result=on_tool_result,
                            on_text_chunk=on_text_chunk,
                        )

                    if outcome.reason == "needs_input":
                        needs_input = True
                        queue.put_nowait({
                            "type": "needs_input",
                            "question": outcome.question,
                        })

                    elif outcome.reason == "circuit_breaker":
                        needs_input = False
                        agent.reset()   # clear history as main.py does
                        queue.put_nowait({
                            "type": "error",
                            "reason": "circuit_breaker",
                            # response may be empty string if the agent had no text output
                            "response": outcome.response,
                            "message": (
                                "The agent exhausted its autonomous step budget. "
                                "History has been cleared — you may start a new task."
                            ),
                        })

                    else:
                        # "done" or "limit_reached"
                        needs_input = False
                        queue.put_nowait({
                            "type": "done",
                            "reason": outcome.reason,
                            # was_streamed=True → text was already sent chunk-by-chunk;
                            # send an empty string so the client does not re-render it.
                            "response": outcome.response if not outcome.was_streamed else "",
                        })

                except Exception as exc:
                    needs_input = False
                    queue.put_nowait({
                        "type": "error",
                        "reason": "exception",
                        "message": str(exc),
                    })

                finally:
                    # Always signal the drainer so it can exit cleanly.
                    queue.put_nowait(_STOP)

            # ── Queue drainer coroutine ────────────────────────────────────────

            async def drain() -> None:
                while True:
                    item = await queue.get()
                    if item is _STOP:
                        break
                    await websocket.send_text(json.dumps(item, ensure_ascii=False))

            # Run agent and drainer concurrently.
            # asyncio.gather() suspends here until both finish; text chunks and
            # tool results are forwarded to the client in real-time at every
            # cooperative yield point inside the agent coroutines.
            await asyncio.gather(run_agent(), drain())
            logger.info(
                "ws_message_done elapsed_ms=%.1f needs_input=%s",
                (time.perf_counter() - message_started) * 1000.0,
                needs_input,
            )

    except WebSocketDisconnect:
        # Client closed the connection - nothing to do.
        logger.info("ws_disconnected")

    except Exception as exc:
        # Unexpected server-side error: inform the client before the socket closes.
        try:
            await websocket.send_text(
                json.dumps({"type": "error", "reason": "fatal", "message": str(exc)})
            )
        except Exception:
            pass


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("server:app", host=SERVER_HOST, port=SERVER_PORT, reload=SERVER_RELOAD)
