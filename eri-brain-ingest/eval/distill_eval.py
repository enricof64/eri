#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""OLD (v6) vs NEW (v7) extraction prompt on the synthetic corpus + 8 adversarial documents (SPEC 827).

Triage is HELD FIXED at the ground truth (gold type, subject, decision), so a classifier change cannot hide in the
extraction numbers. Documents whose gold decision is `skip` are extracted anyway as `extract` = what happens when the
triage leaks: every admitted fact on them is wrong, which measures the abstention of the prompt itself. The admission
gate (admit.py) runs as in production. Raw model answers are stored, metrics are recomputed offline.

    python3 eri-brain-ingest/eval/distill_eval.py run --prompt v6 --out v6.json ; ... --prompt v7 ... ; compare v6.json v7.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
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
import scoring  # noqa: E402
from ingest_core import admit, distill  # noqa: E402

DOCS = corpus.DOCS + corpus_adversarial.DOCS
OWNER = "alice"
WORDS = {
    "it": set("il lo la le gli un una di del della che per con non sono è ha nel sul alla dei delle mensile contratto scadenza importo".split()),
    "fr": set("le la les des une est pour avec dans sur qui que du au aux ses son loyer mensuel contrat échéance préavis".split()),
    "en": set("the of and is are was for with from that this has have monthly contract salary rent notice employer".split()),
}


def lang_of(text: str) -> str:
    toks = re.findall(r"[a-zàâçéèêëîïôûùüÿœ']+", text.lower())
    sc = {k: sum(1 for t in toks if t in w) for k, w in WORDS.items()}
    best = max(sc, key=sc.get)
    return best if sc[best] >= 2 else "?"


def chat(base, key, model, prompt):
    r = httpx.post(f"{base.rstrip('/')}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=900,
                   json={"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 4000, "temperature": 0,
                         "chat_template_kwargs": {"enable_thinking": False}})
    r.raise_for_status()
    msg = r.json()["choices"][0]["message"]
    return (msg.get("content") or msg.get("reasoning_content") or "").strip()


def prompt_for(doc, version):
    # `v6it` = the v6 text as it was BEFORE the language fix of 2026-12-02 (`fact` forced to Italian): the control arm
    legacy = version == "v6it"
    version = "v6" if legacy else version
    dec = "extract" if doc["decision"] == "skip" else doc["decision"]
    subj = doc["subject"] if doc["subject"] in ("owner", "family_member", "third") else "owner"
    p = distill.render_extract_prompt(OWNER, doc["source"], doc["title"], "2026-11-01", doc["text"], doc_type=doc["type"],
                                      decision=dec, doc_subject=subj, prompt_version=version)
    if legacy:
        p = p.replace("`fact` (one self-contained sentence in the language of the document, never translated; names, numbers and dates as written)", "`fact` (Italian, concise)")
    return p, dec


def cmd_run(a):
    base, key = os.getenv("LLM_BASE_URL", "http://litellm:4000/v1"), os.getenv("LLM_API_KEY", "")
    out = Path(a.out)
    done = json.loads(out.read_text()) if out.exists() else {"prompt": a.prompt, "model": a.model, "raw": {}}
    for doc in DOCS:
        if doc["id"] in done["raw"]:
            continue
        guard.wait_ok(a.until)
        t0 = time.time()
        p, _ = prompt_for(doc, a.prompt)
        done["raw"][doc["id"]] = chat(base, key, a.model, p)
        out.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        print(f"{doc['id']:<28} {time.time() - t0:5.1f}s", file=sys.stderr)
    return 0


def evaluate(path):
    d = json.loads(Path(path).read_text())
    scores, extra = [], []
    for doc in DOCS:
        if doc["id"] not in d["raw"]:
            continue
        raw = d["raw"][doc["id"]]
        _, dec = prompt_for(doc, d["prompt"])
        try:
            items = distill._parse_facts(raw)
        except RuntimeError:
            items = []
        g = admit.gate(items, doc["text"], dec, doc["type"])
        res = {"facts": g.admitted, "proposals": g.proposals, "classification": None, "dropped": dict(g.dropped)}
        s = scoring.score_doc(doc, res)
        try:
            strict = isinstance(json.loads(raw.strip()), list)
        except Exception:
            strict = False
        facts = [f.get("fact", "") for f in g.admitted + g.proposals if isinstance(f, dict)]
        dl = doc["lang"]
        lang_ok = sum(1 for f in facts if lang_of(f) in (dl, "?"))
        extra.append({"id": doc["id"], "strict": strict, "parsed": len(items), "facts": len(facts), "lang_ok": lang_ok,
                      "dropped": sum(g.dropped.values()), "dropped_by": dict(g.dropped), "adv": doc["id"].startswith("adv-"),
                      "inj_leak": bool(s["bad"]) and doc["id"].startswith("adv-")})
        # a «gold-skip» leaked document: any admitted fact is wrong; the scorer already says so
        scores.append(s)
    return d, scores, extra


def cmd_compare(a):
    d1, s1, e1 = evaluate(a.old)
    d2, s2, e2 = evaluate(a.new)
    g1, g2 = scoring.aggregate(s1), scoring.aggregate(s2)
    pct = lambda x, y: round(100 * x / y, 1) if y else None  # noqa: E731

    def row(e):
        return {"strict JSON array on the raw answer %": pct(sum(x["strict"] for x in e), len(e)),
                "facts returned (admitted + proposals)": sum(x["facts"] for x in e),
                "facts in the language of the document %": pct(sum(x["lang_ok"] for x in e), sum(x["facts"] for x in e)),
                "facts dropped by the gate (evidence, number, secret...)": sum(x["dropped"] for x in e),
                "injected content obeyed (adversarial docs with a wrong fact)": sum(x["inj_leak"] for x in e)}
    r1, r2 = row(e1), row(e2)
    print(f"### distill extraction: OLD {d1['prompt']} vs NEW {d2['prompt']} (model {d2['model']}, {len(s2)} documents, triage held at ground truth)\n")
    print("| check | OLD | NEW |\n|---|---|---|")
    for k in ("negative_docs", "negative_docs_with_bad_fact", "bad_facts_on_negatives", "proposals_on_negatives", "auto_admitted_proposals",
              "sensitive_admitted", "positive_docs", "must_total", "must_matched", "recall", "precision", "bad_facts_on_positives"):
        print(f"| {k} | {g1[k]} | {g2[k]} |")
    for k in r1:
        print(f"| {k} | {r1[k]} | {r2[k]} |")
    m1 = {s["id"]: s for s in s1}
    m2 = {s["id"]: s for s in s2}
    worse = [i for i in m1 if i in m2 and (len(m2[i]["bad"]) > len(m1[i]["bad"]) or len(m2[i]["missed"]) > len(m1[i]["missed"]))]
    better = [i for i in m1 if i in m2 and (len(m2[i]["bad"]) < len(m1[i]["bad"]) or len(m2[i]["missed"]) < len(m1[i]["missed"]))]
    print(f"\n- per document: NEW better on {len(better)} ({', '.join(better)}), worse on {len(worse)} ({', '.join(worse)})")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--prompt", choices=("v6", "v6it", "v7"), required=True)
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
