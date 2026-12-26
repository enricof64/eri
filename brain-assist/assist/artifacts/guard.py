# SPDX-License-Identifier: MPL-2.0
"""Regression guard for full-content artifact updates (SPEC §113).

A model revising a long document by rewriting it whole drops details nobody
mentioned in the last turn. Before such an update is saved, the structural
items of the old version (headings, list items, table rows; for code the
top-level definitions) are looked for in the new one with a fuzzy match, so a
rephrased item is not a removal. Items with no counterpart are "dropped".

What happens to a drop (`ARTIFACT_REGRESSION_GUARD`):
- `on` (default): the FIRST offending update of a version is rejected with the
  list; the next full update of the same version (and same current content,
  SPEC §116) is saved anyway, with the drops recorded (so the model cannot loop and the user is never stuck);
- `warn`: saved at once, drops recorded and reported to the model;
- `off`: no check.
Targeted `old_text`/`new_text` edits are never checked for dropped items (they
are explicit), nor an update with `allow_removals` + `removed_reason`.

A removal is a removal: the removed text lives only in the previous version.
A section that restates removed content («Rimosso…», «Removed…») is never
accepted as a way to account for it, and an update that ADDS such a heading is
refused (`graveyard`), whatever the mode.
"""
from __future__ import annotations

import difflib
import os
import re
import threading
import time
from typing import Dict, List, Optional, Set, Tuple

