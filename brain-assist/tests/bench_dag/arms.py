# SPDX-License-Identifier: MPL-2.0
"""The three arms of the benchmark, driving the real orchestrator against a model endpoint.

A  the normal tool loop: ONE `orchestrator.start_turn`, step budget 60 (production value).
B  `longjob.run` as it is: a flat plan, one detached chat turn per subtask in a conversation (history
   reloaded each time), condensed results of 1 500 chars, a final synthesis turn.
C  prototype of the clean variant (what a DAG v1 would do, harness-only): a plan with `needs` and
   `expects`, every node a fresh session with no conversation history, seeing only the verbatim request
   and the typed, capped outputs of its direct predecessors.

All arms see the same 15 fake tools (`bx_*`), as a closed tool profile, on the same alias; the fake
tools write into the `World` of the current run (module global: runs are sequential)."""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from .world import NAMES, SPECS, World

CURRENT: Dict[str, Any] = {"world": None}
MODEL = os.environ.get("BENCH_MODEL", "eri-nothink")
STEPS_A = 60                       # production MAX_STEPS
NODE_FIELD_CHARS = 600             # design 3.4
NODE_MAX_STEPS = 10
CHAT_WAIT = {"s": 0.0, "n": 0}     # seconds spent waiting for the model to be free (excluded from wall time)


def _isolate_stores(tmp: str) -> None:
    """Point EVERY store the code defaults to `/data/<file>` at `tmp` (found by scanning the sources, so a
    store added later is covered too): the benchmark must never touch a real data directory."""
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "assist")
    pat = re.compile(r"""["']([A-Z][A-Z0-9_]*)["']\s*,\s*["']/data/([A-Za-z0-9_.\-]+)["']""")
    for dp, _, fs in os.walk(root):
        for f in fs:
            if f.endswith(".py"):
                with open(os.path.join(dp, f), encoding="utf-8") as fh:
                    for env, name in pat.findall(fh.read()):
                        os.environ.setdefault(env, os.path.join(tmp, name))
    os.environ["DATA_DIR"] = tmp


def bootstrap(tmp: str, base: str, key: str) -> None:
    """Env of a throw-away instance: stores in `tmp`, the model through `base`. Call BEFORE importing assist."""
    _isolate_stores(tmp)
    os.environ.update({
        "LITELLM_BASE": base, "LITELLM_KEY": key, "ASSIST_MODEL": MODEL, "ASSIST_MODELS_ALLOWED": MODEL,
        "ERI_BRAIN_API_URL": "http://127.0.0.1:9", "RAG_API_URL": "http://127.0.0.1:9", "HA_URL": "", "SEARXNG_URL": "",
        "BG_WORKER": "0", "BG_STORE": f"{tmp}/bg.sqlite", "CHAT_HISTORY_STORE": f"{tmp}/history.sqlite",
        "CHAT_HISTORY_AUTO_TITLE": "0", "VERIFY_ANSWERS": "0", "TOOL_PACKS": "off",
        "MAX_STEPS": str(STEPS_A), "LLM_TIMEOUT_S": "240", "LLM_MAX_CONCURRENT": "1", "LLM_BACKGROUND_SLOTS": "1",
        "IDEMPOTENCY_STORE": f"{tmp}/idem.sqlite", "SKILLS_STORE": f"{tmp}/skills.sqlite",
        "AGENTS_STORE": f"{tmp}/agents.sqlite", "MCP_STORE": f"{tmp}/mcp.sqlite", "PUSH_STORE": f"{tmp}/push.json",
        "NOTIFY_PREFS_STORE": f"{tmp}/prefs.json", "CHAT_PREFS_STORE": f"{tmp}/chat_prefs.json",
        "APP_SETTINGS_STORE": f"{tmp}/app_settings.json", "NOTIFY_INBOX_STORE": f"{tmp}/notif.sqlite",
        "ASSIST_DATA_DIR": tmp, "TURN_NOTIFY_GRACE_S": "0", "MEMORY_END_WORKER": "0",
        "MEMORY_END_SESSION": "off", "APPROVAL_TEXT_TIMEOUT_S": "0", "INSTANCE_SETTINGS_SYNC": "0",
        "CHAT_FEEDBACK_AUTORUN": "0", "BRAIN_DEFAULT_USER": "bench", "BRAIN_OWNER_NAME": "Bench",
    })


