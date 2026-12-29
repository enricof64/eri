# SPDX-License-Identifier: MPL-2.0
"""Unified retrieval across every layer (/v1/ask) and the streamed answer (/v1/ask/answer)."""

import asyncio
import httpx
import json
import os
import re
import time
import traceback
# Per-scope score normalisation lives in brain_core because there it can be
# tested without bringing up FastAPI, mem0 and Postgres: it is the part of /v1/ask
# that went wrong silently for the longest time (see retrieval/test_fusion.py).
from brain_core.retrieval import (
    aggregate_notice,
    calendar_sources,
    calendar_window,
    coarse_rank,
    content_key,
    content_terms,
    events_to_items,
    normalise_by_scope,
    rerank_informative,
    rrf_score,
    window_iso,
)
from brain_core.scopes import labels as _labels
from datetime import datetime, timedelta, timezone
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException
from .config import MONICA_URL, RAG_API, SIYUAN_OWNER, SIYUAN_URL, _REST_H, _siyuan_headers
from .store import memory
from . import agent_notes as _agent_notes
from . import provenance as _prov
from . import ask_recall as _recall
from brain_core.facts import beliefs as _beliefs
from .memory_review import on_access as _conflict_check
from .identity import _actor, _clamp_users, merge_scopes, norm_user, registry
from .llm import llm_conf
from .calendar import _cal_local_tz, _cal_only, _caldav_creds_for, _calendar_events
from .tasks import _assist_internal_token, _assist_tasks, _may_see_tasks, _own_tasks, _task_due_day
from . import connector_guard as _cg
from .crm import _monica_headers, _monica_token_for
from . import pim_client as _pim
from . import legacy_feeds as _legacy
from .feeds import _eur, _wealthfolio_cookie, _wealthfolio_password_for, _wealthfolio_url_for
from .graph import (
    _graph_related,
    _kuzu,
    _load_aliases,
    _rows,
    _siyuan_doc_owners,
    _siyuan_notebook_owner_map,
)
from . import graph_wiki as _gw
from . import knowledge_wiki as _kw
from brain_core import llm_guard

router = APIRouter()

_MARK_RE = re.compile(r"</?mark[^>]*>", re.I)

def _strip_marks(text: str) -> str:
    """Strips the HTML highlighting that SiYuan puts inside the matched text.

    Only the <mark> tags: any other markup would stay, and rightly so —
    this is not HTML sanitisation and must not look like it. If other markup
    ever came from that source, the place for sanitisation is the entry
    point, not here.
    """
    return _MARK_RE.sub("", text)

class AskRequest(BaseModel):
    query: str = Field(min_length=1, max_length=8_000)
    user_id: str = Field(default="", max_length=80)
    limit: int = Field(default=12, ge=1, le=50)
    include_shared: bool = True
    # SPEC 807 H1, all optional: without them the request is exactly what it was.
    as_of: Optional[str] = Field(default=None, max_length=40)           # «what was true at this day»
    between: Optional[List[str]] = Field(default=None, max_length=2)    # [first day, last day], inclusive
    entity: Optional[str] = Field(default=None, max_length=120)         # boost what names (or neighbours) this entity

    @field_validator("as_of")
    @classmethod
    def _as_of_is_a_day(cls, v):
        if v and not _recall.parse_day(v):
            raise ValueError("as_of must be an ISO date (YYYY-MM-DD)")
        return v

    @field_validator("between")
    @classmethod
    def _between_is_two_days(cls, v):
        if v is not None and (len(v) != 2 or not all(_recall.parse_day(x) or x == "" for x in v)):
            raise ValueError("between must be [first, last] ISO dates; use an empty string for an open end")
        return v

# Fetch depth of the documents layer, PER SCOPE. It used to be 10, and it was not free:
# every extra result requested from eri-rag-api costs ~250 ms, because the
# bge-reranker-v2-m3 cross-encoder runs on CPU and its cost is linear in the
# documents to rerank. Measured on a desktop CPU, 12 documents of 800 characters:
# 1 doc 0.30 s · 2 docs 0.55 s · 4 docs 1.02 s · 8 docs 2.19 s · 12 docs 3.44 s;
# and end-to-end on /v1/search for a personal scope: limit=2 0.59 s · limit=6
# 1.52 s · limit=10 2.38 s. In the final top-12 the documents layer never
# placed beyond its own rank 1 on any of the test queries, so
# ranks 7-10 cost ~0.9 s per query without ever being shown.
ASK_RAG_LIMIT = 6

# Cross-encoder on the memories layer. Same env names as eri-rag-api, so
# whoever changes the reranker changes it in one place only; the default is the stack's `reranker`
# service; an empty RERANK_URL switches it off.
ASK_RERANK_URL = os.getenv("RERANK_URL", "http://reranker:7997").rstrip("/")
ASK_RERANK_PATH = os.getenv("RERANK_PATH", "/rerank")
ASK_RERANK_MODEL = os.getenv("RERANK_MODEL", "local-rerank")  # model-name:allow (default value of the setting; the endpoint names the real one)
# Safety switch: the feature is on by product choice, but
# if the reranker degrades it is turned off with an env instead of a rollback.
ASK_RERANK_MEMORIES = os.getenv("ASK_RERANK_MEMORIES", "1") not in ("0", "false", "no")
# 12 candidates: the cross-encoder cost is linear in tokens and memories are
# short sentences, so here 12 cost 0.4-1.0 s measured, against the 3.4 s that
# 12 document chunks of 800 characters cost.
ASK_RERANK_MEM_TOPN = int(os.getenv("ASK_RERANK_MEM_TOPN", "12"))
# Standard RRF K. Measured against the two acceptance criteria: K=10 is not enough
# (Zeplug stays third on the mortgage query), K=20 and K=60 both pass, and 60
# is kept so as not to sit on the edge.
ASK_RERANK_K = float(os.getenv("ASK_RERANK_K", "60"))

async def _timed(timings: Dict[str, float], name: str, coro) -> None:
    """Each layer stays isolated: a connector being down must not bring the
    query down. But the exception is PRINTED, not swallowed — the silent
    `except: pass` of before is why, during this diagnosis, the graph layer
    appeared broken (Kuzu lock) without anything signalling it."""
    t0 = time.perf_counter()
    try:
        await coro
    except Exception:
        print(f"ask_brain: layer '{name}' failed:\n" + traceback.format_exc())
    timings[name] = round(time.perf_counter() - t0, 3)

