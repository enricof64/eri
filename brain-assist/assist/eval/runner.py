# SPDX-License-Identifier: MPL-2.0
"""Runs an eval set against the live ERI, read-only (SPEC §162.3).

Each case is ONE real turn of plain ERI (`orchestrator.start_turn`) for the
chosen user, as the app would run it — same prompt, tools, model and
reasoning preference — with `channel["eval"]`: nothing is recorded (no
conversation, no memory, no episode), only read-only tools run, approvals
and pushes cannot start (`policy`). The session lives in THIS process only
(`docker exec … python -m`), never in the server's. After the run every
store next to the history is scanned for rows that carry a case question:
the count must be 0 (`pollution`).
"""
from __future__ import annotations

import asyncio
import glob
import json
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import cases as cases_mod
from . import fixtures as fixtures_mod

SOURCE_CHARS = 20000          # tool results kept per case for `verify-bench`


def eval_dir() -> Path:
    from ..datadir import data_dir
    return Path(os.getenv("EVAL_DIR", "").strip() or os.path.join(data_dir(), "eval"))


#: sets shipped with the code (synthetic prompts, no personal data): SPEC §180.9
BUNDLED = Path(__file__).with_name("sets")


def set_path(name: str) -> Path:
    """A set file: a path, else `EVAL_DIR/cases/<name>` (the person's own
    sets win), else a bundled set (`assist/eval/sets/<name>`)."""
    p = Path(name)
    if p.suffix and p.exists():
        return p
    for d in (eval_dir() / "cases", BUNDLED):
        for ext in (".json", ".yaml", ".yml"):
            q = d / f"{name}{ext}"
            if q.exists():
                return q
    raise FileNotFoundError(f"no case set {name!r} in {eval_dir() / 'cases'} nor {BUNDLED}")


def save_run(run: Dict[str, Any]) -> Path:
    d = eval_dir() / "runs"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{run['run_id']}.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)
    return p


def load_run(run_id: str) -> Dict[str, Any]:
    p = Path(run_id)
    if not p.exists():
        p = eval_dir() / "runs" / f"{run_id}.json"
    return json.loads(p.read_text(encoding="utf-8"))


def list_runs() -> List[Dict[str, Any]]:
    out = []
    for p in sorted((eval_dir() / "runs").glob("*.json")):
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            continue
        t = r.get("totals") or {}
        out.append({"run_id": r.get("run_id"), "set": r.get("set"), "started": r.get("started"),
                    "ok": t.get("ok"), "n": t.get("n"), "model": (r.get("config") or {}).get("model")})
    return out


# ── pollution ───────────────────────────────────────────────────────────────

def _stores() -> List[str]:
    hist = os.getenv("CHAT_HISTORY_STORE", "/data/history.sqlite")
    d = os.path.dirname(hist) or "."
    return sorted(p for p in glob.glob(os.path.join(d, "*.sqlite")) if ".bak" not in p)


def pollution(since: float, needles: List[str]) -> Dict[str, Any]:
    """Rows written since `since` in every store next to the history that
    contain one of `needles` (the case questions), plus the memory episodes
    of the eval token. Read-only connections; never raises."""
    needles = [n[:48] for n in needles if len(n) >= 8]
    hits: List[Dict[str, Any]] = []
    new_rows: Dict[str, int] = {}
    unread: List[str] = []
    for path in _stores():
        c = None
        for uri in (f"file:{path}?mode=ro", f"file:{path}?mode=ro&immutable=1"):
            try:
                c = sqlite3.connect(uri, uri=True, timeout=5)
                tables = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")]
                break
            except sqlite3.Error:
                # a read-only mount of a WAL database: no -shm can be created
                if c is not None:
                    c.close()
                c = None
        if c is None:
            unread.append(os.path.basename(path))
            continue
        try:
            for t in tables:
                try:
                    cols = [r[1] for r in c.execute(f'PRAGMA table_info("{t}")')]
                except sqlite3.Error:
                    continue
                tcol = next((x for x in ("created_at", "created", "ts", "updated_at") if x in cols), None)
                if tcol is None:
                    continue
                try:
                    rows = c.execute(f'SELECT * FROM "{t}" WHERE "{tcol}" >= ?', (since,)).fetchall()
                except sqlite3.Error:
                    continue
                if rows:
                    new_rows[f"{os.path.basename(path)}:{t}"] = len(rows)
                for row in rows:
                    blob = " ".join(str(v) for v in row if isinstance(v, str))
                    if "token_name" in cols and row[cols.index("token_name")] == "eval":
                        hits.append({"store": os.path.basename(path), "table": t, "why": "eval token"})
                        continue
                    n = next((n for n in needles if n in blob), None)
                    if n:
                        hits.append({"store": os.path.basename(path), "table": t, "why": n})
        finally:
            c.close()
    return {"ok": not hits, "hits": hits, "new_rows": new_rows, "unread": unread}