def register_tools() -> None:
    from assist.tools import REGISTRY, ServerTool

    def mk(name: str):
        async def handler(ctx, args):
            return CURRENT["world"].call(name, args)
        return handler

    for n, spec in SPECS.items():
        # idempotency "none": the benchmark WANTS to see a duplicate send, not have it deduplicated
        REGISTRY[n] = ServerTool(n, spec["description"], spec["parameters"], mk(n), source="bench",
                                 idempotency="none", max_chars=20000)


def principal():
    from assist.auth import Principal
    return Principal("bench", ("bench",), "bench", "bench", unrestricted=False, display_name="Bench")


async def _noop_registry() -> Dict[str, Any]:
    return {"users": {}, "primary": "bench", "exp": 1e18}


def patch_runtime(gate) -> None:
    """No mem0 lookups; `gate()` awaited before every model call (never take the model from a person)."""
    from assist import brain, llm
    brain.registry = _noop_registry                                  # type: ignore[assignment]
    orig_chat, orig_stream = llm.chat, llm.chat_stream

    async def chat(*a, **k):
        await gate()
        return await orig_chat(*a, **k)

    async def chat_stream(*a, **k):
        await gate()
        async for ev in orig_stream(*a, **k):
            yield ev

    llm.chat, llm.chat_stream = chat, chat_stream                    # type: ignore[assignment]
    if os.environ.get("BENCH_NOTHINK") == "1":
        # direct to the backend (no LiteLLM key available): what the `eri-nothink` alias adds in LiteLLM's config
        orig_payload = llm._payload

        def payload(*a, **k):
            p = orig_payload(*a, **k)
            p["chat_template_kwargs"] = {**(p.get("chat_template_kwargs") or {}), "enable_thinking": False}
            return p

        llm._payload = payload                                       # type: ignore[assignment]


class Meter:
    """Figures of one run, summed over every `start_turn` and planner call it makes."""

    def __init__(self) -> None:
        self.turns = 0
        self.steps = 0
        self.prompt = self.completion = self.cached = 0
        self.loop_stops = 0
        self.wrapups = 0
        self.length_cut = 0
        self.planner_s = 0.0
        self.planner_tokens = 0
        self.max_prompt = 0
        self.errors: List[str] = []
        self.prompts: List[int] = []          # prompt tokens per LLM step, in order (growth curve)

    def add(self, tm: Dict[str, Any]) -> None:
        self.turns += 1
        llm = tm.get("llm") or []
        self.steps += len(llm)
        for x in llm:
            p = int(x.get("prompt_tokens") or 0)
            self.prompt += p
            self.completion += int(x.get("completion_tokens") or 0)
            self.cached += int(x.get("cached_tokens") or 0)
            self.max_prompt = max(self.max_prompt, p)
            self.prompts.append(p)
            if x.get("finish_reason") == "length":
                self.length_cut += 1
        if tm.get("loop_stopped"):
            self.loop_stops += 1
        if tm.get("loop_wrapup"):
            self.wrapups += 1

    def dump(self) -> Dict[str, Any]:
        return {"turns": self.turns, "steps": self.steps, "prompt_tokens": self.prompt,
                "completion_tokens": self.completion, "cached_tokens": self.cached,
                "max_prompt_tokens": self.max_prompt, "loop_stops": self.loop_stops,
                "loop_wrapups": self.wrapups, "length_cuts": self.length_cut,
                "planner_s": round(self.planner_s, 1), "planner_tokens": self.planner_tokens,
                "errors": self.errors[:5], "prompts": self.prompts[:60]}


def _channel(**extra: Any) -> Dict[str, Any]:
    return {"eval": True, "eval_allow": ["bx_*"], "verify": "off", **extra}


def _session():
    from assist import orchestrator as o
    s = o.Session(id="bench-" + uuid.uuid4().hex[:8], user_id="bench", token_name="bench")
    s.client = "chat"
    return s


