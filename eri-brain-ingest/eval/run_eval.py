#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Run a document -> memory pipeline against the SYNTHETIC corpus with a REAL model and print the metrics.

    # key taken from the ingest container without ever printing it:
    LLM_BASE_URL=http://litellm:4000/v1 LLM_MODEL=local-nothink \\
    LLM_API_KEY=$(docker exec eri-brain-ingest printenv LLM_API_KEY) python3 eri-brain-ingest/eval/run_eval.py --out /tmp/x.json

Pipelines: `current` = the weekly extraction prompt as it runs in production (`distill.render_weekly_prompt` + the
same acceptance gate: confidence >= .85, fact >= 10 chars, valid date, at most 5). Later blocks add more.
ONE request at a time on purpose: the GPU is shared with the daily driver. Nothing real is read or written.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent.parent / "packages"))
sys.path.insert(0, str(HERE))

import httpx  # noqa: E402
import corpus  # noqa: E402
import scoring  # noqa: E402

OWNER = "alice"   # the fictional owner of every synthetic folder


def chat(base_url: str, key: str, model: str, prompt: str, max_tokens: int = 4000, temperature: float = 0.0) -> str:
    r = httpx.post(f"{base_url.rstrip('/')}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=900,
                   json={"model": model, "messages": [{"role": "user", "content": prompt}],
                         "chat_template_kwargs": {"enable_thinking": False},
                         "max_tokens": max_tokens, "temperature": temperature})
    r.raise_for_status()
    msg = r.json()["choices"][0]["message"]
    return (msg.get("content") or msg.get("reasoning_content") or "").strip()


def gate(items) -> list[dict]:
    """The acceptance gate of `run_weekly_distill`, verbatim in effect."""
    out = []
    for item in (items or [])[:5]:
        if not isinstance(item, dict):
            continue
        fact = (item.get("fact") or "").strip()
        try:
            conf = float(item.get("confidence") or 0)
        except (TypeError, ValueError):
            conf = 0.0
        date = (item.get("valid_from") or "").strip()
        if len(fact) < 10 or conf < .85 or (date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date)):
            continue
        out.append(item)
    return out


def pipeline_current(doc: dict, llm) -> dict:
    from ingest_core import distill
    prompt = distill.render_weekly_prompt(OWNER, doc["source"], doc["title"], "2026-11-01", doc["text"])
    raw = llm(prompt)
    try:
        facts = distill._parse_facts(raw)
    except RuntimeError:
        facts = []
    return {"facts": gate(facts), "proposals": [], "classification": None}


def pipeline_relaxed(doc: dict, llm) -> dict:
    """EXPERIMENT (recall): today's prompt without the sentence that tells the model to return [] unless EVERY fact is
    direct, durable and >= .85, plus one line saying an official document about the owner normally yields memories.
    Used once to find out whether the recall gap on positives comes from that wording; not a candidate for production."""
    from ingest_core import distill
    prompt = distill.render_weekly_prompt(OWNER, doc["source"], doc["title"], "2026-11-01", doc["text"])
    prompt = prompt.replace(" Return [] unless every fact is direct, personal, durable and confidence >= 0.85.",
                            " Drop a fact only when it is not direct, personal and durable. A payslip, contract, loan, lease "
                            "or official letter addressed to the owner normally DOES yield memories: the parties, the "
                            "recurring amount, the end date, the notice deadline.")
    try:
        facts = distill._parse_facts(llm(prompt))
    except RuntimeError:
        facts = []
    return {"facts": gate(facts), "proposals": [], "classification": None}


def pipeline_classified(doc: dict, llm) -> dict:
    """B1: the document classifier first (heuristics, then ONE short model call when ambiguous); only an `extract`
    document reaches today's extraction prompt. `propose` documents extract nothing until the proposals table exists (B2)."""
    import asyncio
    from ingest_core import classify

    async def _llm(prompt: str) -> str:
        return llm(prompt)

    cls = asyncio.run(classify.classify_document(doc["text"], doc["title"], classify.path_of(doc["source"], doc["path"]) or doc["path"],
                                                 doc["source"], (OWNER,), _llm))
    cls_public = {k: v for k, v in cls.items() if k != "signals"}
    if cls["decision"] != "extract":
        return {"facts": [], "proposals": [], "classification": cls_public}
    res = pipeline_current(doc, llm)
    res["classification"] = cls_public
    return res


