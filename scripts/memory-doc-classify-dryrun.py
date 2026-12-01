#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""READ-ONLY dry run of the document classifier over the documents behind a user's distilled memories.

Question it answers: if the classifier had run before the extraction, how many of today's distilled memories would not
exist (skip) or would only be proposals (propose)? Nothing is written anywhere except the report file you name: the
database is read in a `BEGIN READ ONLY` transaction through `docker exec psql` (the mem0 database publishes no port),
the Markdown mirrors are read from the host copy, the model is called one request at a time.

    LLM_BASE_URL=http://litellm:4000/v1 LLM_API_KEY=... LLM_MODEL=local-nothink \\
    python3 scripts/memory-doc-classify-dryrun.py --user alice --out /path/outside/the/repo/report.md [--limit 50] [--no-llm]

The report is PRIVATE (it carries ids and counts of a real corpus): keep it outside the repository. It prints counts by
type and decision, and per document only a short hash of the document id, the number of live memories and the verdict.
Document titles and text are never written. Resumable: verdicts are cached in <out>.cache.jsonl.
"""
from __future__ import annotations

import argparse
import asyncio
import collections
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mem0-ingest"))
sys.path.insert(0, str(ROOT / "packages"))
sys.path.insert(0, str(ROOT / "scripts"))
import _secrets  # noqa: E402  (pg_container(): the container name comes from configuration, never hard-coded)

QUERY = """
BEGIN READ ONLY;
SELECT json_build_object('source', payload->>'source', 'doc_id', payload->>'source_doc_id', 'title', max(payload->>'title'),
       'n', count(*), 'ids', (array_agg(left(id::text, 8)))[1:3])
FROM mem0_memories
WHERE payload->>'user_id' = '{user}' AND payload->>'distilled' = 'true'
  AND NOT coalesce((payload->'tags') ? 'superseded', false) AND NOT coalesce((payload->'tags') ? 'archived', false)
