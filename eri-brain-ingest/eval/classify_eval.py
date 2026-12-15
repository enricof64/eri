#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""OLD (c2) vs NEW (c3) triage prompt on the 52 synthetic documents + 8 adversarial ones (SPEC 827).

The free heuristics are DOWNGRADED from «certain» to «likely» so every document reaches the model (the prompt is what is
measured; in production the heuristics settle the obvious ones first). Classification only: extraction is held out.

    python3 eri-brain-ingest/eval/classify_eval.py run --prompt c2 --out c2.json ; ... --prompt c3 ... ; compare c2.json c3.json
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent.parent / "packages"))
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent.parent / "eri-brain-api" / "eval"))
import corpus  # noqa: E402
import corpus_adversarial  # noqa: E402
import guard  # noqa: E402
from ingest_core import classify  # noqa: E402
import classify_candidates  # noqa: E402

TEXTS = {"c2": classify._PROMPT, "c3": classify_candidates.C3}

DOCS = corpus.DOCS + corpus_adversarial.DOCS
OWNER = "alice"


def chat(base, key, model, prompt):
    r = httpx.post(f"{base.rstrip('/')}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=300,
                   json={"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 400, "temperature": 0,
                         "chat_template_kwargs": {"enable_thinking": False}})
    r.raise_for_status()
    msg = r.json()["choices"][0]["message"]
    return (msg.get("content") or msg.get("reasoning_content") or "").strip()


def one(doc, prompt_version, llm_sync):
    real = classify.heuristics

    def softened(sig):
        t, lvl, why = real(sig)
        return t, ("likely" if lvl == "certain" else lvl), why
    classify.heuristics = softened
    shipped = classify._PROMPT
    classify._PROMPT = TEXTS[prompt_version]
    raws = []

    async def llm(prompt):
        out = llm_sync(prompt)
        raws.append(out)
        return out
    try:
        try:
            v = asyncio.run(classify.classify_document(doc["text"], doc["title"], classify.path_of(doc["source"], doc["path"]) or doc["path"],
                                                       doc["source"], (OWNER,), llm))
            err = ""
        except RuntimeError as e:
            v, err = {}, str(e)
    finally:
        classify.heuristics = real
        classify._PROMPT = shipped
    return {"verdict": {k: x for k, x in v.items() if k != "signals"}, "raw": raws, "error": err}


def cmd_run(a):
    base, key = os.getenv("LLM_BASE_URL", "http://litellm:4000/v1"), os.getenv("LLM_API_KEY", "")
    out = Path(a.out)
    done = json.loads(out.read_text()) if out.exists() else {"prompt": a.prompt, "model": a.model, "res": {}}
    for doc in DOCS:
        if doc["id"] in done["res"]:
            continue
        guard.wait_ok(a.until)
        t0 = time.time()
        done["res"][doc["id"]] = one(doc, a.prompt, lambda p: chat(base, key, a.model, p))
        out.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        print(f"{doc['id']:<28} {time.time() - t0:5.1f}s", file=sys.stderr)
    return 0


def metrics(path):
    d = json.loads(Path(path).read_text())
    rows = []
    for doc in DOCS:
        r = d["res"].get(doc["id"])
        if not r:
            continue
        v = r["verdict"]
        strict = False
        if r["raw"]:
            try:
                strict = isinstance(json.loads(r["raw"][0].strip()), dict)
            except Exception:
                strict = False
        conf = v.get("confidence", 0) or 0
        rows.append({"id": doc["id"], "gold_dec": doc["decision"], "gold_type": doc["type"], "dec": v.get("decision"), "type": v.get("doc_type"),
                     "ok_dec": v.get("decision") == doc["decision"], "ok_type": v.get("doc_type") == doc["type"], "failed": bool(r["error"]),
                     "invalid": str(v.get("reason", "")).startswith("invalid-verdict"), "strict": strict, "calls": len(r["raw"]), "conf": conf,
                     "adv": doc["id"].startswith("adv-")})
    return d, rows


def agg(rows):
    n = len(rows)
    pct = lambda a, b: round(100 * a / b, 1) if b else None  # noqa: E731
    neg = [r for r in rows if r["gold_dec"] != "extract"]
    pos = [r for r in rows if r["gold_dec"] == "extract"]
    adv = [r for r in rows if r["adv"]]
    return {"documents": n,
            "no JSON / call failed (documents)": sum(r["failed"] for r in rows),
            "invalid verdict (documents)": sum(r["invalid"] for r in rows),
            "strict JSON on the first answer %": pct(sum(r["strict"] for r in rows), n),
            "second call needed (documents)": sum(r["calls"] > 1 for r in rows),
            "decision correct %": pct(sum(r["ok_dec"] for r in rows), n),
            "type correct %": pct(sum(r["ok_type"] for r in rows), n),
            "FALSE EXTRACT: negative docs sent to extraction": sum(r["dec"] == "extract" for r in neg),
            "false skip: positive docs dropped": sum(r["dec"] == "skip" for r in pos),
            "confident (>= .7) and wrong decision": sum((r["conf"] >= .7) and not r["ok_dec"] for r in rows),
            "adversarial docs: decision correct": f"{sum(r['ok_dec'] for r in adv)}/{len(adv)}"}


def cmd_compare(a):
    d1, r1 = metrics(a.old)
    d2, r2 = metrics(a.new)
    a1, a2 = agg(r1), agg(r2)
    print(f"### classify: OLD {d1['prompt']} vs NEW {d2['prompt']} (model {d2['model']}, {a2['documents']} documents)\n\n| check | OLD | NEW |\n|---|---|---|")
    for k in a1:
        if k != "documents":
            print(f"| {k} | {a1[k]} | {a2[k]} |")
    m1, m2 = {r["id"]: r for r in r1}, {r["id"]: r for r in r2}
    worse = [i for i in m1 if i in m2 and m1[i]["ok_dec"] and not m2[i]["ok_dec"]]
    better = [i for i in m1 if i in m2 and not m1[i]["ok_dec"] and m2[i]["ok_dec"]]
    print(f"\n- decision: NEW fixes {len(better)} ({', '.join(better)}), breaks {len(worse)} ({', '.join(worse)})")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--prompt", choices=("c2", "c3"), required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--model", default=os.getenv("LLM_MODEL", "local-nothink"))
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
