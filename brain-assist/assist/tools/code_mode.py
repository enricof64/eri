# SPDX-License-Identifier: MPL-2.0
"""Code Mode pilot: `run_code`, ONE tool that lets the model chain many READ-ONLY tool calls in a short
Python program (SPEC §996).

Why: an aggregation ("spending per category over 12 months, every account") costs one model round trip per
call, and the model adds the numbers in its head. Here it writes one program; the loops, filters and sums run
outside the model and only what the program prints comes back. It is OFF by default (`CODE_MODE=off`), a
pack of its own (`code_mode`) that the model loads with `load_tools` only when it expects about five calls
or more, so with few calls nothing changes and its schema costs nothing.

Safety, in layers (the boundary is the dispatcher in THIS file, never the stub module):

- the program runs in code-runner's network-less sandbox (`/python/bridge/*`, a cold container, 256 MiB, no
  environment, no secrets, 30 s wall clock); it can only talk to us through ONE bridge call;
- every bridge call goes through `Bridge.call`: a frozen name set (read-only tools of this turn's packs, fail
  closed when the metadata is missing), `argcheck`, `spaces.tool_allowed`, `ctx.may_call`, then the SAME
  `_exec_tool` path as a normal call (policy by class, privacy guards, idempotency, audit line with
  `via=code_mode step=<id>`);
- hard limits: 50 bridged calls, 2 programs per turn, output cut with a marker and wrapped as untrusted data.

Nothing here writes: a tool with side effects is not in the bridge, and the runner is told the name list too.
"""
from __future__ import annotations

import asyncio
import hashlib
import keyword
import logging
import os
import time
import uuid
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Dict, List, Optional, Protocol, Tuple

from .. import ratelimit, toollog
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report
from ..untrusted import OPEN_PREFIX, CLOSE, wrap_untrusted

log = logging.getLogger("brain-assist.code_mode")

NAME = "run_code"
PACK = "code_mode"
VIA = "code_mode"

WALL_S = 30                 # the whole program, bridged calls included
MAX_CALLS = 50              # bridged calls per program
MAX_PROGRAMS_PER_TURN = 2
MAX_CODE_CHARS = 20_000
OUT_CHARS = 4000            # what the model reads back
MAX_STUB_CHARS = 14_000     # the generated module's size; tools beyond it are neither shown nor bridged
MAX_ARG_CHARS = 20_000      # one bridged call's arguments, serialised
RESULT_CHARS = 16_000       # one bridged result, as the PROGRAM reads it (the central cap is for the model's context)

#: Read-only is not the same as safe. These are never bridged whatever their metadata says.
DENY = frozenset({
    NAME, "python", "load_tools", "use_tool",              # recursion / the sandbox itself
    "ask_user", "ask_caller", "consult_agent",             # end the turn or recurse into another agent
    "estrai_da_documenti",                                 # may start a background job
    "share_stage",                                         # stages a link
    "web_search", "read_url",                              # a URL carries data out: --network none does not stop it
    "location", "nearby_places", "weather", "percorso", "isocrona",   # may suspend the turn waiting for the phone
    "camera_look", "background_task_status", "research_status", "load_skill",
})


# ── the flag ────────────────────────────────────────────────────────────────

def _truthy(v: str) -> bool:
    return (v or "").strip().lower() in ("1", "on", "true", "yes")


def enabled(user_id: str = "") -> bool:
    """`CODE_MODE=on` (default off); `CODE_MODE_USERS` (commas) limits `on` to those users, like `TOOL_PACKS_USERS`."""
    if not _truthy(os.environ.get("CODE_MODE", "")):
        return False
    users = tuple(u.strip().lower() for u in os.environ.get("CODE_MODE_USERS", "").split(",") if u.strip())
    return not users or (user_id or "").strip().lower() in users


def available(principal: Any = None) -> bool:
    """The flag for this person AND a code-runner to run the program in."""
    uid = getattr(principal, "user_id", "") if principal is not None else ""
    if not enabled(uid):
        return False
    from ..code import service as csvc
    c = csvc.cfg()
    return bool(c["url"] and c["token"])


def agent_listed(agent: Any) -> bool:
    """`CODE_MODE_AGENTS` (commas of agent names or ids, lower case; default none): the SCOPED agents whose turns get
    `run_code`, over THEIR connectors only (e.g. the Finance agent's read-only operations)."""
    raw = tuple(u.strip().lower() for u in os.environ.get("CODE_MODE_AGENTS", "").split(",") if u.strip())
    return bool(raw) and any(str(getattr(agent, a, "") or "").strip().lower() in raw for a in ("name", "id"))


