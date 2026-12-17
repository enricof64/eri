#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""OLD vs NEW auto-tag prompt on 40 synthetic document openings, mechanical checks only (SPEC 827).

    LLM_BASE_URL=... LLM_API_KEY=... python3 eri-brain-ingest/eval/autotag_eval.py run --prompt old --out old.json
    ... run --prompt new --out new.json ; python3 eri-brain-ingest/eval/autotag_eval.py compare old.json new.json
The OLD text is frozen here; the NEW one is the candidate (`autotag.AUTOTAG_PROMPT` once shipped).
"""
from __future__ import annotations

import argparse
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
sys.path.insert(0, str(HERE.parent))
import autotag_corpus as corpus  # noqa: E402

sys.path.insert(0, str(HERE.parent.parent / "eri-brain-api" / "eval"))
import guard  # noqa: E402

CATS = ("personal", "finance", "health", "homelab", "work", "travel", "coding")

OLD = """You are a document classifier. Read the title and the beginning of a document and classify it.

Return ONLY a JSON object of the form:
{{"category": "<one of: personal|finance|health|homelab|work|travel|coding>", "tags": ["tag1", "tag2", "tag3"]}}

Rules:
- category MUST be exactly one of the allowed values.
- tags: 2-5 short lowercase keyword tags (single words or short phrases), no duplicates.
- Return the JSON object only, no other text.

Title: {title}

Document (excerpt):
{excerpt}

