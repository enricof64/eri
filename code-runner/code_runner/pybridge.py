# SPDX-License-Identifier: MPL-2.0
"""Code Mode on the runner: a `run_code` program with a tool bridge (brain-assist SPEC §996).

`/python/run` is one request, one answer. A program that calls tools needs a conversation: the program asks for
a tool, brain-assist runs it (its authorisation, its audit, its rules) and answers, the program goes on. The
transport is a STEP PROTOCOL in which every connection is brain-assist's (this service never calls out, the
sandbox never reaches anything):

    POST /python/bridge/start        {code, prelude, tools, timeout_s, max_calls} -> {id, call} | {id, done, ...}
    POST /python/bridge/<id>/reply   {ok, text}                                   -> {id, call} | {id, done, ...}
    POST /python/bridge/<id>/abort                                                -> {id, done, ...}

`call` is `{tool, args}`; `done` carries `{ok, stdout, error, calls}`. The sandbox is the python tool's, with
two differences: a COLD container whose memory limit is the program's own (CODE_BRIDGE_MEM, default 256m, no
numpy/pandas preload: a warm worker could not honour 256 MiB), and no scratch, no inputs, no files back. Same
hardening: no network, read-only root, cap-drop ALL, tmpfs only, no environment beyond the language's.

The runner enforces the wall clock (CODE_BRIDGE_WALL_S, default 30, the bridged calls' time included), the call
cap and a reaper that kills a run brain-assist abandoned. It never decides what a tool may do: it only knows the
name list it was given, and brain-assist checks every call again.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional

from . import pyexec, sandbox
from .config import settings
from .pyexec import PyError

log = logging.getLogger("code_runner.pybridge")

NAME_PREFIX = "eri-bridge-"
MAX_CALLS = 50
MAX_WALL_S = 30.0
MAX_RUNS = 4                    # at once
MAX_PRELUDE = 200_000
MAX_TOOLS = 300
MAX_OUTPUT = 20_000
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
GRACE_S = 10.0                  # past the deadline the reaper kills a run nobody answers for


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def wall_s() -> float:
    return float(max(1, min(int(MAX_WALL_S), _env_int("CODE_BRIDGE_WALL_S", int(MAX_WALL_S)))))


def mem() -> str:
    return os.environ.get("CODE_BRIDGE_MEM", "").strip() or "256m"


def bridge_argv(s, name: str, env_host_dir: str) -> List[str]:
    """The python tool's worker argv with this module's differences: the program's own memory limit (swap equal,
    so nothing hides in swap), the bridge worker as the entry point, a small /work and no pool label."""
    argv = list(pyexec.worker_argv(s, name, env_host_dir))
    m = mem()
    for i, a in enumerate(argv[:-1]):
        if a in ("--memory", "--memory-swap"):
            argv[i + 1] = m
        elif a == "--label":
            argv[i + 1] = f"{sandbox.LABEL}=py-bridge"
        elif a == "--tmpfs" and argv[i + 1].startswith(f"{pyexec.WORK}:"):
            argv[i + 1] = argv[i + 1].replace("size=512m", "size=16m")
    if argv[-1] != "eri_pyworker":
        raise RuntimeError("worker argv changed shape: update bridge_argv")
    argv[-1] = "eri_bridge"
    return argv


@dataclass
class Run:
    id: str
    name: str
    pipe: Any
    tools: frozenset
    max_calls: int
    deadline: float
    calls: int = 0
    task: Optional[asyncio.Task] = None
    finished: bool = False


RUNS: Dict[str, Run] = {}

#: tests replace these two: how a worker pipe is made, and the package environment
Spawn = Callable[[str], Awaitable[Any]]


async def _default_spawn(name: str) -> Any:
    s = settings()
    env = await pyexec.pool().ensure_env()
    pipe = sandbox.Pipe(bridge_argv(s, name, s.host_path(env.path)), name)
    await pipe.start()
    return pipe


spawn: Spawn = _default_spawn


def clean_job(body: Dict[str, Any]) -> Dict[str, Any]:
    code, prelude, tools = body.get("code"), body.get("prelude") or "", body.get("tools")
    if not isinstance(code, str) or not code.strip():
        raise PyError("python.no_code", "code is required", 422)
    if len(code) > pyexec.MAX_CODE_CHARS:
        raise PyError("python.code_too_long", f"code over {pyexec.MAX_CODE_CHARS} characters", 422)
    if not isinstance(prelude, str) or len(prelude) > MAX_PRELUDE:
        raise PyError("python.prelude", "the prelude is not a string of a sane size", 422)
    if (not isinstance(tools, list) or len(tools) > MAX_TOOLS
            or not all(isinstance(t, str) and _IDENT.match(t) for t in tools)):
        raise PyError("python.tools", "tools must be a list of identifiers", 422)
    try:
        t = float(body.get("timeout_s") or wall_s())
        mc = int(body.get("max_calls") or MAX_CALLS)
    except (TypeError, ValueError):
        raise PyError("python.limits", "timeout_s and max_calls must be numbers", 422) from None
    return {"code": code, "prelude": prelude, "tools": list(dict.fromkeys(tools)),
            "timeout_s": max(0.5, min(t, wall_s())), "max_calls": max(1, min(mc, MAX_CALLS))}


def _done(run: Run, **res: Any) -> Dict[str, Any]:
    out = {"id": run.id, "done": True, "ok": False, "stdout": "", "error": "", "calls": run.calls}
    out.update({k: v for k, v in res.items() if k in ("ok", "stdout", "error", "calls")})
    return out


async def _finish(run: Run) -> None:
    run.finished = True
    RUNS.pop(run.id, None)
    if run.task is not None and run.task is not asyncio.current_task():
        run.task.cancel()
    try:
        await run.pipe.stop(settings())
    except Exception:  # noqa: BLE001
        log.warning("bridge worker %s did not stop cleanly", run.name)


async def _reap(run: Run) -> None:
    """A run brain-assist stopped answering for is killed shortly after its deadline."""
    try:
        await asyncio.sleep(max(0.0, run.deadline - time.monotonic()) + GRACE_S)
    except asyncio.CancelledError:
        return
    if not run.finished:
        log.warning("bridge run %s abandoned: killed", run.id)
        await _finish(run)


async def _next(run: Run) -> Dict[str, Any]:
    """Wait for the worker's next line: a call, or the end."""
    left = run.deadline - time.monotonic() + 3          # the worker's own alarm fires first, normally
    try:
        line = await asyncio.wait_for(run.pipe.readline(), max(0.5, left))
    except asyncio.TimeoutError:
        await _finish(run)
        return _done(run, error=f"TimeoutError: the program ran for more than {wall_s():g} s and was stopped")
    if not line:
        tail = (getattr(run.pipe, "stderr_tail", "") or "").strip()[-300:]
        await _finish(run)
        return _done(run, error=f"the sandbox was stopped before answering: memory limit ({mem()}) or time limit "
                     "reached" + (f" ({tail})" if tail else ""))
    try:
        msg = json.loads(line)
    except ValueError:
        await _finish(run)
        return _done(run, error="the sandbox answered something unreadable")
    if not isinstance(msg, dict):
        await _finish(run)
        return _done(run, error="unexpected sandbox answer")
    if msg.get("done"):
        out = _done(run, ok=bool(msg.get("ok")), stdout=str(msg.get("stdout") or "")[:MAX_OUTPUT],
                    error=str(msg.get("error") or ""), calls=int(msg.get("calls") or run.calls))
        await _finish(run)
        return out
    call = msg.get("call")
    if not isinstance(call, dict) or not isinstance(call.get("tool"), str) or not isinstance(call.get("args"), dict):
        await _finish(run)
        return _done(run, error="the sandbox sent a malformed tool call")
    run.calls += 1
    if call["tool"] not in run.tools or run.calls > run.max_calls:
        # the worker already refuses both; a worker that does not is not trusted: stopped here
        await _finish(run)
        return _done(run, error=(f"more than {run.max_calls} tool calls" if run.calls > run.max_calls
                                 else f"{call['tool']}: not available in run_code"))
    return {"id": run.id, "call": {"tool": call["tool"], "args": call["args"]}}


