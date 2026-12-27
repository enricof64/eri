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


def mail_counts(rows: Iterable[Dict[str, Any]], own: Iterable[str], texts: Optional[Dict[Tuple[str, str], list]] = None) -> List[Dict[str, Any]]:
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
                _mail_text(texts, a, day, r, "out")
        elif frm:
            acc.setdefault((frm, day), [0, 0])[0] += 1
            _mail_text(texts, frm, day, r, "in")
    return [{"email": a, "day": d, "n_in": v[0], "n_out": v[1]} for (a, d), v in sorted(acc.items())]


def _mail_text(texts: Optional[Dict[Tuple[str, str], list]], addr: str, day: str, r: Dict[str, Any], direction: str) -> None:
    if texts is not None:
        add_text(texts, "e:" + addr, day, _mail_ts(r), direction, f"{r.get('subject') or ''} - {r.get('snippet') or ''}")


def _mail_ts(r: Dict[str, Any]) -> float:
    try:
        return datetime.fromisoformat(str(r.get("date") or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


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


# ── summaries of a day (roadmap C2, the `summaries` opt-in) ───────────────────────────────────────────────────────────

SUMMARY_MAX = 300             # characters kept per entry
TEXT_PER_MESSAGE = 280        # characters of one message (or of a mail's subject and preview) shown to the model
MAX_MESSAGES_PER_DAY = 80     # a longer day keeps its first and last messages
MAX_CHARS_PER_DAY = 6000      # what the model reads for one entry
FROZEN_DAYS = 2               # a day older than this is written once and then left alone

_S_EMAIL = re.compile(r"[^\s@<>]{1,64}@[^\s@<>]{1,190}")
_S_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
_S_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{2,4}){3,8}\b")
_S_DIGITS = re.compile(r"(?<![\d])\d(?:[\s.\-]?\d){8,}(?![\d])")
_S_DATE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/.]\d{1,2}[/.]\d{2,4})\b")
_S_QUOTES = str.maketrans({c: "" for c in '"«»“”„‟'})
_S_CTRL = re.compile(r"[\x00-\x1f\x7f]+")


def clean_summary(v: Any) -> str:
    """What may be stored of the model's answer: one line, no quotation marks (a summary does not quote), no address, link, IBAN-like
    or phone-like run of digits (dates stay), at most `SUMMARY_MAX` characters. The server applies the same rule again. Pure."""
    s = _S_CTRL.sub(" ", str(v or ""))
    s = _S_URL.sub("", s)
    s = _S_EMAIL.sub("", s)
    s = _S_IBAN.sub("", s)
    dates: List[str] = []
    s = _S_DATE.sub(lambda m: dates.append(m.group(0)) or f"\x00{len(dates) - 1}\x00", s)
    s = _S_DIGITS.sub("", s)
    s = re.sub(r"\x00(\d+)\x00", lambda m: dates[int(m.group(1))], s)
    s = " ".join(s.translate(_S_QUOTES).split())
    if s in ("-", "—", "none", "None", "NONE"):
        return ""
    return s[:SUMMARY_MAX].rstrip()


def add_text(texts: Dict[Tuple[str, str], List[Tuple[float, str, str]]], key: str, day: str, ts: float, direction: str, text: str) -> None:
    """Remember one message of the day IN MEMORY for the model (`direction`: `in` | `out`). Never stored, never logged."""
    t = " ".join(_S_CTRL.sub(" ", str(text or "")).split())[:TEXT_PER_MESSAGE]
    if t:
        texts.setdefault((key, day), []).append((float(ts), direction, t))


def render_entries(entries: List[Tuple[float, str, str]]) -> str:
    """The day as the model reads it: oldest first, one line per message (`Me:` / `Them:`), cut to the day's budget."""
    ordered = sorted(entries, key=lambda e: e[0])
    if len(ordered) > MAX_MESSAGES_PER_DAY:
        half = MAX_MESSAGES_PER_DAY // 2
        ordered = ordered[:half] + ordered[-half:]
    out, used = [], 0
    for _, d, t in ordered:
        line = ("Me: " if d == "out" else "Them: ") + t
        if used + len(line) > MAX_CHARS_PER_DAY:
            break
        out.append(line)
        used += len(line) + 1
    return "\n".join(out)


def inputs_hash(n_in: int, n_out: int, entries: List[Tuple[float, str, str]]) -> str:
    """Changes when the day's messages change (a new one, an edited one), so a summary is regenerated only then."""
    h = hashlib.sha256(f"{n_in}/{n_out}\x00".encode())
    for ts, d, t in sorted(entries, key=lambda e: (e[0], e[1], e[2])):
        h.update(f"{ts:.0f}\x00{d}\x00{t}\x01".encode())
    return h.hexdigest()[:24]


def should_summarize(rec: Optional[Dict[str, Any]], day: str, today: str, ihash: str) -> bool:
    """No record: yes. A pinned one (the person edited or cleared the text): never. A day older than `FROZEN_DAYS` that has a
    record: never again. Otherwise only when the day's inputs changed. Pure."""
    if rec is None:
        return True
    if rec["state"] == "pinned":
        return False
    try:
        age = (datetime.strptime(today, "%Y-%m-%d") - datetime.strptime(day, "%Y-%m-%d")).days
    except ValueError:
        return False
    if age > FROZEN_DAYS:
        return False
    return rec["inputs_hash"] != ihash
