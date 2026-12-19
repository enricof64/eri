# SPDX-License-Identifier: MPL-2.0
"""The history store's database thread (assist/history/store.py): one
persistent connection, writes grouped in one transaction with a SAVEPOINT per
unit, the turn's bookkeeping queued without blocking the event loop, and
nothing lost when the process drains."""
import asyncio
import os
import sqlite3
import threading
import time

import pytest

from assist.history import service as history
from assist.history import store as store_mod
from assist.history.store import SqliteStore

DML = ("insert", "update", "delete", "replace")


class _SlowConn(sqlite3.Connection):
    """Every write statement takes `delay` seconds: a disk that is slow to
    sync, made visible to the event loop that would wait for it."""
    delay = 0.0

    def execute(self, sql, *a, **k):
        if sql.lstrip().split(None, 1)[0].lower() in DML:
            time.sleep(type(self).delay)
        return super().execute(sql, *a, **k)


@pytest.fixture
def slow(monkeypatch):
    """Connections opened from now on are slow on writes (the open store
    reconnects, so its database thread gets one too)."""
    real = sqlite3.connect

    def connect(*a, **k):
        k.setdefault("factory", _SlowConn)
        return real(*a, **k)

    def set_delay(s: float) -> None:
        _SlowConn.delay = s

    _close_all = getattr(store_mod, "close_all", lambda t: None)   # (the test also runs on the old store)
    _close_all(10)
    monkeypatch.setattr(sqlite3, "connect", connect)
    yield set_delay
    _SlowConn.delay = 0.0
    _close_all(10)                          # the next tests get a normal connection back


def _raw_count(path: str, sql: str, args=()) -> int:
    c = sqlite3.connect(path)
    try:
        return int(c.execute(sql, args).fetchone()[0])
    finally:
        c.close()


@pytest.fixture
def st(tmp_path):
    s = SqliteStore(str(tmp_path / "h.sqlite"))
    yield s
    s.close(10)


def test_one_persistent_connection_not_one_per_operation(st, monkeypatch):
    opened = []
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: opened.append(1) or real(*a, **k))
    for i in range(30):
        st.set_setting("u", f"k{i}", i)
        assert st.get_settings("u")[f"k{i}"] == i
    assert len(opened) <= 1                       # was 60: connect + PRAGMA + commit + close each time


def test_a_queued_write_is_read_back_at_once(st):
    st.execute_later("INSERT INTO settings (owner, key, value) VALUES ('u', 'a', '1')")
    assert st.get_settings("u") == {"a": 1}       # FIFO: the read waits for the write queued before it
    c = st._connect()                             # a raw connection of another module: flushed first
    try:
        assert c.execute("SELECT count(*) FROM settings").fetchone()[0] == 1
    finally:
        c.close()


def test_writes_are_grouped_and_a_failing_one_is_rolled_back_alone(st):
    st.set_setting("u", "dup", 0)
    gate, held = threading.Event(), threading.Event()
    st.run(lambda c: held.set() or gate.wait(5), write=False, wait=False)   # hold the thread: the next units queue up
    assert held.wait(5)
    results = {}

    def write(name, sql, args):
        try:
            results[name] = st.changed(sql, args)
        except Exception as e:  # noqa: BLE001
            results[name] = e

    ins = "INSERT INTO settings (owner, key, value) VALUES (?,?,?)"
    threads = [threading.Thread(target=write, args=("a", ins, ("u", "a", "1"))),
               threading.Thread(target=write, args=("bad", ins, ("u", "dup", "2"))),   # primary key taken
               threading.Thread(target=write, args=("b", ins, ("u", "b", "3")))]
    for t in threads:
        t.start()
        time.sleep(0.05)
    deadline = time.monotonic() + 5
    while st._db.pending() < 3 and time.monotonic() < deadline:   # the gate unit is running, the three wait
        time.sleep(0.01)
    assert st._db.pending() == 3
    commits = st.db_stats()["commits"]
    gate.set()
    for t in threads:
        t.join(5)
    assert results["a"] == 1 and results["b"] == 1
    assert isinstance(results["bad"], sqlite3.IntegrityError)    # the caller gets its own error, as before
    assert st.get_settings("u") == {"dup": 0, "a": 1, "b": 3}    # its siblings were committed
    assert st.db_stats()["commits"] == commits + 1               # one transaction, one commit, for the three


def test_a_deferred_write_that_fails_is_logged_and_counted(st, caplog):
    st.set_setting("u", "dup", 0)
    st.execute_later("INSERT INTO settings (owner, key, value) VALUES ('u', 'dup', '9')", what="test write")
    st.execute_later("INSERT INTO settings (owner, key, value) VALUES ('u', 'ok', '1')")
    assert st.flush(5)
    assert st.get_settings("u") == {"dup": 0, "ok": 1}
    assert st.db_stats()["deferred_errors"] == 1
    assert any("test write" in r.getMessage() for r in caplog.records)