async def _collect_mem0(query: str, layers: Dict[str, List[Dict]], uid: str) -> None:
    # More than needed is requested because the two filters below remove
    # rows: with a strict `limit=15`, fifteen retired memories produced
    # zero useful results.
    res = await asyncio.to_thread(memory.search, query, filters={"user_id": uid}, top_k=30)
    for m in res.get("results", []):
        meta = m.get("metadata") or {}
        tags = meta.get("tags") or []
        # Retired memories are not answers: they are the history of an
        # answer. /v1/memories/search/ has filtered them out since 27/07, this route
        # did not — and this is the one `ask_brain` uses, i.e. the assistants'
        # main entry point. To the question "when was I born" it
        # answered with five retired facts out of six.
        if "superseded" in tags or "archived" in tags:
            continue
        if _agent_notes.memory_is_note(m):      # SPEC §422: an agent's scratchpad is never an answer
            continue
        is_belief = meta.get("kind") == "belief"
        if is_belief and not _beliefs.enabled():
            continue                           # SPEC 807 M4: flag off, a belief is invisible to recall
        layer = meta.get("type") if meta.get("type") in ("journal", "coding_session") else "memory"
        # salta journal infra-daily (rumore di monitoraggio)
        if layer == "journal" and "infra-daily" in (meta.get("tags") or []):
            continue
        # Supersession traces are bookkeeping, not facts: they say
        # "X was replaced by Y", and surfacing at the top of the search
        # they take Y's places. They are generated at every rewrite, so
        # they grow by themselves.
        if "supersession" in tags or "full-consolidation" in tags:
            continue
        item = {
            "layer": layer, "id": m.get("id"), "user_id": uid,
            "text": m.get("memory", ""), "score": m.get("score"),
            "date": (meta.get("date") or m.get("updated_at") or m.get("created_at") or "")[:10],
            "meta": {k: meta.get(k) for k in
                     ("tags", "category", "project", "title", "source", "doc_id",
                      "valid_from", "kind", "confidence", "evidence_ids") if meta.get(k)},
        }
        if meta.get("trust") == "untrusted" or meta.get("type") == "coding_lesson":
            # SPEC §810: written by a summariser reading a transcript: shown as fenced DATA, never as a statement of fact
            from .capture import fence as _fence
            item["text"] = _fence(item["text"])
            item["meta"]["trust"] = "untrusted"
        if is_belief:
            item["label"] = _beliefs.label(meta)     # «belief, N evidence»: an inference, not a fact
        elif layer == "memory":
            # SPEC §166: where the fact comes from, for the client's label
            item["provenance"] = _prov.of(m)
        layers[layer].append(item)

async def _collect_rag(query: str, layers: Dict[str, List[Dict]], users: List[str], user: str) -> None:
    """ONE call for all scopes, not one per scope.

    The documents layer is the only one that pays a cross-encoder on CPU, and it
    paid it twice (2.52 s for the personal scope + 0.66 s for the shared one
    = 3.18 s,
    96% of the endpoint's entire latency). It was not even a
    serialisation problem: launching the two in parallel measured 3.11 s against
    3.18 s, because the reranker queues anyway. The way to pay it
    only once is to ask for only one.

    And above all: two separate lists could not be merged. The `score` that
    comes back from /v1/search is the cosine for vector hits but `rrf*60`
    (0.90-0.98) for lexical-only ones, so reordering by `score`
    promoted FTS hits from another scale and threw away the reranker's
    ordering — 2.4 s of CPU spent and then discarded. With a single ranking
    the ARRIVAL order is the reranker's, and that is what we keep.
    """
    # In a work space eri-rag-api puts every work scope in `deny` unless the request names its
    # space: without the header the service credential got a 403 and the documents of the
    # space vanished from the answer without a trace. The header only NARROWS the credential.
    try:
        _sp = _actor().space
    except HTTPException:           # no request actor (a direct call): the personal space
        _sp = None
    _h = {**_REST_H, "X-Brain-Space": _sp.id} if _sp is not None else _REST_H
    async with httpx.AsyncClient(timeout=60, headers=_h) as c:
        r = await c.post(f"{RAG_API}/v1/search",
                         json={"query": query, "user_ids": users,
                               "limit": ASK_RAG_LIMIT})
        r.raise_for_status()
        hits = r.json().get("results", [])
    for pos, h in enumerate(hits):
        layers["document"].append({
            "layer": "document", "id": str(h.get("doc_id", "")),
            "user_id": h.get("user_id") or user,
            "text": h.get("text", ""), "score": h.get("score"), "date": "",
            # the reranker's order, made explicit because the fusion
            # sorts by `_norm` and `score` here is not a single scale
            "_norm": 1.0 / (1 + pos),
            "meta": {"title": h.get("title"), "source": h.get("source"),
                     "doc_id": h.get("doc_id"),
                     # SPEC §153.3: where the hit is, so a cited source opens there
                     # (§156: the PDF pages of the chunk, `page` = page_start)
                     **{k: h[k] for k in ("chunk_index", "page", "page_start", "page_end")
                        if isinstance(h.get(k), int) and not isinstance(h.get(k), bool)}},
        })

def _collect_knowledge_wiki(query: str, layers: Dict[str, List[Dict]], users: List[str]) -> None:
    """The `knowledge` layer from the native wiki (KNOWLEDGE_BACKEND=wiki): same item shape as the SiYuan one.
    Only pages whose space owner is among the scopes the requester may read (personal:<u> -> u, shared:<s> -> s)."""
    svc, act = _kw.ctx()
    ok = {u.strip().lower() for u in users}
    hits = svc.search(act, query, limit=24)
    pages = {p["id"]: p for p in svc.list_pages(act)}
    for h in hits:
        p = pages.get(h["id"])
        owner = _gw.space_owner(h["space"])
        if not p or not owner or owner not in ok:
            continue
        if len(layers["knowledge"]) >= 8:
            break
        layers["knowledge"].append({
            "layer": "knowledge", "id": h["id"], "user_id": owner,
            "text": (h.get("snippet") or h["title"])[:500], "score": 1.0,
            "date": _kw.day_of(p.get("updated")),
            "meta": {"title": h["title"], "source": "wiki", "wiki_link": _gw.link_for(h["id"])},
        })


async def _collect_knowledge(query: str, layers: Dict[str, List[Dict]], users: List[str]) -> None:
    # SiYuan is ONE instance with everyone's notebooks: the layer shows only the
    # blocks of notebooks whose owner is among the scopes readable
    # by the requester (audit 2026-10-11, finding 8 — before, everything was
    # `family`, i.e. Alice's private notes reached Bob). The
    # filter comes AFTER the search, so more is requested and cut down to 8.
    if _kw.backend_is_wiki():
        await asyncio.to_thread(_collect_knowledge_wiki, query, layers, users)
        return
    if not _kw.siyuan_source_on():
        return                                          # WIKI_SIYUAN_SOURCE=off: the SiYuan layer is skipped
    nb_map = await asyncio.to_thread(_siyuan_notebook_owner_map)
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(f"{SIYUAN_URL}/api/search/fullTextSearchBlock",
            json={"query": query, "method": 0, "pageSize": 24, "page": 1},
            headers=_siyuan_headers())
        r.raise_for_status()
        for blk in r.json().get("data", {}).get("blocks", []) or []:
            nb_owner = _labels.visible_notebook(blk.get("box") or "", users,
                                                nb_map, SIYUAN_OWNER)
            if not nb_owner:
                continue
            if len(layers["knowledge"]) >= 8:
                break
            # fullTextSearchBlock leaves 'updated' empty: the real timestamp
            # is in ial.updated; fall back to the timestamp prefix of the id
            raw_upd = (blk.get("updated")
                       or (blk.get("ial") or {}).get("updated")
                       or (blk.get("id") or "")[:14])
            blk_date = ""
            try:
                if len(raw_upd) >= 8 and raw_upd[:8].isdigit():
                    blk_date = f"{raw_upd[0:4]}-{raw_upd[4:6]}-{raw_upd[6:8]}"
            except Exception:
                blk_date = ""
            layers["knowledge"].append({
                "layer": "knowledge",
                "id": blk.get("rootID") or blk.get("id"),
                "user_id": nb_owner,
                # SiYuan's `content` arrives with the search highlighting
                # already inside: <mark>backup</mark> <mark>restic</mark>. Eight layers
                # out of nine return plain text, and this one does not — a
                # consumer has no way of knowing which one it is reading. Whoever
                # correctly escapes the HTML shows the tags literally; whoever does not
                # escape it injects SiYuan's markup.
                #
                # The MCP decides: `ask_brain` feeds these texts to a
                # model, and highlighting tags there are noise that the
                # model may repeat. So the contract becomes uniform:
                # `text` is text. The dashboard highlights on its own, and the
                # Wiki tab keeps the markers because it queries
                # SiYuan directly, not from here.
                "text": _strip_marks(blk.get("content") or "")[:500], "score": 1.0,
                "date": blk_date,
                "meta": {"title": blk.get("hPath") or blk.get("box")},
            })