def offer(principal: Any = None, agent: Any = None) -> List[str]:
    """The names this turn's pack table gets (`packs.available` keeps only what a profile's pack lists):
    `run_code` when the flag is on for the person, none otherwise: flag off = the pack does not exist.
    An agent turn also needs the agent to be listed in `CODE_MODE_AGENTS`."""
    if agent is not None and not agent_listed(agent):
        return []
    return [NAME] if available(principal) else []


# ── which tools are in the bridge ────────────────────────────────────────────

def bridgeable(name: str, tool: Optional[ServerTool]) -> bool:
    """A tool the bridge may expose. Fail closed: no metadata, no bridge.
    Needs ALL of: not on the denylist, a plain Python identifier (it becomes a function), declared read-only
    (built-in: `eval.policy.READ_ONLY`; MCP/OpenAPI: `read_only is True`) and `idempotency == "natural"`."""
    if tool is None or name in DENY or not name.isidentifier() or keyword.iskeyword(name):
        return False
    from .. import egress
    if name in egress.EGRESS_AFTER_PRIVATE:
        return False
    from ..eval import policy
    read_only = name in policy.READ_ONLY or (getattr(tool, "read_only", False) is True and "__" in name)
    return bool(read_only and getattr(tool, "idempotency", "") == "natural")


_PY = {"string": "str", "integer": "int", "number": "float", "boolean": "bool", "array": "list", "object": "dict"}


def _py_type(spec: Any) -> str:
    t = (spec or {}).get("type") if isinstance(spec, dict) else None
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), None)
    return _PY.get(t or "", "object")


def _doc(text: str) -> str:
    """A docstring-safe, short version of a description."""
    d = " ".join(str(text or "").split())[:420]
    return d.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')


def _signature(name: str, tool: ServerTool) -> Optional[Tuple[str, str]]:
    """`(def line, docstring body)` of a tool's stub, None when its schema cannot be a Python signature."""
    schema = tool.parameters or {}
    props = schema.get("properties") or {}
    req = set(schema.get("required") or [])
    parts: List[str] = []
    notes: List[str] = []
    for k, v in props.items():
        if not isinstance(k, str) or not k.isidentifier() or keyword.iskeyword(k) or k.startswith("_"):
            return None
        ann = _py_type(v)
        parts.append(f"{k}: {ann}" if k in req else f"{k}: {ann} = None")
        desc = str((v or {}).get("description") or "") if isinstance(v, dict) else ""
        enum = (v or {}).get("enum") if isinstance(v, dict) else None
        if isinstance(enum, list) and enum:
            desc = (desc + " " if desc else "") + "One of: " + ", ".join(map(str, enum[:10])) + "."
        desc = _doc(desc)                       # AFTER the enum is appended: a connector's value is text too
        if desc:
            notes.append(f"{k}: {desc}")
    sig = f"def {name}(" + ("*, " + ", ".join(parts) if parts else "") + ") -> str:"
    body = _doc(tool.description)
    if notes:
        body += "\n    Args:\n" + "\n".join(f"        {n}" for n in notes)
    # the return shape: built-in tools and connectors answer TEXT, never a parsed object
    body += "\n    Returns: plain text (not JSON). Print a slice of it first when unsure of the format; parse it with str methods or re."
    return sig, body


def select(tools: Dict[str, ServerTool]) -> Dict[str, Tuple[str, str]]:
    """`{name: (def line, doc)}` for the tools that fit a Python signature and the stub size budget, in order."""
    out: Dict[str, Tuple[str, str]] = {}
    used = 0
    for name, t in tools.items():
        sg = _signature(name, t)
        if sg is None:
            continue
        size = len(sg[0]) + len(sg[1]) + 40
        if used + size > MAX_STUB_CHARS:
            break
        used += size
        out[name] = sg
    return out


def bridge_tools(avail: Dict[str, List[str]]) -> Dict[str, ServerTool]:
    """The read-only tools of the packs this turn's person is offered (`avail` is already filtered by
    visibility, features, agent and space), ordered, each one safe to bridge and shown in the stubs."""
    from . import packs
    cand: Dict[str, ServerTool] = {}
    for pid, names in (avail or {}).items():
        if pid == PACK:
            continue
        for n in names:
            t = packs.tool(n, avail)
            if bridgeable(n, t):
                cand.setdefault(n, t)       # type: ignore[arg-type]
    chosen = select(cand)
    return {n: cand[n] for n in chosen}


