# SPDX-License-Identifier: AGPL-3.0-only
"""The model's thought written inline in `content` (SPEC §37.2, §37.3.3).

Local reasoning models (qwen3.x through LiteLLM / llama-swap) send their thought
either as `reasoning_content` or inline in `content`, wrapped in `<think>` tags.
The same holds for the other inline formats in `PAIRS` (Magistral `[THINK]`,
gpt-oss harmony channels, Gemma 4 channels). Inline, it must never reach the answer: `ThinkSplitter` separates it while the
answer streams (a tag may be split across chunks), `strip_think` does the same
for a whole text.

Two template quirks are handled: the chat template may open `<think>` itself, so
the stream starts INSIDE the thought and only `</think>` shows up; and a model
may stop thinking without closing the tag (then everything after `<think>` is
thought — an answer is never invented from it).
"""
from __future__ import annotations

from typing import List, Tuple

OPEN = "<think>"
CLOSE = "</think>"

# Inline reasoning formats (SPEC §37.3.3), (open, close). Used only when the
# backend does not split the thought into `reasoning_content` itself.
PAIRS: Tuple[Tuple[str, str], ...] = (
    (OPEN, CLOSE),                                   # Qwen3, DeepSeek-R1, GLM-4.5/4.6
    ("[THINK]", "[/THINK]"),                         # Magistral
    ("<|channel|>analysis<|message|>", "<|end|>"),   # gpt-oss (harmony)
    ("<|channel>thought", "<channel|>"),             # Gemma 4 (from model docs, unverified)
)
# Markers that are neither thought nor answer: dropped (harmony's final channel).
DROP: Tuple[str, ...] = ("<|start|>assistant<|channel|>final<|message|>",
                         "<|channel|>final<|message|>", "<|start|>assistant", "<|return|>")
OPENS = tuple(o for o, _ in PAIRS)
CLOSES = tuple(c for _, c in PAIRS)
_ALL = OPENS + CLOSES + DROP


def has_marker(text: str) -> bool:
    """Does `text` carry any inline reasoning marker?"""
    return bool(text) and any(t in text for t in _ALL)


def _partial_suffix(buf: str, tag: str) -> int:
    """Length of the longest suffix of `buf` that is a proper prefix of `tag`."""
    for n in range(min(len(tag) - 1, len(buf)), 0, -1):
        if tag.startswith(buf[-n:]):
            return n
    return 0


def _first(buf: str, tags: Tuple[str, ...]) -> Tuple[int, str]:
    """(index, tag) of the earliest tag in `buf` (longest on a tie); (-1, "") if none."""
    best, tag = -1, ""
    for t in tags:
        i = buf.find(t)
        if i >= 0 and (best < 0 or i < best or (i == best and len(t) > len(tag))):
            best, tag = i, t
    return best, tag


class ThinkSplitter:
    """Feeds content chunks, returns `(answer, thought)` pieces ready to emit.

    Text that might be the start of a tag is held back until the next chunk
    decides it. `flush()` returns what is left at the end of the stream.
    """

    def __init__(self) -> None:
        self.inside = ""          # the close tag awaited ("" = in the answer)
        self.buf = ""
        self.started = False      # some answer text was already emitted
        self.seen_tag = False     # a think tag was met

    def feed(self, chunk: str) -> Tuple[str, str]:
        self.buf += chunk or ""
        answer: List[str] = []
        thought: List[str] = []
        while self.buf:
            if self.inside:
                i = self.buf.find(self.inside)
                if i >= 0:
                    thought.append(self.buf[:i])
                    self.buf = self.buf[i + len(self.inside):]
                    self.inside = ""
                    self.seen_tag = True
                    continue
                keep = _partial_suffix(self.buf, self.inside)
                thought.append(self.buf[:len(self.buf) - keep])
                self.buf = self.buf[len(self.buf) - keep:]
                break
            i, tag = _first(self.buf, _ALL)
            if i >= 0 and tag in CLOSES:
                if not self.started and not self.seen_tag:
                    # the template opened the thought itself: all so far was thought
                    thought.append(self.buf[:i])
                    self.seen_tag = True
                else:
                    # an orphan close tag later in the answer: drop the tag only
                    answer.append(self.buf[:i])
                self.buf = self.buf[i + len(tag):]
                continue
            if i >= 0 and tag in DROP:
                answer.append(self.buf[:i])
                self.buf = self.buf[i + len(tag):]
                continue
            if i >= 0:
                answer.append(self.buf[:i])
                self.buf = self.buf[i + len(tag):]
                self.inside = dict(PAIRS)[tag]
                self.seen_tag = True
                continue
            keep = max(_partial_suffix(self.buf, t) for t in _ALL)
            answer.append(self.buf[:len(self.buf) - keep])
            self.buf = self.buf[len(self.buf) - keep:]
            break
        a, t = "".join(answer), "".join(thought)
        if not self.started:
            # leading blank lines (the usual "\n\n" after </think>) are not an answer
            a = a.lstrip()
            self.started = bool(a)
        return a, t

    def flush(self) -> Tuple[str, str]:
        rest, self.buf = self.buf, ""
        if self.inside:
            return "", rest
        return rest, ""


def split_think(text: str) -> Tuple[str, str]:
    """`(answer, thought)` of a whole text (a non-streamed answer, or the whole
    streamed content at the end). A `</think>` before any `<think>` closes a
    thought the template opened — even when the stream had already shown its
    beginning as answer (`ThinkSplitter` cannot take back what it emitted)."""
    if not has_marker(text):
        return text or "", ""
    thought = ""
    i, tag = _first(text, OPENS + CLOSES)
    if i >= 0 and tag in CLOSES:
        thought, text = text[:i], text[i + len(tag):]
    sp = ThinkSplitter()
    sp.seen_tag = bool(thought)
    a, t = sp.feed(text)
    a2, t2 = sp.flush()
    return (a + a2).strip(), "\n".join(x for x in (thought.strip(), (t + t2).strip()) if x)


def strip_think(text: str) -> str:
    """The answer without any thought or stray think tag."""
    return split_think(text)[0]