async def _turn(prompt: str, meter: Meter, *, sess=None, channel: Optional[Dict[str, Any]] = None,
                max_steps: int = STEPS_A) -> str:
    from assist import orchestrator as o
    sess = sess or _session()
    res = await o.start_turn(principal(), sess, prompt, client="chat", model=MODEL, allowed_tools=NAMES,
                             channel=channel or _channel(max_steps=max_steps),
                             turn_id="bench-" + uuid.uuid4().hex[:8])
    meter.add(res.timings or {})
    return (res.text or "").strip()


# ── arm A ───────────────────────────────────────────────────────────────────

async def arm_a(request: str, meter: Meter) -> str:
    return await _turn(request, meter)


# ── planner (arms B and C) ──────────────────────────────────────────────────

PLAN_FLAT = (
    "Plan the work below as a list of 3 to 15 subtasks, each with a `title` (one imperative sentence) and an "
    "`expected` result, by calling piano_lavoro now. The subtasks will be done one after the other, each in its "
    "own turn with the same tools: {tools}. Put every concrete fact the work needs (names, limits, rules) in "
    "the titles. Work:\n{request}")
PLAN_DAG = (
    "Plan the work below as a small dependency graph, reply with JSON only, no prose, no code fence:\n"
    '{{"nodes":[{{"id":"n1","goal":"<one imperative sentence with every concrete fact needed>",'
    '"needs":[],"expects":"<the fields this node must return, e.g. skus:list of str>"}}]}}\n'
    "3 to 12 nodes; `needs` lists the ids whose output this node reads (none for the first); the last node "
    "does the final write/answer. Nodes run one after the other, each in a clean context that sees only the "
    "original request and the outputs of its `needs`. Tools available: {tools}. Work:\n{request}")


async def _plan_call(prompt: str, meter: Meter, tools=None) -> Dict[str, Any]:
    from assist import llm
    t0 = time.perf_counter()
    res = await llm.chat([{"role": "user", "content": prompt}], tools, MODEL, max_tokens=2500, timeout=240,
                         temperature=0)
    meter.planner_s += time.perf_counter() - t0
    meter.planner_tokens += int((res.get("usage") or {}).get("completion_tokens") or 0)
    return res


def _tools_line() -> str:
    return ", ".join(f"{n}({', '.join(SPECS[n]['parameters']['properties'])})" for n in NAMES)


async def plan_flat(request: str, meter: Meter) -> List[Dict[str, str]]:
    from assist import longjob
    from assist.tools import REGISTRY
    t = REGISTRY[longjob.TOOL]
    sch = [t.schema()]
    for _ in range(2):
        res = await _plan_call(PLAN_FLAT.format(tools=_tools_line(), request=request), meter, sch)
        for c in (res.get("message") or {}).get("tool_calls") or []:
            try:
                args = json.loads(c["function"]["arguments"])
                return longjob.clean_plan(args.get("subtasks"), longjob.limits()["max_subtasks"])
            except (ValueError, KeyError) as e:
                meter.errors.append(f"plan_flat: {str(e)[:80]}")
    raise RuntimeError("no valid flat plan")


def parse_json_obj(text: str) -> Optional[Any]:
    """First balanced JSON object/array of `text` (tolerant of a fence or prose around it)."""
    text = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.M).strip()
    for i, ch in enumerate(text):
        if ch in "{[":
            try:
                return json.JSONDecoder().raw_decode(text[i:])[0]
            except ValueError:
                continue
    return None


def validate_dag(raw: Any) -> List[Dict[str, Any]]:
    """Nodes in topological order. ValueError if the plan is not a DAG of 3..12 nodes (design 3.2)."""
    nodes = (raw or {}).get("nodes") if isinstance(raw, dict) else None
    if not isinstance(nodes, list) or not 3 <= len(nodes) <= 12:
        raise ValueError("3 to 12 nodes required")
    out, ids = [], set()
    for i, n in enumerate(nodes):
        if not isinstance(n, dict) or not str(n.get("goal") or "").strip():
            raise ValueError("every node needs a goal")
        nid = str(n.get("id") or f"n{i + 1}")
        if nid in ids:
            raise ValueError("duplicate id " + nid)
        ids.add(nid)
        needs = [str(x) for x in (n.get("needs") or [])]
        out.append({"id": nid, "goal": " ".join(str(n["goal"]).split())[:600], "needs": needs,
                    "expects": str(n.get("expects") or "")[:200]})
    for n in out:
        if any(x not in ids or x == n["id"] for x in n["needs"]):
            raise ValueError("unknown or self dependency in " + n["id"])
    order, done = [], set()
    pending = list(out)
    while pending:
        ready = [n for n in pending if all(x in done for x in n["needs"])]
        if not ready:
            raise ValueError("cycle")
        for n in ready:
            order.append(n)
            done.add(n["id"])
            pending.remove(n)
    return order


