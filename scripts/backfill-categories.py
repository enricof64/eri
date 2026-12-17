#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""One-shot backfill: categorize the legacy uncategorized plain memories.

~294 memories ingested from Paperless in May 2026 (pre-RAG era) plus a handful
of others have no category, so they all collapse into the L2 "altro" scenario
and dilute the hierarchy. This script asks the LLM to assign each one a
category + tags, and an owner (<owner>|family — family for facts clearly about
both, e.g. joint mortgage/insurance). Updates go straight to the pgvector
payload (jsonb merge) so ids and embeddings are untouched; owner moves just
rewrite payload->>'user_id'.

DRY_RUN=1 prints the plan, writes nothing. Safe to re-run (skips categorized).
"""
import json, os, re, subprocess, urllib.request
import _secrets

LLM_URL = _secrets.llm_chat_url()
LLM_KEY = _secrets.llm_key()
OWNER = _secrets.owner()
OWNER_NAME = _secrets.owner_name()
DRY_RUN = os.getenv("DRY_RUN", "") not in ("", "0")
# the install's list (ERI_CATEGORIES; unset = the five generic buckets), same rules as packages/brain_core/categories.py
CAT_LIST = [w for w in dict.fromkeys(x.strip().lower() for x in os.getenv("ERI_CATEGORIES", "").replace(";", ",").split(","))
            if re.match(r"^[a-z0-9][a-z0-9_-]{0,31}$", w)] or ["personal", "work", "health", "finance", "travel"]
CATS = set(CAT_LIST)
BATCH = 25

def sql(query):
    return subprocess.run(
        ["docker", "exec", "-i", _secrets.pg_container(), "psql", "-U", "mem0",
         "-d", "mem0", "-t", "-A", "-F", "\t"],
        input=query, capture_output=True, text=True, check=True).stdout

def llm(prompt, max_tokens=6000):
    req = urllib.request.Request(LLM_URL, method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {LLM_KEY}"},
        data=json.dumps({"model": _secrets.llm_model(), "max_tokens": max_tokens, "temperature": 0,
                         "chat_template_kwargs": {"enable_thinking": False},
                         "messages": [{"role": "user", "content": prompt}]}).encode())
    with urllib.request.urlopen(req, timeout=300) as r:
        msg = json.load(r)["choices"][0]["message"]
    return msg.get("content") or ""     # never the thought (reasoning_content): a draft is not an answer

def last_json_array(text):
    opens = [i for i, ch in enumerate(text) if ch == "["]
    closes = [i for i, ch in enumerate(text) if ch == "]"]
    for i in reversed(opens[-40:]):
        for j in reversed([c for c in closes if c > i][:40]):
            try:
                val = json.loads(text[i:j + 1])
            except json.JSONDecodeError:
                continue
            if isinstance(val, list) and all(isinstance(x, dict) for x in val):
                return val
    return None

def fetch_targets():
    rows = sql(
        "SELECT id, payload->>'data' FROM mem0_memories "
        f"WHERE payload->>'user_id' = '{OWNER}' "
        "AND payload->>'type' IS NULL AND payload->>'category' IS NULL "
        "AND NOT COALESCE(payload->'tags' ?| array['l2-scenario','l3-persona','digest',"
        "'hygiene','consolidation','supersession','archived-memory'], false) "
        "ORDER BY id;")
    out = []
    for line in rows.splitlines():
        if "\t" in line:
            mid, txt = line.split("\t", 1)
            if mid.strip() and txt.strip():
                out.append((mid.strip(), txt.strip()))
    return out

def classify(batch):
    numbered = "\n".join(f"{i+1}. {t[:300]}" for i, (_, t) in enumerate(batch))
    prompt = (
        f"These are memories about {OWNER_NAME} (and sometimes their partner) in a "
        "personal memory system. For each, assign:\n"
        f"- category: {'|'.join(CAT_LIST)}\n"
        "- tags: 1-4 short lowercase keywords\n"
        f"- owner: \"family\" ONLY if the fact is clearly about both {OWNER_NAME} AND "
        "their partner (joint mortgage/insurance/home purchases/couple plans), else "
        f"\"{OWNER}\".\n"
        "Answer with ONLY a JSON array (no markdown), one object per numbered "
        'item, in order: {"n": <number>, "category": "...", "tags": ["..."], '
        f'"owner": "{OWNER}|family"}}.\n\n' + numbered)
    arr = last_json_array(llm(prompt)) or []
    verdicts = {}
    for o in arr:
        try:
            n = int(o.get("n", 0)) - 1
        except (TypeError, ValueError):
            continue
        cat = (o.get("category") or "").strip().lower()
        if 0 <= n < len(batch) and cat in CATS:
            tags = [re.sub(r"[^a-z0-9_-]", "", str(t).strip().lower())
                    for t in (o.get("tags") or [])][:4]
            owner = "family" if (o.get("owner") or "") == "family" else OWNER
            verdicts[n] = (cat, [t for t in tags if t], owner)
    return verdicts

def main():
    targets = fetch_targets()
    print(f"{len(targets)} uncategorized memories to backfill")
    done = moved = skipped = 0
    for start in range(0, len(targets), BATCH):
        batch = targets[start:start + BATCH]
        verdicts = classify(batch)
        for i, (mid, txt) in enumerate(batch):
            v = verdicts.get(i)
            if not v:
                skipped += 1
                continue
            cat, tags, owner = v
            if DRY_RUN:
                print(f"[dry] {owner:6} {cat:8} {tags} :: {txt[:70]}")
                done += 1
                moved += owner == "family"
                continue
            patch = {"category": cat, "tags": tags}
            if owner == "family":
                patch["user_id"] = "family"
                moved += 1
            sql("UPDATE mem0_memories SET payload = payload || "
                f"'{json.dumps(patch)}'::jsonb WHERE id = '{mid}';")
            done += 1
        print(f"  batch {start//BATCH + 1}: {len(verdicts)}/{len(batch)} classified")
    print(f"done: {done} updated ({moved} moved to family), {skipped} unclassified")

if __name__ == "__main__":
    main()
