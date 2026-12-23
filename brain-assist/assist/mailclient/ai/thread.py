# SPDX-License-Identifier: MPL-2.0
"""A conversation as model material: loaded through the same service the reading screen uses, cleaned by the §940 cleaner, cut to a
token budget (newest first, the first message kept in short form), each message labelled `me` or by the sender's display name.
Addresses are never put in the prompt (a name or the local part is enough to tell the people apart)."""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from .. import service as V
from . import core

OPEN_LAST = 5                                    # message bodies read in full: the last five; older ones are represented by their snippet
_STOP = {
    "en": {"the", "and", "you", "for", "that", "with", "have", "this", "are", "will", "please", "thanks", "from", "your", "not", "can"},
    "it": {"che", "per", "non", "una", "con", "sono", "della", "grazie", "come", "nel", "alla", "anche", "questo", "mia", "vorrei", "buongiorno"},
    "fr": {"les", "des", "pour", "est", "une", "que", "dans", "vous", "nous", "pas", "merci", "avec", "bonjour", "votre", "sur", "mais"},
    "de": {"und", "der", "die", "das", "nicht", "ich", "mit", "ein", "für", "danke", "bitte", "sie", "ist", "wir"},
    "es": {"que", "los", "las", "para", "una", "con", "gracias", "por", "como", "pero", "hola", "usted", "está", "del"},
}


def detect_lang(text: str) -> str:
    """A cheap guess between the languages ERI writes (en, it, fr) and two more; '' when there is no clear winner. It decides a default,
    never a refusal."""
    words = re.findall(r"[a-zà-ÿ']+", (text or "").lower())[:600]
    if len(words) < 6:
        return ""
    score = {k: sum(1 for w in words if w in v) for k, v in _STOP.items()}
    best = max(score, key=lambda k: score[k])
    second = sorted(score.values())[-2]
    return best if score[best] >= 3 and score[best] > second else ""


def _who(j: Dict[str, Any], box: Any) -> Tuple[bool, str]:
    f = j.get("from") or {}
    addr = str(f.get("addr") or "").lower()
    mine = bool(addr) and addr == str(getattr(box, "address", "") or "").lower()
    if mine:
        return True, "me"
    name = core.clean(f.get("name"), 60).replace("\n", " ")
    return False, name or (addr.split("@")[0][:30] if addr else "unknown")


async def load(box: Any, tid: str) -> Dict[str, Any]:
    from . import port
    return await port.core().load_thread(box, tid)


async def load_python(box: Any, tid: str) -> Dict[str, Any]:
    """`{messages: [{id, mine, who, date, subject, text, has_att}], truncated}` oldest first. Raises what the service raises (MailError)."""
    t = await V.thread_view(box, tid, [])
    ms = t["messages"]
    if len(ms) > 1:
        want = [m["id"] for m in ms[-OPEN_LAST:]]
        t = await V.thread_view(box, tid, want[:-1])
        ms = t["messages"]
    out: List[Dict[str, Any]] = []
    for j in ms:
        mine, who = _who(j, box)
        text = j.get("text") if j.get("text") is not None else j.get("snippet")
        out.append({"id": str(j.get("id") or ""), "mine": mine, "who": who, "date": str(j.get("date") or "")[:25],
                    "subject": core.clean(j.get("subject"), 200).replace("\n", " "), "text": core.clean(text, 12000),
                    "has_att": bool(j.get("has_att")), "att_names": [core.clean(a.get("name"), 80) for a in (j.get("attachments") or [])[:8]]})
    return {"messages": out, "truncated": bool(t.get("truncated")), "stale": bool(t.get("stale"))}


def version(msgs: List[Dict[str, Any]]) -> List[List[str]]:
    """What a thread's results depend on: its messages' ids and dates, not their text."""
    return [[m["id"], m["date"]] for m in msgs]


def size(msgs: List[Dict[str, Any]]) -> Tuple[int, int]:
    return len(msgs), sum(len(m["text"]) for m in msgs)


def render(msgs: List[Dict[str, Any]], budget_tokens: int) -> Tuple[str, bool]:
    """The thread as one text block inside the budget. `(text, cut)`."""
    parts = [f"[{i + 1}] {'me' if m['mine'] else 'from ' + m['who']} · {m['date']}\n{m['text']}" for i, m in enumerate(msgs)]
    subj = next((m["subject"] for m in msgs if m["subject"]), "")
    head = f"Subject: {subj}\n" if subj else ""
    kept, cut = core.fit(parts, budget_tokens - core.tokens_of(head))
    if cut and parts and (not kept or kept[0] is not parts[0]) and len(kept) < len(parts):
        kept = [parts[0][:700] + " […]", "[… earlier messages omitted …]"] + [k for k in kept if k is not parts[0]]
    return head + "\n\n".join(kept), cut
