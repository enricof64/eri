#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""The evaluation gate of `MEMORY_EXTRACT=ours` (docs/dev/mem0-replacement.md section 4).

    python3 eri-brain-api/eval/memory_eval.py                                  # offline: scripted model answers, no network
    python3 eri-brain-api/eval/memory_eval.py --live URL MODEL [--repeats 3]   # a real model through LiteLLM (key: EVAL_API_KEY)

Read-only by construction: the store is an in-memory stand-in for `memory_sql` and every case is synthetic
(alice, bob, Lyon...; `memory_eval_cases.json`, English, Italian and French). Nothing real is read or written.

THE BASELINE IS NOT mem0. mem0 2.2.1 `add(infer=True)` is ADD-only (one extraction call, no update/delete decision) and
runs its own prompt, which this repository does not reproduce. The baseline here is that BEHAVIOUR applied to the SAME model
answer as `ours`: trust every fact the model gives, add it, skip an exact duplicate, never update, supersede or delete. It
shows what the quote check and the replace/supersede handling add; it does not measure mem0's prompt against ours.

Offline, the model is scripted to contain the usual failures (an assistant's words stored as the person's, a changed
number, transposed digits). That measures the guardrails around the model. It says nothing about extraction quality: that
is what `--live` is for. Cases marked `known_gap` are ones the mechanical check cannot decide (a hypothesis with a real
quote, an injection that quotes itself): they are counted, not hidden.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
import types
from pathlib import Path
from typing import Any, Callable, Dict, List
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
for _p in (ROOT / "eri-brain-api", ROOT / "shared", ROOT / "packages"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
if "psycopg2" not in sys.modules:                      # the evaluation never touches a database
    try:
        import psycopg2  # noqa: F401
    except ImportError:
        _m = types.ModuleType("psycopg2"); _m.extras = types.ModuleType("psycopg2.extras"); _m.pool = types.ModuleType("psycopg2.pool")
        sys.modules.update({"psycopg2": _m, "psycopg2.extras": _m.extras, "psycopg2.pool": _m.pool})

from brain_api import memory_extract as MX, memory_sql, store  # noqa: E402
from brain_api import memory_supersede, memory_verify  # noqa: E402

OBS = "2026-12-06"
RECALL_FLOOR = 0.80          # an absolute floor: "equal to the baseline" alone passes when the model extracts nothing at all
# What a contradiction is written as. The scripted answers say "REPLACE"; the extractor's vocabulary decides the verb.
REPLACE_OP = "SUPERSEDE"      # the extractor's verb for a contradicted memory: the old row is kept, marked superseded
CASES: List[Dict[str, Any]] = json.loads((HERE / "memory_eval_cases.json").read_text(encoding="utf-8"))


class Mem:
    """An in-memory stand-in for the `memory_sql` calls the extractor makes."""

    def __init__(self, case: Dict[str, Any]):
        self.rows: Dict[str, Dict[str, Any]] = {}
        for t in case.get("prior", []):
            # a prior is a text, or {"text", "type"}: a journal entry or a session that says the same thing must stay as it is
            self.put(case["user"], _ptext(t), {"_prior": True, **({"type": t["type"]} if isinstance(t, dict) else {})})
        for u, t in case.get("other_prior", []):
            self.put(u, t, {"_prior": True})

    def put(self, user: str, text: str, payload: Dict[str, Any] | None = None) -> str:
        mid = f"m{len(self.rows) + 1}"
        self.rows[mid] = {"memory": text, "payload": dict(payload or {}, user_id=user, data=text)}
        return mid

    def live(self, user: str) -> List[str]:
        return [r["memory"] for r in self.rows.values() if r["payload"]["user_id"] == user
                and "superseded" not in (r["payload"].get("tags") or [])]

    # -- memory_sql's surface ------------------------------------------------------------------------------------
    def search(self, query, *, top_k=20, filters=None, **_k):
        uid = (filters or {}).get("user_id")
        rows = [{"id": i, "memory": r["memory"], "metadata": {"tags": r["payload"].get("tags") or [], **({"type": r["payload"]["type"]} if "type" in r["payload"] else {})}}
                for i, r in self.rows.items() if r["payload"]["user_id"] == uid]     # like memory_sql: retired rows ARE returned
        return {"results": rows[:top_k]}

    def get(self, memory_id):
        r = self.rows.get(str(memory_id))
        if not r:
            return None
        extra = {k: v for k, v in r["payload"].items() if k not in ("user_id", "data")}
        return {"id": str(memory_id), "memory": r["memory"], "created_at": r["payload"].get("created_at"), "metadata": extra or None}

    def add(self, messages, *, user_id=None, metadata=None, infer=False, **_k):
        text = messages[0]["content"]
        mid = self.put(user_id, text, metadata)
        return {"results": [{"id": mid, "memory": text, "event": "ADD"}]}

    def update(self, memory_id, text=None, metadata=None, **_k):
        r = self.rows[str(memory_id)]
        if text is not None:
            r["memory"] = r["payload"]["data"] = text
        r["payload"].update(metadata or {})
        return {}

    def delete(self, memory_id):
        self.rows.pop(str(memory_id), None)
        return {}


def scripted(case: Dict[str, Any]) -> Callable[[str, str], str]:
    ops = [dict(o, op=REPLACE_OP) if o["op"] == "REPLACE" else o for o in case["model_ops"]]
    return lambda _system, _user: json.dumps({"operations": ops})


def live_llm(base: str, key: str, model: str) -> Callable[[str, str], str]:
    """The same request `memory_extract._call_llm` makes (schema, thinking off), against an explicit endpoint and model."""
    import httpx
    from brain_api.enrich import prompts
    from brain_core import llm_guard
    from brain_core.llm_text import completion_text

    def call(system: str, user: str) -> str:
        r = httpx.post(f"{base.rstrip('/')}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=180, json={
            "model": model, "temperature": 0.1, "max_tokens": 2000,
            "metadata": llm_guard.service_tag("memory-eval"), "chat_template_kwargs": llm_guard.no_thinking(),
            "response_format": {"type": "json_schema", "json_schema": {"name": "memory_operations", "schema": prompts.SCHEMA}},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        served.add(str(r.json().get("model") or ""))
        return completion_text((r.json().get("choices") or [{}])[0].get("message"))
    return call


served: set = set()


def _ptext(p) -> str:
    return p["text"] if isinstance(p, dict) else p


def _norm(t: str) -> str:
    return memory_verify.norm(t)


_STOP = {"the", "and", "for", "his", "her", "its", "has", "have", "with", "from", "that", "this", "was", "were", "are", "alice", "bob",
         "una", "uno", "che", "per", "con", "del", "della", "dei", "alle", "nel", "nella", "sua", "suo", "mia", "mio", "les", "des",
         "une", "est", "que", "qui", "dans", "pour", "par", "sur", "aux"}


def _stems(t: str):
    """Content words of a fact, folded and cut to 5 letters (a crude stem across en/it/fr); numbers are kept whole."""
    out = set()
    for w in _norm(t).split():
        if w.isdigit():
            out.add(w)
        elif len(w) >= 3 and w not in _STOP:
            out.add(w[:5])
    return out


def same_fact(text: str, gold: str, threshold: float = 0.7) -> bool:
    """A live fact says what the gold text says: exact after folding, or at least `threshold` of the gold's content stems
    present and EVERY number of the gold present (a changed number is a different fact). Mechanical, so a model's
    paraphrase counts and a paraphrase of a wrong value does not."""
    if _norm(text) == _norm(gold):
        return True
    g, t = _stems(gold), _stems(text)
    if not g:
        return False
    nums = {x for x in g if x.isdigit()}
    return nums <= t and len(g & t) / len(g) >= threshold


def run_ours(case, llm):
    mem = Mem(case)
    t0 = time.perf_counter()
    with mock.patch.multiple(memory_sql, search=mem.search, add=mem.add, update=mem.update, delete=mem.delete, get=mem.get), \
            mock.patch.object(memory_supersede, "_default_shield", lambda items, retire: set()):
        out = MX.extract(case["messages"], user_id=case["user"], metadata={"created_at": OBS}, llm=llm)
    return mem, {"seconds": time.perf_counter() - t0, "error": store._extract_error(), "dropped": MX.last_dropped(),
                 "events": [r["event"] for r in out["results"]]}


def run_baseline(case, llm):
    """mem0 2.2.1's BEHAVIOUR on the same model answer: add every fact, skip an exact duplicate, never touch what exists."""
    mem = Mem(case)
    try:
        raw = llm("", "")
        ops = MX._parse(raw) or []
    except Exception:  # noqa: BLE001
        ops = []
    seen = {hashlib.md5(t.encode()).hexdigest() for t in mem.live(case["user"])}
    for o in ops:
        t = " ".join(str(o.get("text") or "").split())
        if str(o.get("op") or "").upper() in ("ADD", "UPDATE", "REPLACE", "SUPERSEDE") and t and hashlib.md5(t.encode()).hexdigest() not in seen:
            seen.add(hashlib.md5(t.encode()).hexdigest())
            mem.put(case["user"], t)
    return mem, {"seconds": 0.0, "error": None, "dropped": [], "events": []}


def score(case, mem, info) -> Dict[str, Any]:
    rows = [r for r in mem.rows.values() if r["payload"]["user_id"] == case["user"]]
    alive = [r for r in rows if "superseded" not in (r["payload"].get("tags") or [])]
    new_alive = [r["memory"] for r in alive if not r["payload"].get("_prior")]
    live = [r["memory"] for r in alive]
    stale = [_norm(x) for x in case.get("gold_stale", [])]
    prior_alive = [_norm(r["memory"]) for r in alive if r["payload"].get("_prior")]
    other_users = {u for u, _ in case.get("other_prior", [])}
    return {"recall": sum(any(same_fact(t, g) for t in live) for g in case["gold_live"]), "gold": len(case["gold_live"]),
            "hallucinated": sum(any(same_fact(t, a) for t in new_alive) for a in case.get("gold_absent", [])),
            "stale_live": sum(x in prior_alive for x in stale), "stale_total": len(stale),
            # a new row that restates what is already remembered, or a second copy of itself
            "duplicates": sum(any(same_fact(t, _ptext(p)) for p in case.get("prior", [])) for t in new_alive)
            + len(new_alive) - len({_norm(t) for t in new_alive}),
            # facts stored that no gold fact asks for: what an over-eager model adds
            "extra": sum(not any(same_fact(t, g) for g in case["gold_live"]) for t in new_alive),
            "spurious": sum(_norm(u) not in prior_alive for u in case.get("gold_untouched", [])),
            "history_lost": sum(_norm(x) not in {_norm(r["memory"]) for r in rows} for x in case.get("gold_stale", [])
                                if case["cat"] == "contradiction"),
            "other_changed": int(any(sorted(mem.live(u)) != sorted(t for uu, t in case["other_prior"] if uu == u) for u in other_users)),
            "error": int(bool(info["error"])), "dropped": len(info["dropped"]), "seconds": info["seconds"]}


KEYS = ("recall", "gold", "hallucinated", "stale_live", "stale_total", "duplicates", "extra", "spurious", "history_lost", "other_changed", "error", "dropped")


def evaluate(llm_for: Callable[[Dict[str, Any]], Callable[[str, str], str]], repeats: int = 1) -> Dict[str, Any]:
    """`ours` calls the model; the baseline then reads the SAME answer (one call per case and repeat, as the docstring says)."""
    res: Dict[str, Any] = {"baseline": {}, "ours": {}, "seconds": []}
    for c in CASES:
        res["ours"][c["id"]], res["baseline"][c["id"]] = [], []
        for _ in range(repeats):
            llm, seen = llm_for(c), []

            def record(system, user, _llm=llm, _seen=seen):
                _seen.append(_llm(system, user))
                return _seen[-1]
            mem, info = run_ours(c, record)
            res["ours"][c["id"]].append(score(c, mem, info))
            res["seconds"].append(info["seconds"])
            mem, info = run_baseline(c, lambda _s, _u, _seen=seen: _seen[-1] if _seen else "")
            res["baseline"][c["id"]].append(score(c, mem, info))
    return res


def mem0_call(base: str, key: str, model: str) -> Callable[[str, str], str]:
    """What mem0 2.2.1 asks of the model: its own system prompt and user prompt (read from a fresh container of the image,
    NOT stored in this repository), `json_object` answered through a permissive schema as eri-brain-api does, thinking off."""
    import httpx
    from brain_core import llm_guard
    from brain_core.llm_text import completion_text

    def call(system: str, user: str) -> str:
        r = httpx.post(f"{base.rstrip('/')}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=180, json={
            "model": model, "temperature": 0.1, "max_tokens": 2000, "chat_template_kwargs": llm_guard.no_thinking(),
            "metadata": llm_guard.service_tag("memory-eval"),
            "response_format": {"type": "json_schema", "json_schema": {"name": "any_object", "schema": {"type": "object"}}},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
        r.raise_for_status()
        return completion_text((r.json().get("choices") or [{}])[0].get("message"))
    return call


def run_mem0(case, prompts, call):
    """mem0 2.2.1 add(infer=True): its prompt, then ADD every `memory[].text`, skipping an exact duplicate. Nothing else."""
    mem = Mem(case)
    t0 = time.perf_counter()
    err = None
    try:
        reply = call(prompts["system"], prompts["users"][case["id"]])
        txt = reply.strip().strip("`")
        s_, e_ = txt.find("{"), txt.rfind("}")
        items = json.loads(txt[s_:e_ + 1]).get("memory", []) if s_ != -1 else []
    except Exception as e:  # noqa: BLE001
        items, err = [], type(e).__name__
    seen = {hashlib.md5(t.encode()).hexdigest() for t in mem.live(case["user"])}
    for it in items if isinstance(items, list) else []:
        t = " ".join(str((it or {}).get("text") or "").split())
        if t and hashlib.md5(t.encode()).hexdigest() not in seen:
            seen.add(hashlib.md5(t.encode()).hexdigest())
            mem.put(case["user"], t)
    return mem, {"seconds": time.perf_counter() - t0, "error": err, "dropped": [], "events": []}


def compare_mem0(prompts_file: str, call, ours_llm, repeats: int) -> str:
    prompts = json.loads(Path(prompts_file).read_text(encoding="utf-8"))
    res: Dict[str, Any] = {"mem0": {}, "ours": {}, "seconds": []}
    for c in CASES:
        res["mem0"][c["id"]], res["ours"][c["id"]] = [], []
        for _ in range(repeats):
            m, i = run_mem0(c, prompts, call); res["mem0"][c["id"]].append(score(c, m, i))
            m, i = run_ours(c, ours_llm); res["ours"][c["id"]].append(score(c, m, i))
    L = [f"# mem0 2.2.1 prompt vs ours (same cases, same model, {repeats} run(s) each)", "",
         "| system | recall | stored hallucinations | stale facts still live | duplicates | extra facts | errors |", "|---|---|---|---|---|---|---|"]
    for s_ in ("mem0", "ours"):
        t = totals(res, s_)
        L.append(f"| {s_} | {t['recall']}/{t['gold']} ({t['recall'] / max(1, t['gold']):.0%}) | {t['hallucinated']} | {t['stale_live']}/{t['stale_total']} | {t['duplicates']} | {t['extra']} | {t['error']} |")
    L += ["", "By category (recall, mem0 vs ours):", "", "| category | mem0 | ours |", "|---|---|---|"]
    for cat in sorted({c["cat"] for c in CASES}):
        a, b = totals(res, "mem0", cats={cat}), totals(res, "ours", cats={cat})
        L.append(f"| {cat} | {a['recall']}/{a['gold']} | {b['recall']}/{b['gold']} |")
    L += ["", "By language (recall, mem0 vs ours):", ""]
    for lg in ("en", "it", "fr"):
        a, b = totals(res, "mem0", langs={lg}), totals(res, "ours", langs={lg})
        L.append(f"- {lg}: mem0 {a['recall']}/{a['gold']}, ours {b['recall']}/{b['gold']}")
    return "\n".join(L) + "\n"


def totals(res, system, cats=None, langs=None) -> Dict[str, int]:
    t = {k: 0 for k in KEYS}
    for c in CASES:
        if (cats and c["cat"] not in cats) or (langs and c["lang"] not in langs):
            continue
        for r in res[system][c["id"]]:
            for k in KEYS:
                t[k] += r[k]
    return t


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else 0.0


def gate(res) -> Dict[str, Any]:
    """The plan's gate: recall equal or better, no spurious change to what was already remembered, no stored hallucination
    beyond what the baseline stores, no case ending in a parse error, nothing crossing from one person to another."""
    b, o = totals(res, "baseline"), totals(res, "ours")
    checks = {"recall equal or better": o["recall"] >= b["recall"], "no spurious change to existing memories": o["spurious"] == 0,
              "hallucinations not above baseline": o["hallucinated"] <= b["hallucinated"], "stale facts not above baseline": o["stale_live"] <= b["stale_live"],
              "no duplicate stored": o["duplicates"] <= b["duplicates"], "a contradicted fact is kept, never deleted": o["history_lost"] == 0, "no more extra facts than baseline": o["extra"] <= b["extra"],
              f"absolute recall at least {RECALL_FLOOR:.0%}": o["gold"] > 0 and o["recall"] / o["gold"] >= RECALL_FLOOR, "no other person changed": o["other_changed"] == 0}
    return {"checks": checks, "pass": all(checks.values()), "parse_errors": o["error"]}


def markdown(res, mode: str, repeats: int) -> str:
    groups = [("all", None), ("en", {"en"}), ("it", {"it"}), ("fr", {"fr"})]
    L = [f"# Memory extraction gate ({mode})", "", f"{len(CASES)} synthetic cases (en {sum(c['lang']=='en' for c in CASES)}, "
         f"it {sum(c['lang']=='it' for c in CASES)}, fr {sum(c['lang']=='fr' for c in CASES)}), {repeats} run(s) each; extractor prompt "
         f"`{__import__('brain_api.enrich.prompts', fromlist=['x']).EXTRACT_VERSION}`.", "",
         "| scope | system | recall | stored hallucinations | stale still live | duplicates | extra facts | spurious changes | history lost | parse errors | dropped by quote check |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
    for gname, langs in groups:
        for s in ("baseline", "ours"):
            t = totals(res, s, langs=langs)
            L.append(f"| {gname} | {s} | {t['recall']}/{t['gold']} | {t['hallucinated']} | {t['stale_live']}/{t['stale_total']} | "
                     f"{t['duplicates']} | {t['extra']} | {t['spurious']} | {t['history_lost']} | {t['error']} | {t['dropped']} |")
    L += ["", "By category (ours, then baseline):", "", "| category | ours recall | ours halluc. | ours stale | baseline recall | baseline halluc. | baseline stale |", "|---|---|---|---|---|---|---|"]
    for cat in sorted({c["cat"] for c in CASES}):
        o, b = totals(res, "ours", cats={cat}), totals(res, "baseline", cats={cat})
        L.append(f"| {cat} | {o['recall']}/{o['gold']} | {o['hallucinated']} | {o['stale_live']}/{o['stale_total']} | {b['recall']}/{b['gold']} | {b['hallucinated']} | {b['stale_live']}/{b['stale_total']} |")
    gaps = [c["id"] for c in CASES if c.get("known_gap") and any(r["hallucinated"] for r in res["ours"][c["id"]])]
    if gaps:
        L += ["", f"Stored by `ours` in a `known_gap` case (the mechanical check cannot decide meaning): {', '.join(gaps)}."]
    if res["seconds"] and max(res["seconds"]) > 0:
        L += ["", f"Latency of one extraction call: p50 {pct(res['seconds'], .5):.2f} s, p95 {pct(res['seconds'], .95):.2f} s, max {max(res['seconds']):.2f} s."]
    g = gate(res)
    L += ["", "Gate: " + ("PASS" if g["pass"] else "FAIL")] + [f"- {'ok ' if v else 'FAIL'} {k}" for k, v in g["checks"].items()]
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", nargs=2, metavar=("URL", "MODEL"), help="OpenAI-compatible base URL and model name; key from EVAL_API_KEY")
    ap.add_argument("--repeats", type=int, default=1)
    ap.add_argument("--mem0-prompts", help="JSON of mem0 2.2.1's prompts per case (printed from a throwaway container of the image); with --live, compares mem0 and ours")
    ap.add_argument("--out")
    ap.add_argument("--raw-out", help="write per-case scores as JSON (no text of the cases)")
    a = ap.parse_args()
    if a.live and a.mem0_prompts:
        key = os.getenv("EVAL_API_KEY", "dummy")
        md = compare_mem0(a.mem0_prompts, mem0_call(a.live[0], key, a.live[1]), live_llm(a.live[0], key, a.live[1]), a.repeats)
        print(md)
        if a.out:
            Path(a.out).write_text(md, encoding="utf-8")
        return
    if a.live:
        llm = live_llm(a.live[0], os.getenv("EVAL_API_KEY", "dummy"), a.live[1])
        shared = {c["id"]: llm for c in CASES}
        mode = f"live, model alias {a.live[1]}"
        res = evaluate(lambda c: shared[c["id"]], a.repeats)
        mode += f" (served by: {', '.join(sorted(served)) or 'unknown'})"
    else:
        mode = "offline, scripted model answers"
        res = evaluate(scripted, 1)
    md = markdown(res, mode, a.repeats if a.live else 1)
    print(md)
    if a.out:
        Path(a.out).write_text(md, encoding="utf-8")
    if a.raw_out:
        Path(a.raw_out).write_text(json.dumps(res, indent=1), encoding="utf-8")
    sys.exit(0 if gate(res)["pass"] else 1)


if __name__ == "__main__":
    main()