async def start(body: Dict[str, Any]) -> Dict[str, Any]:
    s = settings()
    if not s.py_enabled:
        raise PyError("python.disabled", "the python tool is turned off (CODE_PYTHON=0)")
    job = clean_job(body)
    if len(RUNS) >= MAX_RUNS:
        raise PyError("python.busy", "too many programs at once: try again in a moment", 429)
    rid = uuid.uuid4().hex[:16]
    name = NAME_PREFIX + rid
    t0 = time.monotonic()
    pipe = await spawn(name)
    run = Run(id=rid, name=name, pipe=pipe, tools=frozenset(job["tools"]), max_calls=job["max_calls"],
              deadline=t0 + job["timeout_s"])
    RUNS[rid] = run
    run.task = asyncio.get_running_loop().create_task(_reap(run))
    try:
        ready = await asyncio.wait_for(pipe.readline(), 90)
    except asyncio.TimeoutError:
        ready = None
    if not ready:
        await _finish(run)
        raise PyError("python.start_failed", "the Python sandbox did not start: "
                      + ((getattr(pipe, "stderr_tail", "") or "").strip()[-300:] or "no output"))
    run.deadline = time.monotonic() + job["timeout_s"]         # the clock starts when the program does
    await pipe.send({"code": job["code"], "prelude": job["prelude"], "tools": job["tools"],
                     "timeout_s": job["timeout_s"], "max_calls": job["max_calls"], "max_output": MAX_OUTPUT})
    return await _next(run)


def _get(rid: str) -> Run:
    run = RUNS.get(rid)
    if run is None or run.finished:
        raise PyError("python.no_run", "no such program (finished, stopped or timed out)", 404)
    return run


async def reply(rid: str, ok: bool, text: str) -> Dict[str, Any]:
    run = _get(rid)
    if time.monotonic() > run.deadline + 3:
        await _finish(run)
        return _done(run, error=f"TimeoutError: the program ran for more than {wall_s():g} s and was stopped")
    try:
        await run.pipe.send({"ok": bool(ok), "text": str(text or "")[:200_000]})
    except (ConnectionResetError, BrokenPipeError):
        pass                    # the worker ended on its own (its alarm): its last line is still to be read
    return await _next(run)


async def abort(rid: str) -> Dict[str, Any]:
    run = RUNS.get(rid)
    if run is None:
        return {"id": rid, "done": True, "ok": False, "stdout": "", "error": "already finished", "calls": 0}
    await _finish(run)
    return _done(run, error="the program was stopped")


async def shutdown() -> None:
    for run in list(RUNS.values()):
        await _finish(run)