# tasks: open tasks of the person's OWN store (brain-assist, SPEC §36.11)
# with lexical overlap to the query, so a natural question like «cosa devo
# fare per la casa» surfaces to-dos alongside notes.
async def _collect_tasks(query: str, layers: Dict[str, List[Dict]], user: str) -> None:
    if not _may_see_tasks(user):
        return
    qwords = {w for w in re.findall(r"\w+", query.lower()) if len(w) > 2}
    tasks = await _own_tasks(user, "false", timeout=10)
    for t in tasks or []:
        title = (t.get("title") or "").strip()
        notes = (t.get("notes") or "").strip()
        text = (title + (" — " + notes if notes else "")).strip()
        if not text:
            continue
        overlap = len({w for w in re.findall(r"\w+", text.lower())} & qwords)
        if overlap == 0:
            continue
        layers["task"].append({
            "layer": "task", "id": f"task-{t.get('id')}", "user_id": user,
            "text": text, "score": float(overlap), "date": _task_due_day(t),
            "meta": {"title": title, "source": "tasks", "list": t.get("list") or "",
                     "priority": t.get("priority"), "list_id": t.get("list_id")},
        })

# crm (Monica): people/relationships. Server-side query narrows contacts,
# lexical overlap on name+description ranks them within the layer.
# Monica accounts are personal: only query the CRM belonging to the
# requesting user's profile (shared and agent scopes have none).
async def _collect_crm(query: str, layers: Dict[str, List[Dict]], user: str) -> None:
    qwords = {w for w in re.findall(r"\w+", query.lower()) if len(w) > 2}
    async with httpx.AsyncClient(timeout=15) as c:
        if _pim.on("crm"):
            # the same question to the native address book: its list has the same names (`complete_name`, `description`)
            try:
                found = (await _pim.call(_actor(), "GET", "/v1/crm/contacts",
                                         params={"query": query, "limit": 8, "user_id": user})).get("contacts", [])
            except HTTPException as e:
                if e.status_code == 503:     # no address book for this scope: nothing to say, as an unconfigured CRM did
                    return
                raise
            found = [{**x, "updated_at": x.get("last_updated")} for x in found]
        else:
            r = await c.get(f"{MONICA_URL}/api/contacts",
                            params={"query": query, "limit": 8},
                            headers=_monica_headers(user))
            r.raise_for_status()
            found = r.json().get("data", []) or []
        for x in found:
            name = (x.get("complete_name") or "").strip()
            desc = (x.get("description") or "").strip()
            text = (name + (" — " + desc if desc else "")).strip()
            if not text:
                continue
            overlap = len({w for w in re.findall(r"\w+", text.lower())} & qwords)
            # The same gate that the task layer applies twenty lines above,
            # and that was missing here. Monica's search ORs the tokens: on
            # a natural-language question it still returns 8 contacts
            # with ZERO overlap — measured on «quando ho firmato il mutuo e a
            # che tasso?»: Anna Bianchi, Sofia Marchi, Elena Fabbri,
            # Rossi Quadri Snc, Maria Neri Con…, Luca Verdi, all at
            # overlap 0. Without the filter they all got in with score 0.5, and since
            # the layer is small the ranks 0-7 were taken, i.e. THREE places
            # of the top-12 of EVERY query, above the memory about the mortgage. With the
            # gate the contact gets in only if the query really names it
            # (on «Anna» the overlap is 1 and the four Annas pass).
            if overlap == 0:
                continue
            layers["crm"].append({
                "layer": "crm", "id": f"contact-{x.get('id')}", "user_id": user,
                "text": text, "score": float(overlap) + 0.5,
                "date": (x.get("updated_at") or "")[:10],
                "meta": {"title": name, "source": "monica",
                         "contact_id": x.get("id")},
            })

# finance (Wealthfolio): net worth, accounts and recent transactions. Like the
# Monica CRM, financial data is personal: the layer is active only
# for the alice profile (_wealthfolio_password_for is empty for the others).
# Light: login (cached) + 2 GETs; transactions only if the query evokes them.
def _finance_connector():
    from brain_core.connectors import registry as _conn_registry
    return _conn_registry.connector("wealthfolio")


async def _collect_finance_legacy(query: str, layers: Dict[str, List[Dict]], user: str) -> None:
    """The old layer: the person's Wealthfolio called directly (served only while `legacy_feeds` allows it)."""
    qwords = {w for w in re.findall(r"\w+", query.lower()) if len(w) > 2}
    # The words that open this layer come from the Wealthfolio connector (per language).
    _FIN_TERMS = _finance_connector().vocabulary()
    if qwords & _FIN_TERMS:
        async with _cg.client(user, timeout=15) as c:
            hdr = {"Cookie": await _wealthfolio_cookie(c, user)}
            wf_url = _wealthfolio_url_for(user)
            ra = await c.get(f"{wf_url}/api/v1/accounts", headers=hdr)
            rv = await c.get(f"{wf_url}/api/v1/valuations/latest", headers=hdr)
            ra.raise_for_status(); rv.raise_for_status()
            accounts = {a["id"]: a for a in ra.json()}
            vals = rv.json() or []
            total = sum(float(v.get("totalValueBase") or 0) for v in vals)
            as_of = max((v.get("valuationDate") or "" for v in vals), default="")
            per_acct = sorted(
                (((accounts.get(v["accountId"]) or {}).get("name") or v["accountId"],
                  float(v.get("totalValueBase") or 0)) for v in vals),
                key=lambda x: -abs(x[1]))
            top = "; ".join(f"{n}: €{_eur(val)}" for n, val in per_acct[:6])
            layers["finance"].append({
                "layer": "finance", "id": "wealth-networth-latest", "user_id": user,
                "text": (f"Patrimonio netto totale (Wealthfolio, al {as_of}): "
                         f"€{_eur(total)}. Conti principali — {top}"),
                "score": 10.0, "date": as_of,
                "meta": {"title": "Patrimonio netto", "source": "wealthfolio"}})
            # accounts that lexically match the query
            for v in vals:
                a = accounts.get(v["accountId"]) or {}
                name = (a.get("name") or "").strip()
                overlap = len({w for w in re.findall(r"\w+", name.lower())} & qwords)
                if overlap == 0:
                    continue
                layers["finance"].append({
                    "layer": "finance", "id": f"wealth-acct-{v['accountId']}",
                    "user_id": user,
                    "text": (f"Conto {name}"
                             + (f" ({a.get('group')})" if a.get("group") else "")
                             + f": valore €{_eur(float(v.get('totalValueBase') or 0))}"
                             + f" al {v.get('valuationDate')}"),
                    "score": 5.0 + overlap, "date": v.get("valuationDate") or "",
                    "meta": {"title": name, "source": "wealthfolio"}})
            # movimenti recenti (ultimi 45 giorni) con overlap lessicale
            if qwords & _finance_connector().vocabulary(detail=True):
                d_from = (datetime.now(timezone.utc) - timedelta(days=45)).date().isoformat()
                rx = await c.post(f"{wf_url}/api/v1/activities/search",
                                  json={"page": 1, "pageSize": 50, "dateFrom": d_from},
                                  headers=hdr)
                rx.raise_for_status()
                acts = (rx.json() or {}).get("data", []) or []
                scored = []
                for t in acts:
                    blob = " ".join(str(t.get(k) or "") for k in
                                    ("comment", "assetName", "assetSymbol", "accountName"))
                    ov = len({w for w in re.findall(r"\w+", blob.lower())} & qwords)
                    if ov > 0:
                        scored.append((ov, t))
                scored.sort(key=lambda x: -x[0])
                for ov, t in scored[:5]:
                    desc = (t.get("comment") or t.get("assetName")
                            or t.get("assetSymbol") or t.get("activityType") or "")
                    layers["finance"].append({
                        "layer": "finance", "id": f"wealth-act-{t.get('id')}",
                        "user_id": user,
                        "text": (f"Movimento {t.get('activityType')} del "
                                 f"{(t.get('date') or '')[:10]} su {t.get('accountName')}: "
                                 f"€{_eur(float(t.get('amount') or 0))} — {desc[:120]}"),
                        "score": float(ov), "date": (t.get("date") or "")[:10],
                        "meta": {"title": f"Movimento {t.get('activityType')}",
                                 "source": "wealthfolio"}})

