# SPDX-License-Identifier: MPL-2.0
"""Who and what is triaged (SPEC §1002.2), the cheap heuristics, and the data wrapper.

Everything here is pure. The text of a stranger is data: it goes to the model only through ``wrap``."""
from __future__ import annotations

import hashlib
from typing import Any, Iterable, List, Optional, Sequence

from ... import mail_report_intake as ri
from ... import untrusted

#: GitHub's ``author_association`` values with a role on the repository (the sync's trust gate, SECURITY.md).
TRUSTED = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
MAX_TEXT = 12000          # characters of issue + comments given to the heuristics and the model


def is_external(association: Optional[str], author_type: Optional[str]) -> bool:
    if str(author_type or "").strip().lower() == "bot":
        return True
    return str(association or "").strip().upper() not in TRUSTED


def is_bot(author_type: Optional[str], login: str = "") -> bool:
    return str(author_type or "").strip().lower() == "bot" or str(login or "").lower().endswith("[bot]")


def external_comments(comments: Iterable[Any], own_login: str = "") -> List[Any]:
    """The comments written by strangers that are not bots and not us."""
    own = (own_login or "").lower()
    return [c for c in comments
            if is_external(c.author_association, c.author_type) and not is_bot(c.author_type, c.author)
            and (not own or c.author.lower() != own)]


def maintainer_engaged(comments: Iterable[Any], own_login: str = "") -> bool:
    """A person with a role on the repository (not a bot, not us) already commented: triage stays internal."""
    own = (own_login or "").lower()
    return any(not is_external(c.author_association, c.author_type) and not is_bot(c.author_type, c.author)
               and (not own or c.author.lower() != own) for c in comments)


def content_hash(issue: Any, ext: Sequence[Any]) -> str:
    """What a triage looked at: title, body and the strangers' comments. An unchanged hash means nothing new to triage."""
    h = hashlib.sha256()
    for part in (issue.title, issue.body, *[f"{c.remote_id}\n{c.body}" for c in ext]):
        h.update(str(part or "").encode("utf-8", "replace"))
        h.update(b"\x00")
    return h.hexdigest()[:32]


def text_of(issue: Any, ext: Sequence[Any]) -> str:
    parts = [str(issue.title or ""), str(issue.body or "")] + [str(c.body or "") for c in ext]
    return "\n\n".join(p for p in parts if p)[:MAX_TEXT]


def suspicion(text: str) -> Optional[str]:
    """A reason code when the text is aimed at the assistant (the report-intake heuristics, plus a forged delimiter)."""
    t = text or ""
    r = ri.injection_reason(t)
    if r:
        return r
    low = t.lower()
    if untrusted.TAG in low:
        return "forged_delimiter"
    return None


def wrap(number: int, issue: Any, ext: Sequence[Any]) -> str:
    """The issue as data blocks for the model (the same wrapper every agent uses)."""
    blocks = [untrusted.wrap_untrusted(f"issue #{int(number)}", f"{issue.title}\n\n{issue.body}"[:MAX_TEXT])]
    for c in ext[:20]:
        blocks.append(untrusted.wrap_untrusted(f"issue #{int(number)} comment", str(c.body or "")[:4000]))
    return "\n".join(b for b in blocks if b)


QUESTIONS = ("version", "steps", "expected_actual", "logs", "environment")


def missing_basics(text: str) -> List[str]:
    """Question ids for what a report plainly lacks. Used only when no sandbox is available; short and conservative."""
    t = (text or "").lower()
    out: List[str] = []
    if not any(w in t for w in ("version", "v1.", "v2.", "v0.", "commit", "release", "versione", "tag ")):
        out.append("version")
    if not any(w in t for w in ("step", "reproduce", "1.", "run ", "click", "open ", "then ", "passi", "étape")):
        out.append("steps")
    if not any(w in t for w in ("expected", "instead", "should", "actual", "atteso", "attendu", "devrait")):
        out.append("expected_actual")
    return out
