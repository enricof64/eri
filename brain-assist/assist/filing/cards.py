# SPDX-License-Identifier: MPL-2.0
"""Decision cards of the filing assistant (SPEC §999.5): one item, one question, one tap.

A card is what the person sees when the filer is not sure (or the mode is `ask`): the file's name, ONE proposed folder, a reason line
composed by code, the shared-space warning when there is one, and three buttons: «yes, there», «another place», «later». Nothing is
filed until the person answers; an unanswered card changes nothing (the file stays in `To sort`).

Stored in `filing_cards.sqlite` beside the move log (same directory, WAL, mode 0600). What is in clear: ids, states, evidence codes, scores
and the sender's DOMAIN and the pipeline's `doc_type` (the same non-content features the move log keeps for habits), and a HASH of the
correspondent. What is SEALED (the log's key): the file's name, every folder path, the reason, the warning and the correspondent's name. No document text is ever stored.

The same table is the SHADOW record of SPEC §999.11: when the deterministic layers alone would have filed the item by themselves
(`auto_*` columns), the person's answer says whether they agree. The evaluation gate counts those.

A correction (another folder chosen on the card) zeroes the habit that pointed to the wrong folder and counts toward a RULE CANDIDATE:
after two corrections pointing the same way, or at once when the person says «always», the candidate becomes one question of the weekly
session. Nothing is promoted silently.
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
from typing import Any, Dict, List, Optional, Sequence

from . import decide as D
from .log import DAY, FilingLog, log_dir

STATES = ("open", "later", "approved", "kept", "failed", "expired")
CARD_TTL_DAYS = 60
CANDIDATE_AFTER = 2

_SCHEMA = """
CREATE TABLE IF NOT EXISTS card (
  id TEXT PRIMARY KEY, person TEXT NOT NULL, ts INTEGER NOT NULL, day TEXT NOT NULL, state TEXT NOT NULL, source TEXT NOT NULL,
  source_ref TEXT NOT NULL DEFAULT '', item_uid TEXT NOT NULL DEFAULT '', space_from TEXT, content_hash TEXT NOT NULL DEFAULT '',
  nonce TEXT NOT NULL, domain TEXT NOT NULL DEFAULT '', doc_type TEXT NOT NULL DEFAULT '', correspondent_key TEXT NOT NULL DEFAULT '', born_open INTEGER NOT NULL DEFAULT 0,
  confidence REAL NOT NULL DEFAULT 0, evidence TEXT NOT NULL DEFAULT '[]', must_ask TEXT NOT NULL DEFAULT '[]', sensitive TEXT NOT NULL DEFAULT '[]',
  space_to TEXT, folder_to TEXT, auto_space TEXT, auto_folder TEXT,
  answered_ts INTEGER, chosen_space TEXT, chosen_folder TEXT, log_id TEXT, payload BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS card_person_state ON card(person, state, ts);
CREATE INDEX IF NOT EXISTS card_person_day ON card(person, day);
CREATE TABLE IF NOT EXISTS kv (person TEXT NOT NULL, k TEXT NOT NULL, v TEXT NOT NULL, PRIMARY KEY(person, k));
CREATE TABLE IF NOT EXISTS session (
  id TEXT PRIMARY KEY, person TEXT NOT NULL, ts INTEGER NOT NULL, deadline INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'open', asked TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS audit_item (
  id TEXT PRIMARY KEY, person TEXT NOT NULL, ts INTEGER NOT NULL, week TEXT NOT NULL, kind TEXT NOT NULL, space TEXT NOT NULL, item_uid TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT 'open', fp TEXT NOT NULL DEFAULT '', payload BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS audit_person_state ON audit_item(person, state, week);
CREATE TABLE IF NOT EXISTS candidate (
  person TEXT NOT NULL, domain TEXT NOT NULL, doc_type TEXT NOT NULL, correspondent_key TEXT NOT NULL, space TEXT NOT NULL, folder TEXT NOT NULL,
  n INTEGER NOT NULL DEFAULT 0, always INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL DEFAULT 'counting', ts INTEGER NOT NULL, correspondent BLOB,
  PRIMARY KEY(person, domain, doc_type, correspondent_key, space, folder));
"""


def day_of(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts))


class CardStore:
    def __init__(self, directory: Optional[str] = None, log: Optional[FilingLog] = None):
        self.dir = directory or log_dir()
        self.path = os.path.join(self.dir, "filing_cards.sqlite")
        self.log = log or FilingLog(self.dir)

    def _c(self) -> sqlite3.Connection:
        os.makedirs(self.dir, mode=0o700, exist_ok=True)
        new = not os.path.exists(self.path)
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        if new:
            os.chmod(self.path, 0o600)
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(_SCHEMA)
        return c

    # ── creating ────────────────────────────────────────────────────────────
    def create(self, person: str, item: D.Item, dec: D.Decision, *, max_per_day: int = 3, auto: Optional[D.Folder] = None,
               now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """The card for one decision, or None when an open card for the same item exists. Beyond `max_per_day` new cards a day the card is
        created as `later`: it waits for the weekly session and never reaches the person's phone."""
        if dec.kind == "stay" or (dec.folder is None and not dec.blocked_shared):
            return None
        t = float(now if now is not None else time.time())
        top = dec.folder or dec.blocked_shared[0].folder
        key = item.uid or item.name
        c = self._c()
        try:
            dup = c.execute("SELECT id FROM card WHERE person=? AND source=? AND item_uid=? AND state IN ('open','later')", (person, item.source, key)).fetchone()
            if dup:
                return None
            today = day_of(t)
            # the daily cap counts the cards that were OPENED today, not the ones still open: answering one does not open another the same day
            n_today = c.execute("SELECT COUNT(*) FROM card WHERE person=? AND day=? AND born_open=1", (person, today)).fetchone()[0]
            state = "open" if n_today < max_per_day else "later"
            cid = secrets.token_urlsafe(12)
            corr = D.fold(item.correspondent)[:80]
            payload = {"name": item.name, "reason": dec.reason, "warning": dec.warning, "mime": item.mime, "correspondent": corr,
                       "folder": _folder_json(top), "suggestions": [_scored_json(s) for s in dec.suggestions],
                       "blocked": [_scored_json(s) for s in dec.blocked_shared]}
            c.execute("INSERT INTO card(id,person,ts,day,state,source,source_ref,item_uid,space_from,content_hash,nonce,domain,doc_type,correspondent_key,"
                      "confidence,evidence,must_ask,sensitive,space_to,folder_to,auto_space,auto_folder,payload,born_open) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (cid, person, int(t), today, state, item.source, item.uid if item.source == "mail_attachment" else "", key, item.space_from,
                       item.content_hash, secrets.token_urlsafe(12), item.domain, item.doc_type, _hash(corr), float(dec.confidence),
                       json.dumps(dec.evidence), json.dumps(dec.must_ask), json.dumps(dec.sensitive), top.space, top.uid,
                       auto.space if auto else None, auto.uid if auto else None, self.log.seal(person, cid, json.dumps(payload)), int(state == "open")))
            c.commit()
        finally:
            c.close()
        return self.get(person, cid)

    # ── reading ─────────────────────────────────────────────────────────────
    def _row(self, person: str, r: sqlite3.Row) -> Dict[str, Any]:
        d = dict(r)
        d["payload"] = json.loads(self.log.unseal(person, r["id"], r["payload"]) or "{}")
        for k in ("evidence", "must_ask", "sensitive"):
            d[k] = json.loads(d[k])
        return d

    def get(self, person: str, cid: str) -> Optional[Dict[str, Any]]:
        if not os.path.exists(self.path):
            return None
        c = self._c()
        try:
            r = c.execute("SELECT * FROM card WHERE id=? AND person=?", (cid, person)).fetchone()
            return self._row(person, r) if r else None
        finally:
            c.close()

    def list(self, person: str, states: Sequence[str] = ("open",), limit: int = 20) -> List[Dict[str, Any]]:
        if not os.path.exists(self.path):
            return []
        c = self._c()
        try:
            q = ",".join("?" * len(states))
            return [self._row(person, r) for r in c.execute(f"SELECT * FROM card WHERE person=? AND state IN ({q}) ORDER BY ts LIMIT ?",
                                                              (person, *states, int(limit)))]
        finally:
            c.close()

    def counts(self, person: str) -> Dict[str, int]:
        if not os.path.exists(self.path):
            return {}
        c = self._c()
        try:
            return {r[0]: r[1] for r in c.execute("SELECT state, COUNT(*) FROM card WHERE person=? GROUP BY state", (person,))}
        finally:
            c.close()

    # ── answering ───────────────────────────────────────────────────────────
    def set_state(self, person: str, cid: str, state: str, *, chosen_space: Optional[str] = None, chosen_folder: Optional[str] = None,
                  log_id: Optional[str] = None, now: Optional[float] = None) -> None:
        if state not in STATES:
            raise ValueError("state")
        c = self._c()
        try:
            c.execute("UPDATE card SET state=?, answered_ts=?, chosen_space=COALESCE(?,chosen_space), chosen_folder=COALESCE(?,chosen_folder), "
                      "log_id=COALESCE(?,log_id) WHERE id=? AND person=?",
                      (state, int(now if now is not None else time.time()), chosen_space, chosen_folder, log_id, cid, person))
            c.commit()
        finally:
            c.close()

    def expire(self, person: str, now: Optional[float] = None) -> int:
        t = int(now if now is not None else time.time())
        c = self._c()
        try:
            n = c.execute("UPDATE card SET state='expired' WHERE person=? AND state IN ('open','later') AND ts<?", (person, t - CARD_TTL_DAYS * DAY)).rowcount
            c.commit()
            return n
        finally:
            c.close()

    # ── shadow: the data of the evaluation gate (SPEC §999.11) ──────────────
    def shadow(self, person: str, space: str, since: Optional[float] = None) -> Dict[str, Any]:
        """`{decisions, agreed}` for one space: cards where the deterministic layers would have filed by themselves and the person answered
        «yes» (agreed, same folder) or chose another place (disagreed). `later` and unanswered cards say nothing and are not counted."""
        if not os.path.exists(self.path):
            return {"decisions": 0, "agreed": 0, "first": None}
        c = self._c()
        try:
            q = ("SELECT auto_folder, chosen_folder, ts FROM card WHERE person=? AND auto_space=? AND state='approved' "
                 "AND chosen_folder IS NOT NULL AND answered_ts>=?")
            rows = c.execute(q, (person, space, int(since or 0))).fetchall()
        finally:
            c.close()
        return {"decisions": len(rows), "agreed": sum(1 for r in rows if r[0] == r[1]), "first": min((r[2] for r in rows), default=None)}

    # ── the weekly audit's batch (SPEC §999.8) ──────────────────────────────
    def audit_add(self, person: str, week: str, items: Sequence[Dict[str, Any]], now: Optional[float] = None) -> int:
        """At most ONE batch a week: nothing is added for a week that already has one. Names and paths are sealed."""
        t = int(now if now is not None else time.time())
        c = self._c()
        try:
            if c.execute("SELECT 1 FROM audit_item WHERE person=? AND week=? LIMIT 1", (person, week)).fetchone():
                return 0
            for it in items:
                aid = secrets.token_urlsafe(10)
                c.execute("INSERT INTO audit_item(id,person,ts,week,kind,space,item_uid,fp,payload) VALUES (?,?,?,?,?,?,?,?,?)",
                          (aid, person, t, week, it["kind"], it["space"], it.get("item_uid", ""), it.get("fp", ""), self.log.seal(person, aid, json.dumps(it["payload"]))))
            c.commit()
            return len(items)
        finally:
            c.close()

    def _audit_row(self, person: str, r: sqlite3.Row) -> Dict[str, Any]:
        d = dict(r)
        d["payload"] = json.loads(self.log.unseal(person, r["id"], r["payload"]) or "{}")
        return d

    def audit_open(self, person: str, limit: int = 50) -> List[Dict[str, Any]]:
        if not os.path.exists(self.path):
            return []
        c = self._c()
        try:
            return [self._audit_row(person, r) for r in c.execute("SELECT * FROM audit_item WHERE person=? AND state='open' ORDER BY ts, id LIMIT ?", (person, int(limit)))]
        finally:
            c.close()

    def audit_get(self, person: str, aid: str) -> Optional[Dict[str, Any]]:
        if not os.path.exists(self.path):
            return None
        c = self._c()
        try:
            r = c.execute("SELECT * FROM audit_item WHERE id=? AND person=?", (aid, person)).fetchone()
            return self._audit_row(person, r) if r else None
        finally:
            c.close()

    def audit_set(self, person: str, aid: str, state: str) -> None:
        c = self._c()
        try:
            c.execute("UPDATE audit_item SET state=? WHERE id=? AND person=?", (state, aid, person))
            c.commit()
        finally:
            c.close()

    # ── small per-person state (one digest a day, one session offer a week…) ──
    def kv_get(self, person: str, key: str) -> Optional[str]:
        if not os.path.exists(self.path):
            return None
        c = self._c()
        try:
            r = c.execute("SELECT v FROM kv WHERE person=? AND k=?", (person, key)).fetchone()
            return r[0] if r else None
        finally:
            c.close()

    def kv_set(self, person: str, key: str, value: str) -> None:
        c = self._c()
        try:
            c.execute("INSERT INTO kv(person,k,v) VALUES (?,?,?) ON CONFLICT(person,k) DO UPDATE SET v=?", (person, key, value, value))
            c.commit()
        finally:
            c.close()

    # ── corrections and rule candidates ─────────────────────────────────────
    def note_correction(self, person: str, card: Dict[str, Any], space: str, folder: str, *, always: bool = False,
                        now: Optional[float] = None) -> None:
        """The person chose `folder` where ERI proposed another: count it toward a rule candidate for (sender domain, doc_type, correspondent)."""
        if not (card["domain"] or card["correspondent_key"]) or not card["doc_type"]:
            return
        t = int(now if now is not None else time.time())
        corr = str(card["payload"].get("correspondent") or "")
        c = self._c()
        try:
            c.execute("INSERT INTO candidate(person,domain,doc_type,correspondent_key,space,folder,n,always,ts,correspondent) VALUES (?,?,?,?,?,?,1,?,?,?) "
                      "ON CONFLICT(person,domain,doc_type,correspondent_key,space,folder) DO UPDATE SET n=n+1, always=MAX(always,?), ts=?",
                      (person, card["domain"], card["doc_type"], card["correspondent_key"], space, folder, int(always), t,
                       self.log.seal(person, "cand:" + card["correspondent_key"], corr) if corr else None, int(always), t))
            c.commit()
        finally:
            c.close()

    def rule_candidates(self, person: str, limit: int = 2) -> List[Dict[str, Any]]:
        """At most `limit` candidates ready to be ASKED in the weekly session: two corrections the same way, or an explicit «always»."""
        if not os.path.exists(self.path):
            return []
        c = self._c()
        try:
            rows = c.execute("SELECT * FROM candidate WHERE person=? AND state='counting' AND (n>=? OR always=1) ORDER BY always DESC, n DESC, ts LIMIT ?",
                             (person, CANDIDATE_AFTER, int(limit))).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["correspondent"] = (self.log.unseal(person, "cand:" + d["correspondent_key"], d.pop("correspondent")) or "") if r["correspondent"] else ""
                out.append(d)
            return out
        finally:
            c.close()

    def close_candidate(self, person: str, cand: Dict[str, Any], state: str) -> None:
        c = self._c()
        try:
            c.execute("UPDATE candidate SET state=? WHERE person=? AND domain=? AND doc_type=? AND correspondent_key=? AND space=? AND folder=?",
                      (state, person, cand["domain"], cand["doc_type"], cand["correspondent_key"], cand["space"], cand["folder"]))
            c.commit()
        finally:
            c.close()


def _hash(name: str) -> str:
    """The correspondent as a key that can be compared and counted without its name being stored in clear."""
    import hashlib
    return hashlib.sha256(b"eri-filing/correspondent\0" + name.encode()).hexdigest()[:24] if name else ""


def _folder_json(f: D.Folder) -> Dict[str, Any]:
    return {"space": f.space, "uid": f.uid, "path": list(f.path), "role": f.role, "key": f.key, "sensitive": f.sensitive, "nobrain": f.nobrain,
            "planned": f.planned}


def _scored_json(s: D.Scored) -> Dict[str, Any]:
    return {**_folder_json(s.folder), "score": s.score}


def folder_of(j: Dict[str, Any]) -> D.Folder:
    return D.Folder(j["space"], j.get("uid", ""), tuple(j["path"]), j.get("role", "bucket"), j.get("key", ""), "", j.get("sensitive", ""),
                    bool(j.get("nobrain")), bool(j.get("planned")))


def view(card: Dict[str, Any], *, locale: str = "en") -> Dict[str, Any]:
    """What the clients get: names and paths resolved from the sealed payload, ids and the nonce for the answer. No document text."""
    p = card["payload"]
    warn = bool(card["must_ask"]) and "sensitive_shared" in card["must_ask"]
    folder = p["folder"]
    out = {"id": card["id"], "nonce": card["nonce"], "state": card["state"], "source": card["source"], "name": p["name"], "created": card["ts"],
           "folder": {"space": folder["space"], "uid": folder["uid"], "path": folder["path"]}, "reason": p["reason"], "warning": p["warning"],
           "confidence": card["confidence"], "sensitive": card["sensitive"], "must_ask": card["must_ask"],
           "others": [{"space": s["space"], "uid": s["uid"], "path": s["path"]} for s in p["suggestions"] if s["uid"] != folder["uid"]][:2],
           # on a shared-space warning the default button keeps the file where it is
           "default": "keep" if warn and card.get("space_from") else "folder"}
    if warn:
        out["anyway"] = [{"space": s["space"], "uid": s["uid"], "path": s["path"]} for s in p["blocked"]][:5]
    return out
