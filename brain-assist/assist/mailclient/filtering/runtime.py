# SPDX-License-Identifier: MPL-2.0
"""The mail filter at work (SHADOW FIRST). Four moments, each cheap and each bounded:

  observe     while the sync stores a NEW message: layers 0-4 (`verdict.decide`) over the headers it has right then, the facts kept as
              HASHES and labels (never text), and, in shadow, what the filter WOULD sort or silence counted per day.
  notify_ids  between the sync and the push (`events.announce`): which of the new messages deserve a notification under the mailbox's
              `notify` policy. The verdict of a leftover is waited for a short, bounded time (`MAIL_FILTER_WAIT_S`); if it is not
              ready the policy's `on_unknown` decides (default: notify, fail OPEN: a missed important mail costs more than one extra
              ping). Only when the person flipped `live_notify` is the push really cut; before that the same decision is only counted.
  after_sync  leftovers get the LOCAL model (bounded per pass, background lane), then, only when ALL the gates below are open, the
              sort moves junk to the person's dedicated folder.
  feedback    layer 0, written by the person's taps; agreement counts for the shadow report.

THE SORT IS THE ONE PLACE THIS FILTER WRITES TO A MAILBOX, and it is opt-in four times over: the operator's `MAIL_FILTER_SORT`, the
mailbox's `mode: sort`, the person's `live_sort`, and the three conditions of `write/actions.py` (`MAIL_CLIENT_WRITES`, the person's
`write_enabled`, the provider's scope). `MAIL_CLIENT_WRITES` is the LIVE kill switch (read at every call, no restart); the two filter switches are
environment settings read by the process. It issues `move` and nothing else (no delete, no spam, no trash, no flag), only into a folder that
already exists and is neither Trash nor Spam (providers purge those), through `actions.apply` with `actor="filter"` so every move is in
the action audit and the echo ledger. Its own ledger (`db.moved`) keeps old id, new id and source folder so `revert` can put everything
back, one call, long after the 24 hours of the undo records. A server that does not report a moved message's new id gets ONE canary
move and is then blocked (`no_undo_ids`): nothing is sorted that cannot be put back.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from ... import instance as _inst
from ... import mail_triage
from ...errors import ApiError
from .. import backend as B
from ..ai import core, triage as TR
from ..write import actions as W
from . import db, policy as P, verdict as VD

log = logging.getLogger("brain-assist.mailclient.filtering")
_TRUE = ("1", "true", "yes", "on")
MAX_RESOLVE = 10
MAX_SORT_PER_PASS = 100
BATCH = 50
SORT_AGE_S = 48 * 3600
ACTIONS = ("not_spam", "spam", "always_notify", "never_notify", "block_sender", "allow_sender")


def _flag(name: str) -> bool:
    return (_inst.getenv(name) or "").strip().lower() in _TRUE


def enabled() -> bool:
    """The master switch (off by default): nothing is observed, counted, gated or sorted while it is off, and the routes answer 404."""
    return _flag("MAIL_FILTER_ENABLED")


def sort_released() -> bool:
    """The operator's half of the sort (off by default; an environment setting, so a change needs a restart: the live kill switch of every
    write is `MAIL_CLIENT_WRITES`, which the sort also needs)."""
    return _flag("MAIL_FILTER_SORT")


def wait_s() -> float:
    try:
        return max(0.0, min(30.0, float(_inst.getenv("MAIL_FILTER_WAIT_S") or 6)))
    except ValueError:
        return 6.0


def observe_age_s() -> float:
    try:
        return max(3600.0, float(os.getenv("MAIL_FILTER_OBSERVE_AGE_H") or 72) * 3600.0)
    except ValueError:
        return 72 * 3600.0


# ── small helpers ───────────────────────────────────────────────────────────

_HASHES: Dict[str, Tuple[float, set]] = {}


def _contacts() -> set:
    p = os.path.join(mail_triage.triage_dir(), "contacts.hashes")
    try:
        m = os.path.getmtime(p)
    except OSError:
        return set()
    hit = _HASHES.get(p)
    if hit is None or hit[0] != m:
        hit = _HASHES[p] = (m, mail_triage._load_hashes(p))
    return hit[1]


_REL: Dict[Tuple[str, str], Tuple[float, set, set]] = {}
REL_TTL_S = 600
REL_OWN_MAX = 600


def _store_relations(box: Any, st: Any, now: Optional[float] = None) -> Tuple[set, set]:
    """({hash of an address the person wrote to}, {threads with a message of the person's}) from the mailbox's own copy (Sent is synced),
    bounded and cached per mailbox for `REL_TTL_S`. Hashes only leave this function."""
    if st is None:
        return set(), set()
    t = now if now is not None else time.time()
    key = (box.user, box.id)
    hit = _REL.get(key)
    if hit and t - hit[0] < REL_TTL_S:
        return hit[1], hit[2]
    from email.utils import getaddresses
    replied: set = set()
    threads: set = set()
    try:
        rows = st.meta.execute("SELECT mid, thread FROM message WHERE own=1 ORDER BY date DESC LIMIT ?", (REL_OWN_MAX,)).fetchall()
        for r in rows:
            if r["thread"]:
                threads.add(r["thread"])
            m = st.get(r["mid"]) or {}
            for _n, a in getaddresses(list(m.get("to") or []) + list(m.get("cc") or [])):
                if "@" in a:
                    replied.add(db.h(a.lower()))
    except Exception as e:  # noqa: BLE001 - a store problem leaves the relationship layer with the address book only
        log.info("mail filter: relations skipped (%s)", type(e).__name__)
    _REL[key] = (t, replied, threads)
    return replied, threads


def _own(box: Any) -> Tuple[str, ...]:
    twin = getattr(getattr(box, "acc", None), "twin", None)
    return tuple(a.lower() for a in [getattr(box, "address", "")] + [getattr(twin, "email", "")] if a)


def _domains(addr: str) -> List[str]:
    d = mail_triage.domain_of(addr)
    return [db.h(d)] + ([db.h(mail_triage.base_domain(d))] if mail_triage.base_domain(d) != d else [])


def _legacy_fb(user: str, mailbox: str) -> db.Merged:
    return db.Merged(user, mailbox, mail_triage.Feedback(os.path.join(mail_triage.triage_dir(), "feedback.json")))


def _ts(iso: str) -> float:
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).astimezone(timezone.utc).timestamp()
    except (ValueError, TypeError):
        return time.time()


def sort_folder(pol: Dict[str, Any], fv_label: str, bucket: str, conf: float, signals: Tuple[str, ...]) -> str:
    """Which target (`junk`, `bulk`, `phishing`) this verdict would be sorted into under the policy, or ''. A known person is never sorted
    (phishing excepted: it is the spoof of one), and neither is a verdict under the confidence floor."""
    if pol["mode"] != "sort":
        return ""
    if bucket == "phishing":
        return "phishing"
    if bucket not in pol["sort_labels"] or conf < VD.min_sort_conf() or "known" in signals or "owner_allow" in signals:
        return ""
    return "junk" if bucket == "spam" else "bulk"


def _fact_of(fv: Optional[VD.FV], hf: Dict[str, Any], addr: str, known: bool, pol: Dict[str, Any]) -> Dict[str, Any]:
    d: Dict[str, Any] = {"sh": db.h(addr), "dh": _domains(addr), "hf": {k: hf.get(k) for k in ("auth", "auth_fail", "auth_seen", "spam_flag", "spam_score", "list")},
                         "rt": bool(hf.get("rt_mismatch")), "known": bool(known), "decided": fv is not None, "sorted": False, "gate": ""}
    if fv is not None:
        d.update(label=fv.label, conf=fv.conf, reason=fv.reason, layer=fv.layer, signals=list(fv.signals), bucket=fv.bucket,
                 ws=sort_folder(pol, fv.label, fv.bucket, fv.conf, fv.signals))
    return d


def _count_decision(user: str, mailbox: str, fact: Dict[str, Any]) -> None:
    db.bump(user, mailbox, "label:" + fact["label"])
    if fact.get("ws"):
        db.bump(user, mailbox, "would_sort:" + fact["bucket"])


# ── observe: at upsert time, where the headers are ──────────────────────────

def observe(box: Any, env: B.Envelope, now: Optional[float] = None, st: Any = None) -> None:
    """Never raises. One fact per message id, once."""
    try:
        if not enabled() or env.msg is None:
            return
        t = now if now is not None else time.time()
        if t - _ts(env.date) > observe_age_s():
            return
        user, mb = box.user, box.id
        if db.fact_get(user, mb, env.id) is not None:
            return
        addr = (env.from_addr or "").strip().lower()
        if not addr or addr in _own(box):
            return
        replied, threads = _store_relations(box, st)
        rel = mail_triage.Relations(contacts=_contacts(), replied_to=replied, owner_threads=threads, own=_own(box))
        legacy = mail_triage.classify(env.msg, rel, _legacy_fb(user, mb))
        hf = VD.header_facts(env.msg.headers)
        rt = hf.get("reply_to") or ""
        hf["rt_mismatch"] = bool(rt) and rt.rpartition("@")[2] != addr.rpartition("@")[2]
        known = db.h(addr) in rel.contacts or db.h(addr) in rel.replied_to or bool(env.msg.thrid and env.msg.thrid in rel.owner_threads)
        item = VD.item_of(mid=env.id, from_name=env.from_name, from_addr=addr, subject=env.subject, snippet=env.snippet, hf=hf, known=known, list_id=env.list_id)
        fv = VD.decide(item, hf, legacy)
        pol = P.get(user, mb)
        fact = _fact_of(fv, hf, addr, known, pol)
        db.fact_put(user, mb, env.id, fact)
        db.bump(user, mb, "seen")
        if fv is None:
            db.bump(user, mb, "undecided")
        else:
            _count_decision(user, mb, fact)
    except Exception as e:  # noqa: BLE001 - the filter never breaks a sync
        log.info("mail filter: observe skipped (%s)", type(e).__name__)


# ── the verdict of a leftover: the local model, bounded ─────────────────────

def _item_from_store(mid: str, m: Dict[str, Any], fact: Dict[str, Any]) -> Dict[str, Any]:
    f = m.get("from") or {}
    addr = str(f.get("addr", "")).lower()
    hf = dict(fact.get("hf") or {})
    hf["reply_to"] = ("reply@mismatch.invalid" if fact.get("rt") else "")
    it = VD.item_of(mid=mid, from_name=f.get("name", ""), from_addr=addr, subject=m.get("subject", ""), snippet=m.get("snippet", ""), hf=hf,
                    known=bool(fact.get("known")), list_id=m.get("list_id", ""))
    return it


async def _known_in_address_book(user: str, addr: str) -> bool:
    try:
        from ...tools import mail as tmail
        return bool(await tmail._known_sender(user, addr))
    except Exception:  # noqa: BLE001 - no address book: unknown, not an error
        return False


async def resolve(box: Any, st: Any, mids: List[str], *, chat: Any = None) -> int:
    """Give the leftovers a verdict: address book first (a known person needs no model), then the LOCAL model. Returns how many resolved."""
    user, mb = box.user, box.id
    done = 0
    for mid in mids[:MAX_RESOLVE]:
        fact = await asyncio.to_thread(db.fact_get, user, mb, mid)
        m = await asyncio.to_thread(st.get, mid)
        if not fact or fact.get("decided") or not m:
            continue
        item = _item_from_store(mid, m, fact)
        try:
            if not fact.get("known") and await _known_in_address_book(user, item["from_addr"]):
                fact["known"], item["is_contact"] = True, True
                fv: Optional[VD.FV] = VD.FV("fyi", 0.6, "address_book_contact", 1, ("known",))
            else:
                r = await TR.classify(user, box, item, background=True, chat=chat, local_only=True, annotate=False)
                fv = VD.from_model(r["label"], r["confidence"], r["reason"], tuple(r.get("signals") or ()))
        except ApiError as e:
            if e.code in ("mail.filter_local_only", "mail.ai_cloud_off"):
                await asyncio.to_thread(db.audit, user, mb, "model_refused", 1, "not_local")
                return done
            continue
        except Exception as e:  # noqa: BLE001 - one failure leaves one leftover undecided
            log.info("mail filter: model step skipped (%s)", type(e).__name__)
            continue
        await asyncio.to_thread(_finish, user, mb, mid, fact, fv)
        done += 1
    return done


def _finish(user: str, mb: str, mid: str, fact: Dict[str, Any], fv: VD.FV) -> None:
    pol = P.get(user, mb)
    fact.update(decided=True, label=fv.label, conf=fv.conf, reason=fv.reason, layer=fv.layer, signals=list(fv.signals), bucket=fv.bucket,
                ws=sort_folder(pol, fv.label, fv.bucket, fv.conf, fv.signals))
    db.fact_put(user, mb, mid, fact)
    db.bump(user, mb, "late_verdict")
    _count_decision(user, mb, fact)


def record_results(user: str, box: Any, results: List[Dict[str, Any]]) -> None:
    """The live smart inbox (`ai/smart.py`) ran the model on some messages: keep what it learned for the gate and the sort."""
    try:
        if not enabled():
            return
        try:
            TR.require_local(core.model_for("fast"))              # a reading by a cloud model never feeds the gate or the sort
        except ApiError:
            return
        for r in results:
            fact = db.fact_get(user, box.id, str(r["id"]))
            if fact and not fact.get("decided"):
                _finish(user, box.id, str(r["id"]), fact, VD.from_model(r["label"], r["confidence"], r["reason"], tuple(r.get("signals") or ())))
    except Exception as e:  # noqa: BLE001
        log.info("mail filter: results not kept (%s)", type(e).__name__)


def enrich(user: str, box: Any, items: List[Dict[str, Any]]) -> None:
    """Hand the live smart inbox the facts its stored messages lack (headers are not stored): authentication, relationship, and the
    verdict layers 0-4 already gave. Without this the M6 code rules (phishing, the clamps) would see `none` for every live message."""
    try:
        if not enabled():
            return
        facts = db.fact_many(user, box.id, [str(i["id"]) for i in items])
        for it in items:
            f = facts.get(str(it["id"]))
            if not f:
                continue
            hf = f.get("hf") or {}
            it["auth"] = hf.get("auth") or it.get("auth") or {}
            it["is_contact"] = bool(f.get("known")) or it.get("is_contact", False)
            if f.get("rt"):
                it["reply_to"] = "reply@mismatch.invalid"
            if hf.get("list") and not it.get("list_unsubscribe"):
                it["list_unsubscribe"] = "list"
            if f.get("decided") and f.get("layer", 2) < 2 and f.get("label") in TR.LABELS:       # `spam` is the store's own label, not an M6 one
                it["decided"] = {"label": f["label"], "confidence": f["conf"], "reason": f["reason"], "layer": f["layer"], "signals": f.get("signals") or []}
    except Exception as e:  # noqa: BLE001
        log.info("mail filter: enrich skipped (%s)", type(e).__name__)


# ── the notification gate ───────────────────────────────────────────────────

def push_decision(pol: Dict[str, Any], fact: Optional[Dict[str, Any]]) -> Tuple[bool, str]:
    """(notify?, reason code) under the policy. The order: the person's never-list, phishing, the person's always-list, the mode."""
    sender, doms = (fact or {}).get("sh", ""), (fact or {}).get("dh", [])
    if fact and P.matches(pol["never_notify"], sender, doms):
        return False, "never_list"
    label = fact.get("label") if fact and fact.get("decided") else None
    if label == "phishing_suspected":
        return False, "phishing"
    if fact and P.matches(pol["always_notify"], sender, doms):
        return True, "always_list"
    if pol["notify"] == "none":
        return False, "mode_none"
    if pol["notify"] == "all":
        return True, "mode_all"
    w = VD.worth_a_push(label, tuple((fact or {}).get("signals") or ()))
    if w == "unknown":
        return pol["on_unknown"] == "notify", "unknown_" + pol["on_unknown"]
    return w == "yes", "verdict_" + w


async def notify_ids(box: Any, st: Any, ids: List[str], *, chat: Any = None) -> List[str]:
    """The ids whose arrival may be pushed. With the filter off, in shadow, or under `notify: all` with no list match this is `ids` unchanged."""
    if not enabled() or not ids:
        return list(ids)
    user, mb = box.user, box.id
    try:
        pol = await asyncio.to_thread(P.get, user, mb)
        facts = await asyncio.to_thread(db.fact_many, user, mb, list(ids))
        if pol["notify"] == "important_only":
            todo = [i for i in ids if i in facts and not facts[i].get("decided")]
            if todo and wait_s() > 0:
                try:
                    await asyncio.wait_for(resolve(box, st, todo, chat=chat), timeout=wait_s())
                except asyncio.TimeoutError:
                    await asyncio.to_thread(db.bump, user, mb, "wait_timeout")
                facts = await asyncio.to_thread(db.fact_many, user, mb, list(ids))
        keep: List[str] = []
        for i in ids:
            ok, why = push_decision(pol, facts.get(i))
            if i in facts:                                           # only mail the filter observed counts (not mail the person sent, not old mail)
                await asyncio.to_thread(db.bump, user, mb, "would_notify" if ok else "would_silence")
                if not ok:
                    await asyncio.to_thread(db.bump, user, mb, "silence:" + why)
                await asyncio.to_thread(db.fact_patch, user, mb, i, gate="notify" if ok else "silent")
            if ok:
                keep.append(i)
        if not pol["live_notify"]:
            return list(ids)                                       # SHADOW: counted above, nothing is cut
        await asyncio.to_thread(db.bump, user, mb, "silenced_live", len(ids) - len(keep))
        return keep
    except Exception as e:  # noqa: BLE001 - on any trouble the push goes out as it always did
        log.info("mail filter: gate skipped (%s)", type(e).__name__)
        return list(ids)


# ── sorting ─────────────────────────────────────────────────────────────────

async def sort_state(box: Any, pol: Dict[str, Any]) -> Dict[str, Any]:
    """Why a sort would NOT run right now: stable codes. Empty `blocked_by` = every gate is open."""
    from .. import service as V
    out: List[str] = []
    if not sort_released():
        out.append("operator_sort_off")
    if pol["mode"] != "sort":
        out.append("mode_tag_only")
    if not pol["live_sort"]:
        out.append("shadow")
    writer = V.writer_for(box)
    try:
        W.gate(box.user, box.id, writer)
    except W.WriteError as e:
        out.append(e.code.replace("mail.", ""))
    if db.state_get(box.user, box.id, "no_undo") == "1":
        out.append("no_undo_ids")
    return {"operator_released": sort_released(), "effective": not out, "blocked_by": out}


async def _targets(be: Any, pol: Dict[str, Any]) -> Tuple[Dict[str, str], Dict[str, str], str]:
    """({folder key: provider folder id} of the folders that exist and are allowed, {key: why not}, the inbox id)."""
    try:
        folders = await be.folders()
    except B.MailError:
        return {}, {k: "folder_unreadable" for k in P.FOLDER_KEYS}, "INBOX"
    byid = {f.id: f for f in folders}
    inbox = next((f.id for f in folders if f.role == "inbox"), "INBOX")
    ok: Dict[str, str] = {}
    bad: Dict[str, str] = {}
    for k in P.FOLDER_KEYS:
        fid = pol["folders"].get(k) or ""
        if not fid:
            bad[k] = "not_set"
        elif fid not in byid:
            bad[k] = "folder_missing"
        elif byid[fid].role in ("trash", "spam", "inbox", "drafts", "sent"):
            bad[k] = "folder_role_refused"
        else:
            ok[k] = fid
    return ok, bad, inbox


async def folders_state(box: Any, pol: Dict[str, Any]) -> Dict[str, Any]:
    from .. import service as V
    try:
        ok, bad, _ = await _targets(V.backend_for(box), pol)
    except Exception:  # noqa: BLE001
        return {}
    return {k: ("ok" if k in ok else bad.get(k, "not_set")) for k in P.FOLDER_KEYS}


async def sort_pass(box: Any, st: Any) -> Dict[str, Any]:
    """Move what the policy says. Idempotent, bounded, never raises."""
    from .. import service as V
    user, mb = box.user, box.id
    try:
        if not enabled():
            return {"state": "off"}
        pol = await asyncio.to_thread(P.get, user, mb)
        if pol["mode"] != "sort":
            return {"state": "tag_only"}
        ss = await sort_state(box, pol)
        if ss["blocked_by"]:
            return {"state": "blocked", "blocked_by": ss["blocked_by"]}
        be, writer = V.backend_for(box), V.writer_for(box)
        targets, _bad, inbox = await _targets(be, pol)
        cands = await asyncio.to_thread(db.fact_recent, user, mb, time.time() - SORT_AGE_S, 400)
        held = await asyncio.to_thread(db.held, user, mb)
        want: Dict[str, List[Tuple[str, Dict[str, Any]]]] = {}
        for mid, f in cands:
            k = f.get("ws")
            if f.get("ts", 0) < pol["live_sort_at"]:
                continue                                              # mail that arrived before the person flipped `live_sort` is never swept up
            if not k or f.get("sorted") or k not in targets or f.get("sh") in held or not f.get("decided"):
                continue
            if sum(len(v) for v in want.values()) >= MAX_SORT_PER_PASS:
                break
            m = await asyncio.to_thread(st.get, mid)
            flags = set((m or {}).get("flags") or [])
            if not m or "seen" in flags or "flagged" in flags or inbox not in (m.get("containers") or []):
                continue                                              # the person already touched it, or it is not in the Inbox
            want.setdefault(k, []).append((mid, f))
        moved = failed = 0
        for k, rows in want.items():
            if db.state_get(user, mb, "no_undo") == "1":
                break
            ids = [m for m, _ in rows]
            for i in range(0, len(ids), BATCH):
                part = ids[i:i + BATCH]
                canary = db.state_get(user, mb, "undo_ok") != "1"
                if canary:
                    part = part[:1]
                try:
                    res = await W.apply(user, mb, writer, be, st, [{"op": "move", "message_ids": part, "target": targets[k]}], actor="filter")
                except W.WriteError as e:
                    await asyncio.to_thread(db.audit, user, mb, "sort_stopped", 0, e.code[:40])
                    return {"state": "stopped", "code": e.code, "moved": moved}
                applied = [m for m in part if m in set(res.get("applied") or [])]
                new_ids = await asyncio.to_thread(_new_ids, st, res.get("undo_id"), applied)
                if applied and new_ids is None:
                    await asyncio.to_thread(db.state_set, user, mb, "no_undo", "1")
                    await asyncio.to_thread(db.audit, user, mb, "sort_blocked", len(applied), "no_undo_ids")
                    new_ids = applied                                  # recorded as is: the canary message is findable in its folder
                elif applied:
                    await asyncio.to_thread(db.state_set, user, mb, "undo_ok", "1")
                by = {m: f for m, f in rows}
                await asyncio.to_thread(db.moved_add, user, mb, [(o, n, inbox, targets[k], by[o]["bucket"], by[o]["sh"]) for o, n in zip(applied, new_ids)])
                for o in applied:
                    await asyncio.to_thread(db.fact_patch, user, mb, o, sorted=True)
                    await asyncio.to_thread(db.bump, user, mb, "sorted:" + by[o]["bucket"])
                moved += len(applied)
                failed += len(res.get("failed") or [])
                if canary and db.state_get(user, mb, "no_undo") == "1":
                    break
        if moved or failed:
            await asyncio.to_thread(db.audit, user, mb, "sort", moved, f"failed={failed}")
        return {"state": "ok", "moved": moved, "failed": failed}
    except Exception as e:  # noqa: BLE001 - a sort problem never fails a sync
        log.info("mail filter: sort pass skipped (%s)", type(e).__name__)
        return {"state": "error"}


def _new_ids(st: Any, undo_id: Optional[str], applied: List[str]) -> Optional[List[str]]:
    """The ids the moved messages have now, read from the undo record `actions.apply` wrote; None when the server did not say."""
    if not applied:
        return []
    if not undo_id:
        return None
    import json
    r = st.meta.execute("SELECT ops FROM undo WHERE id=?", (undo_id,)).fetchone()
    try:
        ops = json.loads(r[0]) if r else []
        ids = list(ops[0]["ids"]) if ops else []
    except (ValueError, KeyError, IndexError, TypeError):
        return None
    return ids if len(ids) == len(applied) else None


async def revert(box: Any, st: Any, *, since_ts: float = 0.0, ids: Optional[List[str]] = None, hold_days: int = 7, count: bool = True) -> Dict[str, Any]:
    """ONE call puts back what the filter sorted: every ledger row still `moved` (optionally only since a time, or only these ids, old or
    new) goes back to the folder it came from. Needs the write conditions of `actions.apply` but NOT `MAIL_FILTER_SORT`, so switching the
    sort off never traps mail in the filter's folders."""
    from .. import service as V
    user, mb = box.user, box.id
    rows = await asyncio.to_thread(db.moved_list, user, mb, state="moved", since_ts=since_ts, ids=ids)
    if not rows:
        return {"reverted": 0, "failed": 0, "remaining": 0}
    be, writer = V.backend_for(box), V.writer_for(box)
    back = failed = 0
    by_src: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        by_src.setdefault(r["src"], []).append(r)
    for src, rs in by_src.items():
        for i in range(0, len(rs), BATCH):
            part = rs[i:i + BATCH]
            try:
                res = await W.apply(user, mb, writer, be, st, [{"op": "move", "message_ids": [r["new_id"] for r in part], "target": src}], actor="filter:revert")
            except W.WriteError as e:
                raise ApiError(e.status, e.code, "the move back was not done: " + str(e)[:80]) from None
            ok = set(res.get("applied") or [])
            done = [r for r in part if r["new_id"] in ok]
            await asyncio.to_thread(db.moved_mark, user, mb, [r["new_id"] for r in done], "reverted")
            await asyncio.to_thread(db.hold_add, user, mb, [r["sender"] for r in done], hold_days)
            back += len(done)
            failed += len(part) - len(done)
    if count:                                                  # a tap on «not spam» is counted once, as that feedback, not again here
        await asyncio.to_thread(db.bump, user, mb, "reverted", back)
    await asyncio.to_thread(db.audit, user, mb, "revert", back, f"failed={failed}")
    left = len(await asyncio.to_thread(db.moved_list, user, mb, state="moved"))
    return {"reverted": back, "failed": failed, "remaining": left}


def sorted_list(user: str, mailbox: str, limit: int = 200) -> List[Dict[str, Any]]:
    """What the filter moved and can still put back: the id the message has NOW, its kind, the target folder, when. No sender, no subject."""
    keys = {r["new_id"]: r for r in db.moved_list(user, mailbox, state="moved", limit=max(1, min(500, limit)))}
    return [{"id": r["new_id"], "kind": r["bucket"], "folder": r["dst"], "from_folder": r["src"], "at": r["ts"]} for r in keys.values()]


async def after_sync(box: Any, st: Any, *, chat: Any = None) -> None:
    """After a sync: bounded model work for leftovers, then the sort. Never raises."""
    try:
        if not enabled():
            return
        today = db.day_of()
        if db.state_get(box.user, box.id, "purged") != today:
            await asyncio.to_thread(db.purge)
            await asyncio.to_thread(db.state_set, box.user, box.id, "purged", today)
        facts = await asyncio.to_thread(db.fact_recent, box.user, box.id, time.time() - SORT_AGE_S, 200)
        todo = [m for m, f in facts if not f.get("decided")]
        if todo:
            await resolve(box, st, todo, chat=chat)
        await sort_pass(box, st)
    except Exception as e:  # noqa: BLE001
        log.info("mail filter: after-sync skipped (%s)", type(e).__name__)


# ── feedback (layer 0) ──────────────────────────────────────────────────────

async def _sender_facts(box: Any, st: Any, mid: str) -> Tuple[str, List[str], Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """(sender hash, domain hashes, the fact if any, the ledger row if the message was sorted) of one message id, or a 404."""
    user, mb = box.user, box.id
    led = await asyncio.to_thread(db.moved_list, user, mb, state="moved", ids=[mid], limit=1)
    row = led[0] if led else None
    fact = await asyncio.to_thread(db.fact_get, user, mb, row["old_id"] if row else mid)
    if fact:
        return fact["sh"], fact["dh"], fact, row
    m = await asyncio.to_thread(st.get, mid) if st is not None else None
    addr = str(((m or {}).get("from") or {}).get("addr", "")).lower()
    if not addr:
        raise ApiError(404, "mail.filter_unknown_message", "the filter has no record of this message")
    return db.h(addr), _domains(addr), None, row


async def feedback(box: Any, st: Any, mid: str, action: str) -> Dict[str, Any]:
    if action not in ACTIONS:
        raise ApiError(422, "mail.filter_action", "action is one of " + ", ".join(ACTIONS))
    user, mb = box.user, box.id
    sender, doms, fact, row = await _sender_facts(box, st, mid)
    pol = await asyncio.to_thread(P.get, user, mb)
    flagged_junk = bool(fact and fact.get("decided") and fact.get("bucket") in VD.JUNK + ("phishing",)) or bool(row)
    restored = 0
    if action in ("not_spam", "allow_sender"):
        await asyncio.to_thread(db.fb_set, user, mb, "sender", sender, "allow")
        if action == "not_spam":
            await asyncio.to_thread(db.bump, user, mb, "fb_restored" if flagged_junk else "fb_not_spam_noop")
        if row is not None:
            try:
                restored = (await revert(box, st, ids=[mid], count=False))["reverted"]
            except ApiError:
                restored = 0
    elif action in ("spam", "block_sender"):
        await asyncio.to_thread(db.fb_set, user, mb, "sender", sender, "block")
        if action == "spam":
            await asyncio.to_thread(db.bump, user, mb, "fb_confirmed" if flagged_junk else "fb_missed")
        else:
            await _edit_list(user, mb, pol, "never_notify", sender, add=True)
    elif action == "always_notify":
        await _edit_list(user, mb, pol, "always_notify", sender, add=True)
        await asyncio.to_thread(db.bump, user, mb, "fb_notify_missed" if fact and fact.get("gate") == "silent" else "fb_notify_ok")
    elif action == "never_notify":
        await _edit_list(user, mb, pol, "never_notify", sender, add=True)
        await asyncio.to_thread(db.bump, user, mb, "fb_notify_noisy" if fact and fact.get("gate") == "notify" else "fb_notify_agreed")
    await asyncio.to_thread(db.audit, user, mb, "feedback:" + action, 1)
    return {"ok": True, "action": action, "restored": restored}


async def _edit_list(user: str, mb: str, pol: Dict[str, Any], key: str, sender: str, *, add: bool) -> None:
    other = "never_notify" if key == "always_notify" else "always_notify"
    doc = P.get(user, mb)
    doc[key] = ([e for e in doc[key] if e["h"] != sender] + ([{"k": "sender", "h": sender}] if add else []))[:P.MAX_LIST]
    doc[other] = [e for e in doc[other] if e["h"] != sender]
    db.policy_put(user, mb, doc)


# ── the shadow report ───────────────────────────────────────────────────────

def _ratio(a: int, b: int) -> Optional[float]:
    return round(a / b, 3) if b else None


def shadow_report(user: str, mailbox: str, pol: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    pol = pol or P.get(user, mailbox)
    days = pol["shadow_days"]
    first = db.first_day(user, mailbox)
    since = max(first or db.day_of(), db.day_of(time.time() - days * 86400))
    c = db.counters(user, mailbox, since)
    labels = {k[6:]: n for k, n in c.items() if k.startswith("label:")}
    total = sum(labels.values())
    restored, confirmed, missed = c.get("fb_restored", 0) + c.get("reverted", 0), c.get("fb_confirmed", 0), c.get("fb_missed", 0)
    return {"since": since, "days": days, "window_open": first is not None and first >= db.day_of(time.time() - days * 86400),
            "counts": {"seen": c.get("seen", 0), "undecided": c.get("undecided", 0), "late_verdict": c.get("late_verdict", 0),
                       "would_sort": {k[11:]: n for k, n in c.items() if k.startswith("would_sort:")},
                       "sorted": {k[7:]: n for k, n in c.items() if k.startswith("sorted:")},
                       "would_notify": c.get("would_notify", 0), "would_silence": c.get("would_silence", 0),
                       "silenced_live": c.get("silenced_live", 0), "wait_timeout": c.get("wait_timeout", 0), "reverted": c.get("reverted", 0)},
            "label_share": {k: round(n / total, 3) for k, n in sorted(labels.items())} if total else {},
            "agreement": {"restored": restored, "confirmed_spam": confirmed, "missed_spam": missed,
                          # of what the filter flagged and the person then judged: how much did they confirm / restore
                          "precision": _ratio(confirmed, confirmed + restored),
                          # of the spam the person marked by hand: how much the filter had already flagged
                          "recall": _ratio(confirmed, confirmed + missed),
                          "notify_missed": c.get("fb_notify_missed", 0), "notify_noisy": c.get("fb_notify_noisy", 0)},
            "would_sort_total": sum(n for k, n in c.items() if k.startswith("would_sort:"))}


async def status(box: Any) -> Dict[str, Any]:
    pol = await asyncio.to_thread(P.get, box.user, box.id)
    ss = await sort_state(box, pol)
    return {"mode": pol["mode"], "notify": pol["notify"], "live": bool(pol["live_notify"] or pol["live_sort"]),
            "live_notify": pol["live_notify"], "live_sort": pol["live_sort"],
            "shadow": await asyncio.to_thread(shadow_report, box.user, box.id, pol),
            "sort": dict(ss, folders=await folders_state(box, pol), reverts_possible=len(await asyncio.to_thread(db.moved_list, box.user, box.id))),
            "feedback": await asyncio.to_thread(db.fb_count, box.user, box.id), "model": "local_only"}
