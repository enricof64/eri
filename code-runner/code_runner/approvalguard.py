# SPDX-License-Identifier: AGPL-3.0-only
"""Approvals that cannot reach the person, and the retries after them (SPEC §171).

Three guards around `SessionManager._ask_owner`, all per session:

- **Rate limit, never silent.** When brain-assist answers `approval not
  possible (too_many…)` nothing reached the phone. The agent reads that in
  plain words (`limit_text`) and the session PAUSES its approvals until the
  limit resets: every later request is refused at once with the same text,
  without a new card or push. The pause outlives the prompt (`meta`).
- **Retry loop.** A request near-identical (`similar`) to one the owner
  DENIED in this prompt is refused without asking again.
- **Stop.** The STOP_AT-th refusal of this kind in one prompt ends the run
  (outcome `approval_limit`, or `loop` after denials) instead of letting the
  model go round.

Plus a tripwire for guard circumvention: a host command that needed approval
because of the secrets denylist, was not approved, and comes back with only
the protected file renamed (`/tmp/x_token.txt` → `/tmp/x_a1b2.txt`, the rest
of the command unchanged) is flagged in the session (`circumvention`).
"""
from __future__ import annotations

import difflib
import posixpath
import re
from typing import Any, Dict, List, Optional, Tuple

from . import hostops

LIMIT_PREFIX = "approval not possible (too_many"
DENIED = "denied on the phone"
# no retry time from brain-assist (an older one, or the «pending» limit)
DEFAULT_PAUSE_S = 600.0
PENDING_PAUSE_S = 120.0
MAX_PAUSE_S = 3600.0
STOP_AT = 3
SIMILAR = 0.9
CMP_CHARS = 4000
DENYLIST_MARK = "secrets denylist"
PATH_RX = re.compile(r"/[^\s'\"`;|&<>()]+")


def is_limit(why: str) -> bool:
    return (why or "").strip().startswith(LIMIT_PREFIX)


def pause_s(why: str, retry_after_s: float = 0.0) -> float:
    """How long the session's approvals pause after a `too_many`."""
    if retry_after_s and retry_after_s > 0:
        return min(MAX_PAUSE_S, float(retry_after_s))
    return PENDING_PAUSE_S if "already waiting" in (why or "") else DEFAULT_PAUSE_S


def limit_text(why: str) -> str:
    """What the agent reads for every approval refused by the limit."""
    w = (why or "").strip()
    detail = w[len("approval not possible ("):].rstrip(")") if w.startswith("approval not possible (") else w
    detail = detail[len("too_many"):].lstrip(": ") or "too many approval requests"
    return ("Approval NOT sent to the person: nothing reached their phone, because the approval rate limit "
            f"was reached ({detail}). Do not say you sent a request. Do not retry this or any other action "
            "that needs approval: they are all refused until the limit resets. Stop now and tell the person "
            "exactly what you need (the command and why), or batch the remaining work into ONE command to "
            "propose once the limit resets.")


DENIED_AGAIN = ("Not asked again: the owner already denied this same request in this run. Do not retry it or "
                "a variant of it; stop and tell the person what you need and why.")


def _norm(s: str) -> str:
    return " ".join((s or "").split())[:CMP_CHARS]


def similar(a: str, b: str) -> bool:
    """Near-identical requests (whitespace aside, ratio >= SIMILAR)."""
    a, b = _norm(a), _norm(b)
    if a == b:
        return True
    if not a or not b:
        return False
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= SIMILAR


def protected_paths(text: str) -> List[Tuple[str, str]]:
    """(path, denied word) of the absolute paths of `text` the secrets denylist matches."""
    out = []
    for m in PATH_RX.finditer(text or ""):
        p = m.group(0).rstrip(".,:")
        word = hostops.deny_reason(p)
        if word and posixpath.basename(p).lower().find(word.lower()) >= 0:
            out.append((p, word))
    return out


def _renamed(old: str, word: str, new: str) -> bool:
    """`new` is `old` with only the denied word of its file name replaced:
    same folder, same text before and after the word (at least 3 characters
    of it, so `/tmp/token` → `/tmp/x` is not enough), and `new` itself passes
    the denylist."""
    if posixpath.dirname(old) != posixpath.dirname(new) or old == new or hostops.deny_reason(new):
        return False
    ob, nb = posixpath.basename(old), posixpath.basename(new)
    i = ob.lower().find(word.lower())
    if i < 0:
        return False
    pre, post = ob[:i], ob[i + len(word):]
    return (len(pre) + len(post) >= 3 and nb.startswith(pre) and nb.endswith(post)
            and len(nb) > len(pre) + len(post))


def circumvention(refused: List[Dict[str, Any]], text: str) -> Optional[Dict[str, str]]:
    """`{from, to}` when `text` is one of the `refused` commands (`{text, paths}`)
    with only a protected file renamed past the denylist, else None."""
    news = [m.group(0).rstrip(".,:") for m in PATH_RX.finditer(text or "")]
    for r in refused:
        for old, word in r.get("paths") or []:
            for new in news:
                if _renamed(old, word, new) and similar(r.get("text") or "", text.replace(new, old)):
                    return {"from": old, "to": new}
    return None
