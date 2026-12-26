# SPDX-License-Identifier: MPL-2.0
"""The unified inbox and global search over ALL of one person's mailboxes (ERI Mail M2a).

A read-time merge of the per-mailbox stores (one encrypted SQLite each): every mailbox answers its own page from its
conversation index, this module merges them newest first and hydrates (decrypts) only the rows it returns. No provider
is called. A mailbox in `live` mode, without a store, or whose store cannot be opened is LISTED as not included, with a
reason, never silently skipped. Only the person's own mailboxes are ever touched: the caller passes the person id of the
authenticated session and nothing else selects a mailbox.

Cursors are opaque and bound to the filters (`backend.make_cursor`): the list cursor holds, per mailbox, the position
of the last conversation taken from it; the relevance cursor holds the last (score, mailbox, row).
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Tuple

from . import backend as B
from . import crypto, query as Q, recipient as RC, semantic, service as V
from . import settings as cfg
from . import store as S

MAX_LIMIT = 100
VIEWS = S.VIEWS
SNOOZED = ("hide", "only", "include")


def _fold(s: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch)).lower()


def highlight(text: str, terms: Sequence[str]) -> List[List[int]]:
    """`[start, end]` character ranges of `text` where a search term (as a word prefix) matches, diacritics and case folded.
    Ranges are in the original string (folding keeps one character per character), merged, ascending."""
    if not text or not terms:
        return []
    folded = _fold(text)
    if len(folded) != len(text):                      # a character that decomposes: positions would drift, say nothing
        return []
    spans: List[List[int]] = []
    for t in terms:
        t = _fold(t).strip()
        if len(t) < 2:
            continue
        for m in re.finditer(r"(?<![\w])" + re.escape(t), folded):
            spans.append([m.start(), m.start() + len(t)])
    spans.sort()
    out: List[List[int]] = []
    for s, e in spans:
        if out and s <= out[-1][1]:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return out


class Mbx:
    def __init__(self, box: Any, st: Optional[S.MailStore], reason: str = ""):
        self.box, self.st, self.reason = box, st, reason

    @property
    def id(self) -> str:
        return self.box.id

    def chip(self) -> Dict[str, Any]:
        out = {"id": self.box.id, "label": self.box.label, "address": self.box.address, "provider": self.box.provider}
        if getattr(self.box, "is_file", False):
            out["kind"] = "file"                                  # only an archive says so: the answers of every other mailbox stay as they were
        return out

    def container(self, wanted: Optional[str]) -> Optional[str]:
        """The container to ask THIS mailbox's store for. An archive from a file keeps its mail in `import`, not `INBOX`: «Inbox» means
        its whole archive when the person picks it, and `live_for` keeps it out of the all-accounts inbox (years of old mail would
        bury today's)."""
        return "import" if getattr(self.box, "is_file", False) and wanted == "INBOX" else wanted


async def mailboxes_of(uid: str, only: Sequence[str] = ()) -> List[Mbx]:
    """The person's mailboxes with their stores. `only` restricts to those ids (unknown ids are the caller's 404)."""
    out: List[Mbx] = []
    for box in await V.boxes_of(uid):
        if box.is_agent or not (box.supported or getattr(box, "is_file", False)) or (only and box.id not in only):
            continue
        mode = V.mode_of(box)[0]
        if mode not in ("index", "full"):
            out.append(Mbx(box, None, "live"))
            continue
        if not await asyncio.to_thread(S.exists, box.user, box.id):
            out.append(Mbx(box, None, "no_store"))
            continue
        try:
            out.append(Mbx(box, await asyncio.to_thread(V.store_for, box)))
        except crypto.StoreUnavailable:
            out.append(Mbx(box, None, "store_unavailable"))
    return out


def live_for(ms: Sequence[Mbx], container: Optional[str], picked: Sequence[str]) -> List[Mbx]:
    """The mailboxes with a store that a list over `container` reads. The all-accounts Inbox leaves the archives out unless the person
    picked one (its chip) or looks at «all mail» / searches."""
    return [m for m in ms if m.st is not None and not (getattr(m.box, "is_file", False) and container == "INBOX" and not picked)]


def _cursor_state(cursor: Optional[str], key: str) -> Dict[str, Any]:
    return B.read_cursor(cursor, key) or {}


def _pos(v: Any) -> Optional[Dict[str, int]]:
    try:
        return {"d": int(v[0]), "r": int(v[1])}
    except (TypeError, ValueError, IndexError, KeyError):
        return None


def _strip(item: Dict[str, Any], m: Mbx) -> Dict[str, Any]:
    item = dict(item)
    item.pop("_pos", None)
    item.pop("_mid", None)
    item["mailbox"] = m.chip()
    return item


def annotate_recipient(ms: Sequence[Mbx], rows: List[Tuple[str, Dict[str, Any]]]) -> None:
    """Says which of the person's own identities each conversation was ADDRESSED to (`account`: a mailbox id), decided by its To and Cc
    and not by who collected it (a work alias forwarded to a Gmail box belongs to the work identity). A conversation that names none of
    them keeps the mailbox that holds it. The newest message decides; the delivery headers are not kept in the index. Only asked for
    with `by_recipient`: the default answer keeps its shape."""
    if not rows:
        return
    by = {m.id: m for m in ms}
    ids = RC.identity_map([m.box for m in ms], lambda b: cfg.get(b.user, b.id)["aliases"])
    for bid, it in rows:
        msg = by[bid].st.get(it["last_id"]) if by[bid].st is not None else None
        it["account"] = RC.account_by_recipient(RC.headers_of((msg or {}).get("to", []), (msg or {}).get("cc", [])), ids) or bid


def _same_message(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    """The same message delivered to two of the person's OWN mailboxes (a forward to yourself, a Bcc, a send from A to B). A
    Message-ID alone proves nothing (anyone can send one that repeats it), so it must come with the same sender address and the
    same arrival time as well."""
    return bool(a.get("_mid")) and a.get("_mid") == b.get("_mid") and a["from"]["addr"].lower() == b["from"]["addr"].lower() \
        and a["date"] == b["date"]


def dedup_own(rows: List[Tuple[str, Dict[str, Any]]]) -> List[Tuple[str, Dict[str, Any]]]:
    """`rows` = (mailbox id, hydrated conversation) in display order. A conversation whose newest message is the same message as
    one already listed from ANOTHER own mailbox is dropped from the list, and the one kept says where else it is (`also_in`).
    Two conversations of the same mailbox are never merged here (their own store decides that)."""
    kept: List[Tuple[str, Dict[str, Any]]] = []
    for bid, it in rows:
        twin = next((k for k in kept if k[0] != bid and _same_message(k[1], it)), None)
        if twin is None:
            kept.append((bid, it))
        else:
            twin[1].setdefault("also_in", []).append(bid)
    return kept


def _coverage(ms: Sequence[Mbx]) -> Dict[str, Any]:
    per = []
    for m in ms:
        d: Dict[str, Any] = {"id": m.id, "included": m.st is not None, "reason": m.reason or None}
        if m.st is not None:
            d.update(V.coverage_of(m.st))
            d["index"] = {"search": m.st.fts is not None, "recipients": m.st.to_indexed()}
        per.append(d)
    inc = [p for p in per if p["included"]]
    return {"complete": bool(inc) and all(p["complete"] for p in inc) and len(inc) == len(per), "mailboxes": per}


# ── the list ────────────────────────────────────────────────────────────────

async def list_inbox(uid: str, *, accounts: Sequence[str] = (), container: Optional[str] = "INBOX", labels: Sequence[str] = (),
                     unread: bool = False, starred: bool = False, has_att: bool = False, after: Optional[str] = None,
                     before: Optional[str] = None, view: Optional[str] = None, snoozed: str = "hide",
                     cursor: Optional[str] = None, limit: int = 50, counts: bool = False, by_recipient: bool = False) -> Dict[str, Any]:
    """`by_recipient`: `accounts` names the identities a conversation was ADDRESSED to (see `annotate_recipient`), wherever it was collected:
    every mailbox is read and a page keeps the conversations of the picked identities, so a page can hold fewer than `limit` rows."""
    limit = max(1, min(int(limit), MAX_LIMIT))
    ms = await mailboxes_of(uid, () if by_recipient else accounts)
    live = live_for(ms, container, accounts)
    key = "unified|" + json.dumps([sorted(m.id for m in live), container, sorted(labels), unread, starred, has_att, after, before, view, snoozed, bool(by_recipient)],
                                  separators=(",", ":"))
    state = _cursor_state(cursor, key)
    kw = dict(container=container or None, labels=labels, unread=unread, starred=starred, has_att=has_att, after=after,
              before=before, view=view, snoozed=snoozed)

    async def one(m: Mbx) -> List[Dict[str, Any]]:
        pos = _pos(state.get(m.id)) if m.id in state else None
        rows = await asyncio.to_thread(lambda: m.st.list_threads(cursor=pos, limit=limit + 1, **dict(kw, container=m.container(kw["container"]))))
        return [dict(r, _box=m.id) for r in rows]
    got = await asyncio.gather(*[one(m) for m in live])
    merged = sorted((r for rows in got for r in rows), key=lambda r: (-r["last_date"], r["_box"], -r["crow"]))
    page, more = merged[:limit], len(merged) > limit
    nxt: Dict[str, Any] = {m.id: state[m.id] for m in live if m.id in state}
    for r in page:
        nxt[r["_box"]] = [r["last_date"], r["crow"]]
    by = {m.id: m for m in live}
    hyd: Dict[Tuple[str, int], Dict[str, Any]] = {}
    for bid in {r["_box"] for r in page}:
        rows = [r for r in page if r["_box"] == bid]
        for r, it in zip(rows, await asyncio.to_thread(by[bid].st.hydrate_threads, rows)):
            hyd[(bid, r["crow"])] = it
    shown = dedup_own([(r["_box"], dict(hyd[(r["_box"], r["crow"])])) for r in page if (r["_box"], r["crow"]) in hyd])
    if by_recipient:
        await asyncio.to_thread(annotate_recipient, ms, shown)
        if accounts:
            shown = [(bid, it) for bid, it in shown if it["account"] in accounts]
    items = [_strip(it, by[bid]) for bid, it in shown]
    out: Dict[str, Any] = {"items": items, "next_cursor": B.make_cursor(key, nxt) if more else None,
                           "accounts": [m.chip() | {"included": m.st is not None, "reason": m.reason or None} for m in ms],
                           "coverage": await asyncio.to_thread(_coverage, ms)}
    if counts:
        out["counts"] = await counts_of(uid, accounts, container=container, ms=ms)
    return out


async def counts_of(uid: str, accounts: Sequence[str] = (), *, container: Optional[str] = "INBOX", ms: Optional[Sequence[Mbx]] = None) -> Dict[str, Any]:
    ms = ms if ms is not None else await mailboxes_of(uid, accounts)
    live = live_for(ms, container, accounts)
    per = await asyncio.gather(*[asyncio.to_thread(lambda m=m: m.st.thread_counts(m.container(container or None))) for m in live])
    total: Dict[str, Any] = {"conversations": 0, "unread": 0, "starred": 0, "snoozed": 0, "views": {}}
    for c in per:
        for k in ("conversations", "unread", "starred", "snoozed"):
            total[k] += c[k]
        for v, n in c["views"].items():
            total["views"][v] = total["views"].get(v, 0) + n
    return {"total": total, "accounts": {m.id: c for m, c in zip(live, per)}}


# ── search ──────────────────────────────────────────────────────────────────

async def search(uid: str, q: str, *, accounts: Sequence[str] = (), sort: str = "relevance", unread: bool = False,
                 starred: bool = False, has_att: bool = False, after: Optional[str] = None, before: Optional[str] = None,
                 container: Optional[str] = None, cursor: Optional[str] = None, limit: int = 25, semantic_on: bool = False) -> Dict[str, Any]:
    limit = max(1, min(int(limit), MAX_LIMIT))
    pq = Q.parse(q)
    words, senders, subjects = Q.fts_parts(pq)
    to_terms = Q.fts_parts(Q.Query(text=list(pq.to)))[0]
    files = Q.filename_terms(pq)
    att = Q.att_terms(pq)
    terms = words + senders + subjects + to_terms
    ms = await mailboxes_of(uid, accounts)
    live = [m for m in ms if m.st is not None]
    flt = dict(container=None if pq.everywhere else (pq.container or container), labels=(), unread=unread or pq.unread, starred=starred or pq.starred,
               has_att=has_att or pq.has_attachment, after=pq.after or after, before=pq.before or before, important=pq.important,
               category=pq.category)
    key = "usearch|" + json.dumps([sorted(m.id for m in live), q, sort, sorted(flt.items(), key=lambda x: x[0])], default=str, separators=(",", ":"))
    state = _cursor_state(cursor, key)
    skipped: List[Dict[str, str]] = [{"id": m.id, "reason": m.reason} for m in ms if m.st is None]
    ready: List[Mbx] = []
    for m in live:
        if m.st.fts is None:
            skipped.append({"id": m.id, "reason": "no_index"})
        elif to_terms and not m.st.to_indexed():
            skipped.append({"id": m.id, "reason": "recipients_not_indexed"})
        elif att and not m.st.att_enabled():
            skipped.append({"id": m.id, "reason": "attachment_text_off"})
        else:
            ready.append(m)
    by = {m.id: m for m in ready}
    # The recency factor of the relevance score reads the clock. A cursor keeps the `now` of the FIRST page, so every page scores the
    # rows the same way: with a moving clock a row could be re-scored across the cursor and land on two pages (CI flake `96 == 95`).
    try:
        now = int(state["now"]) if "now" in state else int(time.time())
    except (TypeError, ValueError):
        now = int(time.time())
    mode = "text" if (terms or files or att) else "filter"
    rel = sort == "relevance" and mode == "text"
    more = False
    page: List[Dict[str, Any]] = []
    nxt: Dict[str, Any] = {}
    if mode == "filter":
        # operators only (`is:unread has:attachment`): the conversation list with the same filters, newest first
        lflt = dict(container=flt["container"], unread=flt["unread"], starred=flt["starred"], has_att=flt["has_att"], after=flt["after"],
                    before=flt["before"], view=flt["category"], snoozed="include")

        async def lone(m: Mbx) -> List[Dict[str, Any]]:
            pos = _pos(state.get(m.id)) if m.id in state else None
            return [dict(r, _box=m.id) for r in await asyncio.to_thread(lambda: m.st.list_threads(cursor=pos, limit=limit + 1, **lflt))]
        merged = sorted((r for rows in await asyncio.gather(*[lone(m) for m in live]) for r in rows),
                        key=lambda r: (-r["last_date"], r["_box"], -r["crow"]))
        page, more = merged[:limit], len(merged) > limit
        nxt = {m.id: state[m.id] for m in live if m.id in state}
        for r in page:
            nxt[r["_box"]] = [r["last_date"], r["crow"]]
        items: List[Dict[str, Any]] = []
        for bid in {r["_box"] for r in page}:
            rows = [r for r in page if r["_box"] == bid]
            for r, it in zip(rows, await asyncio.to_thread(by_live(live)[bid].st.hydrate_threads, rows)):
                r["_item"] = it
        items = []
        for r in page:
            it = r.get("_item")
            if it is not None:
                it["match"] = {"id": it["last_id"], "subject": it["subject"], "snippet": it["snippet"], "from": it["from"], "date": it["date"]}
                it["highlights"] = {"subject": [], "snippet": [], "from": []}
                items.append(_strip(it, by_live(live)[r["_box"]]))
    else:
        async def one(m: Mbx) -> List[Dict[str, Any]]:
            if rel:
                hits = await asyncio.to_thread(lambda: m.st.search_threads(words, sender=senders, subject=subjects, to=to_terms, filename=files,
                                                                           sort="relevance", pool=300, att_words=att, now=now, **flt))
            else:
                pos = _pos(state.get(m.id)) if m.id in state else None
                hits = await asyncio.to_thread(lambda: m.st.search_threads(words, sender=senders, subject=subjects, to=to_terms, filename=files,
                                                                           sort="date", cursor=pos, limit=limit + 1, att_words=att, **flt))
            return [dict(h, _box=m.id) for h in (hits or [])]
        got = [h for hs in await asyncio.gather(*[one(m) for m in ready]) for h in hs]
        if rel:
            got.sort(key=lambda h: (-h["score"], h["_box"], -h["row"]))
            last = state.get("k")
            if last:
                got = [h for h in got if (-h["score"], h["_box"], -h["row"]) > (-last[0], last[1], -last[2])]
            page, more = got[:limit], len(got) > limit
            if more and page:
                nxt = {"k": [page[-1]["score"], page[-1]["_box"], page[-1]["row"]], "now": now}
        else:
            got.sort(key=lambda h: (-h["date"], h["_box"], -h["row"]))
            page, more = got[:limit], len(got) > limit
            nxt = {m.id: state[m.id] for m in ready if m.id in state}
            for h in page:
                nxt[h["_box"]] = [h["date"], h["row"]]
        items = []
        for bid in {h["_box"] for h in page}:
            rows = [h for h in page if h["_box"] == bid]
            for h, it in zip(rows, await asyncio.to_thread(by[bid].st.hydrate_hits, rows)):
                h["_item"] = it
        for h in page:
            it = h.get("_item")
            if it is None:
                continue
            mt = it["match"]
            it["highlights"] = {"subject": highlight(mt["subject"], terms), "snippet": highlight(mt["snippet"], terms),
                                "from": highlight(mt["from"]["name"] or mt["from"]["addr"], terms)}
            items.append(_strip(it, by[h["_box"]]))
    sem = semantic.get()
    return {"items": items, "next_cursor": B.make_cursor(key, nxt) if more and nxt else None, "mode": mode, "sort": "relevance" if rel else "date",
            "skipped": skipped, "coverage": await asyncio.to_thread(_coverage, ms),
            "semantic": {"available": bool(sem.available(uid)), "used": False},
            "query": {"terms": len(terms)}}


def by_live(live: Sequence[Mbx]) -> Dict[str, Mbx]:
    return {m.id: m for m in live}


# ── one conversation, senders ───────────────────────────────────────────────

async def conversation(uid: str, mailbox: str, cid: str) -> Optional[Dict[str, Any]]:
    ms = await mailboxes_of(uid, [mailbox])
    if not ms or ms[0].st is None:
        return None
    st = ms[0].st
    msgs = await asyncio.to_thread(st.conversation, cid)
    if not msgs:
        return None
    return {"cid": cid, "mailbox": ms[0].chip(), "messages": msgs}


async def pin_sender(uid: str, address: str, category: Optional[str]) -> int:
    """Pin (or with None unpin) a sender's category in every indexed mailbox of the person. Returns how many mailboxes."""
    n = 0
    for m in await mailboxes_of(uid):
        if m.st is not None:
            await asyncio.to_thread(m.st.pin_sender, address, category)
            n += 1
    return n


async def pinned_senders(uid: str) -> List[Dict[str, str]]:
    seen: Dict[str, Dict[str, str]] = {}
    for m in await mailboxes_of(uid):
        if m.st is not None:
            for p in await asyncio.to_thread(m.st.pinned_senders):
                seen.setdefault(p["address"], p)
    return sorted(seen.values(), key=lambda p: p["address"])