def prelude_source(tools: Dict[str, ServerTool]) -> str:
    """The generated module the program runs after: one typed function per tool, each a single bridge call.
    (`_call` is provided by the sandbox worker.) Only a convenience: the dispatcher is the boundary."""
    sel = select(tools)
    lines: List[str] = []
    for n, (sig, doc) in sel.items():
        argnames = list((tools[n].parameters or {}).get("properties") or {})
        payload = "{" + ", ".join(f"{a!r}: {a}" for a in argnames) + "}"
        lines.append(f'{sig}\n    """{doc}"""\n    return _call({n!r}, {payload})\n')
    return "\n".join(lines)


def stubs_text(avail: Dict[str, List[str]]) -> str:
    """What `load_tools(["code_mode"])` adds after the schema: the stub module as the model reads it (signatures
    and docstrings, no bodies), the rules of the sandbox, and the calling convention."""
    tools = bridge_tools(avail)
    sel = select(tools)
    if not sel:
        return "(no read-only tool is available to run_code in this conversation: call the tools directly)"
    head = ("run_code runs ONE Python 3 program with these functions already defined (do not import them; keyword "
            "arguments only; every call returns a str). The program has no network, no files that last, 30 s, "
            f"at most {MAX_CALLS} tool calls; it cannot write or send anything. print() only what you need "
            f"(about {OUT_CHARS} characters come back). A failed call raises RuntimeError.\n```python")
    body = "\n".join(f'{sg}\n    """{doc}"""\n    ...\n' for sg, doc in sel.values())
    return head + "\n" + body + "```"


# ── the dispatcher ───────────────────────────────────────────────────────────

def _unwrap(out: str) -> str:
    """A tool result as the program reads it: our `<dati_esterni>` wrapper peeled off (the program's final
    output is wrapped again as a whole before the model sees it). A result cut by the central cap ends with
    its closed block and a truncation note outside it: the note is kept, as a last line."""
    s = out if isinstance(out, str) else str(out or "")
    t = s.strip()
    if not t.startswith(OPEN_PREFIX):
        return s
    end = t.rfind(CLOSE)
    nl = t.find("\n")
    if end < 0 or nl < 0 or nl > end:
        return s
    body = t[nl + 1:end].strip("\n")
    note = t[end + len(CLOSE):].strip()
    return body + (("\n" + note) if note else "")


class CapExceeded(Exception):
    """The program asked for more than MAX_CALLS bridged calls."""


class Bridge:
    """The ONE dispatcher of a program's calls: counts them, checks them, runs them like normal calls."""

    def __init__(self, ctx: ToolContext, tools: Dict[str, ServerTool], step: str):
        self.ctx = ctx
        self.tools = dict(tools)            # frozen for this run: nothing the program does adds a name
        self.step = step
        self.calls = 0
        self.refused = 0
        self.entries: List[Dict[str, Any]] = []

    def _log(self, name: str, source: str, err: str) -> None:
        tok = toollog.VIA.set(f"{VIA} step={self.step}")
        try:
            self.entries.append(toollog.emit(self.ctx.turn_id, self.ctx.principal.user_id, name, source, None,
                                             None, 0, False, err))
        finally:
            toollog.VIA.reset(tok)

    async def call(self, name: Any, args: Any) -> Tuple[bool, str]:
        """`(ok, text)` for one bridged call. Raises `CapExceeded` over the cap (the run is then stopped)."""
        self.calls += 1
        if self.calls > MAX_CALLS:
            raise CapExceeded()
        ctx = self.ctx
        name = name if isinstance(name, str) else ""
        t = self.tools.get(name)
        if t is None:
            self.refused += 1
            self._log(name or "?", "refused", "code_mode.not_bridged")
            return False, f"{name or '?'}: not available in run_code (only the listed read-only functions are)."
        if not isinstance(args, dict):
            return False, f"{name}: arguments must be keywords."
        if len(repr(args)) > MAX_ARG_CHARS:
            return False, f"{name}: arguments too large."
        from . import argcheck
        errs = argcheck.errors(t.parameters, args)
        if errs:
            self._log(name, "invalid_args", "args.invalid")
            return False, f"{name}: {'; '.join(errs)}."
        args = argcheck.coerce(t.parameters, args)
        from .. import spaces
        if not spaces.tool_allowed(ctx.principal, name) or (ctx.may_call is not None and not ctx.may_call(name)):
            self.refused += 1
            self._log(name, "refused", "tool.not_offered")
            return False, f"{name}: tool not available in this conversation."
        from .. import orchestrator as _o
        import json
        tok = toollog.VIA.set(f"{VIA} step={self.step}")
        try:
            _cid, _n, out, ok, _ms, entry = await _o._exec_tool(ctx, {"id": f"cm{self.calls}", "function": {
                "name": name, "arguments": json.dumps(args, ensure_ascii=False)}})
        finally:
            toollog.VIA.reset(tok)
        entry["via"] = VIA
        entry["step"] = self.step
        self.entries.append(entry)
        return bool(ok), _unwrap(out)


