# SPDX-License-Identifier: MPL-2.0
"""One fact = one Monica note, with a stable header (SPEC §190.4).

Shared by brain-assist (the writer and the exposure guard), eri-brain-api (the
default-deny filter and the note PATCH) and eri-brain-ingest (never copies a
sensitive note into RAG). Only the Python standard library: brain-assist
copies this file alone into its image (Dockerfile), so it must stay self-contained.

Note layout (the first line is the header, the rest the neutral text)::

    [eri-fact:<12 hex>] #sensibile #salute fonte=whatsapp-1:1 data=2026-11-04 [manual]
    Mi ha detto il 2026-11-04 che ...

`fact_id` = hash(contact + normalized text): never the date, the tags or the
source, so the same fact seen again is the same note. A paraphrase is a new fact.

Fail closed: a note that carries the ERI marker but whose header cannot be
parsed counts as sensitive; a note without the marker is an ordinary note.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional

MARKER_PREFIX = "[eri-fact:"
SENSITIVE_TAG = "sensibile"
SUB_TAGS = ("salute", "legale", "famiglia", "denaro", "intimo", "indirizzo")
MANUAL_FLAG = "manual"

_HTML = re.compile(r"<[^>]+>")
_HEADER = re.compile(r"^\s*\[eri-fact:([0-9a-f]{12})\]([^\n]*)$")
_TAG = re.compile(r"(?:^|\s)#([a-z0-9_\-]{2,24})")
_KV = re.compile(r"(?:^|\s)(fonte|data)=(\S+)")


def normalize(text: str) -> str:
    s = unicodedata.normalize("NFKD", str(text or "").lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def fact_id(contact_id: Any, text: str) -> str:
    """Salted (HMAC with `CRM_FACT_SALT`) so a tombstone, which keeps only this id,
    cannot be brute-forced back into a guessable sentence. Without the variable it
    is a plain hash (still no text, but guessable): set it in production."""
    msg = f"{contact_id}|{normalize(text)}".encode()
    salt = os.environ.get("CRM_FACT_SALT", "").encode()
    if salt:
        return hmac.new(salt, msg, hashlib.sha256).hexdigest()[:12]
    return hashlib.sha256(msg).hexdigest()[:12]


def body_hash(body: str) -> str:
    return hashlib.sha256(_HTML.sub("", str(body or "")).strip().encode()).hexdigest()[:16]


def format_note(fid: str, text: str, tags: Iterable[str], source: str, date: str,
                manual: bool = False) -> str:
    tagl = [t for t in dict.fromkeys(tags) if t]
    if any(t in SUB_TAGS for t in tagl) and SENSITIVE_TAG not in tagl:
        tagl.insert(0, SENSITIVE_TAG)
    head = f"{MARKER_PREFIX}{fid}]"
    if tagl:
        head += " " + " ".join(f"#{t}" for t in tagl)
    head += f" fonte={source} data={date}"
    if manual:
        head += f" {MANUAL_FLAG}"
    return f"{head}\n{text.strip()}"


def _plain(body: str) -> str:
    return _HTML.sub("", str(body or "").replace("<br>", "\n").replace("<br/>", "\n")
                     .replace("</p>", "\n")).strip()


def has_marker(body: str) -> bool:
    return MARKER_PREFIX in _plain(body)[:400]


def parse_note(body: str) -> Optional[Dict[str, Any]]:
    """Parsed fact note, or None for an ordinary note. A marker with an
    unreadable header returns `{"fid": None, "tags": ["sensibile"], "broken": True}`
    (fail closed)."""
    plain = _plain(body)
    if MARKER_PREFIX not in plain[:400]:
        return None
    first, _, rest = plain.partition("\n")
    m = _HEADER.match(first)
    if not m:
        return {"fid": None, "tags": [SENSITIVE_TAG], "source": "", "date": "", "manual": False,
                "text": plain, "broken": True}
    tail = m.group(2)
    kv = dict(_KV.findall(tail))
    return {"fid": m.group(1), "tags": _TAG.findall(tail), "source": kv.get("fonte", ""),
            "date": kv.get("data", ""), "manual": bool(re.search(rf"(?:^|\s){MANUAL_FLAG}\s*$", tail)),
            "text": rest.strip(), "broken": False}


def is_sensitive(body: str) -> bool:
    p = parse_note(body)
    return bool(p) and SENSITIVE_TAG in p["tags"]


def filter_notes(notes: List[Dict[str, Any]], include_sensitive: bool) -> List[Dict[str, Any]]:
    if include_sensitive:
        return list(notes)
    return [n for n in notes if not is_sensitive(str(n.get("body") or ""))]


def edit_note(old_body: str, text: Optional[str] = None, tags: Optional[List[str]] = None) -> str:
    """The body after an owner edit: header (marker, fact_id, source, date)
    survives, the edited parts change and the note becomes `manual`. An ordinary
    note is simply replaced by `text`."""
    p = parse_note(old_body)
    if p is None or p.get("broken") or not p["fid"]:
        return (text if text is not None else str(old_body)).strip()
    new_tags = p["tags"] if tags is None else [t.strip().lower().lstrip("#") for t in tags if t.strip()]
    return format_note(p["fid"], p["text"] if text is None else text, new_tags,
                       p["source"] or "manuale", p["date"], manual=True)
