#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Backfill category + tags on RAG documents that were ingested untagged.

WHY THIS EXISTS
---------------
Not to be confused with backfill-categories.py, which fixes MEMORIES from the
pre-RAG era. This one targets `eri_rag`, the document chunks.

Between 2026-07-26 17:00 UTC and 2026-07-27, eri-brain-ingest had
AUTOTAG_MODEL=eri-fast pointing at the 4B that had just been decommissioned
with the move to llama-swap. LiteLLM answered 400 "Invalid model name" and
auto_tag() swallows the exception and returns ([], "") — so the ingest carried
on storing chunks with no category and no tags, silently. The damage landed
squarely on the biggest ingest this system ever did: 44.360 chunks in one night.

Classification is per DOCUMENT, not per chunk: auto_tag() reads the title plus a
500-character excerpt, so re-running it on every chunk of the same document would
be dozens of identical LLM calls. All chunks of a document get the same verdict,
which is exactly what the live path produces.

The prompt and the allowed categories are READ FROM eri-brain-ingest/ingest_core/autotag.py at runtime rather
than copied here. If the production prompt changes, this script follows it — a
backfill that classifies by different rules than the live path is worse than no
backfill, because the inconsistency is invisible afterwards.

SAFETY
------
Postgres via `docker exec psql`, the house pattern — the mem0 database publishes
no host port, so a direct connection to a guessed host reaches a DIFFERENT
Postgres. Memory is bounded: documents are fetched once (a few thousand rows of
title + excerpt), the LLM is called in small batches.

Run it behind a limit anyway; this host has been frozen once by an unbounded
allocation:

    bash -c 'ulimit -v 4000000; python3 backfill-rag-categories.py --apply'

Default is a DRY RUN. Pass --apply to write.
"""
import argparse, json, os, re, subprocess, time, urllib.request
import _secrets

INGEST_PY = os.path.join(os.getenv("BRAIN_DIR") or os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "eri-brain-ingest", "ingest_core", "autotag.py")
LLM_URL = _secrets.llm_chat_url()
LLM_KEY = _secrets.llm_key()
LLM_MODEL = _secrets.llm_model()


def load_production_prompt():
    """Single source of truth: the prompt the live ingest actually uses."""
    src = open(INGEST_PY, encoding="utf-8").read()
    m = re.search(r'AUTOTAG_PROMPT = """(.*?)"""', src, re.DOTALL)
    if not m:
        raise RuntimeError("AUTOTAG_PROMPT non trovato in autotag.py")
    c = re.search(r"AUTOTAG_CATEGORIES = \((.*?)\)", src, re.DOTALL)
    cats = tuple(re.findall(r'"([a-z]+)"', c.group(1))) if c else ()
    if not cats:
        raise RuntimeError("AUTOTAG_CATEGORIES non trovate in autotag.py")
    return m.group(1), cats


def sql(query):
    return subprocess.run(
        ["docker", "exec", "-i", _secrets.pg_container(), "psql", "-U", "mem0",
         "-d", "mem0", "-t", "-A"],
        input=query, capture_output=True, text=True, check=True).stdout


def _sql_str(s):
    return "'" + str(s).replace("'", "''") + "'"


def llm(prompt, max_tokens=2000):
    req = urllib.request.Request(
        LLM_URL, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {LLM_KEY}"},
        data=json.dumps({
            "model": LLM_MODEL, "max_tokens": max_tokens, "temperature": 0,
            # Classification, not deliberation. Measured 2026-07-28 on the very
            # same call: 6.74s with thinking against 0.61s without, and with
            # thinking on a low max_tokens returns an EMPTY content, no error.
            "chat_template_kwargs": {"enable_thinking": False},
            "messages": [{"role": "user", "content": prompt}]}).encode())
    with urllib.request.urlopen(req, timeout=300) as r:
        msg = json.load(r)["choices"][0]["message"]
    return msg.get("content") or ""     # never the thought (reasoning_content): a draft is not an answer


def fetch_documents(limit):
    """One JSON blob out of psql: titles and excerpts contain tabs and newlines."""
    out = sql(
        "SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM ("
        "  SELECT DISTINCT ON (payload->>'doc_id')"
        "         payload->>'doc_id'  AS doc_id,"
        "         payload->>'source'  AS source,"
        "         payload->>'title'   AS title,"
        "         left(payload->>'text', 600) AS excerpt"
        "  FROM eri_rag"
        "  WHERE COALESCE(payload->>'category','') = ''"
        "    AND payload ? 'doc_id'"
        "  ORDER BY payload->>'doc_id', (payload->>'chunk_index')::int NULLS LAST"
        f" LIMIT {int(limit)}) t;")
    return json.loads(out.strip() or "[]")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="scrive nel DB (default: dry run)")
    ap.add_argument("--limit", type=int, default=5000)
    args = ap.parse_args()

    prompt_tpl, categories = load_production_prompt()
    print(f"prompt e categorie letti da autotag.py: {', '.join(categories)}")

    docs = fetch_documents(args.limit)
    print(f"documenti senza categoria: {len(docs)}\n")
    if not docs:
        return

    done = skipped = chunks = 0
    t0 = time.time()
    for i, d in enumerate(docs, 1):
        excerpt = (d.get("excerpt") or "").strip()
        if len(excerpt) < 20:
            skipped += 1
            continue
        try:
            out = llm(prompt_tpl.format(title=(d.get("title") or "")[:200], excerpt=excerpt[:500]))
            out = re.sub(r"```json\s*|\s*```", "", out).strip()
            m = re.search(r"\{.*\}", out, re.DOTALL)
            if not m:
                skipped += 1
                continue
            obj = json.loads(m.group())
        except Exception as e:
            print(f"  [{i}] FALLITO {str(d.get('title'))[:45]}: {e}")
            skipped += 1
            continue

        cat = str(obj.get("category") or "").strip().lower()
        if cat not in categories:
            skipped += 1
            continue
        raw = obj.get("tags") or []
        tags, seen = [], set()
        for t in raw if isinstance(raw, list) else []:
            if isinstance(t, str) and t.strip():
                t = t.strip().lower()[:40]
                if t not in seen:
                    seen.add(t); tags.append(t)
        tags = tags[:5]

        patch = json.dumps({"category": cat, "tags": tags})
        if args.apply:
            # every chunk of the document gets the same verdict, as the live path does
            n = sql("WITH upd AS (UPDATE eri_rag SET payload = payload || "
                    + _sql_str(patch) + "::jsonb WHERE payload->>'doc_id' = "
                    + _sql_str(d["doc_id"]) + " RETURNING 1) SELECT count(*) FROM upd;")
            chunks += int((n.strip() or "0").splitlines()[0])
        done += 1
        if i <= 12 or i % 200 == 0:
            rate = i / max(time.time() - t0, 0.001)
            print(f"  [{i}/{len(docs)}] {cat:8} {','.join(tags[:3]):<32} {str(d.get('title'))[:40]}"
                  f"   ({rate:.1f} doc/s)")

    dt = time.time() - t0
    print(f"\n{'APPLICATO' if args.apply else 'DRY RUN'}: {done} documenti classificati, "
          f"{skipped} saltati, {chunks} chunk aggiornati, {dt/60:.1f} min")
    if not args.apply:
        print("Rilancia con --apply per scrivere.")


if __name__ == "__main__":
    main()