def test_add_message_is_still_one_transaction(st):
    conv = st.create_conversation("u", "app")
    with pytest.raises(KeyError):
        st.add_message("missing", "user", "x", None)
    m = st.add_message(conv["id"], "user", "hello", None)
    assert m["seq"] == 1 and st.get_conversation(conv["id"])["current_leaf_id"] == m["id"]


def test_a_unit_that_calls_the_store_does_not_deadlock(st):
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("r", st.run(lambda c: st.execute("SELECT 1 AS x"),
                                                                     write=False)))
    t.start()
    t.join(5)
    assert not t.is_alive() and out["r"] == [{"x": 1}]


def test_nothing_queued_is_lost_at_close_and_a_late_write_still_lands(slow, tmp_path):
    slow(0.02)
    s = SqliteStore(str(tmp_path / "drain.sqlite"))
    s.set_setting("u", "first", 0)
    for i in range(40):
        s.execute_later("INSERT INTO settings (owner, key, value) VALUES (?,?,?)", ("u", f"k{i}", str(i)))
    assert s._db.pending() > 0                    # still queued when the drain starts
    assert s.close(30) is True
    assert s._db.pending() == 0
    assert _raw_count(s.path, "SELECT count(*) FROM settings") == 41
    s.execute_later("INSERT INTO settings (owner, key, value) VALUES ('u', 'late', '1')")   # after close
    assert _raw_count(s.path, "SELECT count(*) FROM settings") == 42   # ran on the caller's thread
    assert not os.path.exists(s.path + "-wal") or os.path.getsize(s.path + "-wal") == 0   # checkpointed


def test_the_lifespan_drain_writes_the_queue(slow, fake):
    """The real app: writes still queued when the server stops are written by
    the lifespan shutdown (`close_all`), before the process may exit."""
    from fastapi.testclient import TestClient
    from assist.main import app
    st = history.store()
    with TestClient(app):
        st.execute("DELETE FROM settings WHERE owner='drain'")
        slow(0.03)
        for i in range(30):
            st.execute_later("INSERT INTO settings (owner, key, value) VALUES (?,?,?)", ("drain", f"k{i}", "1"))
        assert st._db.pending() > 0
    assert st._db.pending() == 0
    assert _raw_count(st.path, "SELECT count(*) FROM settings WHERE owner='drain'") == 30


def test_the_turn_bookkeeping_does_not_block_the_event_loop(slow):
    """Turn status (twice a turn) and the end-of-conversation memory episode:
    with a disk that takes 100 ms per write, the loop used to stall 100 ms per
    call; now they are queued and the loop keeps ticking."""
    from assist import memory_end
    st = history.store()
    conv = st.create_conversation("erin", "app")
    slow(0.1)

    class P:
        user_id, token_name, space = "erin", "t", None

    class Sess:
        id, ephemeral = "s-lag", False

    class Rec:
        conversation_id, owner, user_seq = conv["id"], "erin", 1

    async def scenario():
        gaps = []
        stop = asyncio.Event()

        async def ticker():
            last = time.perf_counter()
            while not stop.is_set():
                await asyncio.sleep(0.002)
                now = time.perf_counter()
                gaps.append(now - last)
                last = now

        t = asyncio.create_task(ticker())
        await asyncio.sleep(0.02)
        history.set_turn_status(conv["id"], "erin", "t1", "streaming")
        await asyncio.sleep(0.005)
        memory_end.note_turn(P(), Sess(), Rec(), {})
        await asyncio.sleep(0.005)
        history.set_turn_status(conv["id"], "erin", "t1", "done")
        await asyncio.sleep(0.02)
        stop.set()
        await t
        return max(gaps) * 1000

    worst_ms = asyncio.run(scenario())
    assert worst_ms < 50, f"event loop blocked {worst_ms:.0f} ms"
    st._connect().close()                         # flushes
    assert st.get_turn_status(conv["id"])["status"] == "done"
    eps = memory_end._exec("SELECT * FROM memory_episodes WHERE conversation_id=?", (conv["id"],))
    assert len(eps) == 1 and eps[0]["status"] == "open" and eps[0]["session_id"] == "s-lag"


def test_note_turn_extends_the_open_episode_instead_of_opening_another(fake):
    from assist import memory_end
    st = history.store()
    conv = st.create_conversation("erin", "app")

    class P:
        user_id, token_name, space = "erin", "t", None

    class Sess:
        id, ephemeral = "s-one", False

    class Rec:
        conversation_id, owner, user_seq = conv["id"], "erin", 1

    memory_end.note_turn(P(), Sess(), Rec(), {})
    first = memory_end._exec("SELECT * FROM memory_episodes WHERE conversation_id=?", (conv["id"],))
    Sess.id = "s-two"
    memory_end.note_turn(P(), Sess(), Rec(), {})
    eps = memory_end._exec("SELECT * FROM memory_episodes WHERE conversation_id=?", (conv["id"],))
    assert len(first) == 1 and len(eps) == 1
    assert eps[0]["id"] == first[0]["id"] and eps[0]["session_id"] == "s-two" and eps[0]["last"] >= first[0]["last"]
