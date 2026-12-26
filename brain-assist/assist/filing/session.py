# SPDX-License-Identifier: MPL-2.0
"""The weekly «sistemiamo» session (SPEC §999.5): five minutes, one thing at a time, a timer the person sees, never a list at the end.

What it works through, in this order: the oldest waiting cards (singles), then GROUPS («4 bills from the same sender -> Elm Street / Bills»,
one tap, every item still listed by name and fingerprint as in `approval_batch.py`), then at most TWO rule candidates, then at most ONE audit
batch (moves, RENAMES and a few reports). **Renames happen only here**: nothing else in the filer renames a file.

It stops at the time limit with a sentence of closure and how many are left, never a list. «Stop» ends it at any moment; nothing is lost
(an answer not given changes nothing). Skipping a step never changes the card: it stays for next week.

Every step carries ids and fingerprints, never document text. A fingerprint that no longer matches (the card was refreshed, the folder
changed) refuses that item and does the rest.
"""
from __future__ import annotations

import json
import secrets
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from ..approval_batch import BATCH_MAX, fingerprint as _fp
from ..server_texts import t
from . import backlog as BL, cards as C, executor as X, proposer as PR

MAX_RULES = 2
MAX_SINGLES = 10                     # a five-minute session cannot do more than this anyway
GROUP_MIN = 2


def item_fp(card: Dict[str, Any]) -> str:
    """What this card will do, frozen: the item, its destination folder and its name. The client echoes it back."""
    return _fp("filing_card", "move", card["id"], json.dumps({"folder": card["payload"]["folder"]["uid"]}, sort_keys=True), card["payload"]["name"])


def _sess_row(store: C.CardStore, person: str, sid: str) -> Optional[Dict[str, Any]]:
    c = store._c()
    try:
        r = c.execute("SELECT * FROM session WHERE id=? AND person=?", (sid, person)).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def open_session(store: C.CardStore, person: str) -> Optional[Dict[str, Any]]:
    import os
    if not os.path.exists(store.path):
        return None
    c = store._c()
    try:
        r = c.execute("SELECT * FROM session WHERE person=? AND state='open' ORDER BY ts DESC LIMIT 1", (person,)).fetchone()
        return dict(r) if r else None
    finally:
        c.close()


def start(store: C.CardStore, person: str, minutes: int, now: Optional[float] = None) -> Dict[str, Any]:
    t0 = float(now if now is not None else time.time())
    cur = open_session(store, person)
    if cur and cur["deadline"] > t0:
        return cur
    sid = secrets.token_urlsafe(10)
    c = store._c()
    try:
        c.execute("UPDATE session SET state='closed' WHERE person=? AND state='open'", (person,))
        c.execute("INSERT INTO session(id,person,ts,deadline,state,asked) VALUES (?,?,?,?, 'open', '[]')", (sid, person, int(t0), int(t0 + minutes * 60)))
        c.commit()
    finally:
        c.close()
    return _sess_row(store, person, sid)                                     # type: ignore[return-value]


def stop(store: C.CardStore, person: str, sid: Optional[str] = None) -> None:
    c = store._c()
    try:
        if sid:
            c.execute("UPDATE session SET state='closed' WHERE id=? AND person=?", (sid, person))
        else:
            c.execute("UPDATE session SET state='closed' WHERE person=?", (person,))
        c.commit()
    finally:
        c.close()


def _asked(sess: Dict[str, Any]) -> List[str]:
    return list(json.loads(sess["asked"]))


def _mark(store: C.CardStore, sess: Dict[str, Any], step_id: str) -> None:
    asked = _asked(sess)
    if step_id not in asked:
        asked.append(step_id)
    c = store._c()
    try:
        c.execute("UPDATE session SET asked=? WHERE id=?", (json.dumps(asked), sess["id"]))
        c.commit()
    finally:
        c.close()


def group_id(cards: Sequence[Dict[str, Any]]) -> str:
    import hashlib
    return "g:" + hashlib.sha256("|".join(sorted(c["id"] for c in cards)).encode()).hexdigest()[:12]