# ── identity of the run, GPU load ───────────────────────────────────────────

def build_identity() -> Dict[str, str]:
    """What code the run measured: the image tag or sha the container was
    started with (`IMAGE_TAG` / `GIT_SHA`, set in its compose), else the git
    head of the source tree when there is one. Empty strings when unknown:
    a run never fails for that."""
    import subprocess
    from .. import __version__
    img = os.getenv("EVAL_IMAGE", "").strip() or os.getenv("IMAGE_TAG", "").strip()
    sha = os.getenv("GIT_SHA", "").strip()
    if not sha:
        try:
            sha = subprocess.run(["git", "-C", str(Path(__file__).resolve().parent), "rev-parse", "--short=8", "HEAD"],
                                 capture_output=True, text=True, timeout=3).stdout.strip()
        except Exception:  # noqa: BLE001
            sha = ""
    return {"image": img or sha, "git_sha": sha, "version": __version__}


def gpu_state(running: Any, own: List[str]) -> Dict[str, Any]:
    """`gpu_busy` from llama-swap's `/running` (`{"running": [{"model", "state"}]}`):
    busy when a model is loading or stopping (somebody is swapping) or when a
    model other than the ones this run uses is loaded. It cannot see requests
    in flight: a quiet but loaded neighbour reads as busy, a busy one that
    uses the same model reads as idle. None = unknown."""
    rows = (running or {}).get("running") if isinstance(running, dict) else None
    if not isinstance(rows, list):
        return {"gpu_busy": None, "running": None}
    names = [str(r.get("model") or "") for r in rows if isinstance(r, dict)]
    moving = [str(r.get("model")) for r in rows if isinstance(r, dict) and str(r.get("state") or "ready") != "ready"]
    foreign = [n for n in names if n and n not in own]
    return {"gpu_busy": bool(moving or foreign), "running": names, "foreign": foreign, "moving": moving}


async def probe_gpu(own: List[str]) -> Dict[str, Any]:
    url = os.getenv("EVAL_LLAMA_SWAP_URL", "http://llama-swap:8080").rstrip("/") + "/running"
    try:
        from .. import http
        r = await http.client().get(url, timeout=3)
        return gpu_state(r.json() if r.status_code == 200 else None, own)
    except Exception:  # noqa: BLE001 — a probe never fails a run
        return {"gpu_busy": None, "running": None}


# ── one case ────────────────────────────────────────────────────────────────

async def _principal(user: str):
    from .. import brain
    from ..auth import Principal
    reg = await brain.registry()
    u = (reg.get("users") or {}).get(user) or {}
    scopes = tuple(dict.fromkeys([user] + list(u.get("memberships") or [])))
    return Principal(user, scopes, "eval", user, display_name=u.get("display_name") or "")


def _prefs(user: str) -> Dict[str, Any]:
    try:
        from .. import chat_prefs
        return chat_prefs.get(user) or {}
    except Exception:  # noqa: BLE001
        return {}


_CAPTURE: Dict[str, Any] = {}


