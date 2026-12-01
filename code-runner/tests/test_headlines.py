# SPDX-License-Identifier: AGPL-3.0-only
"""Macro-steps of a long reasoning (SPEC §195): a few one-line headlines out of the reasoning stream, so ten minutes of
«thinking» show progress. Bounded, in memory, never the whole text. Fictional reasoning only."""
import asyncio
import json

from code_runner import activity as act
from code_runner.headlines import MAX_CHARS, MAX_LINES, Headlines

REASONING = (
    "Okay, let's see. The user wants a retry with backoff added to the sync client. "
    "Hmm, wait. First, I need to read sync/client.py to see how requests are sent. "
    "So the problem is that errors are swallowed in the loop. "
    "I should add a helper in utils/backoff.py and call it from the loop. "
    "Wait, maybe not. Let me check the tests in tests/test_client.py before changing anything. "
    "Then I will run the suite to verify nothing else breaks."
)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _run(text, clock=None, step=10.0):
    clock = clock or Clock()
    h = Headlines(clock)
    for sentence in text.replace(". ", ".\n").split("\n"):
        h.feed(sentence + "\n")
        clock.t += step
    return h


def test_the_plan_sentences_become_headlines_and_the_filler_goes():
    h = _run(REASONING)
    lines = h.as_list()
    assert any(l.startswith("The user wants a retry with backoff") for l in lines)
    assert any("sync/client.py" in l for l in lines)
    assert any("backoff.py" in l for l in lines)
    # filler, hesitation and short noise never show
    assert not any(l.lower().startswith(("okay", "hmm", "wait", "let's see")) for l in lines)
    assert all(len(l) <= MAX_CHARS for l in lines)


def test_it_does_not_depend_on_how_the_stream_is_chunked():
    a, b = Headlines(Clock()), Headlines(Clock())
    a.feed(REASONING + " ")
    for i in range(0, len(REASONING), 7):
        b.feed(REASONING[i:i + 7])
    b.feed(" ")
    assert a.as_list() == b.as_list() and a.as_list()


def test_at_most_a_few_lines_and_the_newest_win():
    h = Headlines(Clock())
    clock = h.clock
    topics = ["scheduler", "migration script", "retry helper", "socket pool", "config loader",
              "payment webhook", "audit log", "cache layer", "auth middleware", "export job"]
    for t in topics:
        h.feed(f"I need to check the {t} and what depends on it before going on.\n")
        clock.t += 10
    assert len(h.as_list()) == MAX_LINES
    assert "export job" in h.as_list()[-1]


def test_a_flood_is_throttled_and_repeats_are_dropped():
    clock = Clock()
    h = Headlines(clock)
    topics = ["I need to look at the scheduler module now.\n",
              "The bug is the unclosed socket in net/pool.py after a timeout.\n",
              "First, I should read the migration script carefully.\n",
              "I will run the full suite to verify nothing else breaks.\n"]
    h.feed("".join(topics))            # all in the same instant: the first two get in, then the gap applies
    assert len(h.as_list()) == 2
    clock.t += 30
    h.feed(topics[0])                  # the same step again: dropped
    assert len(h.as_list()) == 2
    clock.t += 30
    assert h.feed(topics[2])
    assert h.as_list()[-1].startswith("First, I should read the migration script")


def test_long_sentences_are_cut_and_the_text_is_not_kept():
    h = Headlines(Clock())
    h.feed("I need to refactor " + "the very long handler chain " * 20 + "completely.\n")
    (line,) = h.as_list()
    assert len(line) <= MAX_CHARS and line.endswith("…")
    # only an unfinished sentence waits in the buffer; finished ones are gone
    h.feed("I should now check the")
    assert h.buf == "I should now check the"
    big = Headlines(Clock())
    big.feed("x" * 50_000)
    assert len(big.buf) <= 6000


# ── through the stream meter and the tracker ────────────────────────────────

def _sse(**delta):
    return ("data: " + json.dumps({"choices": [{"delta": delta}]}) + "\n").encode()


def test_the_stream_meter_passes_reasoning_text_only_as_thought_events():
    m = act.StreamMeter()
    out = m.feed(_sse(reasoning_content="I need to check the config file first.") + _sse(content="answer"))
    kinds = [k for k, _ in out]
    assert kinds == [act.THINKING, "thought", act.GENERATING]
    assert dict(out)["thought"].startswith("I need to check")
    assert m.feed(b"") == []


def test_the_tracker_publishes_headlines_for_this_call_only():
    async def go():
        tr = act.Tracker()
        await tr.begin("m", 100)
        await tr.token(act.THINKING)
        await tr.thought("The user wants the login form validated on the server side.\n")
        snap = tr.snapshot()
        assert snap["lines"] == ["The user wants the login form validated on the server side."]
        await tr.begin("m", 100)                          # the next call starts clean
        assert "lines" not in tr.snapshot()

    asyncio.run(go())
