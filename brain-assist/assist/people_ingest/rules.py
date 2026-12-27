# SPDX-License-Identifier: MPL-2.0
"""Pure rules of the ingest: hashes, masked labels, day counts. No I/O, no clock."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

SOURCES = ("messaging", "mail")
MAX_RECIPIENTS = 3            # a mail to more people than this is a list, not a conversation with each of them
_ADDR = re.compile(r"[^\s@<>\",;:()]{1,64}@[^\s@<>\",;:()]{1,190}")


def key_hash(user_id: str, kind: str, value: str) -> str:
    """The stable, opaque id of an address for this person (a salt of the user keeps two people's hashes apart)."""
    return hashlib.sha256(f"{user_id}\x00{kind}\x00{value.strip().lower()}".encode()).hexdigest()[:24]


def address_of(raw: str) -> str:
    m = _ADDR.search(str(raw or ""))
    return m.group(0).lower() if m else ""


def mask(kind: str, value: str) -> str:
    """A label the person can recognise and a stranger cannot read: `d***@example.org`, `+15…111`."""
    v = str(value or "").strip()
    if kind == "email" and "@" in v:
        local, _, dom = v.partition("@")
        return f"{local[:1]}***@{dom}"
    d = re.sub(r"\D", "", v)
    return ("+" if v.startswith("+") else "") + (d[:2] + "…" + d[-3:] if len(d) > 6 else "…")


def day_of_ts(ts: float, ms: bool = False) -> str:
    return datetime.fromtimestamp(ts / 1000 if ms else ts, tz=timezone.utc).strftime("%Y-%m-%d")


def box_allowed(box: Any) -> bool:
    """Only a PERSONAL mailbox feeds the CRM. The mailbox `kind` (`personal` by default, `work`, `shared`; spec 941) is the work flag: a
    `work` or `shared` one is skipped, and so is a row that says `work: true`, the agent's own mailbox and an imported file archive.
    A mailbox added later without a kind is personal; flag it `work` and the next run leaves it out."""
    row = getattr(box, "row", None) or {}
    if getattr(box, "kind", "personal") != "personal" or row.get("work") is True:
        return False
    return not (getattr(box, "is_agent", False) or getattr(box, "is_file", False))


def mail_counts(rows: Iterable[Dict[str, Any]], own: Iterable[str]) -> List[Dict[str, Any]]:
    """`rows`: stored message items (`from`, `to`, `cc`, `date`, `triage`). Only messages the triage calls `people` count (no
    newsletters, no notifications). Counterparty = the sender of a received mail, the recipients of a sent one (at most
    `MAX_RECIPIENTS`). Returns `{email, day, n_in, n_out}` per address and day."""
    mine = {a.lower() for a in own if a}
    acc: Dict[Tuple[str, str], List[int]] = {}
    for r in rows:
        if (r.get("triage") or {}).get("label") != "people":
            continue
        day = str(r.get("date") or "")[:10]
        if len(day) != 10:
            continue
        frm = address_of((r.get("from") or {}).get("addr") or "")
        if frm in mine:
            others = [a for a in dict.fromkeys(address_of(x) for x in list(r.get("to") or []) + list(r.get("cc") or [])) if a and a not in mine]
            if not others or len(others) > MAX_RECIPIENTS:
                continue
            for a in others:
                acc.setdefault((a, day), [0, 0])[1] += 1
        elif frm:
            acc.setdefault((frm, day), [0, 0])[0] += 1
    return [{"email": a, "day": d, "n_in": v[0], "n_out": v[1]} for (a, d), v in sorted(acc.items())]


OVERLAP_DAYS = 2              # a run re-reads the last days before its cursor: late mail and late sync land, writes stay idempotent


def window_for(cursor: Optional[str], today: str, max_days: int) -> int:
    """Days to read back: all of `max_days` on the first run, else only what lies after the cursor plus a small overlap (never more
    than `max_days`, never fewer than the overlap). Pure."""
    if not cursor:
        return max_days
    try:
        gap = (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(cursor, "%Y-%m-%d")).days
    except ValueError:
        return max_days
    return max(OVERLAP_DAYS, min(max_days, gap + OVERLAP_DAYS))
