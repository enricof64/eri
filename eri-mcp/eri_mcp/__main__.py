# SPDX-License-Identifier: MPL-2.0
"""`python -m eri_mcp`: run the listeners `eri_mcp.config.listeners()` names, in one process.

    python -m eri_mcp            serve
    python -m eri_mcp --check    health check: every listener of this configuration accepts a connection
    python -m eri_mcp --plan     print what would run and exit (no import of the servers)

Each listener is `build_server(mode, public_url)` of its server module, run with FastMCP's own
`run_http_async` (same transport, path `/mcp`, host guard and lifespan as `mcp.run`). FastMCP keeps the auth
per instance, so a bearer and an OAuth listener of the same server live in one process. A listener that
stops takes the process down (non-zero), so the restart policy restarts all of them together.
"""
from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import logging
import os
import signal
import socket
import sys
from typing import Any, Dict, List

from . import config, gating

log = logging.getLogger("eri_mcp")
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))

# image layout: /app/{brain_mcp,coding_mcp}/ ; repository layout: eri-brain-mcp/, eri-coding-mcp/
_DIRS = {"brain": ("brain_mcp", "eri-brain-mcp"), "coding": ("coding_mcp", "eri-coding-mcp")}


def _server_dir(endpoint: str) -> str:
    for base in (os.path.dirname(HERE), ROOT):
        for d in _DIRS[endpoint]:
            p = os.path.join(base, d)
            if os.path.isfile(os.path.join(p, "server.py")):
                return p
    raise FileNotFoundError(f"server.py of the {endpoint} MCP not found")


def load_server(endpoint: str):
    """Import `<endpoint>`'s server.py under a name of its own (both files are called server.py)."""
    d = _server_dir(endpoint)
    shared = os.path.join(ROOT, "shared")
    for p in (d, shared):
        if os.path.isdir(p) and p not in sys.path:
            sys.path.insert(0, p)
    spec = importlib.util.spec_from_file_location(f"eri_mcp_{endpoint}_server", os.path.join(d, "server.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def build_all(listeners: List[config.Listener], enabled) -> Dict[str, Any]:
    """{listener id: FastMCP}. Each endpoint module is imported once, only if a listener needs it."""
    modules: Dict[str, Any] = {}
    out: Dict[str, Any] = {}
    for ls in listeners:
        if ls.endpoint not in modules:
            modules[ls.endpoint] = load_server(ls.endpoint)
        out[ls.id] = modules[ls.endpoint].build_server(
            ls.mode, ls.public_url or None, name=ls.name, enabled=enabled)
    return out


def check(env=None) -> int:
    ls, _ = config.listeners(env)
    bad = []
    for x in ls:
        try:
            with socket.create_connection(("127.0.0.1", x.port), timeout=3):
                pass
        except OSError:
            bad.append(f"{x.id}:{x.port}")
    if bad:
        print("not listening: " + ", ".join(bad), file=sys.stderr)
        return 1
    return 0


@contextlib.contextmanager
def _no_signals(self):          # uvicorn.Server.capture_signals replacement: the process owns the signals
    _SERVERS.append(self)
    yield


_SERVERS: List[Any] = []


async def serve(servers: Dict[str, Any], listeners: List[config.Listener]) -> int:
    import uvicorn
    if hasattr(uvicorn.Server, "capture_signals"):
        uvicorn.Server.capture_signals = _no_signals            # type: ignore[assignment]
    loop = asyncio.get_running_loop()

    def stop():
        for s in _SERVERS:
            s.should_exit = True

    def on_signal():
        _signalled.append(True)
        stop()

    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, on_signal)
    tasks = {
        asyncio.create_task(servers[ls.id].run_http_async(
            show_banner=False, transport="streamable-http", host="0.0.0.0", port=ls.port), name=ls.id): ls
        for ls in listeners
    }
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    stop()
    for t in pending:
        with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError, Exception):
            await asyncio.wait_for(t, 10)
    failed = [t for t in done if t.exception() is not None]
    for t in failed:
        log.error("listener %s stopped: %r", tasks[t].id, t.exception())
    return 1 if failed or not _signalled else 0


_signalled: List[bool] = []


def main(argv: List[str]) -> int:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO").upper(), format="%(asctime)s %(name)s %(message)s")
    if "--check" in argv:
        return check()
    ls, notes = config.listeners()
    for n in notes:
        log.warning(n)
    if "--plan" in argv:
        for x in ls:
            print(f"{x.id}\t{x.port}\t{x.mode}\t{x.name}")
        return 0
    servers = build_all(ls, gating.enabled_fn())
    for x in ls:
        log.info("listener %s on :%d (%s, server name %r)", x.id, x.port, x.mode, x.name)
    return asyncio.run(serve(servers, ls))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