async def _collect_finance_native(qwords: set, layers: Dict[str, List[Dict]], user: str) -> bool:
    """The finance layer read from ERI Finance (the native ledger and the bank feed) through brain-assist's internal route.
    Returns True when the person has it (the layer is then final, the legacy call is not made), False when it is not
    configured for them or not reachable: only then may the legacy layer answer."""
    from fastapi import HTTPException as _HTTPException
    try:
        d = await _assist_tasks("GET", "/brief", user, timeout=20.0, base="/v1/internal/finance")
    except _HTTPException:
        return False
    if not isinstance(d, dict) or not d.get("configured"):
        return False
    as_of = str(d.get("as_of") or "")
    net = d.get("net")
    accounts = [a for a in d.get("accounts") or [] if isinstance(a, dict)]
    top = "; ".join(f"{a.get('name')}: €{_eur(float(a.get('value') or 0))}"
                    for a in sorted(accounts, key=lambda a: -abs(float(a.get("value") or 0)))[:6])
    if net is not None:
        warn = (" Attenzione: " + "; ".join(d.get("warnings") or [])) if d.get("warnings") else ""
        layers["finance"].append({
            "layer": "finance", "id": "finance-networth-latest", "user_id": user,
            "text": f"Patrimonio netto (ERI Finance, al {as_of}): €{_eur(float(net))}. Conti principali — {top}.{warn}",
            "score": 10.0, "date": as_of,
            "meta": {"title": "Patrimonio netto", "source": "eri-finance"}})
    for a in accounts:
        name = str(a.get("name") or "").strip()
        overlap = len({w for w in re.findall(r"\w+", name.lower())} & qwords)
        if overlap == 0:
            continue
        layers["finance"].append({
            "layer": "finance", "id": f"finance-acct-{a.get('id')}", "user_id": user,
            "text": f"Conto {name}: valore €{_eur(float(a.get('value') or 0))}" + (f" al {a.get('as_of')}" if a.get("as_of") else ""),
            "score": 5.0 + overlap, "date": str(a.get("as_of") or ""),
            "meta": {"title": name, "source": "eri-finance"}})
    return True


async def _collect_finance(query: str, layers: Dict[str, List[Dict]], user: str) -> None:
    """Finance layer: ERI Finance first; the legacy direct call only for an install that has no ERI Finance for this person
    (and only while `legacy_feeds` serves it, which `FINANCE_WEALTHFOLIO_ENABLED=0` turns off)."""
    qwords = {w for w in re.findall(r"\w+", query.lower()) if len(w) > 2}
    if not qwords & _finance_connector().vocabulary():
        return
    if _assist_internal_token() and await _collect_finance_native(qwords, layers, user):
        return
    if _legacy.enabled("finance") and _wealthfolio_password_for(user):
        await _collect_finance_legacy(query, layers, user)


# calendar (Nextcloud CalDAV): events in the RANGE named by the
# question. It is the only layer that does not do a similarity search, and that is
# deliberate.
#
# The defect that motivates it: to the question «appuntamenti in calendario
# questa settimana» /v1/ask returned old PDFs with «calendar» in the
# title and ZERO events, even though hundreds were indexed with
# `source='calendar'`. It is not a tuning problem: a
# question by date range is not a similarity question. «questa
# settimana» does not resemble the text of any event, while it resembles
# a document called "calendario" very much — semantic retrieval
# was doing exactly its job,
# on the wrong question.
#
# Why live CalDAV and not the chunks already in the RAG, which would be the apparently cheaper
# fix. Three facts, all verified in
# Postgres or on the endpoint:
#  1. the `eri_rag` payload has no date field at all (keys present:
#     text, title, doc_id, source, tags, category, file_type, chunk_index,
#     content_hash, status, user_id, pipeline_version, part_*): the date
#     exists only INSIDE the text. Filtering by range would require
#     adding the field, reindexing, and adding a range parameter
#     to /v1/search of eri-rag-api — three services touched;
#  2. and even then it would not be enough until the corpus was reindexed:
#     yearly recurrences were stored with the DTSTART of the
#     FIRST occurrence (a birthday archived with the birth year as
#     the date), and a filter on the current week over that data would never
#     find them. Since the ingest expands recurrences server-side (PR #7), the defect
#     will fade by itself — but only for events already re-processed. CalDAV
#     queried with `expand=True` is correct immediately, for everyone;
#  3. the ingest runs once a night at 01:00: to the question «cosa ho
#     oggi» the RAG answers with a snapshot up to 24 hours old, and an
#     appointment made this morning is not there.
#
# Cost: one CalDAV call measured between 0.76 and 1.14 s over five runs,
# inside a fan-out that for the documents layer already lasts 1.47 s (the
# cross-encoder on CPU). Being in parallel with the others, the endpoint's
# latency does not change.
#
# End-to-end result on the original question, reproducing the fusion
# with real data: the first four of the twelve results become
# the appointments of the days around today, and the two 2018 PDFs drop out of the
# list. Before, the events in the answer were zero.
#
# WHOSE calendar it is. Since 2026-09-03 (PR #8) CalDAV connections are
# per-user, so the question «which agenda» has the same answer as
# «which memories»: `users`, i.e. the requester plus the shared scopes they
# can read (or only themselves with include_shared=false). Not an
# environment variable: anchoring the layer to CALDAV_OWNER gave the silent case described
# in PR #8 — Bob saw the `family` agenda and never his own, with the
# gate green while it answered with someone else's data. No error,
# no log: only the wrong answer.
async def _collect_calendar(cal_win: Dict[str, Any], cal_raw: List[Dict[str, Any]], owner: str, creds: tuple, win) -> None:
    d0, d1 = window_iso(win.start, win.end, _cal_local_tz())
    # `_calendar_events` is sync (python-caldav is): off the loop.
    if _pim.on("calendar"):
        # one scope's calendars in the native store; a scope without one has nothing to say (503), as an unconfigured agenda did
        try:
            r = await _pim.call(_actor(), "GET", "/v1/calendar/events", params={"start": d0, "end": d1, "user_id": owner})
        except HTTPException as e:
            if e.status_code == 503:
                return
            # the others are the layer's errors, reported with the answer like a calendar that failed
            cal_win.setdefault("errors", []).append(f"{owner}: {e.detail}")
            return
    else:
        r = await asyncio.to_thread(_calendar_events, start=d0, end=d1, creds=creds,
                                    only=_cal_only(owner))
    # An unreachable calendar must not pass for «you have nothing
    # this week»: it is a wrong answer given with confidence, and
    # `_calendar_events` collects errors per calendar instead of
    # raising them, so without these two lines they would vanish.
    if r.get("calendar_errors"):
        errs = [f"{owner}: {e}" for e in r["calendar_errors"]]
        print(f"ask_brain calendar: {errs}")
        cal_win.setdefault("errors", []).extend(errs)
    # `owner` on the event, not on the item: events from all scopes
    # converge into a single list and `events_to_items` runs ONCE, for
    # two measurable reasons. The cap of eight events belongs to the layer, not to the
    # user — building items per user, two calendars would
    # produce sixteen and the calendar would take all twelve
    # places of the answer. And the same appointment present both
    # on the personal agenda and on the family one must be deduplicated across
    # users, not within each: the same appointment copied into two
    # calendars appears twice with different UIDs.
    for ev in r.get("events", []):
        cal_raw.append({**ev, "owner": owner})

