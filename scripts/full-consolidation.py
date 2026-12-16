#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Weekly FULL consolidation — the brain's deep 'defragmentation' pass.

consolidate.py (nightly) dedupes facts ON THE WAY IN, before they are stored.
Nothing, until now, re-read the memories ALREADY SAVED to find duplicates,
redundancies and superseded facts that accumulate over time — the same fact
stored twice with different wording from different sessions, or an old fact
silently contradicted by a newer one. Left alone this slowly degrades search
quality. This script closes that gap.

For each personal scope (people + shared scope) it:
  1. Pulls every non-system memory and finds candidate-duplicate CLUSTERS using
     pgvector's native cosine operator (<=>) over the embeddings already stored
     in mem0_memories — no re-embedding, the HNSW index does the work.
  2. Asks the LLM, one call per cluster, whether they are truly duplicates /
     contradictions, which single version to KEEP (usually the newest / most
     specific) and which to mark SUPERSEDED.
  3. SOFT-marks the losers — NEVER a physical delete. Each loser gets:
        payload.tags += ["superseded"]
        payload.superseded_by = <kept id>
        payload.superseded_at = <today>
     and a #supersession journal entry is written for the audit trail (same
     trail add_memory/delete_memory already produce). The survivor is untouched.
  4. Prints a full, inspectable summary (clusters reviewed, memories merged).

DRY_RUN=1  → logs exactly what it WOULD do, writes nothing.
SIM_THRESHOLD (default 0.85) cosine-similarity floor for two memories to be
              considered candidate duplicates.
MAX_CLUSTERS (default 40) safety cap on LLM calls per run.
SAMPLE       (default 0) if >0, only consider the N most-recent memories per
              scope — handy for a quick dry-run smoke test.
FULL_MAX_SUPERSEDED (default 200) safety cap on the rows marked superseded per
              RUN, all scopes together (dry-run counts the same way, so a
              preview shows what a live run would do). Observed weekly runs:
              93-123 in steady state, 521 the first time a second user was
              consolidated (a backlog), one 1492 outlier. 200 leaves ~60%
              headroom over the steady state and drains a 500-row backlog in
              three weekly runs instead of in one unreviewed burst. When the cap
              is hit the run stops cleanly BETWEEN losers, prints/notifies
              "cap reached, N pending" and exits 0: whatever it did not mark is
              still unmarked, so the next weekly run simply continues. (The cap
              only bounds THIS script; rows retired by other paths, e.g. the
              fact-key sweep, are not counted here.)

Secrets: the LiteLLM key and the brain REST token are read from
the file named by BRAIN_ENV_FILE (LITELLM_KEY= / BRAIN_REST_TOKEN=) or the matching
environment variables — never hardcoded here.

