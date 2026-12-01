# SPDX-License-Identifier: AGPL-3.0-only
"""The golden set and the offline threshold evaluation (SPEC §226.14).

A record is features, never text: `{label, s0, lex, trusted, derived}` with
label `U` (the person must know) or `N` (not urgent). Sources: the design's
synthetic set (loaded from a file, built with the real stage 0 and lexicon) and
the owner's confirmed «Era urgente» (pinned, never purged) and «Non urgente»
items kept by the feedback route.

`recompute` moves each threshold by at most `CAP` (0.05) per run and only when
the result is not worse on the golden set: recall of urgent reaching stage 2,
urgent items promoted to urgent. Among the admissible pairs it takes the one
with the least noise (non-urgent items raised). `main --apply` writes the
thresholds, at most once a week; the running service never does.

    python -m assist.proactive.golden [--user ID] [--synthetic PATH] [--apply]
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import funnel, prefs as prefs_mod, store

CAP = 0.05
GRID_MIN, GRID_MAX = 0.25, 1.0
TARGET_REACH = 0.98
WEEK_S = 7 * 86400
# the synthetic set's assumptions (same as the golden-set test): the personal
# first-name senders are contacts, automated mail carries a DKIM pass
SYNTHETIC_CONTACTS = ("mamma@", "dad@", "elena@", "marco@", "gianni@", "sam@", "lee@", "paolo@", "jo@", "laura@",
                      "anna@", "mike@")

Record = Dict[str, Any]


def verdict_of(rec: Record, tp: float, tb: float) -> str:
    cur = funnel.VERDICT.get(rec.get("s0") or "triage", "batch")
    if cur == "drop":
        return cur
    return funnel.promote(cur, rec.get("lex") or [], bool(rec.get("trusted")), bool(rec.get("derived")), tp, tb)[0]


def evaluate(records: Sequence[Record], tp: float, tb: float) -> Dict[str, Any]:
    u = [r for r in records if r["label"] == "U"]
    n = [r for r in records if r["label"] != "U"]
    vu = [verdict_of(r, tp, tb) for r in u]
    vn = [(r, verdict_of(r, tp, tb)) for r in n]
    return {"urgent": len(u), "reach": sum(1 for v in vu if v in ("batch", "urgent")),
            "promoted": sum(1 for v in vu if v == "urgent"),
            "noise_urgent": sum(1 for _r, v in vn if v == "urgent"),
            "noise_raised": sum(1 for r, v in vn if funnel.RANK[v] > funnel.RANK[funnel.VERDICT.get(r.get("s0") or "triage", "batch")])}


def _grid(cur: float) -> List[float]:
    lo, hi = max(GRID_MIN, cur - CAP), min(GRID_MAX, cur + CAP)
    out, v = [], round(round(lo / 0.05) * 0.05, 2)
    while v <= hi + 1e-9:
        if lo - 1e-9 <= v:
            out.append(round(v, 2))
        v = round(v + 0.05, 2)
    return sorted(set(out + [round(cur, 2)]))


def recompute(records: Sequence[Record], tp: float, tb: float) -> Tuple[float, float, Dict[str, Any]]:
    """`(t_promote, t_batch, report)`; the pair never differs from the current by more than `CAP`
    and never has a lower recall or fewer promoted urgent items than the current one."""
    base = evaluate(records, tp, tb)
    best, best_key = (tp, tb), (base["noise_urgent"] + base["noise_raised"], 0.0)
    for a in _grid(tp):
        for b in _grid(tb):
            e = evaluate(records, a, b)
            if e["reach"] < base["reach"] or e["promoted"] < base["promoted"]:
                continue                                  # never worse on recall
            key = (e["noise_urgent"] + e["noise_raised"], abs(a - tp) + abs(b - tb))
            if key < best_key:
                best, best_key = (a, b), key
    after = evaluate(records, *best)
    return best[0], best[1], {"before": base, "after": after, "changed": best != (tp, tb), "records": len(records),
                              "target_reach_met": after["urgent"] == 0 or after["reach"] / after["urgent"] >= TARGET_REACH}


def features_of(why: Any) -> Dict[str, Any]:
    return funnel.features(why)


def owner_records(uid: str) -> List[Record]:
    return [{"label": r["label"], **(r.get("features") or {})} for r in store.golden_rows(uid)]


def synthetic_records(path: str, owner_list: Sequence[str] = ()) -> List[Record]:
    """The design's dataset (`dataset.py`) through the REAL stage 0 and lexicon."""
    spec = importlib.util.spec_from_file_location("funnel_dataset", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    kw = ["urgente", "scadenza", "scade", "sospetta", "urgent", "deadline", "cancelled", "annullare", "ospedale"]
    p = {**prefs_mod.DEFAULTS, "important_keywords": kw, "sensitive_senders": list(owner_list)}
    out: List[Record] = []
    for lab, _lang, frm, subj, body, hdr, _tag in mod.MAILS:
        h = {"from": frm, "subject": subj, **hdr}
        if "auto-submitted" in hdr:
            h["authentication-results"] = "mx; dkim=pass"
        c = funnel.classify_mail(h, p, ("me@example.org",), known=frm.startswith(SYNTHETIC_CONTACTS), body=body,
                                 promotion=True)
        w = c["why"]
        out.append({"label": "U" if lab == "U" else "N", "s0": c["stage0"], "lex": list(w.get("lex") or []),
                    "trusted": bool(w.get("trusted")), "derived": bool(w.get("derived"))})
    return out


async def run(uid: str, synthetic: Optional[str], apply: bool, now: Optional[float] = None) -> Dict[str, Any]:
    from .. import notify
    now = time.time() if now is None else now
    p = prefs_mod.get(uid)
    recs = owner_records(uid) + (synthetic_records(synthetic) if synthetic else [])
    tp, tb, rep = recompute(recs, float(p["t_promote"]), float(p["t_batch"]))
    rep.update({"t_promote": [p["t_promote"], tp], "t_batch": [p["t_batch"], tb], "applied": False})
    last = store.cursor(uid, "thresholds_updated")
    if apply and rep["changed"]:
        if last is not None and now - float(last) < WEEK_S:
            rep["refused"] = "thresholds were changed less than a week ago"
        else:
            await notify.set_user_section(uid, prefs_mod.BLOCK, {"t_promote": tp, "t_batch": tb})
            store.set_cursor(uid, "thresholds_updated", str(now))
            rep["applied"] = True
    return rep


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--user", default="")
    ap.add_argument("--synthetic", default="", help="path of the design's dataset.py")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    from .. import owner
    rep = asyncio.run(run(a.user or owner.user_id(), a.synthetic or None, a.apply))
    json.dump(rep, sys.stdout, indent=1)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