async def _fan_out(query: str, user: str, users: List[str], layers: Dict[str, List[Dict]],
                 timings: Dict[str, float]) -> Dict[str, Any]:
    """Phase 1: launch every connector in parallel into `layers`; returns the calendar window."""
    cal_win: Dict[str, Any] = {}
    cal_raw: List[Dict[str, Any]] = []

    # The connectors are independent of each other: they are all launched together and
    # the latency becomes the maximum instead of the sum. The gates (`if TOKEN`) stay
    # where they were — an unconfigured connector must not even start.
    jobs = [_timed(timings, f"mem0:{uid}", _collect_mem0(query, layers, uid)) for uid in users]
    jobs.append(_timed(timings, "document", _collect_rag(query, layers, users, user)))
    jobs.append(_timed(timings, "knowledge", _collect_knowledge(query, layers, users)))
    if _assist_internal_token() and _may_see_tasks(user):
        jobs.append(_timed(timings, "task", _collect_tasks(query, layers, user)))
    # The live personal services (CRM, finance, agenda) are not part of a `reader`
    # grant: the grantor's Monica, Wealthfolio and CalDAV answer only to someone who
    # may WRITE their scope (the same rule as the task store). Memories, journal and
    # documents of a readable scope stay in the fan-out above.
    _act = _actor()
    if (_pim.on("crm") or _monica_token_for(user)) and _act.can_write(user):
        jobs.append(_timed(timings, "crm", _collect_crm(query, layers, user)))
    # Legacy core feed: served only while ERI_LEGACY_FEEDS allows it (see legacy_feeds.py);
    # otherwise the layer stays an empty list and no Wealthfolio call is made.
    if _act.can_write(user) and (_assist_internal_token() or (_legacy.enabled("finance") and _wealthfolio_password_for(user))):
        jobs.append(_timed(timings, "finance", _collect_finance(query, layers, user)))
    # One calendar pass for each readable scope that has one configured.
    # Credentials are deduplicated: if two scopes resolve to the same agenda
    # (the historical user and `family` on the same NC_*), querying it twice
    # would cost a second CalDAV call of ~1 s for the same events.
    # The first in `users` wins, which is always the requester.
    _win = calendar_window(query)
    # On a retrospective window the window alone is not the question: «quando
    # ho visto Bob l'ultima volta» looks for a subject, not a list. Without
    # these terms the layer would feed the eight most recent events into the fusion
    # regardless of Bob — the same confident answer that on 02/09
    # answered with three future RDVs, only turned backwards.
    _cal_terms = content_terms(query) if (_win is not None and _win.retrospective) else []
    if _win is not None:
        if _pim.on("calendar"):
            # the scopes the caller may use; whether each has a calendar is the service's answer
            _cal_sources = [(u, None) for u in users if _act.can_write(u)]
        else:
            _cal_sources = calendar_sources([u for u in users if _act.can_write(u)], _caldav_creds_for)
        for _owner, _creds in _cal_sources:
            jobs.append(_timed(timings, f"calendar:{_owner}", _collect_calendar(cal_win, cal_raw, _owner, _creds, _win)))
        # The window is declared only if someone is really querying it:
        # without even one calendar configured, exposing it would make the MCP say
        # «checked the calendar, no events» about a brain that has no
        # calendar.
        if _cal_sources:
            cal_win.update({"start": _win.start.isoformat(), "end": _win.end.isoformat(),
                            "label": _win.label, "explicit": _win.explicit,
                            "users": [o for o, _ in _cal_sources]})
            # `retrospective` and `terms` are not ornament: without them, «no events
            # in that range» and «no events naming Bob in that range»
            # reach the model as the same sentence, and the second becomes
            # the first — i.e. we are back to asserting with confidence something
            # unverified. It is the same reason why `explicit` is already here.
            if _win.retrospective:
                cal_win["retrospective"] = True
            if _cal_terms:
                cal_win["terms"] = list(_cal_terms)
    _t_wall = time.perf_counter()
    await asyncio.gather(*jobs)
    if cal_raw:
        layers["calendar"] = events_to_items(cal_raw, user, match_terms=_cal_terms)
    timings["_fanout_wall"] = round(time.perf_counter() - _t_wall, 3)
    return cal_win

