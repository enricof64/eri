# SPDX-License-Identifier: AGPL-3.0-only
"""A tiny ASGI app for tests/test_lifecycle.py: run by the REAL launcher
(`python -m assist.serve`) in a subprocess, so the SIGTERM path is the one
production uses. Routes: an SSE stream of brain-assist's own OpenAI-compatible
generator with a turn that never ends, a stream that ignores the drain, and a
WebSocket. The lifespan shutdown calls the real `turns.shutdown` and writes a
marker file, which is what the test waits for."""
import asyncio
import json
import os
import time

from fastapi import FastAPI, WebSocket
from fastapi.responses import StreamingResponse

from assist import lifecycle, openai_compat, turns


async def _lifespan(_app):
    lifecycle.startup()
    yield
    summary = await turns.shutdown(lifecycle.drain_budget())
    with open(os.environ["DRAIN_MARKER"], "w") as f:
        json.dump({"at": time.time(), "summary": summary, "draining": lifecycle.draining()}, f)
    lifecycle.mark_clean(summary)


app = FastAPI(lifespan=_lifespan)


@app.get("/health")
async def health():
    return {"status": "ok", **lifecycle.active()}


@app.get("/turn-stream")
async def turn_stream():
    """A turn that never finishes, streamed by the real OpenAI-compatible generator."""
    async def run(on_delta=None, on_status=None):
        with lifecycle.api_turn():
            await on_delta("partial ")
            await asyncio.sleep(3600)
    return StreamingResponse(openai_compat._stream(run, "chatcmpl-t", 0, "eri", False),
                             media_type="text/event-stream")


@app.get("/stubborn-stream")
async def stubborn_stream():
    """Ignores the drain on purpose: only uvicorn's timeout can end it."""
    async def gen():
        yield "data: hello\n\n"
        while True:
            await asyncio.sleep(0.2)
            yield ": still here\n\n"
    return StreamingResponse(gen(), media_type="text/event-stream")


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    await websocket.send_text("ready")
    try:
        while True:
            await websocket.receive_text()
    except Exception:  # noqa: BLE001 - disconnect at shutdown
        pass