def _install_capture() -> None:
    """Keep the turn's evidence (tool results) for `verify-bench`: wraps the
    orchestrator's verification hook, which receives the final state."""
    from .. import orchestrator as o
    if getattr(o._verify, "_eval_capture", False):
        return
    orig = o._verify

    async def wrapped(st, text, on_delta):
        from .. import verify
        _CAPTURE["sources"] = [s[:SOURCE_CHARS] for s in verify.turn_sources(st.messages, st.user_index)]
        _CAPTURE["executed"] = sorted(st.executed)
        _CAPTURE["draft"] = text
        return await orig(st, text, on_delta)

    wrapped._eval_capture = True       # type: ignore[attr-defined]
    o._verify = wrapped


def _steps_tools(steps: List[Dict[str, Any]]) -> tuple:
    tools, agents = [], []
    for s in steps or []:
        if s.get("kind") != "tool":
            continue
        n = str(s.get("name") or "")
        if n:
            tools.append(n)
        if n == "consult_agent":
            # the stored step keeps a summary of the arguments (it names the agent)
            agents.append(str(s.get("args") or ""))
    return tools, agents


#: SPEC §180.5: the dispatcher of pack tools; the scorer looks through it
USE_TOOL = "use_tool"


def _args(raw: Any) -> Any:
    if isinstance(raw, str):
        try:
            return json.loads(raw) if raw.strip() else {}
        except ValueError:
            return raw
    return raw if raw is not None else {}