# ── the sandbox side ─────────────────────────────────────────────────────────

class Result:
    def __init__(self, ok: bool, stdout: str = "", error: str = "", timed_out: bool = False):
        self.ok, self.stdout, self.error, self.timed_out = ok, stdout, error, timed_out


class Executor(Protocol):
    async def run(self, code: str, prelude: str, names: List[str], bridge: Bridge) -> Result: ...


class RunnerExecutor:
    """code-runner's step protocol (`/python/bridge/*`): every connection is OURS (brain-assist asks, the runner
    answers), so the sandbox never reaches back. `start` returns the program's first bridged call or its end;
    each `reply` carries our answer and returns the next call or the end."""

    async def run(self, code: str, prelude: str, names: List[str], bridge: Bridge) -> Result:
        from ..code import service as csvc
        deadline = time.monotonic() + WALL_S
        body = {"code": code, "prelude": prelude, "tools": names, "timeout_s": WALL_S, "max_calls": MAX_CALLS}
        try:
            r = await csvc.runner("POST", "/python/bridge/start", body, timeout=WALL_S + 15)
            while True:
                rid = r.get("id")
                if r.get("done"):
                    return Result(bool(r.get("ok")), str(r.get("stdout") or ""), str(r.get("error") or ""))
                call = r.get("call") or {}
                if time.monotonic() >= deadline:
                    await self._abort(rid)
                    return Result(False, "", f"TimeoutError: the program ran for more than {WALL_S} s and was stopped", True)
                try:
                    ok, text = await bridge.call(call.get("tool"), call.get("args"))
                except CapExceeded:
                    await self._abort(rid)
                    return Result(False, "", f"the program made more than {MAX_CALLS} tool calls and was stopped")
                r = await csvc.runner("POST", f"/python/bridge/{rid}/reply", {"ok": ok, "text": text},
                                      timeout=max(5.0, deadline - time.monotonic()) + 15)
        except ApiError as e:
            return Result(False, "", f"the sandbox is not available right now ({e.message})")

    @staticmethod
    async def _abort(rid: Any) -> None:
        from ..code import service as csvc
        try:
            await csvc.runner("POST", f"/python/bridge/{rid}/abort", {}, timeout=10)
        except Exception:  # noqa: BLE001 — the runner's own deadline stops it anyway
            log.warning("code_mode: abort of %s not delivered", rid)


_EXECUTOR: Optional[Executor] = None        # a test swaps it


def executor() -> Executor:
    return _EXECUTOR or RunnerExecutor()


# ── the tool ────────────────────────────────────────────────────────────────

_PROGRAMS: "OrderedDict[str, int]" = OrderedDict()


def _count_program(turn_id: str) -> int:
    n = _PROGRAMS.get(turn_id, 0) + 1
    _PROGRAMS[turn_id] = n
    _PROGRAMS.move_to_end(turn_id)
    while len(_PROGRAMS) > 512:
        _PROGRAMS.popitem(last=False)
    return n


def _cut(text: str) -> str:
    text = (text or "").rstrip()
    if len(text) <= OUT_CHARS:
        return text
    return text[:OUT_CHARS] + f"\n[output cut: {len(text) - OUT_CHARS} more characters; print less, e.g. totals or a top-N]"