_REMOVED_HEAD = re.compile(r"^(rimoss[oaie]|removed|eliminat[oaie]|tolt[oaie])\b", re.I)
_TABLE_HEAD = "richieste coperte"            # SPEC §111 table: rewritten by the review
_HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d{1,3}[.)])\s+(?:\[[ xX]\]\s+)?(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_CODE_DEF = re.compile(r"^\s*(?:export\s+|public\s+|private\s+|async\s+|static\s+)*"
                       r"(?:def|class|function|fun|func|fn|interface|struct|enum|object)\s+"
                       r"([A-Za-z_][\w]*)")
_EMPH = re.compile(r"[*_`~]+|\[([^\]]*)\]\([^)]*\)")
_NUM = re.compile(r"\d+(?:[.,]\d+)?")
_WORD = re.compile(r"[\w]+", re.U)
MIN_ITEM_CHARS = 4


def mode() -> str:
    m = os.getenv("ARTIFACT_REGRESSION_GUARD", "on").strip().lower()
    if m in ("0", "false", "no", "off"):
        return "off"
    return "warn" if m == "warn" else "on"


def _num(name: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(os.getenv(name, "") or default)
    except ValueError:
        v = default
    return max(lo, min(hi, v))


def threshold() -> float:
    """Similarity (0-1) above which an old item counts as still present."""
    return _num("ARTIFACT_REGRESSION_THRESHOLD", 0.6, 0.3, 0.95)


def max_listed() -> int:
    return int(_num("ARTIFACT_REGRESSION_MAX_LIST", 15, 3, 50))


# ── items ───────────────────────────────────────────────────────────────────

def norm(s: str) -> str:
    """Item text without markdown emphasis/links, lowercase, one space."""
    s = _EMPH.sub(lambda m: m.group(1) or " ", s)
    return " ".join(s.replace("|", " ").lower().split())


def _md_items(content: str) -> Tuple[List[str], List[str]]:
    """(items, []) of a markdown text, raw text. Fenced code is skipped; the
    «Richieste coperte» table is skipped. (The second value is kept empty: a
    «Rimosso» section is not a place where content may live, see `graveyard`.)"""
    items: List[str] = []
    removed: List[str] = []
    fence = False
    section = ""                           # "removed", "table" or ""
    level = 0
    for line in content.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
            continue
        if fence or not line.strip():
            continue
        h = _HEADING.match(line)
        if h:
            title = norm(h.group(2))
            lv = len(h.group(1))
            if section and lv > level:     # a sub-heading stays in the section
                continue
            section, level = "", lv
            if title.startswith(_TABLE_HEAD):
                section, level = "table", lv
            else:
                items.append(h.group(2))
            continue
        b = _BULLET.match(line)
        text = None
        if b:
            text = b.group(1)
        elif line.lstrip().startswith("|") and not _TABLE_SEP.match(line):
            text = line.strip().strip("|")
        if text is None:
            continue
        if section != "table":
            items.append(text)
    return items, removed


def _code_items(content: str) -> List[str]:
    return [m.group(1) for m in map(_CODE_DEF.match, content.splitlines()) if m]


def items_of(type_: str, content: str) -> Tuple[List[str], List[str]]:
    if type_ == "code":
        return _code_items(content), []
    if type_ == "markdown":
        return _md_items(content)
    return [], []


def checked(type_: str) -> bool:
    return type_ in ("markdown", "code")


# ── matching ────────────────────────────────────────────────────────────────

def _words(s: str) -> Set[str]:
    return {w for w in _WORD.findall(s) if len(w) >= 2}


def _similar(old: str, cand: str, ow: Set[str]) -> float:
    if not cand:
        return 0.0
    cw = _words(cand)
    contain = len(ow & cw) / len(ow) if ow else 0.0
    sm = difflib.SequenceMatcher(None, old, cand, autojunk=False)
    ratio = sm.ratio() if sm.real_quick_ratio() > 0.3 and sm.quick_ratio() > 0.3 else 0.0
    return max(contain, ratio)


def _present(old: str, new_items: List[str], new_text: str, thr: float) -> bool:
    if old in new_text:                   # verbatim somewhere (also moved into a paragraph)
        return True
    nums = set(_NUM.findall(old))
    ow = _words(old)
    for cand in new_items:
        if nums and not nums <= set(_NUM.findall(cand)):
            continue                       # a number of the old item is gone: not the same
        if _similar(old, cand, ow) >= thr:
            return True
    return False


def dropped(type_: str, old: str, new: str, thr: Optional[float] = None) -> List[str]:
    """Items of `old` with no counterpart in `new` (raw text, in order)."""
    if not checked(type_):
        return []
    thr = threshold() if thr is None else thr
    old_items, _ = items_of(type_, old)
    new_items, _ = items_of(type_, new)
    if type_ == "code":
        have = set(new_items)
        return [n for n in dict.fromkeys(old_items) if n not in have]
    cands = [norm(x) for x in new_items]
    text = norm(new)
    out: List[str] = []
    seen: Set[str] = set()
    for raw in old_items:
        o = norm(raw)
        if len(o) < MIN_ITEM_CHARS or o in seen:
            continue
        seen.add(o)
        ow = _words(o)
        if not _present(o, cands, text, thr):
            out.append(raw.strip())
    return out


def shrink_ratio() -> float:
    """New/old length below which a full rewrite counts as a big shrink."""
    return _num("ARTIFACT_REGRESSION_SHRINK", 0.6, 0.0, 0.95)


SHRINK_MIN_CHARS = 1500


def shrunk(type_: str, old: str, new: str) -> Optional[float]:
    """new/old length when a full rewrite lost a big part of the text (None =
    not shrunk)."""
    if not checked(type_) or len(old) < SHRINK_MIN_CHARS:
        return None
    ratio = len(new) / len(old)
    if ratio >= shrink_ratio():
        return None
    return round(ratio, 2)


def graveyard(type_: str, old: str, new: str) -> List[str]:
    """Headings of `new` like «Rimosso (da approvare)» / «Removed sections»
    that `old` did not have: the pattern of a model that moves removed content
    to the end of the document instead of removing it."""
    if type_ != "markdown":
        return []
    def heads(text: str) -> List[str]:
        out, fence = [], False
        for line in text.splitlines():
            if line.lstrip().startswith(("```", "~~~")):
                fence = not fence
                continue
            h = None if fence else _HEADING.match(line)
            if h and _REMOVED_HEAD.match(norm(h.group(2))):
                out.append(norm(h.group(2)))
        return out
    have = set(heads(old))
    return [h for h in heads(new) if h not in have]


def outline(content: str, n: int = 12, chars: int = 400) -> str:
    """The headings of a markdown text, for the context line."""
    heads = [" ".join(m.group(2).split()) for m in map(_HEADING.match, content.splitlines()) if m]
    out = " · ".join(heads[:n])
    return out if len(out) <= chars else out[:chars - 1] + "…"


def listing(items: List[str], cap: Optional[int] = None, chars: int = 140) -> str:
    cap = max_listed() if cap is None else cap
    lines = [f"- {i if len(i) <= chars else i[:chars - 1] + '…'}" for i in items[:cap]]
    if len(items) > cap:
        lines.append(f"- … and {len(items) - cap} more")
    return "\n".join(lines)


# ── reject once per version ─────────────────────────────────────────────────
# (artifact id, base version, state) -> time of the rejection. `state` is a
# digest of the current content (SPEC §116: amends in a turn keep the version
# number, so the number alone would let a later in-turn rewrite through
# unchecked). In-process: the harness is one process; a restart in between
# only costs one more rejection.

_REJECTED: Dict[Tuple[str, int, str], float] = {}
_LOCK = threading.Lock()
TTL_S = 3600.0


def already_rejected(aid: str, version: int, state: str = "") -> bool:
    now = time.time()
    with _LOCK:
        for k in [k for k, t in _REJECTED.items() if now - t > TTL_S]:
            _REJECTED.pop(k, None)
        return (aid, int(version), state) in _REJECTED


def mark_rejected(aid: str, version: int, state: str = "") -> None:
    with _LOCK:
        _REJECTED[(aid, int(version), state)] = time.time()


def reset() -> None:
    with _LOCK:
        _REJECTED.clear()
