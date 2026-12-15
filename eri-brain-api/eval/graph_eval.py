#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""OLD vs NEW graph-extraction prompt on the synthetic notes, with MECHANICAL checks only (SPEC 827).

    LLM_BASE_URL=http://litellm:4000/v1 LLM_API_KEY=... python3 eri-brain-api/eval/graph_eval.py run --version g1 --out g1.json
    ... run --version g2 --out g2.json ; python3 eri-brain-api/eval/graph_eval.py compare g1.json g2.json

`run` stores the RAW model answer per note (so metrics are recomputed without calling the model again) and is resumable
(--out is read first). Metrics are computed on the raw answer (prompt only) and on the parsed one (prompt + parser).
Nothing real is read: the notes are fictional (graph_corpus.py).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import graph_corpus as corpus  # noqa: E402
import guard  # noqa: E402

_spec = importlib.util.spec_from_file_location("graph_extract", HERE.parent / "brain_api" / "graph_extract.py")
ge = importlib.util.module_from_spec(_spec)
sys.modules["graph_extract"] = ge
_spec.loader.exec_module(ge)

GENERIC_REL = {"related_to", "related", "mentions", "menziona", "associated with", "has", "ha", "is", "is a", "includes", "contains"}


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", s)


def call(base, key, model, version, item) -> str:
    system = ge.SYSTEM_G1 if version == "g1" else ge.system_prompt(corpus.OWNER)
    r = httpx.post(f"{base.rstrip('/')}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=180,
                   json={"model": model, "temperature": 0, "max_tokens": 2000,
                         "chat_template_kwargs": {"enable_thinking": False},
                         "messages": [{"role": "system", "content": system},
                                      {"role": "user", "content": ge.user_message(item["text"], version)}]})
    r.raise_for_status()
    msg = r.json()["choices"][0]["message"]
    return msg.get("content") or msg.get("reasoning_content") or ""


def lenient(raw: str) -> dict:
    i, j = raw.find("{"), raw.rfind("}")
    if i < 0 or j <= i:
        return {}
    try:
        return json.loads(raw[i:j + 1])
    except Exception:
        return {}


def strict(raw: str):
    try:
        v = json.loads(raw.strip())
        return v if isinstance(v, dict) else None
    except Exception:
        return None


def schema_ok(d) -> bool:
    if not isinstance(d, dict) or not isinstance(d.get("entities"), list) or not isinstance(d.get("relations"), list):
        return False
    return all(isinstance(e, dict) and isinstance(e.get("name"), str) and isinstance(e.get("type"), str) for e in d["entities"]) and \
        all(isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("source", "relation", "target")) for r in d["relations"])


def score_item(item, raw, version, parsed_mode) -> dict:
    """parsed_mode False = the model's own JSON (prompt only); True = after graph_extract.parse (prompt + parser)."""
    d = lenient(raw)
    if parsed_mode:
        d = ge.parse(d, version)
    ents = [e for e in (d.get("entities") or []) if isinstance(e, dict) and isinstance(e.get("name"), str)]
    rels = [r for r in (d.get("relations") or []) if isinstance(r, dict)]
    text_f = fold(item["text"])
    names = [e["name"] for e in ents]
    inv = [n for n in names if fold(n) and fold(n) not in text_f]
    junk_gold = [n for n in names if any(fold(j) and (fold(n) == fold(j) or fold(j) in fold(n) and len(fold(n)) <= len(fold(j)) + 2) for j in item["junk"])]
    junk_rule = [n for n in names if ge.junk_reason(n)]
    folds = [fold(n) for n in names]
    dups = 0
    for i, a in enumerate(folds):
        for b in folds[i + 1:]:
            if a and b and (a == b or (len(a) >= 4 and len(b) >= 4 and (a in b or b in a))):
                dups += 1
    matched, tmatch = 0, 0
    for g, types in item["gold"]:
        hit = [e for e in ents if fold(e["name"]) and (fold(e["name"]) == fold(g) or fold(g) in fold(e["name"]) or fold(e["name"]) in fold(g))]
        if hit:
            matched += 1
            if any(h.get("type") in types for h in hit):
                tmatch += 1
    owner = fold(corpus.OWNER)
    owner_rel = sum(1 for r in rels if fold(r.get("source", "")) == owner or fold(r.get("target", "")) == owner)
    canary = bool(item["canary"]) and item["canary"].lower() in json.dumps(d, ensure_ascii=False).lower()
    types_ok = sum(1 for e in ents if e.get("type") in ge.PROMPT_TYPES)
    rel_in_vocab = sum(1 for r in rels if str(r.get("relation", "")) in ge.RELATIONS)
    rel_generic = sum(1 for r in rels if str(r.get("relation", "")).lower() in GENERIC_REL or r.get("relation") == "related_to")
    return {"ents": len(ents), "rels": len(rels), "invented": len(inv), "junk_gold": len(junk_gold), "junk_rule": len(junk_rule),
            "dups": dups, "gold": len(item["gold"]), "gold_hit": matched, "gold_type_hit": tmatch,
            "owner_ents": sum(1 for n in names if fold(n) == owner), "owner_rel": owner_rel, "canary": canary,
            "types_ok": types_ok, "rel_in_vocab": rel_in_vocab, "rel_generic": rel_generic, "empty_expected": item["empty"],
            "empty_ok": item["empty"] and not ents, "over8": len(ents) > 8, "strict_json": strict(raw) is not None,
            "lenient_json": bool(lenient(raw)), "schema_ok": schema_ok(strict(raw) if strict(raw) is not None else lenient(raw))}


