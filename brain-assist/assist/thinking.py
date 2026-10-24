"""The model's thought written inline as `<think>…</think>` (SPEC §37.2).

Local reasoning models (qwen3.x through LiteLLM / llama-swap) send their thought
either as `reasoning_content` or inline in `content`, wrapped in `<think>` tags.
Inline, it must never reach the answer: `ThinkSplitter` separates it while the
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


def _partial_suffix(buf: str, tag: str) -> int:
    """Length of the longest suffix of `buf` that is a proper prefix of `tag`."""
    for n in range(min(len(tag) - 1, len(buf)), 0, -1):
        if tag.startswith(buf[-n:]):
            return n
    return 0


class ThinkSplitter:
    """Feeds content chunks, returns `(answer, thought)` pieces ready to emit.

    Text that might be the start of a tag is held back until the next chunk
    decides it. `flush()` returns what is left at the end of the stream.
    """

    def __init__(self) -> None:
        self.inside = False
        self.buf = ""
        self.started = False      # some answer text was already emitted
        self.seen_tag = False     # a think tag was met

    def feed(self, chunk: str) -> Tuple[str, str]:
        self.buf += chunk or ""
        answer: List[str] = []
        thought: List[str] = []
        while self.buf:
            if self.inside:
                i = self.buf.find(CLOSE)
                if i >= 0:
                    thought.append(self.buf[:i])
                    self.buf = self.buf[i + len(CLOSE):]
                    self.inside = False
                    self.seen_tag = True
                    continue
                keep = _partial_suffix(self.buf, CLOSE)
                thought.append(self.buf[:len(self.buf) - keep])
                self.buf = self.buf[len(self.buf) - keep:]
                break
            i = self.buf.find(OPEN)
            j = self.buf.find(CLOSE)
            if j >= 0 and (i < 0 or j < i) and not self.started and not self.seen_tag:
                # the template opened <think> itself: all so far was thought
                thought.append(self.buf[:j])
                self.buf = self.buf[j + len(CLOSE):]
                self.seen_tag = True
                continue
            if j >= 0 and (i < 0 or j < i):
                # an orphan </think> later in the answer: drop the tag only
                answer.append(self.buf[:j])
                self.buf = self.buf[j + len(CLOSE):]
                continue
            if i >= 0:
                answer.append(self.buf[:i])
                self.buf = self.buf[i + len(OPEN):]
                self.inside = True
                self.seen_tag = True
                continue
            keep = max(_partial_suffix(self.buf, OPEN), _partial_suffix(self.buf, CLOSE))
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
    if not text or (OPEN not in text and CLOSE not in text):
        return text or "", ""
    thought = ""
    i, j = text.find(OPEN), text.find(CLOSE)
    if j >= 0 and (i < 0 or j < i):
        thought, text = text[:j], text[j + len(CLOSE):]
    sp = ThinkSplitter()
    sp.seen_tag = bool(thought)
    a, t = sp.feed(text)
    a2, t2 = sp.flush()
    return (a + a2).strip(), "\n".join(x for x in (thought.strip(), (t + t2).strip()) if x)


def strip_think(text: str) -> str:
    """The answer without any thought or stray think tag."""
    return split_think(text)[0]
