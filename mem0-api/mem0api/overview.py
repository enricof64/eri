"""Dashboard support: ingest overview, stats, recent ingest, service health (/v1/ingest, /v1/stats, /v1/health/services)."""

import asyncio
import httpx
import os
import psycopg2
import time
import traceback
from brain_core.auth.deps import require_actor as any_actor, require_scope as require_scope_dep
from datetime import datetime, timezone
from fastapi import APIRouter, Depends
from typing import Any, Dict, Optional
from .config import MONICA_URL, RAG_API, SIYUAN_URL, conn_catalog
from .store import get_pg_conn
from .identity import merge_scopes, require_known_user, require_owner
from .tasks import ASSIST_URL, _own_tasks, _task_overdue
from . import swr as _swr_mod
from .swr import swr

router = APIRouter()

# ── Ingest overview (dashboard "Sorgenti" / "Copertura") ────────────────────
# I metadati statici dei connettori vengono dal catalogo condiviso
# (packages/brain_core/connectors/), non ridichiarati qui: una seconda lista si sarebbe
# disallineata alla prima aggiunta di un connettore. Tutto ciò che è dinamico
# — è configurato? ha girato? cosa ha prodotto? — è derivato dal database.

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
                             FROM jarvis_rag GROUP BY 1,2""")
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

# ── Endpoint di supporto per la dashboard «Oggi» ─────────────────────────────
#
# Tre rotte di sola lettura. Esistono perché oggi la home ricava gli stessi
# numeri con quattro fetch a mano e due probe dal browser, e perché la pill di
# stato in topbar non ha una sorgente: senza queste, l'unico modo di riempirla
# sarebbe scrivere un numero fisso.
#
# `/v1/ingest/overview` fa già le scansioni raggruppate pesanti, ma è globale e
# per amministratori: queste tre sono per-utente e devono restare veloci, perché
# `/v1/stats` viene chiamata a ogni apertura di Oggi.

# Cache a tempo, e solo dove serve davvero. Misurato nel 2026-11 (jarvis_rag a
# 489k righe): `/v1/stats` costava 4-14 s a freddo (il vecchio «21 ms» era di
# quando le righe erano mille) e ~5 ms dalla cache: ora è servita con
# stale-while-revalidate (`swr.py`), quindi nessuna richiesta paga più il conto.
# Per le altre: `/v1/stats` 8 ms con la cache, `/v1/ingest/recent` 9 ms, `/v1/health/services` 47 ms con
# otto sonde in parallelo — quest'ultima quindi NON è cachata, perché a 47 ms una
# cache aggiungerebbe solo il rischio di mostrare un servizio spento come sano.
# Le altre due sono sotto la soglia dei 300 ms del piano anche a freddo: il TTL è
# lì per il giorno in cui il corpus cresce, non per oggi. Corto di proposito —
# questi numeri dicono «com'è adesso», e una cache lunga li trasformerebbe in
# «com'era», che è peggio di non averli.
_SUPPORT_CACHE = _swr_mod.CACHE      # one dict for both caches: `_cached` and `swr.swr`

def _cached(key: str, ttl: float, produce):
    hit = _SUPPORT_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    val = produce()
    _SUPPORT_CACHE[key] = (time.monotonic(), val)
    return val

async def _cached_async(key: str, ttl: float, produce):
    """Come `_cached`, per i produttori che fanno I/O di rete."""
    hit = _SUPPORT_CACHE.get(key)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    val = await produce()
    _SUPPORT_CACHE[key] = (time.monotonic(), val)
    return val

@router.get("/v1/stats")
async def support_stats(user_id: str = "", act = Depends(require_scope_dep())):
    """Conteggi per i KPI della home, nello scope leggibile dall'utente.

    Conta sugli STESSI scope da cui la ricerca pesca (`merge_scopes`), non sul
    solo `user_id`: un KPI che dice «1053 memorie» mentre una ricerca ne trova
    anche di `family` racconterebbe un archivio più piccolo di quello reale.

    Le memorie superate (fatti a valore unico rimpiazzati) sono escluse dal
    totale, come in `/v1/ingest/overview`: restano nel database ma non sono più
    cercabili, e contarle gonfierebbe il numero con roba che non si può trovare.
    """
    # `require_known_user` e non `norm_user`: con un token di servizio l'actor ha
    # tutti gli scope, quindi `require_scope` da sola lascia passare qualunque
    # stringa. Un `user_id` scritto male tornava 200 con tutti zeri — cioè un
    # archivio vuoto invece di un errore, che è il modo peggiore di sbagliare un
    # KPI: sembra un dato.
    user = require_known_user(user_id)
    scopes = merge_scopes(user)
    # La chiave porta anche `user`: `tasks` è per persona, gli scope no.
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
                cur.execute("""SELECT count(*) FROM jarvis_rag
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

        None e non `{0,0}`: «non ho potuto contare» e «non ce ne sono» sono cose
        diverse, e uno zero inventato su un KPI di cose scadute è il tipo di
        bugia che fa perdere una scadenza.
        """
        try:
            items = await _own_tasks(user, "false", timeout=8.0)
            if items is None:
                return None
            mine = [t for t in items if t.get("mine", True)]
            now = datetime.now(timezone.utc)
            return {"open": len(mine), "overdue": sum(1 for t in mine if _task_overdue(t, now))}
        except Exception:
            print("stats: task non leggibili\n" + traceback.format_exc())
            return None

    def _db():
        conn = get_pg_conn()
        try:
            with conn.cursor() as cur:
                # `payload->>'created_at'` e non una colonna: mem0_memories non ha
                # created_at come colonna, solo dentro il payload. Su 1060 righe è
                # una scansione irrilevante; su jarvis_rag la colonna esiste.
                # `type` distingue i quattro layer che vivono in questa tabella:
                # memoria vera (NULL), journal, sessione di coding. `total` conta
                # SOLO le memorie, perché è la parola che compare sulla card.
                #
                # La prima versione non filtrava e dava 780 per alice: 560
                # memorie più 82 voci di journal più 138 sessioni. Una card che
                # dice «780 memorie» accanto a una sezione Memorie che ne mostra
                # 560 è lo stesso numero con due valori, ed è il modo in cui un
                # KPI smette di essere creduto. Gli altri layer non spariscono,
                # sono in `by_type`: nascondere il totale sarebbe stato l'errore
                # opposto.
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
                # `since` resta sull'insieme dei layer: «da quanto il brain
                # ricorda» non è una domanda sulle sole memorie.
                mem_since = min(sinces) if sinces else None

                # Documenti: si contano le TESTE (chunk_index = '0'), non tutti i
                # chunk. `count(DISTINCT doc_id)` sui ~340k chunk di uno scope
                # ordinava su disco (4 s a freddo); sulle teste usa l'indice
                # parziale `jarvis_rag_doc_head_idx` (0.17 s). DISTINCT resta,
                # perché lo stesso doc_id può esistere in due scope o sorgenti.
                # Verificato su ogni utente: stesso numero del DISTINCT completo.
                cur.execute("""SELECT count(DISTINCT payload->>'doc_id'),
                                      count(DISTINCT payload->>'doc_id')
                                        FILTER (WHERE created_at >= %s),
                                      min(created_at)
                                 FROM jarvis_rag
                                WHERE payload->>'user_id' = ANY(%s)
                                  AND payload->>'chunk_index' = '0'""",
                    (datetime.now(timezone.utc).date(), scopes))
                doc_total, doc_today, doc_since = cur.fetchone()
                chunks = None      # a parte: vedi `_chunk_count`
        finally:
            conn.close()

        # Il primo giorno coperto è il più vecchio fra memorie e documenti: è
        # l'unica lettura sensata di «da quanto tempo il brain ricorda».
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
        # Database e task in parallelo: il primo è CPU su Postgres, il secondo
        # è rete. Farli in fila sommerebbe due attese che non hanno niente a che
        # vedere l'una con l'altra.
        db, tasks, chunks = await asyncio.gather(
            asyncio.to_thread(_db), _tasks(), _chunk_count(scopes))
        db["documents"]["chunks"] = chunks or 0
        return {"user_id": user, "scopes": scopes, **db, "tasks": tasks,
                "generated_at": datetime.now(timezone.utc).isoformat()}

    return await _produce()

@router.get("/v1/ingest/recent")
def support_ingest_recent(user_id: str = "", limit: int = 5,
                          act = Depends(require_scope_dep())):
    """Ultimi giri di ingest, con quanti documenti hanno aggiunto.

    `delta` è calcolato, non registrato: `ingest_source_status.details` contiene
    `last_started_at`/`last_completed_at`/`last_error` ma **nessun conteggio**.
    Si contano quindi i documenti di quella sorgente creati da `last_started_at`
    in poi. Ha un limite noto e va detto: un giro che non aggiunge nulla e un
    giro il cui `last_started_at` è illeggibile danno entrambi `0`, e sono cose
    diverse. Per distinguerle c'è `status`, che viene dal database e non da un
    calcolo.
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
                                     FROM jarvis_rag
                                    WHERE payload->>'source' = %s
                                      AND payload->>'user_id' = ANY(%s)
                                      AND created_at >= %s""",
                                (source, scopes, started))
                            delta = cur.fetchone()[0]
                        except (ValueError, psycopg2.Error):
                            # Una data illeggibile non deve far cadere l'elenco:
                            # `delta` resta None, che l'interfaccia distingue da 0.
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

# Servizi sondati da /v1/health/services. `internal` = raggiungibile solo dalla
# rete Docker, quindi la dashboard non potrebbe sondarlo dal browser: è metà del
# motivo per cui questa rotta esiste invece di lasciare i probe al client.
_HEALTH_TARGETS = [
    ("mem0-api",        None),                                  # siamo noi
    ("eri-rag-api",     f"{RAG_API}/health"),
    ("postgres",        None),                                  # via query
    ("agentmemory",     os.getenv("AGENTMEMORY_URL", "http://agentmemory:3111")
                        + "/agentmemory/health"),
    ("siyuan",          f"{SIYUAN_URL}/api/system/version"),
    ("brain-assist",    f"{ASSIST_URL}/health"),
    ("monica",          f"{MONICA_URL}/"),
    ("reranker",        os.getenv("RERANK_URL", "http://sb-reranker:7997") + "/health"),
]

@router.get("/v1/health/services")
async def support_health_services(act = Depends(any_actor)):
    """Stato dei servizi in un payload solo, per la card e per la pill in topbar.

    Sostituisce tre probe fatti dal browser: oltre a essere tre viaggi, dal
    browser non si possono raggiungere i servizi interni alla rete Docker, che
    quindi risultavano assenti invece che sani.

    Timeout corto e sonde in parallelo: questa rotta sta davanti a una pill di
    stato, e una pill che arriva in ritardo di quattro secondi ha già fallito il
    suo compito. Un servizio lento è indistinguibile da uno spento — è la scelta
    corretta qui, perché per chi guarda la dashboard lo sono davvero.
    """
    async def _probe(name: str, url: Optional[str]) -> dict:
        t0 = time.monotonic()
        if name == "mem0-api":
            return {"name": name, "ok": True, "ms": 0}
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
                # < 500 e non == 200: diversi di questi servizi rispondono 401 o
                # 404 su una rotta senza credenziali, e un 401 dimostra che il
                # servizio è in piedi e sta rispondendo. Qui si misura se il
                # processo è vivo, non se abbiamo il permesso.
                ok = r.status_code < 500
        except Exception:
            ok = False
        return {"name": name, "ok": ok, "ms": int((time.monotonic() - t0) * 1000)}

    services = await asyncio.gather(*(_probe(n, u) for n, u in _HEALTH_TARGETS))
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
