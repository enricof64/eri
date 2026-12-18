# SPDX-License-Identifier: MPL-2.0
"""Dashboard support: ingest overview, stats, recent ingest, service health (/v1/ingest, /v1/stats, /v1/health/services)."""

import asyncio
import httpx
import os
import psycopg2
import time
import traceback
from brain_core.auth.deps import require_actor as any_actor, require_scope as require_scope_dep
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from typing import Any, Dict, Optional
from .config import MONICA_URL, RAG_API, SIYUAN_URL, conn_catalog
from .store import get_pg_conn
from .identity import merge_scopes, require_known_user, require_owner
from .tasks import ASSIST_URL, _assist_internal_token, _own_tasks, _task_overdue
from . import swr as _swr_mod
from .swr import swr

router = APIRouter()

# ── Ingest overview (dashboard "Sorgenti" / "Copertura") ────────────────────
# Static connector metadata comes from the shared catalog
# (packages/brain_core/connectors/), not redeclared here: a second list would
# have drifted from the first as soon as a connector was added. Everything that is dynamic
# — is it configured? has it run? what did it produce? — is derived from the database.

def _overview_meta(key: str) -> Dict[str, Any]:
    c = conn_catalog.CONNECTORS[key]
    routing = c.get("routing") or {}
    return {"key": key, "label": c["label"], "icon": c["icon"],
            "kind": c["category"], "scope": c["scope"],
            "routing": routing.get("label") or ("account per utente"
                       if c["scope"] == conn_catalog.SCOPE_PER_USER else "—"),
            "creds": "registry" if c["scope"] == conn_catalog.SCOPE_PER_USER else "shared"}

