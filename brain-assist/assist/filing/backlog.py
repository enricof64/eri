# SPDX-License-Identifier: MPL-2.0
"""The `import_backlog` lane (SPEC §999.3, §999.10): what a big import leaves in `To sort`.

When more than `FILING_BURST` new files show up in one inbox at once, that is an import, not documents arriving. The watcher MARKS them here (ids
only, the name sealed with the move log's key) and leaves them alone: no card, no push, nothing in the digest, and the daily card limit is not touched.
The mark is STICKY: as the import drains and fewer than `FILING_BURST` remain, they are not suddenly turned into cards.

The weekly session takes **at most one folder-level group** from the lane each time: «the folder `Misc 2019` -> Archive / Misc?». A folder that arrived with
its contents is one decision, not a hundred. Only folders get a proposal (code, layer 1, inside the folder's own space, never the model); loose files
stay where they are and the weekly audit looks at them at its own pace. The person's yes moves the folder with the ordinary executor (undoable, logged);
a no closes it for good.

Its own tiny SQLite file beside the move log (WAL, 0600), so the cards' pool, the session's singles and the weekly offer's counts never see it.
"""
from __future__ import annotations

import os
import sqlite3
import time
from typing import Any, Dict, Iterable, List, Optional, Set

from ..approval_batch import fingerprint as _fp
from . import decide as D
from .log import FilingLog, log_dir

_SCHEMA = """
CREATE TABLE IF NOT EXISTS backlog (
  person TEXT NOT NULL, space TEXT NOT NULL, item_uid TEXT NOT NULL, ts INTEGER NOT NULL, is_dir INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT 'open', name BLOB, PRIMARY KEY(person, space, item_uid));
"""
STATES = ("open", "done", "declined", "gone")
MIN_SCORE = 0.2          # two words of a folder's purpose found in the dropped folder's name (decide: 0.4 x hits / min(words, 4))


def fp_of(uid: str, folder_uid: str, name: str) -> str:
    """What the yes will do, frozen: this folder into that folder. The client echoes it back."""
    return _fp("filing_backlog", "move", uid, folder_uid, name)


class Backlog:
    def __init__(self, directory: Optional[str] = None, log: Optional[FilingLog] = None):
        self.dir = directory or log_dir()
        self.path = os.path.join(self.dir, "filing_backlog.sqlite")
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

    def mark(self, person: str, space: str, entries: Iterable[Dict[str, Any]], now: Optional[float] = None) -> int:
        """Mark entries `{id, name, is_dir}` as backlog. Already marked ones are left as they are (a decided one never comes back)."""
        t = int(now if now is not None else time.time())
        n = 0
        c = self._c()
        try:
            for e in entries:
                uid = str(e.get("id") or "")
                if not uid:
                    continue
                cur = c.execute("INSERT OR IGNORE INTO backlog(person,space,item_uid,ts,is_dir,name) VALUES (?,?,?,?,?,?)",
                                (person, space, uid, t, int(bool(e.get("is_dir"))), self.log.seal(person, f"bl:{space}:{uid}", str(e.get("name") or "")[:200])))
                n += cur.rowcount
            c.commit()
        finally:
            c.close()
        return n

    def marked(self, person: str, space: str) -> Set[str]:
        """Every uid ever marked in this space (any state): the watcher never looks at them again."""
        if not os.path.exists(self.path):
            return set()
        c = self._c()
        try:
            return {r[0] for r in c.execute("SELECT item_uid FROM backlog WHERE person=? AND space=?", (person, space))}
        finally:
            c.close()

    def counts(self, person: str) -> Dict[str, int]:
        if not os.path.exists(self.path):
            return {}
        c = self._c()
        try:
            return {r[0]: r[1] for r in c.execute("SELECT state, COUNT(*) FROM backlog WHERE person=? GROUP BY state", (person,))}
        finally:
            c.close()

    def open_dirs(self, person: str, limit: int = 20) -> List[Dict[str, Any]]:
        if not os.path.exists(self.path):
            return []
        c = self._c()
        try:
            rows = c.execute("SELECT * FROM backlog WHERE person=? AND state='open' AND is_dir=1 ORDER BY ts, item_uid LIMIT ?", (person, int(limit))).fetchall()
        finally:
            c.close()
        out = []
        for r in rows:
            d = dict(r)
            d["name"] = self.log.unseal(person, f"bl:{r['space']}:{r['item_uid']}", r["name"]) or ""
            out.append(d)
        return out

    def get(self, person: str, space: str, uid: str) -> Optional[Dict[str, Any]]:
        return next((d for d in self.open_dirs(person, 500) if d["space"] == space and d["item_uid"] == uid), None)

    def set_state(self, person: str, space: str, uid: str, state: str) -> None:
        if state not in STATES:
            raise ValueError("state")
        c = self._c()
        try:
            c.execute("UPDATE backlog SET state=? WHERE person=? AND space=? AND item_uid=?", (state, person, space, uid))
            c.commit()
        finally:
            c.close()


def step_id(space: str, uid: str) -> str:
    return f"b:{space}:{uid}"


def parse_step(sid: str) -> Optional[tuple]:
    if not sid.startswith("b:"):
        return None
    space, _, uid = sid[2:].partition(":")
    return (space, uid) if space and uid else None


def propose_folder(ctx: Any, row: Dict[str, Any]) -> Optional[D.Decision]:
    """Layer 1 only, inside the folder's own space. None when nothing points clearly to one folder (the folder then stays, and is asked again later)."""
    item = D.Item(source="import_backlog", name=row["name"], space_from=row["space"], uid=row["item_uid"], doc_type="folder")
    dec = D.decide(item, ctx.person, ctx.spaces, ctx.settings, habits=ctx.habits, samples=ctx.samples, shadow_spaces=ctx.shadow, used_folders=ctx.used,
                   only_space=row["space"])
    if not dec.suggestions or dec.blocked_shared or "rule_conflict" in dec.must_ask:
        return None
    top = dec.suggestions[0]
    # a person's yes is the authority here, so the bar is lower than for a card (0.55), but a folder name that shares ONE word with a purpose proves nothing
    if top.score < MIN_SCORE or not top.folder.uid or top.folder.uid == ctx.inbox.get(row["space"]) or top.folder.uid.lower() == row["item_uid"].lower():
        return None
    from dataclasses import replace
    return replace(dec, kind="ask", folder=top.folder, confidence=top.score)


def next_group(bl: Backlog, ctx: Any, person: str, asked: Set[str]) -> Optional[Dict[str, Any]]:
    """The one backlog step of a session, or None."""
    for row in bl.open_dirs(person, 20):
        sid = step_id(row["space"], row["item_uid"])
        if sid in asked:
            continue
        dec = propose_folder(ctx, row)
        if dec is None:
            continue
        f = dec.folder
        return {"kind": "backlog", "id": sid, "items": [{"id": row["item_uid"], "name": row["name"], "fp": fp_of(row["item_uid"], f.uid, row["name"]),
                                                          "needs_anyway": False}],
                "space": row["space"], "folder": list(f.path), "reason": dec.reason}
    return None