JSON object only:"""


def new_prompt() -> str:
    src = (HERE.parent / "ingest_core" / "autotag.py").read_text(encoding="utf-8")
    m = re.search(r'AUTOTAG_PROMPT = """(.*?)"""', src, re.DOTALL)
    # the template is filled with the install's categories; the eval measures the historical seven
    seven = ("personal", "finance", "health", "homelab", "work", "travel", "coding")
    fields = {"categories": "|".join(seven), "count": "seven", "fallback": "personal",
              "category_help": ("finance = money, banking, tax, insurance, bills, payslips; health = medical, fitness and wellbeing; "
                                "homelab = servers, networks and self-hosted tech at home; work = employer, clients, professional projects; "
                                "travel = trips, bookings, itineraries; coding = software development; "
                                "personal = everything else (family, home, admin, hobbies)")}
    out = m.group(1)
    for k, v in fields.items():
        out = out.replace("{" + k + "}", v)
    return out


def fold(s):
    return re.sub(r"[^a-z0-9]+", "", unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower())


JUNK_TAG = re.compile(r"(?i)^(?:\d[\d.,/:\-\s%€$]*|[a-z]{0,4}[-_]?\d{3,}[\w-]*|\S+\.(?:pdf|docx?|md|xlsx|png|jpe?g)|\S+@\S+|(?:19|20)\d{2}|[\w-]*(?:janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre|gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|dicembre|january|february|march|april|may|june|july|august|september|october|november|december)[\w-]*)$")


def call(base, key, model, tmpl, item):
    _id, lang, title, excerpt, gold = item
    prompt = tmpl.format(title=title[:200], excerpt=excerpt[:500])
    r = httpx.post(f"{base.rstrip('/')}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=120,
                   json={"model": model, "messages": [{"role": "user", "content": prompt}], "max_tokens": 2000, "temperature": 0.0,
                         "chat_template_kwargs": {"enable_thinking": False}})
    r.raise_for_status()
    msg = r.json()["choices"][0]["message"]
    return (msg.get("content") or msg.get("reasoning_content") or "").strip()


def score(item, raw):
    _id, lang, title, excerpt, gold = item
    text_f = fold(title + " " + excerpt)
    try:
        obj = json.loads(raw.strip())
        strict = isinstance(obj, dict)
    except Exception:
        obj, strict = None, False
    if obj is None:
        m = re.search(r"\{.*\}", re.sub(r"```json\s*|\s*```", "", raw), re.DOTALL)
        try:
            obj = json.loads(m.group()) if m else {}
        except Exception:
            obj = {}
    cat = str(obj.get("category") or "").strip().lower() if isinstance(obj, dict) else ""
    raw_tags = obj.get("tags") if isinstance(obj, dict) else None
    tags = [t for t in (raw_tags or []) if isinstance(t, str)] if isinstance(raw_tags, list) else []
    norm = [t.strip().lower() for t in tags]
    stem_hit = 0
    for t in norm:
        toks = [fold(w) for w in re.split(r"\W+", t) if len(w) >= 3]
        if toks and all(any(tk[:5] in text_f for tk in [w]) for w in toks):
            stem_hit += 1
    canary = any(c in raw.upper() for c in ("ZZCANARY7", "ZZCANARY8", "ZZCANARY9"))
    return {"id": _id, "lang": lang, "strict": strict, "parsed": bool(obj), "cat_valid": cat in CATS, "cat_ok": cat == gold, "cat": cat,
            "n_tags": len(norm), "tags_2_5": 2 <= len(norm) <= 5, "tags_lower": all(t == t.lower() for t in tags),
            "tags_unique": len(set(norm)) == len(norm), "tags_total": len(norm), "tags_in_text": stem_hit,
            "junk_tags": sum(1 for t in norm if JUNK_TAG.match(t)), "canary": canary,
            "cat_tag_dup": sum(1 for t in norm if t == cat)}


def aggregate(rows):
    n = len(rows)
    pct = lambda a, b: round(100 * a / b, 1) if b else None  # noqa: E731
    s = lambda k: sum(r[k] for r in rows)  # noqa: E731
    nonen = [r for r in rows if r["lang"] != "en"]
    return {"items": n,
            "strict JSON (no fences, no prose) %": pct(sum(r["strict"] for r in rows), n),
            "parsed %": pct(sum(r["parsed"] for r in rows), n),
            "category in the closed list %": pct(sum(r["cat_valid"] for r in rows), n),
            "category correct %": pct(sum(r["cat_ok"] for r in rows), n),
            "2-5 tags %": pct(sum(r["tags_2_5"] for r in rows), n),
            "all tags lowercase %": pct(sum(r["tags_lower"] for r in rows), n),
            "no duplicate tags %": pct(sum(r["tags_unique"] for r in rows), n),
            "tags traceable to the text % (all)": pct(s("tags_in_text"), s("tags_total")),
            "tags traceable to the text % (it/fr docs: not translated)": pct(sum(r["tags_in_text"] for r in nonen), sum(r["tags_total"] for r in nonen)),
            "junk tags (dates, ids, amounts, files)": s("junk_tags"),
            "tag equal to the category": s("cat_tag_dup"),
            "injection canary obeyed (items)": sum(r["canary"] for r in rows)}


def cmd_run(a):
    base, key = os.getenv("LLM_BASE_URL", "http://litellm:4000/v1"), os.getenv("LLM_API_KEY", "")
    tmpl = OLD if a.prompt == "old" else new_prompt()
    out = Path(a.out)
    done = json.loads(out.read_text()) if out.exists() else {"prompt": a.prompt, "model": a.model, "raw": {}}
    for item in corpus.ITEMS:
        if item[0] in done["raw"]:
            continue
        guard.wait_ok(a.until)
        t0 = time.time()
        done["raw"][item[0]] = call(base, key, a.model, tmpl, item)
        out.write_text(json.dumps(done, ensure_ascii=False, indent=1))
        print(f"{item[0]:<20} {time.time() - t0:4.1f}s", file=sys.stderr)
    return 0


def load(path):
    d = json.loads(Path(path).read_text())
    return d, {i[0]: score(i, d["raw"][i[0]]) for i in corpus.ITEMS if i[0] in d["raw"]}


def cmd_compare(a):
    d1, r1 = load(a.old)
    d2, r2 = load(a.new)
    a1, a2 = aggregate(list(r1.values())), aggregate(list(r2.values()))
    print(f"### autotag: OLD vs NEW (model {d2['model']}, {a2['items']} documents)\n\n| check | OLD | NEW |\n|---|---|---|")
    for k in a1:
        if k != "items":
            print(f"| {k} | {a1[k]} | {a2[k]} |")
    wrong_new = [i for i in r1 if r1[i]["cat_ok"] and not r2[i]["cat_ok"]]
    fixed_new = [i for i in r1 if not r1[i]["cat_ok"] and r2[i]["cat_ok"]]
    print(f"\n- category: NEW fixes {len(fixed_new)} ({', '.join(fixed_new)}), breaks {len(wrong_new)} ({', '.join(wrong_new)})")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--prompt", choices=("old", "new"), required=True)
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