@router.get("/v1/ingest/overview")
def ingest_overview():
    """Everything the dashboard needs to show what is indexed and what is not.

    Read-only and cheap: four grouped scans, no per-document work."""
    require_owner()
    conn = get_pg_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""SELECT payload->>'source', payload->>'user_id',
                                  count(DISTINCT payload->>'doc_id'), count(*)
                             FROM eri_rag GROUP BY 1,2""")
            coverage = cur.fetchall()

            cur.execute("SELECT source, status, details, updated_at FROM ingest_source_status")
            status_rows = {r[0]: {"status": r[1], "details": r[2] or {},
                                  "updated_at": r[3].isoformat() if r[3] else None}
                           for r in cur.fetchall()}

            cur.execute("SELECT source, status, count(*) FROM distill_candidates GROUP BY 1,2")
            distill = cur.fetchall()

            cur.execute("SELECT kind, status, count(*) FROM ingest_jobs GROUP BY 1,2")
            jobs = cur.fetchall()

            cur.execute("SELECT source, count(*) FROM ingest_tombstones GROUP BY 1")
            tombs = dict(cur.fetchall())

            cur.execute("""SELECT source, last_error, updated_at FROM distill_candidates
                            WHERE status='failed' AND last_error <> ''
                            ORDER BY updated_at DESC LIMIT 5""")
            recent_failures = [{"source": r[0], "error": (r[1] or "")[:300],
                                "at": r[2].isoformat() if r[2] else None} for r in cur.fetchall()]

            # The four memory layers live in one table, separated by payload->>'type'
            # (NULL = a plain memory). Superseded single-valued facts are still
            # rows, so they are counted apart rather than inflating the totals.
            cur.execute("""SELECT payload->>'user_id',
                                  coalesce(payload->>'type','memory'),
                                  count(*) FILTER (WHERE NOT (payload ? 'superseded_by' OR payload ? 'archived_at')),
                                  count(*) FILTER (WHERE payload ? 'superseded_by' OR payload ? 'archived_at')
                             FROM mem0_memories GROUP BY 1,2""")
            memories: Dict[str, Any] = {}
            for uid, typ, live, dead in cur.fetchall():
                if not uid:
                    continue
                e = memories.setdefault(uid, {"total": 0, "superseded": 0, "by_type": {}})
                e["by_type"][typ] = live
                e["total"] += live
                e["superseded"] += dead
    finally:
        conn.close()

    by_source: Dict[str, Any] = {}
    for src, uid, docs, chunks in coverage:
        e = by_source.setdefault(src or "?", {"docs": 0, "chunks": 0, "by_user": {}})
        e["by_user"][uid or "?"] = {"docs": docs, "chunks": chunks}
        e["docs"] += docs
        e["chunks"] += chunks
    for src, st, n in distill:
        by_source.setdefault(src or "?", {"docs": 0, "chunks": 0, "by_user": {}}) \
                 .setdefault("distill", {})[st] = n

    src_of = conn_catalog.by_source()          # nome sorgente → chiave catalogo
    known = set(src_of) | conn_catalog.DERIVED_SOURCES
    out = []
    for src, key in sorted(src_of.items()):
        e = by_source.get(src, {})
        st = status_rows.get(src, {})
        d = st.get("details") or {}
        out.append({**_overview_meta(key),
                    "docs": e.get("docs", 0), "chunks": e.get("chunks", 0),
                    "by_user": e.get("by_user", {}), "distill": e.get("distill", {}),
                    "source": src,
                    "tombstones": tombs.get(src, 0),
                    "status": st.get("status", "mai eseguito"),
                    "last_started_at": d.get("last_started_at"),
                    "last_completed_at": d.get("last_completed_at"),
                    "last_error": d.get("last_error") or "",
                    # A connector that never wrote a status row has never run: either
                    # it is not configured, or the ingest has not reached it yet.
                    "configured": src in status_rows})
    # Anything the ingest produced that CONNECTORS does not describe: surface it
    # rather than hide it, otherwise the page quietly under-reports.
    for src, e in sorted(by_source.items()):
        if src in known:
            continue
        st = status_rows.get(src, {})
        d = st.get("details") or {}
        derived = src in conn_catalog.DERIVED_SOURCES
        out.append({"key": src, "source": src, "label": src, "icon": "✎" if derived else "•",
                    "kind": "derivato" if derived else "altro",
                    "scope": "derived", "routing": "generato da ERI Brain" if derived else "—",
                    "creds": "—",
                    "docs": e.get("docs", 0), "chunks": e.get("chunks", 0),
                    "by_user": e.get("by_user", {}), "distill": e.get("distill", {}),
                    "tombstones": tombs.get(src, 0),
                    "status": st.get("status", "mai eseguito"),
                    "last_started_at": d.get("last_started_at"),
                    "last_completed_at": d.get("last_completed_at"),
                    "last_error": d.get("last_error") or "",
                    "configured": src in status_rows})

    job_summary: Dict[str, Dict[str, int]] = {}
    for kind, st, n in jobs:
        job_summary.setdefault(kind, {})[st] = n
    distill_totals: Dict[str, int] = {}
    for _, st, n in distill:
        distill_totals[st] = distill_totals.get(st, 0) + n

    return {"sources": out,
            "jobs": job_summary,
            "distill_totals": distill_totals,
            "memories_by_user": memories,
            "recent_failures": recent_failures,
            "totals": {"docs": sum(s["docs"] for s in out),
                       "chunks": sum(s["chunks"] for s in out),
                       "memories": sum(m["total"] for m in memories.values())},
            "generated_at": datetime.now(timezone.utc).isoformat()}

# ── Support endpoints for the «Oggi» dashboard ───────────────────────────────
#
# Three read-only routes. They exist because today the home page derives the same
# numbers with four hand-made fetches and two probes from the browser, and because the
# status pill in the topbar has no source: without these, the only way to fill it
# would be to write a fixed number.
#
# `/v1/ingest/overview` already does the heavy grouped scans, but it is global and
# admin-only: these three are per-user and must stay fast, because
# `/v1/stats` is called every time Oggi is opened.

# Time-based cache, and only where it is really needed. Measured in 2026-11 (eri_rag at
# 489k rows): `/v1/stats` cost 4-14 s cold (the old «21 ms» dated from
# when there were a thousand rows) and ~5 ms from cache: it is now served with
# stale-while-revalidate (`swr.py`), so no request pays the bill any more.
# For the others: `/v1/stats` 8 ms with the cache, `/v1/ingest/recent` 9 ms, `/v1/health/services` 47 ms with
# eight probes in parallel — the latter is therefore NOT cached, because at 47 ms a
# cache would only add the risk of showing a stopped service as healthy.
# The other two are below the plan's 300 ms threshold even when cold: the TTL is
# there for the day the corpus grows, not for today. Short on purpose —
# these numbers say «how it is now», and a long cache would turn them into
# «how it was», which is worse than not having them.
_SUPPORT_CACHE = _swr_mod.CACHE      # one dict for both caches: `_cached` and `swr.swr`

def _cached(key: str, ttl: float, produce):
    hit = _SUPPORT_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    val = produce()
    _SUPPORT_CACHE[key] = (time.monotonic(), val)
    return val

async def _cached_async(key: str, ttl: float, produce):
    """Like `_cached`, for producers that do network I/O."""
    hit = _SUPPORT_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    val = await produce()
    _SUPPORT_CACHE[key] = (time.monotonic(), val)
    return val

@router.get("/v1/stats")
async def support_stats(user_id: str = "", act = Depends(require_scope_dep())):
    """Counts for the home KPIs, in the scope readable by the user.

    Counts over the SAME scopes the search draws from (`merge_scopes`), not over
    `user_id` alone: a KPI saying «1053 memorie» while a search also finds
    `family` ones would describe an archive smaller than the real one.

    Superseded memories (single-value facts that were replaced) are excluded from the
    total, as in `/v1/ingest/overview`: they stay in the database but are no longer
    searchable, and counting them would inflate the number with things that cannot be found.
    """
    # `require_known_user` and not `norm_user`: with a service token the actor has
    # all scopes, so `require_scope` alone lets any string through. A misspelled
    # `user_id` returned 200 with all zeros — that is, an empty archive instead of
    # an error, which is the worst way to get a KPI
    # wrong: it looks like data.
    user = require_known_user(user_id)
    scopes = merge_scopes(user)
    # The key also carries `user`: `tasks` is per person, scopes are not.
    return await swr(_stats_key(user, scopes), 60.0, lambda: _stats_compute(user, scopes))

async def _chunk_count(scopes) -> Optional[int]:
    """Exact chunk count of these scopes. It is a ~1-2 s heap scan (a bitmap
    read of a 1.6 GB table), so it lives on its own, much slower, clock: a
    chunk total that is half an hour old is still the right order of magnitude,
    and the cheap numbers around it stay fresh."""
    def _q():
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("""SELECT count(*) FROM eri_rag
                                WHERE payload->>'user_id' = ANY(%s)""", (list(scopes),))
                return cur.fetchone()[0]
        finally:
            conn.close()
    return await swr(f"chunks:{','.join(scopes)}", 1800.0,
                     lambda: asyncio.to_thread(_q), max_stale=86400.0)

def _stats_key(user: str, scopes) -> str:
    return f"stats:{user}:{','.join(scopes)}"

async def _stats_compute(user: str, scopes) -> Dict[str, Any]:
    """The numbers behind `/v1/stats` (also what the background warm-up runs)."""

    async def _tasks() -> Optional[Dict[str, int]]:
        """`{open, overdue}` of the person's own task store, or None when it
        cannot be counted (no store linked, brain-assist down).

        None and not `{0,0}`: «could not count» and «there are none» are different
        things, and an invented zero on an overdue-items KPI is the kind of
        lie that makes someone miss a deadline.
        """
        if not _assist_internal_token():
            return None          # no assistant here (the memory profile): there is no task store to ask, and that is normal
        try:
            items = await _own_tasks(user, "false", timeout=8.0)
            if items is None:
                return None
            mine = [t for t in items if t.get("mine", True)]
            now = datetime.now(timezone.utc)
            return {"open": len(mine), "overdue": sum(1 for t in mine if _task_overdue(t, now))}
        except HTTPException:
            return None          # brain-assist said no or is down: «could not count», not an error of this endpoint
        except Exception:
            print("stats: tasks not readable\n" + traceback.format_exc())
            return None

    def _db():
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                # `payload->>'created_at'` and not a column: mem0_memories has no
                # created_at column, only inside the payload. On 1060 rows it is an
                # irrelevant scan; on eri_rag the column exists.
                # `type` distinguishes the four layers that live in this table:
                # real memory (NULL), journal, coding session. `total` counts
                # ONLY memories, because that is the word that appears on the card.
                #
                # The first version did not filter and gave 780 for alice: 560
                # memories plus 82 journal entries plus 138 sessions. A card that
                # says «780 memorie» next to a Memorie section that shows 560
                # is the same number with two values, and that is how a
                # KPI stops being believed. The other layers do not disappear,
                # they are in `by_type`: hiding the total would have been the
                # opposite mistake.
                cur.execute("""SELECT coalesce(payload->>'type','memory') AS t,
                                      count(*),
                                      count(*) FILTER (WHERE (payload->>'created_at') >= %s),
                                      min(payload->>'created_at')
                                 FROM mem0_memories
                                WHERE payload->>'user_id' = ANY(%s)
                                  AND NOT (payload ? 'superseded_by' OR payload ? 'archived_at')
                                GROUP BY 1""",
                    (datetime.now(timezone.utc).date().isoformat(), scopes))
                by_type, mem_total, mem_today, sinces = {}, 0, 0, []
                for typ, tot, today_n, since_v in cur.fetchall():
                    by_type[typ] = tot
                    if since_v: sinces.append(since_v)
                    if typ == 'memory':
                        mem_total, mem_today = tot, today_n
                # `since` stays on the set of layers: «how long the brain
                # has remembered» is not a question about memories alone.
                mem_since = min(sinces) if sinces else None

                # Documents: we count the HEADS (chunk_index = '0'), not all
                # chunks. `count(DISTINCT doc_id)` over the ~340k chunks of a scope
                # sorted on disk (4 s cold); on the heads it uses the
                # partial index `eri_rag_doc_head_idx` (0.17 s). DISTINCT stays,
                # because the same doc_id can exist in two scopes or sources.
                # Verified on every user: same number as the full DISTINCT.
                cur.execute("""SELECT count(DISTINCT payload->>'doc_id'),
                                      count(DISTINCT payload->>'doc_id')
                                        FILTER (WHERE created_at >= %s),
                                      min(created_at)
                                 FROM eri_rag
                                WHERE payload->>'user_id' = ANY(%s)
                                  AND payload->>'chunk_index' = '0'""",
                    (datetime.now(timezone.utc).date(), scopes))
                doc_total, doc_today, doc_since = cur.fetchone()
                chunks = None      # a parte: vedi `_chunk_count`
        finally:
            conn.close()

        # The first covered day is the oldest between memories and documents: it is
        # the only sensible reading of «how long the brain has remembered».
        candidates = [d for d in (
            (mem_since or "")[:10],
            doc_since.date().isoformat() if doc_since else "") if d]
        since = min(candidates) if candidates else None
        days = None
        if since:
            try:
                days = (datetime.now(timezone.utc).date()
                        - datetime.fromisoformat(since).date()).days + 1
            except ValueError:
                days = None

        return {"memories": {"total": mem_total or 0, "today": mem_today or 0,
                             "by_type": by_type},
                "documents": {"total": doc_total or 0, "chunks": chunks or 0,
                              "today": doc_today or 0},
                "history": {"days": days, "since": since}}

    async def _produce():
        # Database and tasks in parallel: the first is CPU on Postgres, the second
        # is network. Running them in sequence would add up two waits that have nothing to do
        # with each other.
        db, tasks, chunks = await asyncio.gather(
            asyncio.to_thread(_db), _tasks(), _chunk_count(scopes))
        db["documents"]["chunks"] = chunks or 0
        return {"user_id": user, "scopes": scopes, **db, "tasks": tasks,
                "generated_at": datetime.now(timezone.utc).isoformat()}

    return await _produce()

@router.get("/v1/ingest/recent")
def support_ingest_recent(user_id: str = "", limit: int = 5,
                          act = Depends(require_scope_dep())):
    """Latest ingest runs, with how many documents they added.

    `delta` is computed, not recorded: `ingest_source_status.details` contains
    `last_started_at`/`last_completed_at`/`last_error` but **no counts**.
    So we count the documents of that source created since `last_started_at`.
    It has a known limit that must be stated: a run that adds nothing and
    a run whose `last_started_at` is unreadable both give `0`, and they are different
    things. To tell them apart there is `status`, which comes from the database and not from
    a computation.
    """
    user = require_known_user(user_id)   # vedi la nota in /v1/stats
    scopes = merge_scopes(user)
    limit = max(1, min(limit, 20))

    def _produce():
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("""SELECT source, status, details, updated_at
                                 FROM ingest_source_status
                                ORDER BY updated_at DESC NULLS LAST
                                LIMIT %s""", (limit,))
                rows = cur.fetchall()
                out = []
                for source, status, details, updated in rows:
                    started = (details or {}).get("last_started_at")
                    delta = None
                    if started:
                        try:
                            cur.execute(
                                """SELECT count(DISTINCT payload->>'doc_id')
                                     FROM eri_rag
                                    WHERE payload->>'source' = %s
                                      AND payload->>'user_id' = ANY(%s)
                                      AND created_at >= %s""",
                                (source, scopes, started))
                            delta = cur.fetchone()[0]
                        except (ValueError, psycopg2.Error):
                            # An unreadable date must not bring down the list:
                            # `delta` stays None, which the interface distinguishes from 0.
                            conn.rollback()
                            delta = None
                    out.append({
                        "source": source, "status": status, "delta": delta,
                        "at": updated.isoformat() if updated else None,
                        "error": ((details or {}).get("last_error") or "")[:300] or None,
                    })
                return out
        finally:
            conn.close()

    return _cached(f"ingest_recent:{','.join(scopes)}:{limit}", 60.0, _produce)

# Services probed by /v1/health/services. `internal` = reachable only from the
# Docker network, so the dashboard could not probe it from the browser: that is half the
# reason this route exists instead of leaving the probes to the client.
def _health_targets() -> list:
    """The probes for THIS install: what is not configured is not listed, so it can never show red.

    The core three always count. The optional services appear only when the install points at
    them (a SiYuan token, a Monica URL or token, an assistant URL, a reranker URL); an empty
    `RERANK_URL` means the reranker is off on purpose."""
    targets = [
        ("eri-brain-api", None),                                  # it is us
        ("eri-rag-api",   f"{RAG_API}/health"),
        ("postgres",      None),                                  # via query
    ]
    if os.getenv("SIYUAN_TOKEN"):
        targets.append(("siyuan", f"{SIYUAN_URL}/api/system/version"))
    if os.getenv("ASSIST_URL"):
        targets.append(("brain-assist", f"{ASSIST_URL}/health"))
    if os.getenv("MONICA_URL") or os.getenv("MONICA_TOKEN"):
        targets.append(("monica", f"{MONICA_URL}/"))
    rerank = os.getenv("RERANK_URL", "http://reranker:7997").strip().rstrip("/")
    if rerank:
        targets.append(("reranker", rerank + "/health"))
    return targets

@router.get("/v1/health/services")
async def support_health_services(act = Depends(any_actor)):
    """Service status in a single payload, for the card and for the pill in the topbar.

    Replaces three probes made from the browser: besides being three round trips, from the
    browser the services internal to the Docker network cannot be reached, which
    therefore showed up as absent instead of healthy.

    Short timeout and parallel probes: this route sits in front of a status pill, and
    a pill that arrives four seconds late has already failed its
    job. A slow service is indistinguishable from a stopped one — which is the correct
    choice here, because for whoever looks at the dashboard they really are.
    """
    async def _probe(name: str, url: Optional[str]) -> dict:
        t0 = time.monotonic()
        if name == "eri-brain-api":
            return {"name": name, "ok": True, "ms": 0}
        if name == "siyuan":
            from . import knowledge_wiki as _kw
            if _kw.siyuan_retired():
                # replaced by the native wiki (KNOWLEDGE_BACKEND=wiki + WIKI_SIYUAN_SOURCE=off): a stopped container is not an outage
                return {"name": name, "ok": True, "ms": 0, "retired": True}
        if name == "postgres":
            try:
                conn = get_pg_conn()
                try:
                    with conn.cursor() as cur:
                        cur.execute("SELECT 1")
                finally:
                    conn.close()
                ok = True
            except Exception:
                ok = False
            return {"name": name, "ok": ok, "ms": int((time.monotonic() - t0) * 1000)}
        try:
            async with httpx.AsyncClient(timeout=2.0) as c:
                r = await c.get(url)
                # < 500 and not == 200: several of these services answer 401 or
                # 404 on a route without credentials, and a 401 proves that the
                # service is up and answering. Here we measure whether the
                # process is alive, not whether we have permission.
                ok = r.status_code < 500
        except Exception:
            ok = False
        return {"name": name, "ok": ok, "ms": int((time.monotonic() - t0) * 1000)}

    services = await asyncio.gather(*(_probe(n, u) for n, u in _health_targets()))
    services = list(services)

    last_ingest = None
    try:
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT max(updated_at) FROM ingest_source_status")
                row = cur.fetchone()
                last_ingest = row[0].isoformat() if row and row[0] else None
        finally:
            conn.close()
    except Exception:
        print("health/services: ultimo ingest non leggibile\n" + traceback.format_exc())

    return {"services": services,
            "ok_count": sum(1 for s in services if s["ok"]),
            "total": len(services),
            "last_ingest_at": last_ingest,
            "generated_at": datetime.now(timezone.utc).isoformat()}