Runs weekly (Sunday 03:30) from second-brain.cron — deliberately NOT nightly, so
it never piles onto the nightly consolidation / graph-refresh window (see the
the 2026-07-17 OOM: keep heavy LLM jobs spread out).
"""
import json, os, subprocess, urllib.request
from datetime import date
import _secrets
import _spaces

LLM_URL = _secrets.llm_chat_url()
ERI_BRAIN_API_URL = "http://localhost:8050"

DRY_RUN       = os.getenv("DRY_RUN", "") not in ("", "0")
SIM_THRESHOLD = float(os.getenv("SIM_THRESHOLD", "0.85"))
MAX_CLUSTERS  = int(os.getenv("MAX_CLUSTERS", "40"))
SAMPLE        = int(os.getenv("SAMPLE", "0"))
FULL_MAX_SUPERSEDED = int(os.getenv("FULL_MAX_SUPERSEDED", "200"))

# System / synthesized memories that must never be touched by dedup: coding
# sessions, journal entries, the hierarchy layers, and anything already marked.
SKIP_TAGS = {"l2-scenario", "l3-persona", "digest", "journal-digest", "hygiene",
             "consolidation", "supersession", "archived-memory", "superseded", "archived",
             "audio-diary"}
SKIP_TYPES = {"coding_session", "coding_lesson", "journal"}


# ── Secret loading: env var first, then cron-tokens.env, never a literal ─────
def _load_token(name: str) -> str:
    val = os.getenv(name, "")
    if val:
        return val.strip()
    try:
        for line in open(_secrets.ENV_FILE):
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip()
    except OSError:
        pass
    return ""

LLM_KEY = _load_token("LITELLM_KEY")
_REST_TOKEN = _load_token("BRAIN_REST_TOKEN")


# ── Second Brain REST auth (journal writes go through the API) ───────────────
class _BrainAuth(urllib.request.BaseHandler):
    _tok = _REST_TOKEN
    def http_request(self, req):
        if self._tok and req.full_url.startswith(ERI_BRAIN_API_URL) and not req.has_header("Authorization"):
            req.add_header("Authorization", f"Bearer {self._tok}")
        if req.full_url.startswith(ERI_BRAIN_API_URL):
            # SPEC §60: inside _spaces.acting_in(<work scope>) every request
            # carries that space's header; outside it, nothing changes.
            for k, v in _spaces.header().items():
                req.add_header(k, v)
        return req
urllib.request.install_opener(urllib.request.build_opener(_BrainAuth))


# ── Postgres (same pattern as backfill-categories.py: docker exec psql) ──────
def sql(query):
    return subprocess.run(
        ["docker", "exec", "-i", _secrets.pg_container(), "psql", "-U", "mem0",
         "-d", "mem0", "-t", "-A", "-F", "\t"],
        input=query, capture_output=True, text=True, check=True).stdout


def llm(prompt, max_tokens=6000):
    headers = {"Content-Type": "application/json"}
    if LLM_KEY:
        headers["Authorization"] = f"Bearer {LLM_KEY}"
    req = urllib.request.Request(LLM_URL, method="POST", headers=headers,
        data=json.dumps({"model": _secrets.llm_model(), "max_tokens": max_tokens, "temperature": 0,
                         "chat_template_kwargs": {"enable_thinking": False},
                         "messages": [{"role": "user", "content": prompt}]}).encode())
    with urllib.request.urlopen(req, timeout=300) as r:
        msg = json.load(r)["choices"][0]["message"]
    return msg.get("content") or msg.get("reasoning_content") or ""


def _last_json(text, want_array=True):
    """Reasoning models bury the answer in prose — scan for the last parseable
    JSON array (or object)."""
    op, cl = ("[", "]") if want_array else ("{", "}")
    opens = [i for i, ch in enumerate(text) if ch == op]
    closes = [i for i, ch in enumerate(text) if ch == cl]
    for i in reversed(opens[-40:]):
        for j in reversed([c for c in closes if c > i][:40]):
            try:
                val = json.loads(text[i:j + 1])
            except json.JSONDecodeError:
                continue
            if want_array and isinstance(val, list):
                return val
            if not want_array and isinstance(val, dict):
                return val
    return None


def _sql_str(s):
    return "'" + s.replace("'", "''") + "'"


# ── Candidate cluster discovery via pgvector cosine ──────────────────────────
def fetch_memories(user):
    """Non-system personal memories for a scope, newest first."""
    limit = f"LIMIT {SAMPLE}" if SAMPLE > 0 else ""
    rows = sql(
        "SELECT id, payload->>'data', "
        "COALESCE(payload->>'valid_from', LEFT(payload->>'created_at', 10), ''), "
        "COALESCE(payload->>'category', '') "
        "FROM mem0_memories "
        f"WHERE payload->>'user_id' = {_sql_str(user)} "
        "AND payload->>'type' IS NULL "
        "AND NOT COALESCE(payload->'tags' ?| array["
        + ",".join(_sql_str(t) for t in sorted(SKIP_TAGS)) + "], false) "
        "ORDER BY payload->>'created_at' DESC "
        f"{limit};")
    mems = {}
    for line in rows.splitlines():
        parts = line.split("\t")
        if len(parts) < 4:
            continue
        mid, txt, vf, cat = parts[0].strip(), parts[1].strip(), parts[2].strip(), parts[3].strip()
        if mid and txt:
            mems[mid] = {"id": mid, "text": txt, "valid_from": vf, "category": cat}
    return mems


def candidate_pairs(user, ids):
    """For the given memory ids, return cosine-similar pairs (a<b, sim>=threshold)
    computed entirely inside Postgres against the stored embeddings."""
    if len(ids) < 2:
        return []
    id_list = ",".join(_sql_str(i) for i in ids)
    max_dist = 1.0 - SIM_THRESHOLD
    # self-join restricted to the candidate set; a.id < b.id dedupes symmetric pairs.
    rows = sql(
        "SELECT a.id::text, b.id::text, (a.vector <=> b.vector) AS dist "
        "FROM mem0_memories a JOIN mem0_memories b "
        "ON a.id < b.id "
        f"WHERE a.id IN ({id_list}) AND b.id IN ({id_list}) "
        f"AND (a.vector <=> b.vector) <= {max_dist} "
        "ORDER BY dist ASC;")
    pairs = []
    for line in rows.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        try:
            pairs.append((parts[0].strip(), parts[1].strip(), 1.0 - float(parts[2])))
        except ValueError:
            continue
    return pairs


def build_clusters(pairs):
    """Union-Find over candidate pairs → connected components (clusters)."""
    parent = {}
    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    def union(a, b):
        parent[find(a)] = find(b)
    for a, b, _ in pairs:
        union(a, b)
    groups = {}
    for node in list(parent):
        groups.setdefault(find(node), set()).add(node)
    return [g for g in groups.values() if len(g) >= 2]


# ── LLM adjudication of one cluster ──────────────────────────────────────────
def adjudicate(user, cluster_ids, mems):
    items = [mems[i] for i in cluster_ids if i in mems]
    listing = "\n".join(
        f"[{m['id'][:8]}] (valid_from {m['valid_from'] or '?'}, cat {m['category'] or '-'}) {m['text']}"
        for m in items)
    prompt = (
        f"These {'work' if _spaces.is_work(user) else 'personal'} memories of "
        f"'{_spaces.name_of(user)}' were flagged as near-duplicates "
        "by embedding similarity. Decide if they really are DUPLICATES of the same "
        "fact, or CONTRADICTIONS of each other (an older fact overtaken by a newer "
        "one). If so, choose the ONE id to KEEP — prefer the most recent (higher "
        "valid_from) and most specific/complete wording — and list the other ids as "
        "SUPERSEDED. If they are genuinely distinct facts that merely sound similar, "
        "keep them ALL (return an empty supersede list).\n"
        "Answer with ONLY a JSON object (no markdown):\n"
        '{"duplicate": true|false, "keep": "<8-char id>", '
        '"supersede": ["<8-char id>", ...], "reason": "<short>"}\n\n'
        f"{listing}")
    verdict = _last_json(llm(prompt), want_array=False) or {}
    if not verdict.get("duplicate"):
        return None
    short = {m["id"][:8]: m["id"] for m in items}
    keep = short.get((verdict.get("keep") or "").strip()[:8])
    supersede = [short[s.strip()[:8]] for s in (verdict.get("supersede") or [])
                 if s.strip()[:8] in short and short[s.strip()[:8]] != keep]
    if not keep or not supersede:
        return None
    return {"keep": keep, "supersede": supersede, "reason": (verdict.get("reason") or "").strip()}


# ── Soft supersession (NEVER a physical delete) ──────────────────────────────
def mark_superseded(loser_id, keep_id, mems):
    """Tag the loser 'superseded' and stamp who replaced it, via a jsonb merge on
    the pgvector payload — id and embedding stay put, nothing is deleted."""
    patch = {"superseded_by": keep_id, "superseded_at": date.today().isoformat()}
    # jsonb: merge the stamps, then append 'superseded' to tags (create array if
    # missing). Idempotent: skip rows that already carry the tag so re-runs are safe.
    sql(
        "UPDATE mem0_memories SET payload = "
        "jsonb_set(payload || " + _sql_str(json.dumps(patch)) + "::jsonb, "
        "'{tags}', "
        "COALESCE(payload->'tags', '[]'::jsonb) || "
        + _sql_str(json.dumps(["superseded"])) + "::jsonb) "
        f"WHERE id = {_sql_str(loser_id)} "
        "AND NOT COALESCE(payload->'tags' ?| array['superseded'], false);")


def journal_trail(user, lines):
    if not lines:
        return
    text = "Full-consolidation supersession trail:\n" + "\n".join(f"- {l}" for l in lines)
    body = json.dumps({"text": text[:2400], "tags": ["supersession", "full-consolidation"],
                       "user_id": user, "source_ui": "full-consolidation-cron"}).encode()
    urllib.request.urlopen(urllib.request.Request(
        f"{ERI_BRAIN_API_URL}/v1/journal/", method="POST",
        headers={"Content-Type": "application/json"}, data=body), timeout=30)


# ── Per-scope driver ─────────────────────────────────────────────────────────
def run_full_consolidation(user_id: str, budget=None):
    """`budget` is the run-wide {"left": n} of rows still allowed to be marked."""
    if budget is None:
        budget = {"left": FULL_MAX_SUPERSEDED}
    mems = fetch_memories(user_id)
    if len(mems) < 2:
        print(f"[{user_id}] {len(mems)} eligible memories — nothing to do")
        return {"user": user_id, "reviewed": len(mems), "clusters": 0, "merged": 0, "pending": 0}

    pairs = candidate_pairs(user_id, list(mems))
    clusters = build_clusters(pairs)
    print(f"[{user_id}] {len(mems)} memories, {len(pairs)} similar pairs "
          f"(>= {SIM_THRESHOLD}), {len(clusters)} candidate clusters")

    merged = 0
    trail = []
    pending = 0     # work the FULL_MAX_SUPERSEDED cap left for the next run (clusters + rows)
    capped_at = None
    for n_cl, cl in enumerate(clusters[:MAX_CLUSTERS]):
        if budget["left"] <= 0:
            capped_at = n_cl
            break
        verdict = adjudicate(user_id, cl, mems)
        if not verdict:
            print(f"  cluster {sorted(i[:8] for i in cl)}: kept distinct (no merge)")
            continue
        keep = verdict["keep"]
        keep_txt = mems.get(keep, {}).get("text", "")[:80]
        for loser in verdict["supersede"]:
            if budget["left"] <= 0:
                pending += 1                         # decided, not marked: next run redoes it
                continue
            loser_txt = mems.get(loser, {}).get("text", "")[:80]
            line = f'"{loser_txt}" [{loser[:8]}] -> superseded by [{keep[:8]}] "{keep_txt}"'
            if DRY_RUN:
                print(f"  [dry-run] {_spaces.redact(user_id, line)}  "
                      f"({_spaces.redact(user_id, verdict['reason'])})")
            else:
                mark_superseded(loser, keep, mems)
                print(f"  merged: {_spaces.redact(user_id, line)}")
                trail.append(line)
            merged += 1
            budget["left"] -= 1
    if capped_at is not None:
        pending += len(clusters[:MAX_CLUSTERS]) - capped_at

    if not DRY_RUN and trail:
        try:
            journal_trail(user_id, trail)
        except Exception as e:
            print(f"[{user_id}] journal trail failed: {e}")

    return {"user": user_id, "reviewed": len(mems), "clusters": len(clusters), "merged": merged,
            "pending": pending}


def fetch_scopes():
    """Human + shared scopes, from the registry (fallback: the owner + shared)."""
    try:
        with urllib.request.urlopen(f"{ERI_BRAIN_API_URL}/v1/users/?active=true", timeout=15) as r:
            rows = json.load(r).get("results", [])
        scopes = [u["user_id"] for u in rows if u.get("kind") in ("human", "shared")]
        scopes = scopes or _fallback_scopes()
    except Exception:
        scopes = _fallback_scopes()
    _spaces.load(ERI_BRAIN_API_URL)
    return scopes + [u["user_id"] for u in _spaces.work_users()]      # SPEC §60


def _fallback_scopes():
    return list(dict.fromkeys([_secrets.owner(), _secrets.get("BRAIN_SHARED_SCOPE") or "family"]))


def main():
    reports = []
    budget = {"left": FULL_MAX_SUPERSEDED}
    for scope in fetch_scopes():
        try:
            with _spaces.acting_in(scope):            # its journal trail stays in the space
                reports.append(run_full_consolidation(scope, budget))
        except Exception as e:
            import traceback; traceback.print_exc()
            print(f"[{scope}] full consolidation failed: {e}")

    total_merged = sum(r["merged"] for r in reports)
    total_reviewed = sum(r["reviewed"] for r in reports)
    print(f"\n=== FULL CONSOLIDATION SUMMARY ({'DRY-RUN' if DRY_RUN else 'LIVE'}) ===")
    for r in reports:
        print(f"  {r['user']:8} reviewed={r['reviewed']:4} clusters={r['clusters']:3} merged={r['merged']}")
    print(f"  TOTAL: {total_reviewed} reviewed, {total_merged} soft-superseded")
    pending = sum(r.get("pending", 0) for r in reports)
    cap_hit = budget["left"] <= 0 and pending > 0
    if cap_hit:
        print(f"  CAP REACHED (FULL_MAX_SUPERSEDED={FULL_MAX_SUPERSEDED}): {pending} pending "
              "(clusters/rows left for the next run). Exit 0 by design.")

    # SPEC §60: the owner's report and the host notification count personal
    # scopes only; a work space's trail is in its own journal.
    reports = [r for r in reports if not _spaces.is_work(r["user"])]
    total_merged = sum(r["merged"] for r in reports)
    pending = sum(r.get("pending", 0) for r in reports)     # personal scopes only
    cap_hit = budget["left"] <= 0 and pending > 0
    if DRY_RUN or (total_merged == 0 and not cap_hit):
        return
    # human-facing report entry + Unraid notify (mirrors memory-hygiene.py)
    lines = [f"{r['user']}: {r['merged']} fuse (su {r['reviewed']} riviste, {r['clusters']} cluster)"
             for r in reports if r["merged"]]
    if cap_hit:
        lines.append(f"cap reached ({FULL_MAX_SUPERSEDED} per run): {pending} pending, the next run continues")
    body = json.dumps({"text": "Full consolidation (dedup memorie):\n" + "\n".join(lines),
                       "tags": ["full-consolidation"], "user_id": _secrets.owner(),
                       "source_ui": "cron"}).encode()
    try:
        urllib.request.urlopen(urllib.request.Request(
            f"{ERI_BRAIN_API_URL}/v1/journal/", method="POST",
            headers={"Content-Type": "application/json"}, data=body), timeout=30)
    except Exception as e:
        print(f"report journal failed: {e}")
    desc = f"{total_merged} memorie duplicate marcate superseded"
    if cap_hit:
        desc += f"; cap reached ({FULL_MAX_SUPERSEDED}), {pending} pending: continues next run"
    subprocess.run(["/usr/local/emhttp/webGui/scripts/notify",
                    "-s", f"{_secrets.mail_prefix()} — full consolidation",
                    "-d", desc,
                    "-i", "warning" if cap_hit else "normal"], check=False)


def _cron_push(job: str, rc: int, t0: int) -> None:
    import time as _t
    try:
        now = int(_t.time()); dur = now - t0; pg = "http://127.0.0.1:9091"
        urllib.request.urlopen(urllib.request.Request(
            f"{pg}/metrics/job/{os.getenv('CRON_METRICS_JOB', 'cron_eri')}/instance/{job}",
            data=f"cron_exit_code {rc}\ncron_duration_seconds {dur}\ncron_last_run_timestamp {now}\n".encode(),
            method="POST"), timeout=5)
        if rc == 0:
            urllib.request.urlopen(urllib.request.Request(
                f"{pg}/metrics/job/{os.getenv('CRON_METRICS_JOB', 'cron_eri')}_ok/instance/{job}",
                data=f"cron_last_success_timestamp {now}\n".encode(), method="POST"), timeout=5)
    except Exception:
        pass


if __name__ == "__main__":
    import time as _time; _t0 = int(_time.time()); _rc = 1
    try:
        main(); _rc = 0
    finally:
        _cron_push("second_brain_full_consolidation", _rc, _t0)