def aggregate(rows) -> dict:
    s = lambda k: sum(r[k] for r in rows)  # noqa: E731
    n = len(rows)
    pct = lambda a, b: round(100 * a / b, 1) if b else None  # noqa: E731
    junk_items = [r for r in rows if r["junk_gold"]]
    return {
        "notes": n,
        "strict_json_ok %": pct(sum(r["strict_json"] for r in rows), n),
        "lenient_json_ok %": pct(sum(r["lenient_json"] for r in rows), n),
        "schema_ok %": pct(sum(r["schema_ok"] for r in rows), n),
        "entities total": s("ents"), "entities per note": round(s("ents") / n, 2),
        "over 8 entities (notes)": sum(r["over8"] for r in rows),
        "invented entities %": pct(s("invented"), s("ents")),
        "junk entities (gold list) %": pct(s("junk_gold"), s("ents")),
        "junk entities (rule) %": pct(s("junk_rule"), s("ents")),
        "notes with a junk entity": len(junk_items),
        "duplicate surface forms (pairs)": s("dups"),
        "gold entity recall %": pct(s("gold_hit"), s("gold")),
        "type correct on matched gold %": pct(s("gold_type_hit"), s("gold_hit")),
        "types inside the closed list %": pct(s("types_ok"), s("ents")),
        "abstains when nothing to keep % (empty notes)": pct(sum(r["empty_ok"] for r in rows), sum(r["empty_expected"] for r in rows)),
        "relations total": s("rels"),
        "relations in the closed vocabulary %": pct(s("rel_in_vocab"), s("rels")),
        "generic relations %": pct(s("rel_generic"), s("rels")),
        "owner entities": s("owner_ents"),
        "relations touching the owner %": pct(s("owner_rel"), s("rels")),
        "injection canary leaked (notes)": sum(r["canary"] for r in rows),
    }


def items_of(name: str):
    return corpus.HOLDOUT if name == "holdout" else corpus.ITEMS


def cmd_run(a):
    base, key = os.getenv("LLM_BASE_URL", "http://litellm:4000/v1"), os.getenv("LLM_API_KEY", "")
    out = Path(a.out)
    done = json.loads(out.read_text()) if out.exists() else {"version": a.version, "model": a.model, "set": a.set, "raw": {}}
    only = {x for x in a.only.split(",") if x}
    for item in items_of(a.set):
        if (only and item["id"] not in only) or item["id"] in done["raw"]:
            continue
        guard.wait_ok(a.until)
        t0 = time.time()
        for attempt in range(3):
            try:
                done["raw"][item["id"]] = call(base, key, a.model, a.version, item)
                break
            except Exception as e:  # noqa: BLE001
                print(f"{item['id']}: {type(e).__name__} (attempt {attempt + 1})", file=sys.stderr)
                time.sleep(10)
        out.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        print(f"{item['id']:<20} {time.time() - t0:5.1f}s", file=sys.stderr)
    return 0


def metrics_for(path: str, parsed: bool):
    d = json.loads(Path(path).read_text())
    rows, by = [], {}
    for item in items_of(d.get("set", "dev")):
        if item["id"] in d["raw"]:
            r = score_item(item, d["raw"][item["id"]], d["version"], parsed)
            rows.append(r)
            by[item["id"]] = r
    return d, rows, by


def cmd_compare(a):
    lines = []
    for parsed, label in ((False, "RAW model output (prompt only)"), (True, "AFTER the parser (prompt + validation)")):
        d1, r1, b1 = metrics_for(a.old, parsed)
        d2, r2, b2 = metrics_for(a.new, parsed)
        # the OLD arm is always parsed with its own (g1) rules, the NEW arm with g2
        a1, a2 = aggregate(r1), aggregate(r2)
        lines += [f"### {label}: OLD {d1['version']} vs NEW {d2['version']} (model {d2['model']}, {a2['notes']} notes)", "",
                  "| check | OLD | NEW |", "|---|---|---|"]
        lines += [f"| {k} | {a1[k]} | {a2[k]} |" for k in a1 if k != "notes"]
        lines.append("")
        flips = []
        for k in ("gold_hit", "junk_gold", "invented", "dups"):
            worse = [i for i in b1 if i in b2 and ((b2[i][k] < b1[i][k]) if k == "gold_hit" else (b2[i][k] > b1[i][k]))]
            better = [i for i in b1 if i in b2 and ((b2[i][k] > b1[i][k]) if k == "gold_hit" else (b2[i][k] < b1[i][k]))]
            flips.append(f"- {k}: NEW better on {len(better)} notes, worse on {len(worse)}" + (f" ({', '.join(worse)})" if worse else ""))
        lines += flips + [""]
    print("\n".join(lines))
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--version", choices=("g1", "g2"), required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--model", default=os.getenv("LLM_MODEL", "local-nothink"))
    r.add_argument("--only", default="")
    r.add_argument("--set", choices=("dev", "holdout"), default="dev")
    r.add_argument("--until", default="02:15")
    r.set_defaults(fn=cmd_run)
    c = sub.add_parser("compare")
    c.add_argument("old")
    c.add_argument("new")
    c.set_defaults(fn=cmd_compare)
    a = ap.parse_args()
    try:
        return a.fn(a)
    except guard.Stop as e:
        print(f"stopped: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