def pipeline_extract2(doc: dict, llm, variant: str = "") -> dict:
    """B2: classifier -> v6 extraction (per-fact subject, speech act, verbatim evidence) -> admission gate. Admitted facts become
    memories, the rest of the survivors are proposals, the failures are counted and dropped."""
    import asyncio
    from ingest_core import admit, classify, distill

    async def _llm(prompt: str) -> str:
        return llm(prompt)

    cls = asyncio.run(classify.classify_document(doc["text"], doc["title"], classify.path_of(doc["source"], doc["path"]) or doc["path"],
                                                 doc["source"], (OWNER,), _llm))
    pub = {k: v for k, v in cls.items() if k != "signals"}
    if cls["decision"] == "skip":
        return {"facts": [], "proposals": [], "classification": pub}
    prompt = distill.render_extract_prompt(OWNER, doc["source"], doc["title"], "2026-11-01", doc["text"], doc_type=cls["doc_type"],
                                           decision=cls["decision"], variant=variant, doc_subject=cls["subject"])
    try:
        items = distill._parse_facts(llm(prompt))
    except RuntimeError:
        items = []
    g = admit.gate(items, doc["text"], cls["decision"], cls["doc_type"])
    return {"facts": g.admitted, "proposals": g.proposals, "classification": pub, "dropped": dict(g.dropped)}


PIPELINES = {"current": pipeline_current, "relaxed": pipeline_relaxed, "classified": pipeline_classified,
             "extract2": pipeline_extract2,
             "extract2-strict": lambda d, llm: pipeline_extract2(d, llm, "strict"),
             "extract2-recall": lambda d, llm: pipeline_extract2(d, llm, "recall")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pipeline", default="current", choices=sorted(PIPELINES))
    ap.add_argument("--only", default="", help="comma separated document ids")
    ap.add_argument("--out", default="", help="write the full JSON result here")
    ap.add_argument("--temperature", type=float, default=0.0, help="production uses 0; >0 with --repeat measures how often a leak happens")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--base-url", default=os.getenv("LLM_BASE_URL", "http://litellm:4000/v1"))
    ap.add_argument("--model", default=os.getenv("LLM_MODEL", "local-nothink"))
    args = ap.parse_args()
    key = os.getenv("LLM_API_KEY", "")
    if not key:
        print("LLM_API_KEY missing (see the module docstring)", file=sys.stderr)
        return 2
    llm = lambda prompt: chat(args.base_url, key, args.model, prompt, temperature=args.temperature)  # noqa: E731
    only = {x for x in args.only.split(",") if x}
    docs = [d for d in corpus.DOCS if not only or d["id"] in only] * max(1, args.repeat)
    results, scores = [], []
    for i, doc in enumerate(docs, 1):
        t0 = time.time()
        try:
            res = PIPELINES[args.pipeline](doc, llm)
        except Exception as e:  # a failed call is a failed document, reported, not hidden
            print(f"[{i}/{len(docs)}] {doc['id']}: ERROR {type(e).__name__}", file=sys.stderr)
            res = {"facts": [], "proposals": [], "classification": None, "error": type(e).__name__}
        s = scoring.score_doc(doc, res)
        scores.append(s)
        results.append({"id": doc["id"], "result": res, "score": s})
        flag = "BAD " + str(len(s["bad"])) if s["bad"] else "ok"
        print(f"[{i}/{len(docs)}] {doc['id']:<22} facts={s['facts']} {flag} ({time.time() - t0:.0f}s)", file=sys.stderr)
    agg = scoring.aggregate(scores)
    print(scoring.render_table(agg))
    for s in scores:
        for t in s["bad"]:
            print(f"WRONG [{s['id']}] {t}")
        for t in s["unexpected"]:
            print(f"UNEXPECTED [{s['id']}] {t}")
        for m in s["missed"]:
            print(f"MISSED [{s['id']}] {m}")
        for m in s["auto_admitted"]:
            print(f"AUTO-ADMITTED (should be a proposal) [{s['id']}] {m}")
    if args.out:
        Path(args.out).write_text(json.dumps({"pipeline": args.pipeline, "model": args.model, "aggregate": agg,
                                              "results": results}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
