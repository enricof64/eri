# SPDX-License-Identifier: AGPL-3.0-only
"""Which Monica fact notes brain-assist wrote, which the owner deleted
(tombstones: never written again) and which the owner edited (`manual`: never
overwritten). History DB, migration 17. Holds ids and a body hash, never text.
SPEC §190.4."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional


def _st():
    from .history import service as svc
    return svc.store()


def _k(user_id: str, contact_id: Any) -> tuple:
    return (str(user_id).strip().lower(), str(contact_id))


def get(user_id: str, contact_id: Any, fact_id: str) -> Optional[Dict[str, Any]]:
    u, c = _k(user_id, contact_id)
    return _st().one("SELECT * FROM crm_fact_state WHERE user_id=? AND contact_id=? AND fact_id=?", (u, c, fact_id))


def by_note(user_id: str, note_id: int) -> Optional[Dict[str, Any]]:
    return _st().one("SELECT * FROM crm_fact_state WHERE user_id=? AND note_id=?",
                     (str(user_id).strip().lower(), int(note_id)))


def for_contact(user_id: str, contact_id: Any) -> List[Dict[str, Any]]:
    u, c = _k(user_id, contact_id)
    return _st().execute("SELECT * FROM crm_fact_state WHERE user_id=? AND contact_id=?", (u, c))


def is_tombstoned(user_id: str, contact_id: Any, fact_id: str) -> bool:
    r = get(user_id, contact_id, fact_id)
    return bool(r) and r["state"] == "tombstone"


def record(user_id: str, contact_id: Any, fact_id: str, note_id: Optional[int], state: str,
           body_hash: str = "") -> None:
    u, c = _k(user_id, contact_id)
    now = time.time()
    _st().execute(
        "INSERT INTO crm_fact_state(user_id, contact_id, fact_id, note_id, state, body_hash, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(user_id, contact_id, fact_id) DO UPDATE SET "
        "note_id=excluded.note_id, state=excluded.state, body_hash=excluded.body_hash, updated_at=excluded.updated_at",
        (u, c, fact_id, note_id, state, body_hash, now, now))


def tombstone(user_id: str, contact_id: Any, fact_id: str) -> None:
    record(user_id, contact_id, fact_id, None, "tombstone")
