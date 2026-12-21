#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Where the time of a chat turn goes, from brain-assist's own per-turn traces (read only).

Usage: python3 assist_turn_breakdown.py [--db /path/history.sqlite] [--days 30] [--json out.json]

Never opens the live DB: it copies history.sqlite (+ -wal/-shm) to a temp dir first.
Each recorded assistant message keeps meta.trace (feedback/trace.py): total_ms, llm.ms (sum of LLM
steps), calls[].ms (tool calls), verify.ms (shadow verifier LLM call), phases.route/prefetch/stt.
residual = total - llm - tools - verify - stt - route - prefetch  -> orchestration in brain-assist's own Python
(context assembly, history, tool dispatch, JSON, event emission) plus anything not traced.
Tool calls can overlap (parallel), so residual can be slightly negative: clamped at 0 in the sums.
"""
import argparse, json, os, shutil, sqlite3, sys, tempfile, time

DB = os.environ.get("BENCH_ASSIST_DB", "history.sqlite")


def pct(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * p / 100
    f = int(k); c = min(f + 1, len(xs) - 1)
    return round(xs[f] + (xs[c] - xs[f]) * (k - f), 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--days", type=float, default=30)
    ap.add_argument("--json")
    a = ap.parse_args()
    tmp = tempfile.mkdtemp()
    for suf in ("", "-wal", "-shm"):
        if os.path.exists(a.db + suf):
            shutil.copy2(a.db + suf, os.path.join(tmp, "h.sqlite" + suf))
    c = sqlite3.connect(os.path.join(tmp, "h.sqlite"))
    since = time.time() - a.days * 86400
    rows = c.execute("SELECT m.meta, m.channel FROM messages m WHERE m.role='assistant' AND m.created_at>=? "
                     "AND m.meta LIKE '%llm_steps%'", (since,)).fetchall()
    shutil.rmtree(tmp, ignore_errors=True)
    out = {}
    for meta, channel in rows:
        t = (json.loads(meta) or {}).get("trace") or {}
        total = t.get("total_ms")
        if not total:
            continue
        llm = (t.get("llm") or {}).get("ms") or 0
        ftok = (t.get("llm_steps") or [{}])[0].get("first_token_ms")
        tools = sum(x.get("ms") or 0 for x in t.get("calls") or [])
        ph = t.get("phases") or {}
        route, pre = ph.get("route") or 0, ph.get("prefetch") or 0
        stt = ph.get("stt") or 0                      # voice: STT runs after t0 (ws.py passes t0)
        ver = (t.get("verify") or {}).get("ms") or 0  # shadow verifier = one more LLM call
        resid = total - llm - tools - route - pre - stt - ver
        surf = t.get("surface") or channel or "?"
        steps = (t.get("llm") or {}).get("steps") or 0
        for key in (surf, "ALL"):
            d = out.setdefault(key, {k: [] for k in ("total", "llm", "ttft", "tools", "stt", "verify", "route", "prefetch", "resid", "resid_per_step", "n_calls")})
            d["total"].append(total); d["llm"].append(llm); d["ttft"].append(ftok); d["tools"].append(tools)
            d["stt"].append(stt); d["verify"].append(ver); d["route"].append(route); d["prefetch"].append(pre); d["resid"].append(max(resid, 0))
            d["resid_per_step"].append(max(resid, 0) / max(steps, 1)); d["n_calls"].append(len(t.get("calls") or []))
    res = {}
    print(f"{'surface':14s} {'n':>4s} | {'metric':15s} {'p50':>9s} {'p95':>9s} {'sum share':>9s}")
    for surf, d in sorted(out.items(), key=lambda kv: -len(kv[1]["total"])):
        tot = sum(d["total"])
        res[surf] = {"n": len(d["total"])}
        for m in ("total", "llm", "ttft", "tools", "stt", "verify", "route", "prefetch", "resid", "resid_per_step", "n_calls"):
            share = sum(x for x in d[m] if x) / tot if m in ("llm", "tools", "stt", "verify", "route", "prefetch", "resid") and tot else None
            res[surf][m] = {"p50": pct(d[m], 50), "p95": pct(d[m], 95), "share": round(share, 4) if share is not None else None}
            print(f"{surf:14s} {len(d['total']):4d} | {m:15s} {str(pct(d[m],50)):>9s} {str(pct(d[m],95)):>9s} {('%.1f%%' % (100*share)) if share is not None else '':>9s}")
    if a.json:
        json.dump(res, open(a.json, "w"), indent=1)


if __name__ == "__main__":
    sys.exit(main())
