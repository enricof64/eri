# SPDX-License-Identifier: AGPL-3.0-only
"""Launcher: `python -m assist.serve` (the image's CMD; SPEC §217).

Same server as `uvicorn assist.main:app --workers 1 --proxy-headers`, with two
things the CLI cannot do:

1. `handle_exit` marks the process as draining the instant SIGTERM arrives
   (`lifecycle.mark_draining`). uvicorn runs the lifespan shutdown only after
   every connection is closed, far too late for streams and sockets to say
   goodbye. Without this, an open SSE stream held the process until Docker's
   SIGKILL and the shutdown code (turn drain, push flush) never ran.
2. `--timeout-graceful-shutdown` from `SHUTDOWN_GRACEFUL_S` (default 15 s):
   what a stream that ignores the drain can hold the shutdown for.

One worker, on purpose: the session state lives in this process's memory
(orchestrator.SESSIONS) and about twenty in-process workers must not run twice.
Environment: `ASSIST_APP` (default `assist.main:app`), `ASSIST_HOST`
(`0.0.0.0`), `ASSIST_PORT` (8000). The CLI's `UVICORN_*` variables are NOT read
here (`FORWARDED_ALLOW_IPS` still is, by uvicorn's own Config).
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
from types import FrameType
from typing import Optional

import uvicorn

from . import lifecycle

log = logging.getLogger("brain-assist.serve")


def _announce() -> None:
    lifecycle.report_drain_start()


class DrainServer(uvicorn.Server):
    def handle_exit(self, sig: int, frame: Optional[FrameType]) -> None:
        if sig == signal.SIGTERM:
            lifecycle.mark_draining()
            try:      # the log line is not signal-safe: run it on the loop
                asyncio.get_running_loop().call_soon_threadsafe(_announce)
            except RuntimeError:
                pass
        super().handle_exit(sig, frame)


def main() -> None:
    config = uvicorn.Config(
        os.getenv("ASSIST_APP", "assist.main:app"),
        host=os.getenv("ASSIST_HOST", "0.0.0.0"),  # noqa: S104 - the container's own interface
        port=int(os.getenv("ASSIST_PORT", "8000")),
        proxy_headers=True,
        # audit 2026-11-29: the default frame limit is 16 MB; the apps send files in pieces (<= 1.4 MB of base64)
        ws_max_size=max(65536, int(os.getenv("ASSIST_WS_MAX_BYTES", str(4 * 1024 * 1024)))),
        timeout_graceful_shutdown=max(1, int(lifecycle.graceful_s())),
    )
    DrainServer(config).run()


if __name__ == "__main__":
    main()
