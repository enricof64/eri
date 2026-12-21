#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Compare two rust-bench runs: python3 compare.py OLD_TAG NEW_TAG [filter] [--only-out]

Flattens every $BENCH_RESULTS/<step>-<TAG>.json (default ./results), keeps the numeric leaves that measure latency or
memory (p50/p95/p99, anon/swap/footprint/RssAnon, total) and prints old -> new, the change in %, and a mark.

"Stable" (the gate of phase 0.7/0.8) means: within +-15 %  OR, for a LATENCY value (p50/p95/p99/p50_ms), an absolute
difference of at most 2 ms. A relative-only rule cannot be met on values of 1-7 ms (a 0.3 ms wobble is 15 %); the
absolute floor is the measurement noise of this host, not a loosening of the gate for slow things: a 100 ms route still
has to stay within 15 %. Memory and duration keys (anon, swap, total ... in MiB/kB/s) use the relative rule only.

The summary counts the p50 values (the gate is on the p50) with a non-zero old value, three ways: everything; without the
`turns` step (it re-reads historical traces, so it is not a second measurement); and also without `caddy` and `ingest-cycle`
(the other steps that read history). Unstable = out of both rules; marked `*` in the table.
"""
import glob, json, os, re, sys

KEEP = re.compile(r"(p50|p95|p99|anon|swap|footprint|RssAnon|p50_ms|total)$")
LATENCY = re.compile(r"(p50|p95|p99|p50_ms)$")
P50 = re.compile(r"(p50|p50_ms)$")
REL = 15.0       # percent
ABS_MS = 2.0     # milliseconds, latency keys only
HISTORY_STEPS = ("turns", "caddy", "ingest-cycle")


def flat(o, pre=""):
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "procs":
                continue
            yield from flat(v, f"{pre}.{k}" if pre else str(k))
    elif isinstance(o, list):   # e.g. caddy: a list of {route, p50, ...}: keyed by route, else by position
        for i, v in enumerate(o):
            yield from flat(v, f"{pre}[{v['route'] if isinstance(v, dict) and 'route' in v else i}]")
    elif isinstance(o, (int, float)) and not isinstance(o, bool):
        yield pre, o


def load(tag):
    out = {}
    base = os.environ.get("BENCH_RESULTS") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "results")
    for f in glob.glob(os.path.join(base, f"*-{tag}.json")):
        step = os.path.basename(f)[: -len(f"-{tag}.json")]
        if step.startswith("meta-"):
            continue
        try:
            d = json.load(open(f))
        except ValueError:
            continue
        for k, v in flat(d):
            if KEEP.search(k):
                out[f"{step}:{k}"] = v
    return out


def stable(key, o, n):
    """True if the change is inside the gate."""
    if o == n:
        return True
    if o and abs(100 * (n - o) / o) <= REL:
        return True
    return bool(LATENCY.search(key) and abs(n - o) <= ABS_MS)


def step_of(key):
    return key.split(":", 1)[0]


def summary(rows, label, skip):
    sel = [(k, o, n) for k, o, n in rows if P50.search(k) and o and not step_of(k).startswith(skip)]
    ok = sum(1 for k, o, n in sel if stable(k, o, n))
    rel_only = sum(1 for k, o, n in sel if o and abs(100 * (n - o) / o) <= REL)
    ident = sum(1 for k, o, n in sel if o == n)
    return f"p50 {label:34s} stable {ok:4d} / {len(sel):4d}   (relative rule only: {rel_only}; identical old=new: {ident})"


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    only_out = "--only-out" in sys.argv
    a, b = load(args[0]), load(args[1])
    filt = args[2] if len(args) > 2 else ""
    rows = [(k, a[k], b[k]) for k in sorted(set(a) & set(b))]
    print(f"{'metric':80s} {'old':>10s} {'new':>10s} {'chg':>7s}")
    for k, o, n in rows:
        if filt and filt not in k:
            continue
        bad = not stable(k, o, n)
        if only_out and not bad:
            continue
        ch = f"{100 * (n - o) / o:+.0f}%" if o else ""
        print(f"{k[:80]:80s} {o:10.1f} {n:10.1f} {ch:>7s} {'*' if bad else ''}")
    print()
    print(f"gate: within +-{REL:.0f}% OR (latency) |diff| <= {ABS_MS:g} ms; * = outside both")
    print(summary(rows, "all steps", ()))
    print(summary(rows, "without `turns`", ("turns",)))
    print(summary(rows, "without turns / caddy / ingest-cycle", HISTORY_STEPS))


if __name__ == "__main__":
    main()