async def _collect_graph(query: str, layers: Dict[str, List[Dict]], users: List[str], user: str,
                         timings: Dict[str, float]) -> None:
    """Phase 2: graph layer, outside the fan-out on purpose (Kuzu holds an exclusive lock)."""
    # graph layer: entities named in the query → their typed relations (Kuzu, ~free)
    # It stays OUTSIDE the fan-out on purpose: Kuzu takes an exclusive lock on the
    # graph file, and it costs only 0.06 s measured anyway — parallelising it would
    # buy nothing and would introduce contention on a non-shareable resource.
    _t_graph = time.perf_counter()
    try:
        c_kuzu = _kuzu(user)
        if c_kuzu:
            q_low = " " + query.lower() + " "
            # match canonical names AND their aliases ("maria" → node "Maria Rossi")
            name_map = {}   # searchable name (lower) → canonical node name
            for nm, in _rows(c_kuzu.execute(
                    "MATCH (n:Entity) RETURN n.name ORDER BY n.cnt DESC LIMIT 400")):
                name_map.setdefault(nm.lower(), nm)
            try:
                for alias, canonical in _load_aliases().items():
                    if canonical.lower() in name_map:
                        name_map.setdefault(alias.lower(), canonical)
            except Exception:
                pass
            found = []
            for key, canonical in name_map.items():
                if (f" {key} " in q_low or (len(key) > 3 and key in q_low)) and canonical not in found:
                    found.append(canonical)
                if len(found) >= 2:
                    break
            layers["graph"] = []
            for ename in found:
                for n2, typ, rel, w in _rows(c_kuzu.execute(
                        "MATCH (a:Entity {name:$n})-[r:RELATES]-(b:Entity) "
                        "RETURN b.name, b.type, r.relation, r.weight "
                        "ORDER BY r.weight DESC LIMIT 5", {"n": ename})):
                    layers["graph"].append({
                        "layer": "graph", "id": f"graph-{ename}-{n2}", "user_id": user,
                        "text": f"{ename} —[{rel}]— {n2} ({typ})",
                        "score": float(w), "date": "",
                        "meta": {"title": ename, "source": "knowledge-graph"}})
            # graph boost (Part 3): pull the documents/memories actually linked to
            # the named entity and inject them with a high in-layer score, so a
            # question about a known entity surfaces its connected wiki notes even
            # when pure vector similarity would have missed them.
            seen_docs = {d["id"] for d in layers["knowledge"]}
            linked = []
            for ename in found:
                try:
                    rel = _graph_related(ename, limit=6)
                except Exception:
                    continue
                linked.extend((ename, d) for d in rel.get("related_documents", []))
            # Same per-notebook filter as the `knowledge` layer: the graph may
            # have been built before the fix and
            # contain other people's notes. A document whose notebook is unknown does not pass.
            _ids = [d.get("doc_id") or "" for _, d in linked]
            if _gw.source_on():
                _svc, _act = _kw.ctx()
                doc_owner = _gw.doc_owners(_svc, _act, _ids, users)
            else:
                doc_owner = _siyuan_doc_owners(_ids, users)
            for ename, d in linked:
                did = d.get("doc_id") or ""
                if not did or did in seen_docs or did not in doc_owner:
                    continue
                seen_docs.add(did)
                layers["knowledge"].append({
                    "layer": "knowledge", "id": did, "user_id": doc_owner[did],
                    "text": f"{d['name']} (nota wiki collegata a {ename})",
                    # sits above lexical wiki hits (score 1.0) — it's a
                    # structural match on the asked entity
                    "score": 2.0 + d.get("score", 0), "date": "",
                    "meta": {"title": d["name"], "source": "knowledge-graph-linked",
                             "entity": ename}})
    except Exception:
        print("ask_brain graph layer failed:\n" + traceback.format_exc())
        layers.setdefault("graph", [])
    timings["graph"] = round(time.perf_counter() - _t_graph, 3)

async def _rerank_memories(query: str, layers: Dict[str, List[Dict]], timings: Dict[str, float]) -> None:
    """Phase 3: cross-encoder rank fused into the memory layer (in place)."""
    # ── cross-encoder on the memories layer ─────────────────────────────────
    #
    # Why it is needed: normalise_by_scope guarantees each scope a `_norm` of
    # exactly 1.0 for its best item, so the personal scope's best vector
    # neighbour takes a place at the top WHATEVER its absolute quality
    # is — the mirror image of the defect fixed for the shared scope. And the 901
    # personal memories are largely auto-distilled from invoices, rich in generic
    # sentences («payment deadline is the 13th of each month») that are hub vectors,
    # close to any question about dates, payments or rates. No absolute threshold
    # separates them: on the mortgage query that sentence has the highest cosine
    # of the WHOLE brain (0.5901).
    # The cross-encoder instead sends it eighth out of twelve.
    #
    # How: the two ranks are MERGED, the order is not replaced. Replacing it
    # would regress «chi è <persona>» (the reranker puts a marginal detail
    # above the sentence that declares the relationship), and summing the scores is impossible
    # because they are on different scales — the same mistake that made the documents
    # layer insensitive to its own reranker. The reranker's rank enters
    # coarsened to terciles: see coarse_rank for the numbers that motivate it.
    if ASK_RERANK_MEMORIES and len(layers["memory"]) > 1:
        _t_rr = time.perf_counter()
        timings["rerank:memory"] = 0.0
        try:
            # The current order, with the same criteria (and the same deduplication)
            # that the fusion would use: it is rank A, and must be computed here because
            # after the fusion it can no longer be reconstructed.
            _cur = sorted(layers["memory"], key=lambda x: (
                -(x.get("_norm") if x.get("_norm") is not None else (x.get("score") or 0)),
                -(x.get("score") or 0), x.get("user_id") or "", str(x.get("id") or "")))
            _cand, _seen = [], set()
            for _it in _cur:
                _ck = content_key(_it["text"])
                if _it.get("id") in _seen or (_ck and _ck in _seen):
                    continue
                if _it.get("id"):
                    _seen.add(_it["id"])
                if _ck:
                    _seen.add(_ck)
                _cand.append(_it)
            _head = _cand[:ASK_RERANK_MEM_TOPN]
            async with httpx.AsyncClient(timeout=30) as c:
                _r = await c.post(f"{ASK_RERANK_URL}{ASK_RERANK_PATH}", json={
                    "model": ASK_RERANK_MODEL, "query": query,
                    "documents": [i["text"][:800] for i in _head], "top_n": len(_head)})
                _r.raise_for_status()
                _res = _r.json().get("results", [])
            _scores = [x.get("relevance_score") or 0.0 for x in _res]
            if rerank_informative(_scores):
                # reranker ordering, with the index as tie-breaker: two identical
                # scores must not depend on the return order
                _by_rr = sorted(_res, key=lambda x: (-(x.get("relevance_score") or 0.0),
                                                     x.get("index", 0)))
                _rank_b = {o.get("index"): p for p, o in enumerate(_by_rr)}
                _n = len(_head)
                _fused = sorted(
                    range(_n),
                    key=lambda i: (-rrf_score(i + 1, coarse_rank(_rank_b.get(i, _n - 1), _n),
                                              ASK_RERANK_K), i))
                _order = [_head[i] for i in _fused] + _cand[ASK_RERANK_MEM_TOPN:]
                # strictly decreasing `_norm`: the fusion further down sorts
                # by `_norm` and so reproduces exactly this order, without
                # a second path that could get out of sync with this one.
                for _p, _it in enumerate(_order):
                    _it["_norm"] = 1.0 / (1 + _p)
                layers["memory"] = _order
                timings["rerank:gate"] = 1
            else:
                # opinion without information: keep the current order
                timings["rerank:gate"] = 0
        except Exception:
            print("ask_brain memory rerank failed:\n" + traceback.format_exc())
        timings["rerank:memory"] = round(time.perf_counter() - _t_rr, 3)