async def _run_code(ctx: ToolContext, args: Dict[str, Any]) -> str:
    code = args.get("code")
    if not isinstance(code, str) or not code.strip():
        return "run_code: 'code' (a Python program as a string) is required."
    if len(code) > MAX_CODE_CHARS:
        return f"run_code: the program is over {MAX_CODE_CHARS} characters; make it shorter."
    pk = getattr(ctx, "packs", None)
    if pk is None or not available(ctx.principal):
        return "run_code: not available in this conversation; call the tools directly."
    if _count_program(ctx.turn_id) > MAX_PROGRAMS_PER_TURN:
        report(source="code_mode", err="code_mode.programs_per_turn")
        return (f"run_code: at most {MAX_PROGRAMS_PER_TURN} programs per turn. Answer with what you have, "
                "or use the tools directly.")
    try:
        ratelimit.check("expensive", ctx.principal.user_id)
    except ApiError as e:
        report(source="code_mode", err="code_mode.rate_limited")
        return f"run_code: {e.message}"
    tools = bridge_tools(pk.avail)
    if not tools:
        return "run_code: no read-only tool is available to it here; call the tools directly."
    step = uuid.uuid4().hex[:8] + "-" + hashlib.sha256(code.encode()).hexdigest()[:8]
    bridge = Bridge(ctx, tools, step)
    sel = select(tools)
    names = list(sel)
    t0 = time.monotonic()
    res = await executor().run(code, prelude_source({n: tools[n] for n in names}), names, bridge)
    secs = time.monotonic() - t0
    log.info("code_mode step=%s user=%s calls=%d refused=%d ok=%s secs=%.1f", step, ctx.principal.user_id,
             bridge.calls, bridge.refused, res.ok, secs)
    report(source="code_mode", results=min(bridge.calls, MAX_CALLS), detail=f"{min(bridge.calls, MAX_CALLS)} calls",
           err=None if res.ok else ("code_mode.timeout" if res.timed_out else "code_mode.error"))
    parts: List[str] = []
    out = _cut(res.stdout)
    parts.append("Output:\n" + (wrap_untrusted("run_code output", out) if out else
                               "(nothing printed — print() what you need)"))
    if not res.ok:
        parts.append("Error:\n" + wrap_untrusted("run_code error", (res.error or "unknown error")[-1500:])
                     + "\nFix the program and run it again, or use the tools directly.")
    parts.append(f"[{min(bridge.calls, MAX_CALLS)} tool calls in {secs:.1f} s]")
    return "\n\n".join(parts)


register(ServerTool(
    NAME,
    "Run ONE short Python 3 program that calls many read-only tools in loops and filters, and get only what it "
    "prints. Use it when you expect about 5 or more calls (a scan per month, per account or per item, sums, "
    "top-N, counting); for 1-3 calls use the tools directly. The functions it can call are listed when the "
    "code_mode pack is loaded. No network, 30 s, at most 50 tool calls, read-only.",
    {"type": "object", "properties": {
        "code": {"type": "string", "description": "the Python program; call the listed functions with keyword "
                                                   "arguments and print() the result"}},
     "required": ["code"]},
    _run_code, source="code_mode", timeout_s=WALL_S + 60, feature="code_mode",
    hint="run_code: write the whole aggregation as one program (loops, sums, top-N) and print only the answer "
         "figures; never repeat it with the same code; do not use it for 1-3 calls.",
    idempotency="natural"))


# ── the nudge ────────────────────────────────────────────────────────────────

NUDGE_TEXT = "Consider load_tools(code_mode) to batch the remaining calls into one program."
_SEEN: "OrderedDict[str, int]" = OrderedDict()      # turn id -> model tool calls so far (-1 = nudged already)


def nudge_after() -> int:
    """`CODE_MODE_NUDGE_AFTER` (default 6, 0 = off): the model's tool call after which the hint is given."""
    try:
        return max(0, int(os.environ.get("CODE_MODE_NUDGE_AFTER", "") or 6))
    except ValueError:
        return 6


def nudge(ctx: ToolContext, name: str, out: Any, ok: bool, entry: Dict[str, Any]) -> Any:
    """After the Nth tool call of a turn, once: a short hint at the end of THAT result (the volatile tail; the
    stable prefix is untouched). Never with the flag off, the pack unavailable or already loaded, nor on the result
    of a call that is not a read-only tool of the bridge's kind (a write)."""
    n = nudge_after()
    pk = getattr(ctx, "packs", None)
    if n <= 0 or pk is None or name in ("load_tools", "use_tool") or not isinstance(out, str) or toollog.VIA.get():
        return out
    if PACK not in pk.avail or PACK in pk.loaded or not available(ctx.principal):
        return out
    tid = ctx.turn_id
    c = _SEEN.get(tid, 0)
    if c < 0:
        return out
    c += 1
    _SEEN[tid] = c
    _SEEN.move_to_end(tid)
    while len(_SEEN) > 512:
        _SEEN.popitem(last=False)
    if c < n:
        return out
    from ..eval import policy
    from ..tool_core import REGISTRY
    t = ctx.extra_tools.get(name) or REGISTRY.get(name)
    if not ok or t is None or not (name in policy.READ_ONLY or getattr(t, "read_only", False) is True):
        return out                              # keeps counting: the next read-only call may carry it
    _SEEN[tid] = -1
    entry["code_mode_nudge"] = True
    log.info("code_mode_nudge turn=%s user=%s calls=%d", tid, ctx.principal.user_id, c)
    return out + "\n\n" + NUDGE_TEXT