GROUP BY payload->>'source', payload->>'source_doc_id';
ROLLBACK;
"""


def read_docs(container: str, user: str) -> list[dict]:
    out = subprocess.run(["docker", "exec", "-i", container, "psql", "-U", "mem0", "-d", "mem0", "-At", "-v", "ON_ERROR_STOP=1"],
                         input=QUERY.format(user=user.replace("'", "")), capture_output=True, text=True, check=True).stdout
    return [json.loads(ln) for ln in out.splitlines() if ln.startswith("{")]


def mirror_text(markdown_dir: str, user: str, primary: str, source: str, doc_id: str) -> str | None:
    from ingest_core.text import _md5
    base = Path(markdown_dir) / source if user == primary else Path(markdown_dir) / user / source
    p = base / f"{_md5(str(doc_id))[:16]}.md"
    if not p.exists():
        return None
    raw = p.read_text(encoding="utf-8", errors="ignore")
    return raw.split("---", 2)[-1].strip() if raw.startswith("---") else raw


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--user", required=True)
    ap.add_argument("--primary", default=os.getenv("INGEST_USER", "enrico"), help="user whose mirror lives in markdown/<source>/")
    ap.add_argument("--out", required=True, help="report path (outside the repository)")
    ap.add_argument("--pg-container", default=_secrets.pg_container(), help="default from PG_CONTAINER / the compose name")
    ap.add_argument("--markdown-dir", default=os.getenv("MARKDOWN_DIR", ""), help="host path of the Markdown mirrors (or MARKDOWN_DIR)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--no-llm", action="store_true", help="heuristics only: unknown documents are counted as `needs-model`")
    ap.add_argument("--aliases", default="", help="extra owner names, comma separated")
    args = ap.parse_args()
    if not args.markdown_dir:
        print("--markdown-dir or MARKDOWN_DIR is required", file=sys.stderr)
        return 2
    out = Path(args.out).resolve()
    if str(out).startswith(str(ROOT)):
        print("refusing to write the report inside the repository", file=sys.stderr)
        return 2

    from ingest_core import classify
    import httpx

    base, key, model = os.getenv("LLM_BASE_URL", ""), os.getenv("LLM_API_KEY", ""), os.getenv("LLM_MODEL", "local-nothink")

    async def llm(prompt: str) -> str:
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.post(f"{base.rstrip('/')}/chat/completions", headers={"Authorization": f"Bearer {key}"}, json={
                "model": model, "messages": [{"role": "user", "content": prompt}],
                "chat_template_kwargs": {"enable_thinking": False}, "max_tokens": 400, "temperature": 0.0})
            r.raise_for_status()
            m = r.json()["choices"][0]["message"]
        return (m.get("content") or m.get("reasoning_content") or "").strip()

    use_llm = not args.no_llm and bool(base and key)
    owners = tuple(dict.fromkeys([args.user] + [a.strip() for a in args.aliases.split(",") if a.strip()]))
    docs = read_docs(args.pg_container, args.user)
    docs.sort(key=lambda d: (d["source"] or "", d["doc_id"] or ""))
    if args.limit:
        docs = docs[:args.limit]
    cache_path = Path(str(out) + ".cache.jsonl")
    cache = {}
    if cache_path.exists():
        for ln in cache_path.read_text().splitlines():
            r = json.loads(ln)
            cache[r["k"]] = r["v"]

    rows, no_doc, no_mirror = [], [], []
    for i, d in enumerate(docs, 1):
        if not d["doc_id"]:
            no_doc.append(d)
            continue
        h = hashlib.sha256(f"{d['source']}\0{d['doc_id']}".encode()).hexdigest()[:8]
        text = mirror_text(args.markdown_dir, args.user, args.primary, d["source"], d["doc_id"])
        if text is None:
            no_mirror.append((h, d))
            continue
        if h in cache:
            v = cache[h]
        else:
            path = classify.path_of(d["source"], d["doc_id"])
            try:
                v = asyncio.run(classify.classify_document(text, d["title"] or "", path, d["source"], owners, llm if use_llm else None))
            except Exception as e:  # keep going: a failed document is reported, not hidden
                v = {"doc_type": "error", "decision": "error", "subject": "-", "confidence": 0, "source": type(e).__name__}
            v = {**{k: v.get(k) for k in ("doc_type", "decision", "subject", "mode", "confidence", "source")},
                 "invalid": str(v.get("reason") or "").startswith("invalid-verdict")}
            cache[h] = v
            with cache_path.open("a") as f:
                f.write(json.dumps({"k": h, "v": v}) + "\n")
        rows.append({"h": h, "n": d["n"], "ids": d["ids"], "source": d["source"], "invalid": False, **v})
        if i % 25 == 0:
            print(f"{i}/{len(docs)}", file=sys.stderr)

    by_type = collections.defaultdict(lambda: [0, 0])
    by_dec = collections.defaultdict(lambda: [0, 0])
    by_src = collections.Counter()
    for r in rows:
        by_type[r["doc_type"]][0] += 1
        by_type[r["doc_type"]][1] += r["n"]
        by_dec[r["decision"]][0] += 1
        by_dec[r["decision"]][1] += r["n"]
        by_src[r["source"]] += 1
    lines = [f"# Dry run of the document classifier - user `{args.user}`", "",
             f"PRIVATE. Read-only. Model {'`' + model + '`' if use_llm else 'none (heuristics only)'}; documents with live distilled memories: "
             f"{len(docs)}; classified {len(rows)}; without document id {len(no_doc)} ({sum(d['n'] for d in no_doc)} memories); "
             f"mirror missing {len(no_mirror)} ({sum(d['n'] for _, d in no_mirror)} memories).", "",
             "## By decision", "", "| decision | documents | live memories |", "|---|---|---|"]
    lines += [f"| {k} | {v[0]} | {v[1]} |" for k, v in sorted(by_dec.items())]
    lines += ["", "## By type", "", "| doc_type | documents | live memories |", "|---|---|---|"]
    lines += [f"| {k} | {v[0]} | {v[1]} |" for k, v in sorted(by_type.items())]
    lines += ["", f"Verdict source: {dict(by_src)}; invalid verdicts (fell back to a proposal): {sum(1 for r in rows if r.get('invalid'))}", "", "## Type x decision (documents)", "", "| doc_type | extract | propose | skip | error |", "|---|---|---|---|---|"]
    for t in sorted(by_type):
        c = collections.Counter(r["decision"] for r in rows if r["doc_type"] == t)
        lines.append(f"| {t} | {c['extract']} | {c['propose']} | {c['skip']} | {c['error']} |")
    for dec in ("skip", "propose"):
        lines += ["", f"## Documents decided `{dec}` that have live memories (hash of source+doc id, memories, type, subject, confidence, first memory ids)", ""]
        for r in sorted((r for r in rows if r["decision"] == dec), key=lambda r: (r["doc_type"], -r["n"])):
            lines.append(f"- {r['h']} n={r['n']} {r['doc_type']} {r['subject']} {r['confidence']} [{r['source']}] {','.join(r['ids'] or [])}")
    out.write_text("\n".join(lines) + "\n")
    out.chmod(0o600)
    print(f"report: {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
