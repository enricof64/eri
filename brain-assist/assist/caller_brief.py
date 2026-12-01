# SPDX-License-Identifier: AGPL-3.0-only
"""The caller brief (SPEC §189.32): what ERI Telefono shows under the caller's name, in at
most three short Italian lines, built from the caller card without a model call.

The raw Brain texts carry machinery the person should not read in a call: tag prefixes
(`[wa-analisi 2026-09]`), provenance («Estratti dalle chat e fusi il 2026-09-09, approvati
…»), section headers («Fatti dalla cronologia WhatsApp»). `clean` strips them; the brief
then says:

- the last interaction as a sentence with a relative date: «Sentiti un mese fa: la caldaia»;
- the open tasks as titles (at most 2, the count of the rest);
- one key fact (the contact's description, else the first clean sentence of a note).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List, Optional

MAX_LINE = 90

_TAG = re.compile(r"^\s*\[[^\]]{1,40}\]\s*")
_HEADERS = re.compile(
    r"^\s*(fatti|facts|note|riassunto|summary|estratti?)\b[^:.\n]{0,60}[:\n]\s*", re.I)
_PROVENANCE = re.compile(
    r"(estratt[ioe]|fus[io]|approvat[ioe]|importat[ioe]|generat[ioe]|sincronizzat[ioe])\b[^.]*"
    r"(\d{4}-\d{2}-\d{2}|chat|cronologia|whatsapp|automatic)[^.]*\.?", re.I)
_SPACES = re.compile(r"\s+")


def clean(text: Optional[str]) -> str:
    """Brain text → plain words: no HTML, tag prefixes, headers or provenance sentences."""
    t = re.sub(r"<[^>]+>", " ", text or "")
    for _ in range(3):
        t2 = _HEADERS.sub("", _TAG.sub("", t))
        if t2 == t:
            break
        t = t2
    t = _PROVENANCE.sub("", t)
    t = re.sub(r"^[\s\-•*·:;,]+", "", t)
    return _SPACES.sub(" ", t).strip()


def first_sentence(text: str, limit: int = MAX_LINE) -> str:
    t = clean(text)
    if not t:
        return ""
    m = re.match(r"(.+?[.!?])(\s|$)", t)
    s = (m.group(1) if m else t).rstrip(".")
    if len(s) > limit:
        s = s[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return s


def relative(day: Optional[str], today: date) -> str:
    """ISO date → «oggi», «ieri», «3 giorni fa», «un mese fa», «2 anni fa»."""
    try:
        d = date.fromisoformat((day or "")[:10])
    except ValueError:
        return ""
    n = (today - d).days
    if n <= 0:
        return "oggi"
    if n == 1:
        return "ieri"
    if n < 7:
        return f"{n} giorni fa"
    if n < 14:
        return "una settimana fa"
    if n < 30:
        return f"{n // 7} settimane fa"
    if n < 60:
        return "un mese fa"
    if n < 365:
        return f"{n // 30} mesi fa"
    return "un anno fa" if n < 730 else f"{n // 365} anni fa"


def build(contact: Dict[str, Any], today: date) -> Dict[str, Any]:
    """{"last": str|None, "tasks": [titles], "more_tasks": int, "fact": str|None, "lines": [≤3]}."""
    lt = contact.get("last_talk") or {}
    last = None
    when = relative(lt.get("date"), today)
    topic = first_sentence(lt.get("text") or "", 70)
    if when or topic:
        verb = "Sentiti" if lt.get("source") in ("call", "activity") else "Ultima nota"
        last = f"{verb} {when}".strip() + (f": {topic}" if topic else "")
    titles = [first_sentence(t.get("title") or "", 60) for t in contact.get("open_tasks") or []]
    titles = [t for t in titles if t]
    fact = first_sentence(contact.get("description") or "")
    if not fact:
        used = clean(lt.get("text") or "")
        for n in contact.get("notes") or []:
            s = first_sentence(n.get("body") or "")
            if s and s not in used:
                fact = s
                break
    lines: List[str] = []
    if last:
        lines.append(last)
    if titles:
        more = len(titles) - 2
        lines.append("Da fare: " + "; ".join(titles[:2]) + (f" (+{more})" if more > 0 else ""))
    if fact and len(lines) < 3:
        lines.append(fact)
    return {"last": last, "tasks": titles[:5], "more_tasks": max(0, len(titles) - 5),
            "fact": fact or None, "lines": lines[:3]}
