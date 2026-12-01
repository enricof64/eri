# SPDX-License-Identifier: AGPL-3.0-only
"""Macro-steps of a long reasoning: what the model is working on, in a few short lines (SPEC §195).

A reasoning can run for ten minutes and the only thing a person sees is «thinking». The egress proxy sees the
reasoning stream as it passes; this picks out of it the sentences that say what the model decides, plans or
examines («I need to check the policy file», «The bug is in the retry loop», «First, read the config»), drops the
filler, and keeps the last few as one-line headlines for the live activity.

The reasoning text itself is NOT kept: only a small rolling buffer for the unfinished sentence, the headlines
(each at most `MAX_CHARS`, at most `MAX_LINES`), all in memory, replaced at every model call, delivered only on
the session's own activity channel (the owner's live view) and never stored or logged. Pure: no I/O.
"""
from __future__ import annotations

import re
import time
from collections import deque
from typing import Callable, Deque, List

MAX_LINES = 6            # headlines kept for the current call
MAX_CHARS = 140          # each one
MIN_CHARS = 28           # shorter is noise («Let me think.»)
MIN_GAP_S = 5.0          # at most one new headline per this many seconds (after the first two)
BUF_MAX = 6000           # the unfinished sentence can't grow without bound
SIMILAR = 0.6            # a headline this close (token overlap) to a recent one is the same step

_SPLIT = re.compile(r"(?<=[.!?:;])\s+|\n+")
_FILLER = re.compile(r"^(okay|ok|alright|all right|well|so|now|hmm+|wait|actually|right|then|and|but|also|"
                     r"let me think|let's see|first of all|i think|maybe|perhaps)\b[,.:!]?\s+", re.I)
_STOP_START = re.compile(r"^(wait\b|hmm+\b|but wait|oh\b|oops\b|ah\b|no,|yes,)", re.I)
_PLAN = re.compile(
    r"\b(i need to|i should|i'll|i will|i can|i could|i want to|let me|let's|we need|we should|we can|"
    r"the plan|plan is|approach|first|next|finally|step \d|option|alternatively|instead|"
    r"the problem|the issue|the bug|the fix|root cause|the best|better to|so the|this means|which means|"
    r"check|verify|look at|looking at|read|write|run|test|implement|refactor|replace|add|remove|update|fix|"
    r"the user (wants|is asking|asks|needs|said))\b", re.I)
_PATH = re.compile(r"[\w./-]+\.(py|ts|tsx|js|jsx|kt|java|go|rs|md|json|ya?ml|toml|sh|css|html|sql|xml|gradle)\b|`[^`]{3,60}`")
_MARKUP = re.compile(r"[*_#>]+")
_LIST = re.compile(r"^\s*(\d+[.)]|[-•])\s+")


# the words every plan sentence shares («I need to check the … before going on») say nothing about WHAT it is about
_STOP = frozenset("""the and that this with for are was but not you your can could would should will need needs want
wants then than them they there their what when where which while who why how also into onto from have has had been
being does did done doing going just only more most some any all one two first next finally now check look looking
read write run test see let make sure using use used before after again still over under about its it's
i'll let's""".split())


def _tokens(s: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]{3,}", s.lower()) if w not in _STOP}


class Headlines:
    """Feed the reasoning deltas in order; `lines` is the current list of headlines (oldest first)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.buf = ""
        self.lines: Deque[str] = deque(maxlen=MAX_LINES)
        self._last_t = float("-inf")

    def feed(self, text: str) -> bool:
        """More reasoning text. True when a new headline was added."""
        if not text:
            return False
        self.buf = (self.buf + text)[-BUF_MAX:]
        parts = _SPLIT.split(self.buf)
        self.buf = parts.pop() if parts else ""        # the unfinished sentence stays for the next delta
        added = False
        for sent in parts:
            line = self._headline(sent)
            if line and self._accept(line):
                added = True
        return added

    @staticmethod
    def _headline(sentence: str) -> str:
        s = _LIST.sub("", sentence.strip())
        s = _MARKUP.sub("", s)
        s = re.sub(r"\s+", " ", s).strip()
        for _ in range(3):                              # «Okay, so now I need to…» → «I need to…»
            t = _FILLER.sub("", s, count=1)
            if t == s:
                break
            s = t
        if len(s) < MIN_CHARS or _STOP_START.match(s):
            return ""
        if not (_PLAN.search(s) or _PATH.search(s)):
            return ""
        s = s[0].upper() + s[1:]
        if len(s) > MAX_CHARS:
            cut = s[:MAX_CHARS - 1]
            s = (cut.rsplit(" ", 1)[0] if " " in cut[60:] else cut).rstrip(" ,;:.") + "…"
        return s

    def _accept(self, line: str) -> bool:
        now = self.clock()
        if len(self.lines) >= 2 and now - self._last_t < MIN_GAP_S:
            return False
        tk = _tokens(line)
        for old in self.lines:
            o = _tokens(old)
            if o and tk and len(o & tk) / len(o | tk) >= SIMILAR:
                return False
        self.lines.append(line)
        self._last_t = now
        return True

    def as_list(self) -> List[str]:
        return list(self.lines)