def _pool(store: C.CardStore, person: str) -> List[Dict[str, Any]]:
    return store.list(person, ("later", "open"), 200)


def waiting(store: C.CardStore, person: str) -> Dict[str, int]:
    return {"cards": len(_pool(store, person)), "rules": len(store.rule_candidates(person, 50)), "audit": len(store.audit_open(person))}


def left(store: C.CardStore, person: str, sess: Dict[str, Any]) -> int:
    asked = set(_asked(sess))
    n = sum(1 for c in _pool(store, person) if c["id"] not in asked) + sum(1 for r in store.rule_candidates(person, 50) if _rule_id(r) not in asked)
    return n + sum(1 for a in store.audit_open(person) if a["id"] not in asked)


def _rule_id(cand: Dict[str, Any]) -> str:
    return "r:" + "|".join(str(cand[k]) for k in ("domain", "doc_type", "correspondent_key", "space", "folder"))


def next_step(store: C.CardStore, ctx: PR.Context, person: str, sess: Dict[str, Any], now: Optional[float] = None, lang: str = "en") -> Dict[str, Any]:
    """The step to show now, or the closure. Never more than one step."""
    t0 = float(now if now is not None else time.time())
    base = {"session": sess["id"], "deadline": sess["deadline"], "seconds_left": max(0, int(sess["deadline"] - t0))}
    if sess["state"] != "open" or t0 >= sess["deadline"]:
        n = left(store, person, sess)
        return {**base, "closed": True, "message": t("filing_session_closure", lang, left=n) if n else t("filing_session_done", lang), "left": n}
    asked = set(_asked(sess))
    cards = [c for c in _pool(store, person) if c["id"] not in asked]
    # groups: the same sender domain, type and destination, at least two of them; everything else is a single
    keyed: Dict[tuple, List[Dict[str, Any]]] = {}
    for c in cards:
        if "sensitive_shared" in c["must_ask"]:
            continue                                  # a document that needs the shared-space warning is never part of a group: it is one step, with its warning
        keyed.setdefault((c["domain"], c["doc_type"], c["payload"]["folder"]["uid"]), []).append(c)
    in_group = {c["id"] for k, v in keyed.items() if k[0] and k[1] and len(v) >= GROUP_MIN for c in v}
    singles = [c for c in cards if c["id"] not in in_group]
    done_singles = sum(1 for a in asked if not a.startswith(("g:", "r:", "a:", "b:")))
    if singles and done_singles < MAX_SINGLES:
        return {**base, "kind": "card", "id": singles[0]["id"], "items": [_card_item(singles[0])], "folder": singles[0]["payload"]["folder"]["path"],
                "reason": singles[0]["payload"]["reason"], "warning": singles[0]["payload"]["warning"], "default": "keep" if singles[0]["payload"]["warning"] else "folder"}
    for k, v in keyed.items():
        if k[0] and k[1] and len(v) >= GROUP_MIN:
            members = sorted(v, key=lambda c: c["ts"])[:BATCH_MAX]
            gid = group_id(members)
            if gid not in asked:
                return {**base, "kind": "group", "id": gid, "items": [_card_item(c) for c in members], "folder": members[0]["payload"]["folder"]["path"],
                        "domain": k[0], "doc_type": k[1]}
    rules_done = sum(1 for a in asked if a.startswith("r:"))
    if rules_done < MAX_RULES:
        for cand in store.rule_candidates(person, MAX_RULES):
            if _rule_id(cand) in asked:
                continue
            fo = ctx.folder(cand["space"], cand["folder"])
            if fo is None:
                store.close_candidate(person, cand, "gone")
                continue
            return {**base, "kind": "rule", "id": _rule_id(cand), "domain": cand["domain"], "doc_type": cand["doc_type"], "correspondent": cand["correspondent"],
                    "space": cand["space"], "folder": list(fo.path)}
    audit = [a for a in store.audit_open(person) if a["id"] not in asked]
    if audit and not any(a.startswith("a:") for a in asked):
        return {**base, "kind": "audit", "id": "a:" + audit[0]["id"], "items": [_audit_item(a) for a in audit]}
    if not any(a.startswith("b:") for a in asked):                    # the import backlog: at most ONE folder-level group a session, never in the digest
        bstep = BL.next_group(BL.Backlog(log=store.log), ctx, person, asked)
        if bstep is not None:
            return {**base, **bstep}
    n = left(store, person, sess)
    return {**base, "closed": True, "message": t("filing_session_closure", lang, left=n) if n else t("filing_session_done", lang), "left": n}


