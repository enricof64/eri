# SPDX-License-Identifier: MPL-2.0
"""The stream-event contract (SPEC §843.2): every event a turn emits is declared in assist/events.py,
`v`/`seq` are additive and monotone, and a replay keeps the original numbering."""
import ast
import asyncio
import pathlib

from assist import events, turns

ASSIST = pathlib.Path(__file__).resolve().parent.parent / "assist"
# other protocols with their own messages (not a turn stream): the dictation socket, raw ASGI events
OTHER_PROTOCOLS = {"dictation.py", "bodylimit.py"}
SENDERS = {"emit", "on_event", "_emit", "send", "send_json", "_send"}


def _literals():
    """(file, line, type, keys, has_splat) of every dict literal with a constant "type" handed to a sender."""
    for f in sorted(ASSIST.rglob("*.py")):
        if f.name in OTHER_PROTOCOLS:
            continue
        for n in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call):
                continue
            fn = n.func
            name = fn.attr if isinstance(fn, ast.Attribute) else getattr(fn, "id", "")
            if name not in SENDERS:
                continue
            for a in n.args:
                if not isinstance(a, ast.Dict):
                    continue
                kv = {k.value: v for k, v in zip(a.keys, a.values) if isinstance(k, ast.Constant)}
                t = kv.get("type")
                if isinstance(t, ast.Constant) and isinstance(t.value, str):
                    yield f.name, n.lineno, t.value, set(kv), any(k is None for k in a.keys)


def test_every_emitted_type_is_declared():
    unknown = sorted({(f, ln, t) for f, ln, t, _, _ in _literals()
                      if t not in events.SCHEMA and t not in events.CONNECTION_LEVEL})
    assert not unknown, f"declare these event types in assist/events.py: {unknown}"


def test_literals_use_only_declared_fields_and_the_required_ones():
    bad = []
    for f, ln, t, keys, splat in _literals():
        spec = events.SCHEMA.get(t)
        if spec is None:
            continue
        if not spec["open"]:
            extra = keys - spec["required"] - spec["optional"] - {"type", *events.STAMP_KEYS}
            if extra:
                bad.append(f"{f}:{ln} {t}: undeclared field(s) {sorted(extra)}")
            if not splat and not spec["required"] <= keys:
                bad.append(f"{f}:{ln} {t}: missing {sorted(spec['required'] - keys)}")
    assert not bad, "\n".join(bad)


def test_stamp_is_additive_and_validate_never_raises():
    ev = {"type": "text_delta", "turn_id": "t", "delta": "x"}
    before = dict(ev)
    events.stamp(ev, 3)
    assert ev == {**before, "v": 1, "seq": 3}
    assert events.validate(ev) == []
    events.stamp(ev, 9)                                  # never overwrites
    assert ev["seq"] == 3
    for junk in (None, 3, {}, {"type": 5}, {"type": "text_delta"}, {"type": "nope"},
                 {"type": "text_delta", "delta": "x", "seq": 0}, {"type": "text_delta", "delta": "x", "v": 2},
                 {"type": "text_delta", "delta": "x", "surprise": 1}):
        assert isinstance(events.validate(junk), list)
    assert events.validate({"type": "text_delta"}) == ["text_delta: missing field delta"]
    assert events.validate({"type": "pong"}) == []        # connection level: allowed, not a turn event


def _run():
    sent = []

    class Conn:
        async def send(self, o):
            sent.append(dict(o))

    run = turns.TurnRun("t1", "erin", "chat", "hi")
    run.conn = Conn()
    return run, sent


def test_turn_run_numbers_events_from_one_and_keeps_fields():
    run, sent = _run()

    async def go():
        await run.emit({"type": "status", "turn_id": "t1", "text": "Searching"})
        await run.emit({"type": "text_delta", "turn_id": "t1", "delta": "Hi"})
        await run.emit({"type": "step", "turn_id": "t1", "step": {"id": "s1", "kind": "tool", "status": "running"}})
    asyncio.run(go())
    assert [e["seq"] for e in sent] == [1, 2, 3] and {e["v"] for e in sent} == {1}
    assert sent[1] == {"type": "text_delta", "turn_id": "t1", "delta": "Hi", "v": 1, "seq": 2}
    assert all(events.validate(e) == [] for e in sent)


def test_replayed_events_keep_their_first_seq():
    run, _ = _run()

    async def go():
        await run.emit({"type": "text_delta", "turn_id": "t1", "delta": "a"})
        await run.emit({"type": "artifact", "turn_id": "t1", "artifact": {"id": "a1"}})
    asyncio.run(go())
    assert [(e["type"], e["seq"]) for e in run.events] == [("artifact", 2)]     # what `attach` replays