def _fuse_layers(layers: Dict[str, List[Dict]]) -> List[Dict]:
    """Phase 4: per-layer deterministic sort, dedup, prior x recency, global sort. Pure."""
    # graph fires only when the query literally names an entity — a high prior
    # is safe: at most ~10 compact relation facts about explicitly asked things
    # `calendar` has the highest prior of all, and can afford it for the same
    # reason as the graph: it fires only when the question names a date
    # range or the agenda, and in that case an event in that range is an EXACT
    # match, not a similarity. With K=20 its first item is worth
    # 1.10/21 × 1.5 (recency multiplier, maximum because the event is today
    # or in the future) = 0.0786 against 0.0595 for the first document: on «cosa ho
    # questa settimana» the real appointment goes ahead of the 2018 PDF, which is
    # exactly the behaviour that was missing. The cap of eight events
    # (MAX_EVENTS) prevents it from taking the whole answer.
    PRIORS = {"memory": 1.0, "document": 1.0, "journal": 0.85, "coding_session": 0.7, "knowledge": 1.0, "task": 1.0, "crm": 0.9, "finance": 0.85, "graph": 1.05, "calendar": 1.1}
    K = 20
    now = datetime.now(timezone.utc)
    merged: List[Dict] = []
    for layer, items in layers.items():
        # DETERMINISTIC ordering. `_norm` alone is not enough: normalise_by_scope
        # brings the first of each scope to exactly 1.0, so at the top of the layer
        # there is always a tie between scopes. With parallel collection the append order
        # varies between requests, and a stable sort on a tie preserves that order:
        # measured in production, two identical runs of the same query swapped the first
        # result. The tie-break criteria are the raw score, then the scope, then the id —
        # arbitrary but fixed,
        # which is all that is needed.
        items.sort(key=lambda x: (
            -(x.get("_norm") if x.get("_norm") is not None else (x.get("score") or 0)),
            -(x.get("score") or 0),
            x.get("user_id") or "",
            str(x.get("id") or ""),
        ))
        seen, rank = set(), 0
        for it in items:
            # Two keys, not one as an alternative to the other. Before it was
            # `id or text[:60]`, and since for memories the `id` is ALWAYS there (it is a
            # mem0 UUID) the fallback on the text never came into play: there was
            # no content deduplication. Measured on «quando è nata
            # <persona>»: the first three memories were three times the same sentence
            # 'Nato il <data>' with three different UUIDs. Now an item is discarded if either the
            # identifier OR the same normalised sentence has already been seen.
            ckey = content_key(it["text"])
            if it.get("id") in seen or (ckey and ckey in seen):
                continue
            if it.get("id"):
                seen.add(it["id"])
            if ckey:
                seen.add(ckey)
            s = PRIORS[layer] / (K + rank + 1)
            if layer == "memory" and it.get("provenance"):
                s *= _prov.weight(it["provenance"])     # SPEC §166
            # recency multiplier ×1.0–1.5; undated items (documents) get the
            # neutral midpoint so they aren't structurally outranked
            mult = 1.25
            if it["date"]:
                try:
                    age = max(0, (now - datetime.fromisoformat(it["date"] + "T00:00:00+00:00")).days)
                    mult = 1 + 0.5 * (0.5 ** (age / 180))
                except (ValueError, TypeError): pass
            s *= mult
            if (it.get("meta") or {}).get("kind") == "belief":
                # an inference ranks below a fact of equal relevance, more so when it is doubtful
                s *= 0.5 + 0.4 * _beliefs.clamp((it.get("meta") or {}).get("confidence"))
            it["rank_score"] = round(s, 6)
            merged.append(it)
            rank += 1
    merged.sort(key=lambda x: x["rank_score"], reverse=True)
    # `_norm` is a detail of the fusion, not a field of the contract
    for it in merged:
        it.pop("_norm", None)
    return merged

def _safe_aliases() -> Dict[str, str]:
    try:
        return _load_aliases()
    except Exception:
        return {}

def _neighbour_names(entity: Optional[str], user: str) -> List[str]:
    """Graph neighbours of `entity` (a weaker signal than naming it). Best effort: Kuzu may be down or locked."""
    if not entity:
        return []
    try:
        rel = _graph_related(entity, limit=8, user_id=user)
        return [e.get("name") or "" for e in rel.get("related_entities", [])[:8] if isinstance(e, dict)]
    except Exception:
        return []

@router.post("/v1/ask")
async def ask_brain(req: AskRequest):
    """Unified retrieval: one query fanned out across memories, journal,
    coding sessions (mem0), documents (RAG), SiYuan knowledge, open tasks
    (the person's own store, via brain-assist), Monica CRM contacts, Wealthfolio finance and the live CalDAV
    calendar, merged with rank fusion. Scores live on different scales per
    layer, so fusion is rank-based with layer priors, plus a recency multiplier
    on dated items.

    Eight layers out of nine answer by SIMILARITY; `calendar` does not, it answers by
    date range, and that is the point — see `_collect_calendar` for
    why a question like «cosa ho questa settimana» cannot be solved with
    the embedding, and what was returned before that layer existed.

    The layers are collected in PARALLEL. Not because most of the time is
    waiting — measured, it is not: of the starting 3.3 s, 3.18 s were the two
    calls to eri-rag-api, and that is real CPU work (the reranker), so much so that
    launching them together gained nothing (3.11 s in parallel against 3.18 s
    in sequence: the cross-encoder queues anyway). Parallelism is there
    for another, sounder reason: in sequence the endpoint's latency is
    the SUM of the connectors, so a single slow or timing-out connector
    makes every query pay for it in full; in parallel it is the maximum, not the sum.

    The response exposes `timings` (seconds per layer). The diagnosis of the 5.7 s was
    done by hand once; without this field it has to be redone by hand every
    time someone says /v1/ask is slow.
    """
    user = norm_user(req.user_id)
    users = _clamp_users(merge_scopes(user)) if req.include_shared else [user]
    layers: Dict[str, List[Dict]] = {"memory": [], "journal": [], "coding_session": [], "document": [], "knowledge": [], "task": [], "crm": [], "finance": [], "graph": [], "calendar": []}
    timings: Dict[str, float] = {}

    cal_win = await _fan_out(req.query, user, users, layers, timings)
    await _collect_graph(req.query, layers, users, user, timings)

    # The mem0 layers are the only ones where a single list mixes the scores of
    # different searches (one per scope): they must be normalised before sorting, or
    # whoever has the biggest corpus wins (see _normalise_by_scope). Documents
    # now come from a single query and already carry their `_norm` from the reranker's
    # order; the other layers have a single source and the raw score
    # is comparable with itself.
    for _lay in ("memory", "journal", "coding_session"):
        normalise_by_scope(layers[_lay])

    await _rerank_memories(req.query, layers, timings)

    # SPEC 807 H1: temporal window and entity boost, after the rerank so they reshape the final candidate lists.
    win = _recall.window(req.as_of, req.between)
    if win:
        _recall.filter_window(layers, win)
    if req.entity or req.as_of:
        direct, near = _recall.entity_terms(req.entity or "", _safe_aliases(), _neighbour_names(req.entity, user))
        _recall.fuse(layers, direct, near, req.as_of)

    # SPEC §166: memories and documents retrieved together — numbers that
    # disagree are flagged now (deterministic; ambiguous pairs go to the
    # low-priority LLM lane). On access only, never a sweep.
    if layers["memory"] and layers["document"]:
        _t_cf = time.perf_counter()
        _conflict_check(layers["memory"][:8], layers["document"])
        timings["conflicts"] = round(time.perf_counter() - _t_cf, 3)

    merged = _fuse_layers(layers)
    results = merged[:req.limit]
    for it in results:            # derived on read, never stored (SPEC 807 M1)
        net = _recall.network_of(it)
        if net:
            it["network"] = net
    out = {"query": req.query, "user_id": user, "results": results,
           "timings": timings}
    if win or req.entity:
        out["recall"] = {k: v for k, v in (("as_of", req.as_of), ("between", req.between),
                                           ("window", list(win) if win else None), ("entity", req.entity)) if v}
    # The recognised window is the only thing that distinguishes «you have nothing
    # this week» from «I did not understand you were asking about the week».
    # Without exposing it, that diagnosis has to be redone by hand every time.
    if cal_win:
        out["calendar_window"] = cal_win
    # SPEC §121: a count, a total or «all of them» is not a relevance search.
    # The hits stay (they may still help), the notice says they are partial —
    # for every client, the MCP connector of an external assistant included.
    notice = aggregate_notice(req.query, req.limit)
    if notice:
        out["notice"] = notice
    return out