def _card_item(c: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": c["id"], "name": c["payload"]["name"], "fp": item_fp(c), "needs_anyway": "sensitive_shared" in c["must_ask"]}


def _audit_item(a: Dict[str, Any]) -> Dict[str, Any]:
    p = a["payload"]
    return {"id": a["id"], "kind": a["kind"], "space": a["space"], "path": p.get("path"), "to": p.get("to"), "fp": a["fp"], "actionable": a["kind"] in ("move", "rename")}


@dataclass
class Outcome:
    done: int = 0
    refused: int = 0
    detail: str = ""


async def answer(store: C.CardStore, ctx: PR.Context, ex: X.Executor, person: str, sess: Dict[str, Any], step_id: str, action: str,
                 fps: Optional[Dict[str, str]] = None, *, now: Optional[float] = None, rule_writer: Any = None, anyway: bool = False) -> Outcome:
    """`yes` does what the step says, for the listed items whose fingerprint still matches; `no` / `skip` change nothing (the step is not asked
    again this session); `stop` ends the session. A rule needs `rule_writer` (the space OWNER's write of the policy)."""
    out = Outcome()
    t0 = float(now if now is not None else time.time())
    if action == "stop":
        stop(store, person, sess["id"])
        return out
    if sess["state"] != "open" or t0 >= sess["deadline"]:
        out.detail = "closed"
        return out
    if action in ("no", "skip"):
        if step_id.startswith("g:"):
            _mark(store, sess, step_id)
        elif step_id.startswith("r:"):
            if action == "no":
                cand = _find_rule(store, person, step_id)
                if cand:
                    store.close_candidate(person, cand, "habit")             # «No» keeps it as a habit: nothing is written anywhere
            _mark(store, sess, step_id)
        elif step_id.startswith("b:"):
            bs = BL.parse_step(step_id)
            if action == "no" and bs:
                BL.Backlog(log=store.log).set_state(person, bs[0], bs[1], "declined")        # a no closes the folder for good: it is not asked again
            _mark(store, sess, step_id)
        elif step_id.startswith("a:"):
            for a in store.audit_open(person):
                if action == "no":
                    store.audit_set(person, a["id"], "declined")
            _mark(store, sess, step_id)
        else:
            _mark(store, sess, step_id)
        return out
    if action != "yes":
        out.detail = "bad_action"
        return out
    fps = fps or {}
    if step_id.startswith("r:"):
        cand = _find_rule(store, person, step_id)
        if cand is None or rule_writer is None:
            out.detail = "no_rule"
            return out
        fo = ctx.folder(cand["space"], cand["folder"])
        if fo is None:
            out.detail = "folder_gone"
            return out
        await rule_writer(cand, person)
        store.close_candidate(person, cand, "written")
        _mark(store, sess, step_id)
        out.done = 1
        return out
    if step_id.startswith("b:"):
        return await _answer_backlog(store, ctx, ex, person, sess, step_id, fps, out)
    if step_id.startswith("a:"):
        for a in store.audit_open(person):
            if a["kind"] not in ("move", "rename"):
                store.audit_set(person, a["id"], "seen")
                continue
            if fps.get(a["id"]) != a["fp"]:
                out.refused += 1                                             # no fingerprint or a changed one: never done
                continue
            res = await _apply_audit(ex, ctx, a)
            store.audit_set(person, a["id"], "done" if res.ok else "failed")
            out.done += int(res.ok)
            out.refused += int(not res.ok)
        _mark(store, sess, step_id)
        return out
    cards = [c for c in _pool(store, person) if c["id"] == step_id] if not step_id.startswith("g:") else \
        [c for c in _pool(store, person) if fps.get(c["id"]) is not None]
    for c in cards:
        if fps.get(c["id"]) != item_fp(c):
            out.refused += 1
            continue
        r = await PR.answer(c, "approve", ctx, ex, store, anyway=anyway, now=t0)
        if r.code == "sensitive_shared":
            out.detail = "sensitive_shared"                            # the step carried the warning: a «yes» without `anyway` moves nothing
        out.done += int(r.ok)
        out.refused += int(not r.ok)
    _mark(store, sess, step_id)
    return out


async def _answer_backlog(store: C.CardStore, ctx: PR.Context, ex: X.Executor, person: str, sess: Dict[str, Any], step_id: str,
                          fps: Dict[str, str], out: "Outcome") -> "Outcome":
    """«Yes» on the folder-level group: the folder moves where the step said, only if the fingerprint the client echoes is still the one of today's proposal."""
    from . import decide as D
    bl = BL.Backlog(log=store.log)
    bs = BL.parse_step(step_id)
    row = bl.get(person, bs[0], bs[1]) if bs else None
    dec = BL.propose_folder(ctx, row) if row else None
    if row is None or dec is None or dec.folder is None:
        out.detail = "folder_gone"
        _mark(store, sess, step_id)
        return out
    if fps.get(row["item_uid"]) != BL.fp_of(row["item_uid"], dec.folder.uid, row["name"]):
        out.refused += 1                                                  # the proposal changed since the client drew it: nothing is moved
        return out
    item = D.Item(source="import_backlog", name=row["name"], space_from=row["space"], uid=row["item_uid"], doc_type="folder")
    res = await ex.file_item(D.Decision("ask", dec.folder, 1.0, ["backlog"], "", [], "ask", [], []), item, approved=True, source_ref=step_id[:80])
    bl.set_state(person, row["space"], row["item_uid"], "done" if res.ok else "gone" if res.code == "gone" else "open")
    out.done += int(res.ok)
    out.refused += int(not res.ok)
    out.detail = "" if res.ok else res.code
    _mark(store, sess, step_id)
    return out


def _find_rule(store: C.CardStore, person: str, step_id: str) -> Optional[Dict[str, Any]]:
    return next((c for c in store.rule_candidates(person, 50) if _rule_id(c) == step_id), None)


async def _apply_audit(ex: X.Executor, ctx: PR.Context, a: Dict[str, Any]) -> X.Result:
    p = a["payload"]
    if a["kind"] == "rename":
        return await ex.rename_item(a["space"], a["item_uid"], str(p["to"]), approved=True, source="audit")
    fo = ctx.folder(a["space"], str(p.get("to_uid") or ""))
    if fo is None:
        return X.Result(False, "folder_gone")
    from . import decide as D
    dec = D.Decision("ask", fo, 1.0, ["audit"], "", [], "ask", [], [])
    return await ex.file_item(dec, D.Item(source="audit", name=str((p.get("path") or [""])[-1]), space_from=a["space"], uid=a["item_uid"]), approved=True)


def learned_rule(cand: Dict[str, Any], person: str, folder_uid: str, today: str, existing: Sequence[str]) -> Dict[str, Any]:
    """The rule that a «yes» writes into the space policy: `origin: learned`, approved by the person, from the features the corrections shared."""
    when: Dict[str, Any] = {"doc_type": [cand["doc_type"]]}
    if cand["domain"]:
        when["sender_domain"] = [cand["domain"]]
    elif cand.get("correspondent"):
        when["correspondent"] = [cand["correspondent"]]
    n = 1
    while f"learned-{n}" in existing:
        n += 1
    return {"id": f"learned-{n}", "when": when, "then": {"folder": folder_uid}, "origin": "learned", "approved_by": person, "since": today}
