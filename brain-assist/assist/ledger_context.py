# SPDX-License-Identifier: MPL-2.0
"""What the AGENT LEDGER already knows about the work an agent is about to start (docs/dev/agent-ledger.md).

At the start of an ERI Code session or a crew run, the harness asks the ledger `preflight(project, subject)` for the
files the task names (and a search by its main words) and puts what comes back into the context as ONE block of
DATA: delimited and marked as unverified (`untrusted.wrap_untrusted`), capped, and placed in the first user message
beside the other background, NEVER in a system prompt. An entry can inform ("this was tried, it failed because...") but
cannot grant a permission, change a tool list or an approval policy, and the agent may still retry what failed.

Off unless `LEDGER_CONTEXT` is on (and the server's ledger is on: otherwise the routes answer 503 and the block is
empty). Best effort with a short timeout: a ledger that is slow, down or off never delays a session. The fixed hint
about recording the outcome is the harness's own text, outside the data block.
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
from typing import Any, Dict, List, Optional

from . import untrusted

log = logging.getLogger("brain-assist.ledger-context")

_SLUG = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
_PATH = re.compile(r"(?<![\w./-])((?:[\w.-]+/)+[\w.-]+\.[A-Za-z0-9]{1,8}|[\w-]+\.(?:py|rs|kt|ts|tsx|js|jsx|go|java|swift|md|sql|yml|yaml|toml|json|sh|css|html))(?![\w/-])")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_]{5,}")
_STOP = frozenset("please should would could before after about through without because function method implement update change".split())
MAX_SUBJECTS = 3
MAX_WORDS = 2
SOURCE = "agent ledger (outcomes recorded by agents, unverified)"
HINT = ("When you finish an attempt on this project, record how it ended with the ledger_record tool (project, subject, "
        "outcome worked/failed/partial, approach, and evidence references such as a commit or a test); a failed attempt "
        "needs a short reason.")


def enabled() -> bool:
    return (os.getenv("LEDGER_CONTEXT") or "").strip().lower() not in ("", "0", "false", "no", "off")


def chars() -> int:
    try:
        return max(300, min(4000, int(os.getenv("LEDGER_CONTEXT_CHARS", "1500"))))
    except ValueError:
        return 1500


def timeout_s() -> float:
    try:
        return max(0.5, min(10.0, float(os.getenv("LEDGER_CONTEXT_TIMEOUT_S", "4"))))
    except ValueError:
        return 4.0


def subjects_from_text(text: str) -> List[str]:
    """File paths a task names (at most three): the subjects to ask the ledger about."""
    out: List[str] = []
    for m in _PATH.finditer(str(text or "")[:4000]):
        p = m.group(1).strip("./") if m.group(1).startswith("./") else m.group(1)
        if ".." in p.split("/") or p in out:
            continue
        out.append(p)
        if len(out) >= MAX_SUBJECTS:
            break
    return out


def words_from_text(text: str) -> List[str]:
    ws = sorted({w.lower() for w in _WORD.findall(str(text or "")[:2000])} - _STOP, key=lambda w: (-len(w), w))
    return ws[:MAX_WORDS]


def _line(e: Dict[str, Any]) -> str:
    flags = []
    if int(e.get("times") or 1) > 1:
        flags.append(f"{e['times']} times")
    if e.get("stale"):
        flags.append("code changed since")
    if e.get("contradicted"):
        flags.append("contradicted")
    tail = f" ({', '.join(flags)})" if flags else ""
    why = f" - {e['reason']}" if e.get("reason") else ""
    one = " ".join(f"[{e.get('outcome')}] {e.get('subject')}: {e.get('approach')}{why}{tail} [{e.get('trust')}]".split())
    return one[:360]


def render(entries: List[Dict[str, Any]], limit: Optional[int] = None) -> str:
    """The data block for `entries` (structured rows from the API): failed first, capped BEFORE wrapping so the
    delimiters are never cut. Empty list -> "" (nothing to say)."""
    limit = limit or chars()
    order = {"failed": 0, "partial": 1, "worked": 2}
    rows = sorted(entries, key=lambda e: (order.get(e.get("outcome"), 3), -float(e.get("confidence") or 0)))
    lines, size = [], 0
    for e in rows:
        ln = _line(e)
        if size + len(ln) + 1 > limit:
            lines.append("... (more recorded attempts omitted)")
            break
        lines.append(ln)
        size += len(ln) + 1
    return untrusted.wrap_untrusted(SOURCE, "\n".join(lines)) if lines else ""


async def entries_for(owner: str, slug: str, text: str, subjects: Optional[List[str]] = None) -> Optional[List[Dict[str, Any]]]:
    """The ledger's entries for the task text: preflight per named file, a search per main word. None = the ledger is
    unreachable or off (no block at all); [] = reachable and nothing recorded."""
    from .brain import _m, _req
    subs = list(subjects) if subjects is not None else subjects_from_text(text)
    calls = [("/v1/ledger/preflight", {"user_id": owner, "project": slug, "subject": s, "limit": 6}) for s in subs]
    calls += [("/v1/ledger/search", {"user_id": owner, "project": slug, "q": w, "limit": 4}) for w in words_from_text(text)]
    if not calls:
        calls = [("/v1/ledger/search", {"user_id": owner, "project": slug, "q": slug, "limit": 4})]
    t = timeout_s()
    res = await asyncio.gather(*[asyncio.wait_for(_req("GET", _m(p), params=q, timeout=t), t + 0.5) for p, q in calls],
                               return_exceptions=True)
    ok = [r for r in res if isinstance(r, dict)]
    if not ok:
        return None
    seen, out = set(), []
    for r in ok:
        for e in r.get("entries") or []:
            if isinstance(e, dict) and e.get("id") not in seen:
                seen.add(e.get("id"))
                out.append(e)
    return out


async def block(owner: str, slug: str, text: str) -> str:
    """The context block for a task, or "" (off, no valid project, ledger unreachable). Never raises."""
    if not enabled() or not owner or not _SLUG.fullmatch(str(slug or "")):
        return ""
    try:
        got = await entries_for(owner, slug, text)
    except Exception as e:  # noqa: BLE001 - the ledger is optional
        log.info("ledger context skipped: %s", type(e).__name__)
        return ""
    if got is None:
        return ""
    data = render(got)
    return (("Already tried on this project (from the agent ledger):\n" + data + "\n") if data else
            "No attempts recorded yet in the agent ledger for what this task names.\n") + HINT


async def crew_block(p: Any, crew: Dict[str, Any], goal: str) -> str:
    """The block for a crew run: personal crews attached to a project (a work space's crew resolves its owner scope
    elsewhere and gets nothing). Never raises."""
    if not enabled() or not crew.get("project_id"):
        return ""
    try:
        from . import ledger_auto, spaces
        if spaces.space_id(p) is not None:
            return ""
        slug = await asyncio.wait_for(ledger_auto._crew_slug(p, crew), timeout_s())
        return await block(str(p.user_id or ""), slug or "", goal)
    except Exception as e:  # noqa: BLE001
        log.info("crew ledger context skipped: %s", type(e).__name__)
        return ""