async def plan_dag(request: str, meter: Meter) -> List[Dict[str, Any]]:
    for _ in range(2):
        res = await _plan_call(PLAN_DAG.format(tools=_tools_line(), request=request), meter)
        try:
            return validate_dag(parse_json_obj((res.get("message") or {}).get("content") or ""))
        except ValueError as e:
            meter.errors.append(f"plan_dag: {e}")
    raise RuntimeError("no valid dag plan")


# ── arm B: longjob as it is ─────────────────────────────────────────────────

async def arm_b(request: str, meter: Meter) -> str:
    from assist import longjob, orchestrator
    from assist.history import service as history
    plan = await plan_flat(request, meter)
    cid = history.store().create_conversation("bench", "chat")["id"]
    row = {"goal": request, "conversation_id": cid, "requested_by": "bench", "space_id": None,
           "meta": json.dumps({"plan": plan, "asks": [request]})}
    orig = orchestrator.start_turn

    async def start_turn(p, sess, prompt, **kw):
        # same closed tool profile and alias as the other arms; the rest is longjob's own call
        res = await orig(p, sess, prompt, allowed_tools=NAMES, model=MODEL, **kw)
        meter.add(res.timings or {})
        return res

    orchestrator.start_turn = start_turn                              # type: ignore[assignment]
    try:
        longjob.reset()
        text, _ = await longjob.run("bench-" + uuid.uuid4().hex[:6], row, principal(), lambda meta, done: None)
    finally:
        orchestrator.start_turn = orig                               # type: ignore[assignment]
    return text


# ── arm C: clean micro-contexts (prototype) ─────────────────────────────────

NODE_TMPL = (
    "[Node {i}/{n} of a plan] Goal: {goal}\n"
    "Original request (verbatim): {request}\n"
    "Inputs from earlier nodes: {inputs}\n"
    "Do ONLY this node's goal, using the tools. Finish with one JSON object on its own last line holding "
    "these fields: {expects} (keep values short; if a value is large, summarise it). Do not do other nodes.")


def cap_output(obj: Any, text: str) -> str:
    """Typed, capped hand-over to the next node: the JSON object if parsed, else the capped text."""
    if isinstance(obj, dict):
        d = {}
        for k, v in list(obj.items())[:12]:
            s = json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v
            d[str(k)[:40]] = s[:NODE_FIELD_CHARS]
        return json.dumps(d, ensure_ascii=False)
    return (text or "")[:NODE_FIELD_CHARS]


async def arm_c(request: str, meter: Meter) -> str:
    nodes = await plan_dag(request, meter)
    outs: Dict[str, str] = {}
    last = ""
    for i, nd in enumerate(nodes, start=1):
        inputs = "; ".join(f"{k}: {outs[k]}" for k in nd["needs"] if k in outs) or "none"
        prompt = NODE_TMPL.format(i=i, n=len(nodes), goal=nd["goal"], request=request, inputs=inputs,
                                  expects=nd["expects"] or "a short `result` string")
        try:
            text = await _turn(prompt, meter, max_steps=NODE_MAX_STEPS)
        except Exception as e:  # noqa: BLE001 - a failed node: the plan goes on, the oracle decides
            meter.errors.append(f"node {nd['id']}: {type(e).__name__}")
            outs[nd["id"]] = "FAILED"
            continue
        obj = parse_json_obj(text[text.rfind("{"):] if "{" in text else "")
        if not isinstance(obj, dict):
            meter.errors.append(f"node {nd['id']}: no typed output")
        outs[nd["id"]] = cap_output(obj, text)
        last = text
    return last


ARMS = {"A": arm_a, "B": arm_b, "C": arm_c}
