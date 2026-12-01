# SPDX-License-Identifier: AGPL-3.0-only
"""Routing eval of `consult_agent` (SPEC §154.12).

Fixtures: `routing_cases.json` (generic questions → the agent(s) expected by a
part of their name, or none).

- Offline (CI, no model): the per-turn keyword hint (`consult.matches`) over
  the fixture roster. A case passes when every expected agent is among the
  hinted ones and «none» gets no hint.
- Live (the owner runs it on the server, read-only):

      docker exec -w /app brain-assist python -m assist.agents.routing_eval --live --user <id>

  For each question it builds the real first step of a plain ERI turn of
  that user (system prompt, tools, roster and hint, as `prewarm` does) and
  asks the model ONCE: the `consult_agent` calls it makes are the
  prediction. No tool runs, nothing is recorded, no conversation is created.
  A case passes when the consulted agents are exactly the expected ones.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import consult

CASES = Path(__file__).with_name("routing_cases.json")


def load(path: Optional[str] = None) -> Dict[str, Any]:
    return json.loads(Path(path or CASES).read_text(encoding="utf-8"))


def _want(names: Sequence[str], expect: Sequence[str]) -> List[str]:
    """The roster names an expectation («Finance») stands for."""
    out = []
    for e in expect:
        hits = [n for n in names if e.casefold() in n.casefold()]
        out.append(hits[0] if len(hits) == 1 else e)
    return out


def offline(data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The hint over the fixture roster, scored. Pure."""
    data = data or load()
    rows = [{"name": a["name"], "meta": {"keywords": a.get("keywords") or []}} for a in data["agents"]]
    names = [a["name"] for a in data["agents"]]
    res = []
    for c in data["cases"]:
        pred = [n for n, _ in consult.matches(rows, c["q"], limit=2)]
        want = _want(names, c["expect"])
        ok = (not want and not pred) or (bool(want) and set(want) <= set(pred))
        res.append({"q": c["q"], "expect": want, "pred": pred, "ok": ok})
    return _score(res)


def _score(res: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(res)
    good = sum(1 for r in res if r["ok"])
    deleg = [r for r in res if r["expect"]]
    none = [r for r in res if not r["expect"]]
    return {"cases": res, "n": n, "ok": good, "accuracy": round(good / n, 3) if n else 0.0,
            "delegate_ok": sum(1 for r in deleg if r["ok"]), "delegate_n": len(deleg),
            "none_ok": sum(1 for r in none if r["ok"]), "none_n": len(none)}


# ── live ────────────────────────────────────────────────────────────────────

async def _first_step(p: Any, text: str) -> List[str]:
    """The agents the model consults on the first step of a plain ERI turn
    of `p` asking `text` (app client, no phone tools). No tool runs."""
    from .. import ask_user, followups, llm, openui, orchestrator as o, prompt, sources, timers
    from ..artifacts import tool as artifact_tool
    from ..config import settings
    from ..router import route
    from ..tools import enabled, schemas, visible
    client = "chat"
    r = route(text, [])
    names = consult.offer(await enabled(visible(r.server_tools, p), p), p)
    for mod in (artifact_tool, ask_user, timers, followups, openui):
        names = mod.offer(names, client)
    mcp = o.mcp_tools_for(p, None)
    tools = schemas(names) + [t.schema() for t in mcp]
    system = await prompt.system_prompt(p, clarify=ask_user.NAME in names, client=client,
                                        offered=names, mcp=mcp, cite=sources.enabled_for(client))
    hint = consult.hint_block(p, text) if consult.NAME in names else ""
    user = "\n".join(x for x in (prompt.context_block(None), hint, text) if x)
    res = await llm.chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                         tools, settings().model_default, max_tokens=600)
    msg = (res or {}).get("message") or {}
    out = []
    for c in msg.get("tool_calls") or []:
        f = c.get("function") or {}
        if f.get("name") != consult.NAME:
            continue
        try:
            a = json.loads(f.get("arguments") or "{}")
        except ValueError:
            a = {}
        hit = consult.resolve(p, str(a.get("agent") or ""))
        out.append(str(hit.get("name")) if hit else str(a.get("agent") or "?"))
    return list(dict.fromkeys(out))


async def live(user: str, data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from .. import brain, llm
    from ..auth import Principal
    data = data or load()
    reg = await brain.registry()
    u = (reg.get("users") or {}).get(user) or {}
    scopes = tuple(dict.fromkeys([user] + list(u.get("memberships") or [])))
    p = Principal(user, scopes, "routing-eval", user, display_name=u.get("display_name") or "")
    names = [str(a.get("name")) for a in consult.consultable(p)]
    res = []
    for c in data["cases"]:
        t0 = time.perf_counter()
        try:
            with llm.background():          # never ahead of a person waiting
                pred = await _first_step(p, c["q"])
        except Exception as e:  # noqa: BLE001 - one failed case never stops the eval
            pred = [f"error:{type(e).__name__}"]
        want = _want(names, c["expect"])
        res.append({"q": c["q"], "expect": want, "pred": pred, "ok": set(pred) == set(want),
                    "ms": round((time.perf_counter() - t0) * 1000)})
    out = _score(res)
    out["roster"] = names
    return out


def _print(out: Dict[str, Any]) -> None:
    for r in out["cases"]:
        mark = "ok " if r["ok"] else "NO "
        ms = f" {r['ms']} ms" if "ms" in r else ""
        print(f"{mark} {r['q'][:70]:<70} expect={r['expect'] or '-'} got={r['pred'] or '-'}{ms}")
    print(f"accuracy {out['ok']}/{out['n']} = {out['accuracy']:.0%}  "
          f"(delegate {out['delegate_ok']}/{out['delegate_n']}, none {out['none_ok']}/{out['none_n']})")


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--live", action="store_true", help="ask the real model (read-only)")
    ap.add_argument("--user", default="", help="the user whose agents and prompt are used (live)")
    ap.add_argument("--cases", default=None, help="another fixtures file")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    data = load(a.cases)
    if a.live:
        if not a.user:
            ap.error("--live needs --user")
        out = asyncio.run(live(a.user.strip().lower(), data))
    else:
        out = offline(data)
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        _print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