# ── /v1/ask/answer — streaming synthesis on top of the /v1/ask results ───────
#
# `/v1/ask` is pure retrieval: it merges the rankings of seven layers and returns the
# passages. This endpoint adds the missing piece — an answer written
# *on the results shown*, with references to the sources — and sends it token by
# token, because synthesising twelve passages with a local 31B takes
# seconds and a card that stays blank for five seconds is read as broken.
#
# The contract is: the sources arrive FIRST and complete, the synthesis after. So if
# the LLM is down, slow or produces nothing, the interface already has everything to show
# «N results» with the provenance chips — i.e. the fallback that the plan
# describes (§8.4), served by the same endpoint instead of by a separate
# code branch that nobody ever tests.

ANSWER_SYSTEM = (
    "You answer questions using ONLY the numbered excerpts from the user's "
    "personal knowledge base that follow. Rules:\n"
    "- Cite the excerpts you use as [1], [2], … matching their numbers.\n"
    "- If the excerpts do not contain the answer, say so plainly in one "
    "sentence. Do not fill the gap from general knowledge.\n"
    "- Never invent a figure, a date or a name that is not in an excerpt.\n"
    "- Answer in the language of the question.\n"
    "- Be brief: three sentences unless the question needs more.\n"
    # Without this line the model does not know who it is talking to and produces answers
    # with a conditional — measured: «<B> is <A>'s partner. If you are <A>,
    # then she is your partner; otherwise there are no references».
    # The caller has the identity, and is the only one who does.
    "- The excerpts are {who}'s own knowledge base and the question comes from "
    "{who}. Address them in the second person; never hedge about who they are."
)

REFLECT_SYSTEM = (
    "\n- Reflect: compare the excerpts before answering. Say where they disagree and which is newer or better "
    "supported. An excerpt labelled «belief» is an inference, not a fact: say so when you use it, and never present "
    "it as established."
)

class AskAnswerRequest(AskRequest):
    # Lower than the `limit` of /v1/ask on purpose: here the passages end up in
    # a prompt, and beyond a dozen the model starts citing the least
    # relevant one just for the sake of using it. Retrieval stays at `limit`.
    synth_limit: int = Field(default=8, ge=1, le=20)
    # SPEC 807 M5: spend more reasoning on this one question. Read-only by construction (nothing in this route
    # writes), and ignored unless BRAIN_REFLECT_ENABLED is on.
    reflect: bool = False

def _sse(event: dict) -> bytes:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode()

@router.post("/v1/ask/answer")
async def ask_answer(req: AskAnswerRequest):
    """Like /v1/ask, but followed by a streaming synthesis (SSE).

    Events, in order: `sources` (once, with the results and the
    retrieval time), zero or more `thinking`, zero or more `delta`, and exactly one
    `done` or one `error`. A consumer can ignore everything except `sources` and
    still have a useful interface.
    """
    t0 = time.monotonic()
    retrieval = await ask_brain(req)
    results = retrieval["results"]
    took_ms = int((time.monotonic() - t0) * 1000)

    async def stream():
        yield _sse({"type": "sources", "query": req.query,
                    "user_id": retrieval["user_id"],
                    "results": results, "took_ms": took_ms})

        # Rare in practice: vector search returns the nearest
        # neighbours even for a meaningless query, so `results` is almost
        # always full — sometimes of irrelevant stuff, which is a retrieval
        # problem and not this endpoint's. The branch stays because the alternative
        # is to send a prompt without excerpts, and then the model would
        # answer from memory: exactly what the prompt forbids.
        if not results:
            yield _sse({"type": "done", "answer": "", "reason": "no_results",
                        "took_ms": took_ms})
            return

        base, key, model = llm_conf()
        if not base or not model:
            yield _sse({"type": "error", "reason": "llm_unconfigured",
                        "message": "No generative model configured"})
            return

        who = (((registry().get("users") or {}).get(retrieval["user_id"]) or {})
               .get("display_name") or retrieval["user_id"].capitalize())
        system = ANSWER_SYSTEM.replace("{who}", who)
        limit = req.synth_limit
        if req.reflect and _beliefs.reflect_enabled():
            limit = min(20, req.synth_limit * 2)
            system += REFLECT_SYSTEM

        excerpts = []
        for i, r in enumerate(results[:limit], 1):
            label = r.get("label") or (r.get("meta") or {}).get("title") or r["layer"]
            excerpts.append(f"[{i}] ({label}) {r['text'][:1200]}")
        prompt = f"Question: {req.query}\n\nExcerpts:\n" + "\n\n".join(excerpts)

        answer = []
        thinking = False
        try:
            # The timeout is per-chunk (`read`), not total: a total timeout
            # would cut a long answer in half just when the model
            # is working. `connect` is short because LiteLLM is on the same
            # Docker network: if it does not answer right away, it will not answer.
            timeout = httpx.Timeout(connect=5.0, read=120.0, write=10.0, pool=5.0)
            async with httpx.AsyncClient(timeout=timeout) as c:
                async with c.stream(
                    "POST", f"{base}/chat/completions",
                    headers={"Authorization": f"Bearer {key}"},
                    json={"model": model, "stream": True, "temperature": 0.2,
                          "metadata": llm_guard.service_tag("ask"), "chat_template_kwargs": llm_guard.no_thinking(),   # said explicitly, not left to the alias
                          # Generous on purpose. Gemma 4 31B is a
                          # reasoning model: it emits `reasoning_content` before
                          # `content`, and the two share the budget. With a tight
                          # max_tokens the reasoning eats it
                          # all and `content` comes out EMPTY — no error, just
                          # an answer that is not there. It is the same trap
                          # documented for Qwopus in CLAUDE.md.
                          "max_tokens": 2000,
                          "messages": [{"role": "system", "content": system},
                                       {"role": "user", "content": prompt}]},
                ) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode(errors="replace")[:300]
                        yield _sse({"type": "error", "reason": "llm_http",
                                    "message": f"{resp.status_code}: {body}"})
                        return
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        payload = line[5:].strip()
                        if payload == "[DONE]":
                            break
                        try:
                            delta = json.loads(payload)["choices"][0]["delta"]
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
                        # `reasoning_content` is NOT concatenated to the answer:
                        # it is the model's monologue and showing it as the answer is
                        # the quickest way to make the card useless. It becomes
                        # instead the interface's "thinking" state, which is real
                        # information: it is working, not stuck.
                        if delta.get("reasoning_content") and not thinking:
                            thinking = True
                            yield _sse({"type": "thinking"})
                        chunk = delta.get("content")
                        if chunk:
                            answer.append(chunk)
                            yield _sse({"type": "delta", "text": chunk})
        except (httpx.HTTPError, asyncio.TimeoutError) as e:
            yield _sse({"type": "error", "reason": "llm_unreachable",
                        "message": f"{type(e).__name__}: {e}"})
            return

        text = "".join(answer).strip()
        if not text:
            # Distinct from `no_results`: here the sources are there and the model
            # answered, but no answer came out — almost always the whole
            # budget spent on reasoning. Saying it explicitly keeps
            # the interface from showing an empty card indistinguishable from a success.
            yield _sse({"type": "error", "reason": "empty_answer",
                        "message": "Model produced no content (reasoning only)"})
            return
        yield _sse({"type": "done", "answer": text, "took_ms": took_ms})

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store",
        # nginx buffers by default and a proxy that buffers defeats
        # streaming: the answer would arrive all at once at the end. The
        # dedicated location in eri-brain-dashboard/nginx.conf already has
        # `proxy_buffering off`, this header is the belt for any other
        # proxy in front (it is the convention nginx itself honours).
        "X-Accel-Buffering": "no",
    })