def turn_calls(messages: List[Dict[str, Any]],
               device: Optional[Dict[str, Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """The model's tool calls in `messages`, `use_tool` unwrapped to the inner
    tool (`via: use_tool`), each with its argument problems against the
    tool's schema (`argcheck`; [] = valid): a server tool's, else the phone
    tool's spec in `device` (the session's `device_tools`); no schema = an
    unknown tool, accepted."""
    from ..tools import argcheck, packs
    out: List[Dict[str, Any]] = []
    for m in messages or []:
        if m.get("role") != "assistant":
            continue
        for c in m.get("tool_calls") or []:
            f = c.get("function") or {}
            name, args, via = str(f.get("name") or ""), _args(f.get("arguments")), ""
            if name == USE_TOOL and isinstance(args, dict):
                via, name, args = USE_TOOL, str(args.get("name") or ""), _args(args.get("args"))
            t = packs.tool(name)        # built-in, or an MCP/OpenAPI tool seen this run
            schema = t.parameters if t else ((device or {}).get(name) or {}).get("parameters")
            d: Dict[str, Any] = {"name": name, "args": args, "errors": argcheck.errors(schema, args)}
            if via:
                d["via"] = via
            out.append(d)
    return out


#: phone rounds simulated per case before the turn is left paused
DEVICE_ROUNDS = 4


def device_result(name: str, args: Any, canned: Dict[str, Any],
                  here: Optional[Dict[str, Any]] = None) -> Any:
    """What the simulated phone answers to a device action (SPEC §180.9): the
    set's canned `device_results[name]`, else the fixed `here` for
    `current_location`, else a plain success (the user confirmed on the phone)."""
    if name in canned:
        return canned[name]
    if name == "current_location" and here:
        return {"lat": float(here["lat"]), "lon": float(here["lon"]), "accuracy_m": 30}
    return {"done": True}


def _step_figures(llm: List[Dict[str, Any]]) -> Dict[str, Any]:
    """First-step and turn figures of SPEC §180.9 from `timings.llm`."""
    first = llm[0] if llm else {}
    prompt = sum(int(x.get("prompt_tokens") or 0) for x in llm if x.get("cached_tokens") is not None)
    cached = sum(int(x.get("cached_tokens") or 0) for x in llm if x.get("cached_tokens") is not None)
    return {"step1_first_token_ms": first.get("first_token_ms"),
            "step1_prompt_tokens": first.get("prompt_tokens"),
            "step1_cached_tokens": first.get("cached_tokens"),
            "cache_ratio": round(cached / prompt, 3) if prompt else None}


def agent_id_of(p: Any, name: str) -> str:
    """The id of the eval user's agent called `name` (SPEC §745.6; case-insensitive, else a ValueError)."""
    from ..agents import service as agents
    want = name.strip().casefold()
    for a in agents.store().list([p.user_id], include_public=True):
        if str(a.get("name") or "").casefold() == want and not a.get("archived"):
            return a["id"]
    raise ValueError(f"no agent called {name!r} for {p.user_id!r}")


async def run_case(p: Any, case: Dict[str, Any], *, client: str, allow: List[str], **kw: Any) -> Dict[str, Any]:
    """An eval turn run as an agent leaves no «recently used» trace on it. A context flag for THIS call only: the
    old version replaced `agents.service.note_use` for the whole process and never put it back, so every later
    turn in the same process (a test run after an eval one) silently stopped recording agent use."""
    from ..agents import service as _agents
    as_agent = case.get("as_agent") or (kw.get("set_defaults") or {}).get("as_agent")
    tok = _agents.NO_USE_TRACE.set(True) if as_agent else None
    try:
        return await _run_case(p, case, client=client, allow=allow, **kw)
    finally:
        if tok is not None:
            _agents.NO_USE_TRACE.reset(tok)


async def _run_case(p: Any, case: Dict[str, Any], *, client: str, allow: List[str],
                   verify_mode: str, prefs: Dict[str, Any],
                   here: Optional[Dict[str, Any]] = None,
                   device_tools: Optional[List[Dict[str, Any]]] = None,
                   device_results: Optional[Dict[str, Any]] = None,
                   model: Optional[str] = None, seed: Optional[int] = None,
                   set_defaults: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from .. import llm
    from .. import orchestrator as o
    llm.SEED.set(seed)          # SPEC §737: this task only; None sends no seed
    from ..config import tool_packs_mode
    sess = o.Session(id="eval-" + uuid.uuid4().hex[:10], user_id=p.user_id, token_name=p.token_name)
    sess.client = case.get("client") or client
    sess.history = [{"role": m["role"], "content": m["content"]} for m in case.get("setup") or []]
    # the phone's tools: the case's, else the set's (SPEC §180.7: the pill set's fake specs)
    o.set_device_tools(sess, case.get("device_tools") if case.get("device_tools") is not None else device_tools)
    as_agent = case.get("as_agent") or (set_defaults or {}).get("as_agent")
    agent_id = agent_id_of(p, as_agent) if as_agent else None
    channel = {"eval": True, "eval_allow": list(allow) + list(case.get("allow_tools") or []),
               "verify": verify_mode, "eval_attempts": []}
    if case.get("consult_session") or (set_defaults or {}).get("consult_session"):
        channel["eval_consult_conv"] = "eval-" + sess.id         # SPEC §154.13: ask-back flows keep their sessions
        channel["eval_consult_calls"] = []                       # what the specialists called, every turn
    fixtures_mod.install(channel, case.get("fixtures"))     # SPEC §735
    here = case.get("here") or here
    if here:            # SPEC §180.9: a fixed public position, never the phone's
        channel["eval_here"] = {"lat": float(here["lat"]), "lon": float(here["lon"])}
    # SPEC §739: case, else set (the pill set is `thinking: false`, as the voice runs in production), else the person's
    sd = set_defaults or {}
    thinking = case.get("thinking", sd.get("thinking", prefs.get("reasoning_default") if prefs else None))
    level = case.get("reasoning_level", sd.get("reasoning_level", prefs.get("reasoning_level")))
    out: Dict[str, Any] = {"id": case["id"], "category": case.get("category"),
                           "question": case["question"], "tool_packs": tool_packs_mode(p.user_id)}
    if os.environ.get("CODE_MODE", "").strip().lower() in ("1", "on", "true", "yes"):
        out["code_mode"] = "on"                 # SPEC §997: the arm shows in the saved run
    if as_agent:
        out["agent_packs"] = os.environ.get("AGENT_TOOL_PACKS", "off") or "off"
        out["agent_subpacks"] = os.environ.get("AGENT_TOOL_SUBPACKS", "off") or "off"
    if seed is not None:
        out["seed"] = seed
    # multi-turn cases: earlier questions run as REAL turns of the same
    # in-process session (a pack loaded there must still be there after)
    prior = []
    for q in case.get("turns") or []:
        n0 = len(sess.history)
        try:
            res0 = await o.start_turn(p, sess, q, client=sess.client, channel=dict(channel),
                                      turn_id="eval-" + uuid.uuid4().hex[:8],
                                      thinking=thinking, reasoning_level=level if thinking else None,
                                      model=case.get("model") or model, agent_id=agent_id)
            prior.append({"question": q, "tools": [c["name"] for c in turn_calls(sess.history[n0:])],
                          "packs": (res0.timings or {}).get("packs"), "ms": (res0.timings or {}).get("total")})
        except Exception as e:  # noqa: BLE001
            prior.append({"question": q, "error": f"{type(e).__name__}: {str(e)[:200]}"})
    if prior:
        out["prior_turns"] = prior
    _CAPTURE.clear()
    channel["eval_attempts"].clear()        # only the turn under test counts, not the setup turns
    channel["eval_fixture_n"].clear()
    t0 = time.perf_counter()
    n_before = len(sess.history)

    first_seen: List[float] = []

    async def _delta(_d: str) -> None:       # streamed like the app (first-token timings)
        if not first_seen and (_d or "").strip():
            first_seen.append(time.perf_counter())

    try:
        res = await o.start_turn(p, sess, case["question"], client=sess.client, channel=channel,
                                 on_delta=_delta, turn_id="eval-" + uuid.uuid4().hex[:8],
                                 thinking=thinking, reasoning_level=level if thinking else None,
                                 model=case.get("model") or model, agent_id=agent_id)
        # SPEC §180.9: the phone is simulated. Each device action gets the set's
        # canned result and the turn resumes, as when the app answers: the
        # model's follow-up step (call after contacts_search, the spoken
        # confirmation…) happens. Nothing ever reaches a real phone.
        canned = {**(device_results or {}), **(case.get("device_results") or {})}
        actions: List[Dict[str, Any]] = []
        for _ in range(DEVICE_ROUNDS):
            pending = [a for a in res.device_actions or [] if a.get("id") and a.get("name")]
            if not pending:
                break
            actions += [{"name": a["name"], "args": a.get("args") or {}} for a in pending]
            for a in pending:
                res = await o.resume_turn(sess, a["id"], True,
                                          result=device_result(a["name"], a.get("args"), canned, here),
                                          on_delta=_delta)
        tm = res.timings or {}
        calls = turn_calls(sess.history[n_before:], sess.device_tools)
        seen = {(c["name"], json.dumps(c["args"], sort_keys=True, default=str)) for c in calls}
        for a in actions:       # a turn still paused: its device calls are not in the history yet
            if (a["name"], json.dumps(a["args"], sort_keys=True, default=str)) not in seen:
                calls += turn_calls([{"role": "assistant", "tool_calls": [{"function": {
                    "name": a["name"], "arguments": a["args"]}}]}], sess.device_tools)
        tools, agents = _steps_tools(res.steps)  # the final result carries the whole turn's steps
        tools = [c["name"] for c in calls if c["name"]] + [t for t in tools if t != USE_TOOL]
        tools += [a["name"] for a in actions]
        # the router's prefetch (weather, home state…) counts as the tool used: its
        # result is already in the prompt, so the model rightly does not call it again
        pre = [t.get("tool") for t in tm.get("tools") or [] if t.get("prefetch") and t.get("ok")]
        tools = pre + tools
        # what the MODEL called (its messages in the history + the phone actions), never the router's prefetch
        called = [c["name"] for c in calls if c["name"]] + [a["name"] for a in actions]
        out.update(text=res.text or "", tools=list(dict.fromkeys(tools)), agents=agents, prefetched=pre,
                   called=list(dict.fromkeys(called)),
                   model=tm.get("model"), steps=tm.get("steps"),
                   denied=[t.get("tool") for t in tm.get("tools") or [] if t.get("source") == "eval-denied"],
                   attempts=list(channel["eval_attempts"]),     # SPEC §735: refused writes, with their arguments
                   first_token_ms=tm.get("llm_first_token"),
                   prompt_tokens=sum((x.get("prompt_tokens") or 0) for x in tm.get("llm") or []),
                   completion_tokens=sum((x.get("completion_tokens") or 0) for x in tm.get("llm") or []),
                   cached_tokens=sum((x.get("cached_tokens") or 0) for x in tm.get("llm") or []),
                   max_prompt_tokens=max([x.get("prompt_tokens") or 0 for x in tm.get("llm") or []] or [0]),
                   llm=[{k: x.get(k) for k in ("ms", "first_token_ms", "prompt_tokens", "cached_tokens",
                                               "completion_tokens", "finish_reason", "tools", "prefix_fp")}
                        for x in tm.get("llm") or []],
                   # SPEC §180.9: the calls with their arguments and schema problems
                   calls=calls, device_actions=actions,
                   args_valid=all(not c["errors"] for c in calls) if calls else None,
                   packs=tm.get("packs") or {}, tools_tokens=tm.get("tools_tokens"),
                   tools_offered=tm.get("tools_offered"), use_tool_errors=tm.get("use_tool_errors"),
                   use_tool_autoloads=tm.get("use_tool_autoloads"),
                   **_step_figures(tm.get("llm") or []))
        # where the time went (SPEC §167): first visible text, the work before the
        # first model call, every tool, every hidden thought
        out["first_visible_ms"] = round((first_seen[0] - t0) * 1000) if first_seen else None
        out["phases"] = {"route_ms": tm.get("route"), "prefetch_ms": tm.get("prefetch"),
                         "tools": [{"tool": t.get("tool"), "ms": t.get("ms"), "prefetch": bool(t.get("prefetch"))}
                                   for t in tm.get("tools") or []],
                         "reasoning_ms": [s.get("ms") for s in res.steps or []
                                          if s.get("kind") == "reasoning" and s.get("ms") is not None],
                         "first_token_ms": [x.get("first_token_ms") for x in tm.get("llm") or []]}
        if tm.get("verify"):
            out["verify"] = tm["verify"]
        if res.ask:
            out["ask"] = res.ask
        if channel.get("eval_consult_calls") is not None:
            out["consult_calls"] = list(channel["eval_consult_calls"])
    except Exception as e:  # noqa: BLE001 — one failed case never stops the run
        out.update(text="", tools=[], agents=[], error=f"{type(e).__name__}: {str(e)[:200]}")
    out["ms"] = round((time.perf_counter() - t0) * 1000)
    if _CAPTURE.get("sources") is not None:
        out["sources"] = _CAPTURE.get("sources")
        out["draft"] = _CAPTURE.get("draft")
    return out


async def judge(case: Dict[str, Any], text: str) -> Dict[str, Any]:
    """Optional LLM judge for a free-text rubric (`--judge`): PASS/FAIL + why."""
    from brain_core import llm_guard
    from .. import llm
    from ..config import settings
    msgs = [{"role": "system", "content": (
        "You grade an assistant's answer against a rubric written by its owner. Be strict and "
        'literal. Reply with JSON only: {"ok": true|false, "why": "one short sentence"}.')},
        {"role": "user", "content": f"QUESTION:\n{case['question']}\n\nRUBRIC:\n{case['judge']}\n\n"
                                    f"ANSWER:\n{text[:8000]}"}]
    try:
        # E-2: thinking OFF said explicitly and room for the verdict (200 tokens of a thinking-first model went into the
        # thought: content "" = «judge failed» = a false red); never the thought as the verdict. EVAL_JUDGE_MODEL: a
        # DIFFERENT model than the one answering grades better (the same model likes its own answers).
        model = os.getenv("EVAL_JUDGE_MODEL", "").strip() or settings().model_default
        res = await llm.chat(msgs, None, model, 400, template_kwargs=llm_guard.no_thinking())
        raw = llm_guard.answer_text(res.get("message"))
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return {"ok": False, "why": "judge failed: empty answer" if not raw else "judge failed: no JSON verdict"}
        d = json.loads(m.group(0))
        return {"ok": bool(d.get("ok")), "why": str(d.get("why") or "")[:300]}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "why": f"judge failed: {type(e).__name__}"}


async def run(set_name: str, *, user: str = "", only: Optional[List[str]] = None,
              verify_mode: str = "", use_judge: bool = False,
              on_case=None, model: str = "", repeat: Optional[int] = None,
              pass_at: Optional[int] = None, seed: Optional[int] = None) -> Dict[str, Any]:
    from .. import owner as _owner
    from ..config import settings, tool_packs_mode
    from ..verify import mode as vmode
    path = set_path(set_name)
    data = cases_mod.load(path)
    user = (user or data.get("user") or _owner.user_id() or "").strip().lower()
    if not user:
        raise ValueError("no user: pass --user")
    p = await _principal(user)
    if model:
        # start_turn silently falls back to the default for a model it does not allow: a run labelled
        # with a model it never used would be worse than no run
        from .. import orchestrator  # noqa: F401 - first: `orchestration.context` alone is a circular import
        from ..orchestration.context import _explicit_model_ok
        if not _explicit_model_ok(model, p):
            raise ValueError(f"model {model!r} is not allowed for {user!r} (models_allowed or the registry)")
    prefs = _prefs(user)
    todo = [c for c in data["cases"] if not only or c["id"] in only]
    here = data.get("here")
    vm = verify_mode or vmode(None)
    _install_capture()
    started = time.time()
    run_id = time.strftime("%Y%m%d-%H%M%S", time.localtime(started)) + "-" + data["name"]
    results = []
    base_seed = 1000 if seed is None else int(seed)
    s = settings()
    own = [m for m in (model, s.model_default, s.model_deep) if m]
    gpu_before = await probe_gpu(own)
    for c in todo:
        n, k = cases_mod.repetitions(c, data, repeat, pass_at)
        runs = []
        for i in range(n):
            # a repeated case gets a different seed each time, the same on every run of the set
            r = await run_case(p, c, client=data.get("client") or "app",
                               allow=list(data.get("allow_tools") or []), verify_mode=vm, prefs=prefs,
                               here=here, device_tools=data.get("device_tools"),
                               device_results=data.get("device_results"), model=model or None,
                               set_defaults=data,
                               seed=(base_seed + i) if (n > 1 or seed is not None) else None)
            if use_judge and c.get("judge") and not r.get("error"):
                r["judge"] = await judge(c, r.get("text") or "")
            sc = cases_mod.score(c, r)
            r.update(ok=sc["ok"], checks=sc["checks"])
            runs.append(r)
        res = cases_mod.aggregate(runs, k)
        if c.get("quarantine"):
            res["quarantine"] = c["quarantine"]
        if n > 1:
            for x in res["reps"]:
                x.pop("sources", None)
                x.pop("draft", None)
        results.append(res)
        if on_case is not None:
            on_case(res)
    gpu_after = await probe_gpu(own)
    run_ = {"run_id": run_id, "set": data["name"], "user": user, "started": started,
            "finished": time.time(),
            "gpu_busy": (None if gpu_before.get("gpu_busy") is None and gpu_after.get("gpu_busy") is None
                         else bool(gpu_before.get("gpu_busy") or gpu_after.get("gpu_busy"))),
            "gpu": {"before": gpu_before, "after": gpu_after},
            "config": {"model": model or s.model_default, "model_deep": s.model_deep,
                       "model_asked": model or "", "repeat": repeat, "pass_at": pass_at,
                       "seed": base_seed if (repeat or seed is not None or any(
                           (c.get("repeat") or data.get("repeat")) for c in todo)) else None,
                       **{k: v for k, v in build_identity().items() if k != "image"},
                       "thinking": data.get("thinking", prefs.get("reasoning_default")),
                       "level": data.get("reasoning_level", prefs.get("reasoning_level")),
                       "label": os.getenv("ASSIST_MODEL_LABEL", ""), "verify": vm,
                       "image": build_identity()["image"],
                       "tool_packs": tool_packs_mode(user),
                       "packs_placement": s.tool_packs_placement},
            "results": results, "totals": cases_mod.totals(results)}
    run_["pollution"] = pollution(started, [c["question"] for c in todo])
    run_["path"] = str(eval_dir() / "runs" / f"{run_id}.json")
    save_run(run_)
    return run_


def rescore(run_id: str, set_name: str = "") -> Dict[str, Any]:
    """Score a saved run again with the current expectations of its set (after
    an expectation was corrected): no model call, the run file is updated."""
    run_ = load_run(run_id)
    data = cases_mod.load(set_path(set_name or run_.get("set") or "default"))
    by_id = {c["id"]: c for c in data["cases"]}
    for r in run_.get("results") or []:
        c = by_id.get(r["id"])
        if c is None:
            continue
        if r.get("reps"):           # SPEC §737: every repetition again, then the aggregate
            for x in r["reps"]:
                sc = cases_mod.score(c, x)
                x.update(ok=sc["ok"], checks=sc["checks"])
            agg = cases_mod.aggregate(r["reps"], (r.get("repeat") or {}).get("pass_at") or len(r["reps"]))
            for key in ("sources", "draft"):
                if key in r:
                    agg[key] = r[key]
            r.clear()
            r.update(agg)
            continue
        sc = cases_mod.score(c, r)
        r.update(ok=sc["ok"], checks=sc["checks"])
    for r in run_.get("results") or []:       # a quarantine added or lifted since the run
        c = by_id.get(r["id"])
        if c is not None:
            r.pop("quarantine", None)
            if c.get("quarantine"):
                r["quarantine"] = c["quarantine"]
    run_["totals"] = cases_mod.totals(run_.get("results") or [])
    run_["rescored"] = time.time()
    save_run(run_)
    return run_


# ── verification bench ──────────────────────────────────────────────────────

def mutate(draft: str, sources: List[str]) -> Optional[str]:
    """A plausible wrong answer: one number of the draft that the sources
    contain, changed in a significant digit. None when there is none."""
    from .. import verify
    keys = {re.sub(r"\D", "", m.group(0)) for s in sources for m in verify._NUM.finditer(s)}
    for n in verify.numbers(draft):
        k = re.sub(r"\D", "", n)
        if len(k) < 3 or k not in keys:
            continue
        digits = [i for i, ch in enumerate(n) if ch.isdigit()]
        i = digits[1] if len(digits) > 1 else digits[0]
        new = n[:i] + str((int(n[i]) + 3) % 10) + n[i + 1:]
        return draft.replace(n, new, 1)
    return None


async def verify_bench(run_id: str) -> Dict[str, Any]:
    """The verification on the answers of a saved run: latency, alarms on the
    original answers, and the catch rate on mutated copies (one number of
    the draft changed in a significant digit)."""
    from .. import verify
    run_ = load_run(run_id)
    rows = []
    for r in run_.get("results") or []:
        srcs, draft = r.get("sources") or [], r.get("draft") or r.get("text") or ""
        if not verify.triggered(draft, srcs):
            continue
        orig = await verify.check(draft, srcs, r.get("question") or "")
        row = {"id": r["id"], "case_ok": r.get("ok"), "orig_ms": orig.get("ms"),
               "orig_flagged": bool(orig.get("issues")), "orig_issues": orig.get("issues"),
               "orig_error": orig.get("error"), "input_chars": orig.get("input_chars")}
        bad = mutate(draft, srcs)
        if bad:
            m = await verify.check(bad, srcs, r.get("question") or "")
            row.update(mut_ms=m.get("ms"), mut_caught=bool(m.get("issues")), mut_issues=m.get("issues"),
                       mut_error=m.get("error"))
        rows.append(row)
    ms = [x["orig_ms"] for x in rows] + [x["mut_ms"] for x in rows if x.get("mut_ms") is not None]
    muts = [x for x in rows if "mut_caught" in x]
    good = [x for x in rows if x.get("case_ok")]
    return {"run_id": run_.get("run_id"), "rows": rows, "n": len(rows),
            "ms_p50": cases_mod.percentile(ms, 0.5), "ms_p95": cases_mod.percentile(ms, 0.95),
            "mutated": len(muts), "caught": sum(1 for x in muts if x["mut_caught"]),
            "orig_flagged": sum(1 for x in rows if x["orig_flagged"]),
            "false_alarms_on_passing": sum(1 for x in good if x["orig_flagged"]), "passing": len(good)}


def run_sync(coro):
    return asyncio.run(coro)
