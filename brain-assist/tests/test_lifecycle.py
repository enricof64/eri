# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §217: a deploy that does not kill live work. `active_turns`/`draining`
on /health, the restart counters, the note a chat turn cut by a restart leaves
in the history, 1012 on the sockets, the idle-aware deploy script, and the real
launcher (`python -m assist.serve`) under SIGTERM with open streams."""
import asyncio
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

import pytest

from assist import lifecycle, notify, orchestrator, turns
from assist.history import service as history_svc
from conftest import bearer
from test_turns_background import Gate, _connect, _hello, _start_turn  # noqa: F401

H = bearer("sbmcp_e")
ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent


# ── active work ─────────────────────────────────────────────────────────────

def test_active_counts_what_a_restart_would_cut():
    assert lifecycle.active()["active_turns"] == 0

    async def go():
        running = turns.TurnRun("r", "erin", "chat")
        running.task = asyncio.create_task(asyncio.sleep(5))
        running.conn = None                                 # detached
        suspended = turns.TurnRun("s", "erin", "chat")
        suspended.pending = (None, None, None)
        done = turns.TurnRun("d", "erin", "chat")
        done.finished = True
        turns._RUNS.update({"c1": running, "c2": suspended, "c3": done})
        with lifecycle.api_turn(), lifecycle.stream("code_events"):
            a = lifecycle.active()
        running.task.cancel()
        return a

    a = asyncio.run(go())
    assert a["running"] == 1 and a["suspended"] == 1 and a["detached"] == 2
    assert a["api"] == 1 and a["active_turns"] == 3
    assert a["open_streams"] == 1                           # reported, never counted as a turn
    assert lifecycle.active()["api"] == 0 and lifecycle.active()["open_streams"] == 0


def test_health_reports_active_turns_and_draining(client):
    h = client.get("/health").json()
    assert h["status"] == "ok" and h["active_turns"] == 0 and h["draining"] is False
    lifecycle.mark_draining()
    assert client.get("/health").json()["draining"] is True


def test_health_deep_carries_the_lifecycle_block(client):
    lc = client.get("/health/deep").json()["lifecycle"]
    assert lc["counters"]["restarts"] >= 1 and lc["active_turns"] == 0
    assert set(lc["counters"]) == {"restarts", "unclean_restarts", "interrupted_turns",
                                   "suspended_at_shutdown", "action_result_without_pending",
                                   "suspended_saved", "suspended_resumed", "suspended_expired"}
    assert lc["stop_grace_s"] == 45.0 and lc["graceful_s"] == 15.0


# ── counters ────────────────────────────────────────────────────────────────

def test_counters_persist_and_a_killed_process_is_noticed(tmp_path, monkeypatch):
    store = tmp_path / "lc.json"
    monkeypatch.setenv("LIFECYCLE_STORE", str(store))
    lifecycle.startup()
    assert lifecycle.counters()["restarts"] == 1 and lifecycle.counters()["unclean_restarts"] == 0
    lifecycle.bump("interrupted_turns", 2)
    lifecycle.mark_clean({"cancelled": 2})
    lifecycle.reset()
    lifecycle.startup()                                     # after a clean stop
    c = lifecycle.counters()
    assert c["restarts"] == 2 and c["unclean_restarts"] == 0 and c["interrupted_turns"] == 2
    lifecycle.reset()
    lifecycle.startup()                                     # the previous one never stopped cleanly
    c = lifecycle.counters()
    assert c["restarts"] == 3 and c["unclean_restarts"] == 1
    assert json.loads(store.read_text())["running"] is True
    with pytest.raises(ValueError):
        lifecycle.bump("nope")


def test_unwritable_store_never_breaks_the_process(tmp_path, monkeypatch):
    monkeypatch.setenv("LIFECYCLE_STORE", str(tmp_path / "missing" / "lc.json"))
    lifecycle.startup()
    lifecycle.bump("restarts")
    assert lifecycle.counters()["restarts"] == 2            # kept in memory


def test_drain_budget_never_exceeds_the_stop_grace(monkeypatch):
    monkeypatch.setenv("TURN_DRAIN_S", "30")
    monkeypatch.setenv("STOP_GRACE_S", "45")
    monkeypatch.setenv("SHUTDOWN_GRACEFUL_S", "15")
    # SIGTERM not seen (another launcher): assume uvicorn spent its whole timeout
    assert lifecycle.drain_budget() == 45 - lifecycle.GRACE_MARGIN_S - 15
    monkeypatch.setenv("TURN_DRAIN_S", "10")
    assert lifecycle.drain_budget() == 10
    monkeypatch.setenv("TURN_DRAIN_S", "20")
    lifecycle.mark_draining()
    assert lifecycle.drain_budget() == 20                   # idle server: nothing spent yet


def test_loop_lag_stats():
    assert lifecycle.lag_stats() == {"samples": 0}
    for ms in (1.0, 2.0, 40.0):
        lifecycle.lag_sample(ms)
    s = lifecycle.lag_stats()
    assert s["samples"] == 3 and s["max_ms"] == 40.0 and s["last_ms"] == 40.0 and s["p99_ms"] == 40.0


def test_loop_lag_worker_measures_a_blocked_loop(monkeypatch):
    monkeypatch.setenv("LOOP_LAG_WORKER", "1")
    monkeypatch.setattr(lifecycle, "LAG_INTERVAL_S", 0.05)

    async def go():
        lifecycle.start_lag_monitor()
        await asyncio.sleep(0.12)
        time.sleep(0.3)                                     # block the loop
        await asyncio.sleep(0.12)
        await lifecycle.stop_lag_monitor()

    asyncio.run(go())
    assert lifecycle.lag_stats()["max_ms"] >= 200


# ── the note a restart leaves ───────────────────────────────────────────────

def _st(sess, cid, client="chat"):
    from assist.orchestrator import TurnState
    binding = history_svc.Binding(conversation_id=cid, owner="erin", channel="app")
    return TurnState(messages=[{"role": "user", "content": "scrivi il riassunto"}],
                     tools=[], model="m", route=None,
                     ctx=types.SimpleNamespace(session=sess, turn_id="t7"), t0=0.0,
                     turn_id="t7", user_compact="scrivi il riassunto", user_index=0,
                     binding=binding, input_kind="text", client=client, executed={"remember": True})


def _rows(cid):
    import sqlite3
    c = sqlite3.connect(os.environ["CHAT_HISTORY_STORE"])
    try:
        return c.execute("SELECT role, content, meta FROM messages WHERE conversation_id=? "
                         "ORDER BY seq", (cid,)).fetchall()
    finally:
        c.close()


def test_a_chat_turn_cut_by_a_restart_leaves_a_note(client, fake):
    fake.add_token("sbmcp_e", "erin", ["erin"])
    fake.llm_reply("ok")
    cid = client.post("/v1/assist", json={"text": "ciao"}, headers=H).json()["conversation_id"]
    before = len(_rows(cid))
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False, device_tools={}, history=[])
    st = _st(sess, cid)
    orchestrator.note_interrupted(st)                       # not restarting: a chat turn leaves nothing
    assert st.recorded is False and len(_rows(cid)) == before
    lifecycle.mark_draining()
    orchestrator.note_interrupted(st)
    rows = _rows(cid)
    assert len(rows) == before + 2
    assert rows[-1][1].startswith(orchestrator.RESTART_NOTE) and "remember" in rows[-1][1]
    assert rows[-2][1] == "scrivi il riassunto"             # what history already holds, nothing more
    assert json.loads(rows[-2][2])["turn_id"] == "t7"       # the re-send finds it again
    assert lifecycle.counters()["interrupted_turns"] == 1
    orchestrator.note_interrupted(st)                       # idempotent
    assert len(_rows(cid)) == before + 2 and lifecycle.counters()["interrupted_turns"] == 1


def test_a_voice_turn_keeps_its_ordinary_note_while_draining(client, fake):
    fake.add_token("sbmcp_e", "erin", ["erin"])
    fake.llm_reply("ok")
    cid = client.post("/v1/assist", json={"text": "ciao"}, headers=H).json()["conversation_id"]
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False, device_tools={}, history=[])
    lifecycle.mark_draining()
    orchestrator.note_interrupted(_st(sess, cid, client="assist"))
    assert _rows(cid)[-1][1].startswith("Turno interrotto: eseguite remember")
    assert lifecycle.counters()["interrupted_turns"] == 0


def test_shutdown_ends_a_suspended_chat_turn_with_a_note_and_no_push(client, fake, monkeypatch):
    fake.add_token("sbmcp_e", "erin", ["erin"])
    fake.llm_reply("ok")
    sent = []

    async def fake_notify(*a, **k):
        sent.append((a, k))
    monkeypatch.setattr(notify, "notify", fake_notify)
    cid = client.post("/v1/assist", json={"text": "ciao"}, headers=H).json()["conversation_id"]
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False, device_tools={}, history=[])
    sess.pending = _st(sess, cid)
    run = turns.TurnRun("t7", "erin", "chat", "scrivi il riassunto")
    run.sess, run.pending = sess, (None, None, None)
    turns.reserve(cid, run)

    async def go():
        lifecycle.mark_draining()
        return await turns.shutdown(1.0)
    out = client.portal.call(go)
    assert out["suspended"] == 1 and out["cancelled"] == 0
    assert run.finished and run.status == "error"
    assert _rows(cid)[-1][1].startswith(orchestrator.RESTART_NOTE)
    assert lifecycle.counters()["suspended_at_shutdown"] == 1
    assert lifecycle.counters()["interrupted_turns"] == 1
    assert sent == []
    st = turns.state(cid)
    assert st["status"] == "error" and st["error"] == "interrupted"


def test_shutdown_cancels_a_slow_chat_turn_and_it_says_interrupted(client, fake, monkeypatch):
    fake.add_token("sbmcp_e", "erin", ["erin"])
    gate = Gate()
    monkeypatch.setattr(orchestrator, "_llm_step", gate.step)
    sent = []

    async def fake_notify(*a, **k):
        sent.append(1)
        return notify.DeliveryResult(user_id="erin", category="message", requested="push",
                                     delivered=True, notification_id="n")
    monkeypatch.setattr(notify, "notify", fake_notify)
    try:
        with _connect(client) as ws:
            _hello(ws)
            cid = _start_turn(ws)
        assert lifecycle.active()["running"] == 1           # detached, still running
        assert lifecycle.active()["detached"] == 1

        async def go():
            lifecycle.mark_draining()
            return await turns.shutdown(0.2)
        out = client.portal.call(go)
        assert out["left_after_drain"] == 1 and out["cancelled"] == 1
        st = turns.state(cid)
        assert st["status"] == "error" and st["error"] == "interrupted"
        rows = _rows(cid)
        assert rows[-1][1].startswith(orchestrator.RESTART_NOTE)
        assert sent == []
    finally:
        gate.release.set()


def test_shutdown_never_outlives_the_stop_grace(monkeypatch):
    """A turn that outlives the drain plus a push still in its grace must not push
    the shutdown past the container's grace (Docker's SIGKILL would skip the
    cleanup and the next start would count an unclean restart)."""
    monkeypatch.setenv("STOP_GRACE_S", "10")        # 10 - 8 s margin: ~2 s usable
    monkeypatch.setenv("TURN_DRAIN_S", "20")
    monkeypatch.setenv("TURN_NOTIFY_GRACE_S", "30")

    async def go():
        slow = turns.TurnRun("s", "erin", "chat")
        slow.task = asyncio.create_task(asyncio.sleep(60))
        turns._RUNS["c-slow"] = slow
        late_push = asyncio.create_task(asyncio.sleep(60))     # a push in its grace window
        turns._PENDING_NOTIFY.add(late_push)
        lifecycle.mark_draining()
        t0 = time.monotonic()
        out = await turns.shutdown(lifecycle.drain_budget())
        late_push.cancel()
        return time.monotonic() - t0, out

    elapsed, out = asyncio.run(go())
    assert out["cancelled"] == 1
    assert elapsed < 20, elapsed                     # budget ~2 s + the 1 s floor, not 20 + 35 + 5 (wide: a slow runner)


def test_a_resent_message_after_a_restart_note_reuses_the_stored_message(client, fake, monkeypatch):
    """The turn was cut by a restart (note written, attachment recorded); the client
    sends the same turn_id again to the new process: one user message, its
    attachments kept, the answer recorded."""
    fake.add_token("sbmcp_e", "erin", ["erin"])
    fake.llm_reply("primo")
    cid = client.post("/v1/assist", json={"text": "ciao"}, headers=H).json()["conversation_id"]
    sess = types.SimpleNamespace(conversation_id=cid, conversation_new=False, device_tools={}, history=[])
    st = _st(sess, cid)
    st.attachments_meta = [{"name": "bolletta.pdf", "mime": "application/pdf", "size": 10, "kind": "file"}]
    lifecycle.mark_draining()
    orchestrator.note_interrupted(st)               # the restart note
    lifecycle.reset()                               # ... and the new process
    assert turns.state(cid)["status"] in ("none", "done", "error")

    fake.llm_reply("risposta dopo il riavvio")
    with _connect(client) as ws:
        _hello(ws)
        ws.send_text(json.dumps({"type": "text", "turn_id": "t7", "text": "scrivi il riassunto",
                                 "conversation_id": cid}))
        done = None
        while done is None:
            d = json.loads(ws.receive_text())
            if d["type"] == "done":
                done = d
    import sqlite3
    c = sqlite3.connect(os.environ["CHAT_HISTORY_STORE"])
    try:
        users = c.execute("SELECT id, content, meta FROM messages WHERE conversation_id=? AND role='user' "
                          "AND content=?", (cid, "scrivi il riassunto")).fetchall()
        assert len(users) == 1 and json.loads(users[0][2])["turn_id"] == "t7"
        names = [r[0] for r in c.execute("SELECT name FROM attachments WHERE message_id=?", (users[0][0],))]
        assert names == ["bolletta.pdf"]
        answers = [r[0] for r in c.execute("SELECT content FROM messages WHERE conversation_id=? "
                                           "AND role='assistant' ORDER BY seq", (cid,))]
    finally:
        c.close()
    # first answer, the restart note, then the re-run turn's own answer
    assert len(answers) == 3 and answers[1].startswith(orchestrator.RESTART_NOTE)
    assert answers[2] and not answers[2].startswith(orchestrator.RESTART_NOTE)


# ── sockets ─────────────────────────────────────────────────────────────────

def test_a_turn_that_races_in_while_draining_is_refused_with_1012(client, fake):
    fake.add_token("sbmcp_e", "erin", ["erin"])
    from starlette.websockets import WebSocketDisconnect
    with _connect(client) as ws:
        _hello(ws)
        lifecycle.mark_draining()
        ws.send_text(json.dumps({"type": "ping"}))
        assert json.loads(ws.receive_text())["type"] == "pong"      # not a turn: still answered
        ws.send_text(json.dumps({"type": "text", "turn_id": "t1", "text": "ciao"}))
        err = json.loads(ws.receive_text())
        assert err["type"] == "error" and err["code"] == "server.restarting"
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_text()
        assert e.value.code == 1012
    assert lifecycle.active()["active_turns"] == 0


def test_an_action_result_without_a_pending_turn_is_counted(client, fake):
    fake.add_token("sbmcp_e", "erin", ["erin"])
    with _connect(client) as ws:
        _hello(ws)
        ws.send_text(json.dumps({"type": "action_result", "id": "call_1", "ok": True}))
        err = json.loads(ws.receive_text())
        assert err["code"] == "action.unexpected"
    assert lifecycle.counters()["action_result_without_pending"] == 1


# ── the deploy helper ───────────────────────────────────────────────────────

def _fake_docker(tmp_path, answers):
    """A `docker` that answers the probe from a list, one per call, and logs the rest."""
    (tmp_path / "answers").write_text("\n".join(answers) + "\n")
    log = tmp_path / "docker.log"
    exe = tmp_path / "docker"
    exe.write_text(f"""#!/usr/bin/env bash
echo "$@" >> {log}
case "$*" in
  *" exec "*)
    n=$(head -n1 {tmp_path}/answers); tail -n +2 {tmp_path}/answers > {tmp_path}/answers.tmp
    mv {tmp_path}/answers.tmp {tmp_path}/answers
    [ -n "$n" ] && echo "$n" ;;
  *" up "*) exit 0 ;;
esac
""")
    exe.chmod(0o755)
    return log


def _deploy(tmp_path, *args):
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"}
    return subprocess.run(["bash", str(REPO / "scripts" / "deploy-when-idle.sh"), *args],
                          capture_output=True, text=True, env=env, timeout=60)


def test_deploy_script_waits_for_idle_then_deploys(tmp_path):
    log = _fake_docker(tmp_path, ["2", "1", "0"])
    r = _deploy(tmp_path, "-i", "1", "--", "-f", "x.yml")
    assert r.returncode == 0, r.stderr
    assert "2 active turn(s)" in r.stdout and "idle after" in r.stdout
    calls = log.read_text().splitlines()
    assert sum(" exec " in c for c in calls) == 3
    assert calls[-1] == "compose -f x.yml up -d brain-assist"


def test_deploy_script_deploys_anyway_after_the_timeout_and_says_so(tmp_path):
    log = _fake_docker(tmp_path, ["3"] * 50)
    r = _deploy(tmp_path, "-t", "0", "-i", "1")
    assert r.returncode == 0 and "forced" in r.stdout
    assert log.read_text().splitlines()[-1] == "compose up -d brain-assist"


def test_deploy_script_dry_run_and_unanswering_service(tmp_path):
    log = _fake_docker(tmp_path, ["0"])
    r = _deploy(tmp_path, "-n")
    assert r.returncode == 0 and "dry run" in r.stdout
    assert " up " not in log.read_text()
    _fake_docker(tmp_path, [""])
    r = _deploy(tmp_path, "-n")
    assert "not answering" in r.stdout


# ── the real launcher under SIGTERM ─────────────────────────────────────────

def _pin(path, name):
    m = re.search(rf"^{name}==([0-9][^\s\\]*)", Path(path).read_text(), re.M)
    return m.group(1) if m else None


def test_ci_and_image_pin_the_same_uvicorn():
    """The SIGTERM behaviour below was verified on the version the image ships."""
    assert _pin(REPO / ".github" / "requirements-ci.lock", "uvicorn") == \
        _pin(ROOT / "requirements.lock", "uvicorn") is not None


def _uvicorn_matches_lock() -> bool:
    import uvicorn
    return uvicorn.__version__ == _pin(ROOT / "requirements.lock", "uvicorn")


needs_lock_uvicorn = pytest.mark.skipif(
    not _uvicorn_matches_lock(),
    reason="the installed uvicorn is not the one in brain-assist/requirements.lock")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _spawn(tmp_path, app, **extra):
    port = _free_port()
    # The suite's stores live under one temp dir (conftest): the subprocess gets
    # its own, or its startup recovery would run on rows other tests left behind.
    shared = os.path.dirname(os.environ["LIFECYCLE_STORE"])
    own = {k: v.replace(shared, str(tmp_path / "stores")) for k, v in os.environ.items()
           if v.startswith(shared)}
    (tmp_path / "stores").mkdir(exist_ok=True)
    (tmp_path / "stores" / "calls-audio").mkdir(exist_ok=True)
    env = {**os.environ, **own,
           "PYTHONPATH": os.pathsep.join([str(ROOT), str(ROOT / "tests"),
                                          str(REPO / "packages")]),
           "ASSIST_APP": app, "ASSIST_HOST": "127.0.0.1", "ASSIST_PORT": str(port),
           "DRAIN_MARKER": str(tmp_path / "marker.json"),
           "LIFECYCLE_STORE": str(tmp_path / "lifecycle.json"),
           "DATA_DIR": str(tmp_path), "DATA_PERMS": "keep",
           "SHUTDOWN_GRACEFUL_S": "4", "STOP_GRACE_S": "30", "TURN_DRAIN_S": "20",
           "LOOP_LAG_WORKER": "0", **extra}
    proc = subprocess.Popen([sys.executable, "-m", "assist.serve"], cwd=str(ROOT), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    import httpx
    deadline = time.time() + 120
    while time.time() < deadline:
        if proc.poll() is not None:
            raise AssertionError("server exited early:\n" + (proc.stdout.read() if proc.stdout else ""))
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                return proc, port
        except httpx.HTTPError:
            time.sleep(0.2)
    proc.kill()
    raise AssertionError("server did not start")


def _read_stream(port, path, out, started):
    import httpx
    try:
        with httpx.stream("GET", f"http://127.0.0.1:{port}{path}", timeout=60) as r:
            started.set()
            for line in r.iter_lines():
                out.append(line)
    except Exception as e:  # noqa: BLE001 - a cut stream is a result, not an error here
        out.append(f"!! {type(e).__name__}")


@needs_lock_uvicorn
def test_sigterm_with_open_streams_runs_the_shutdown_within_budget(tmp_path):
    from websockets.sync.client import connect
    from websockets.exceptions import ConnectionClosed
    proc, port = _spawn(tmp_path, "drain_app:app")
    killed = False
    try:
        turn_out, stubborn_out = [], []
        started = [threading.Event(), threading.Event()]
        threads = [threading.Thread(target=_read_stream, args=(port, "/turn-stream", turn_out, started[0])),
                   threading.Thread(target=_read_stream, args=(port, "/stubborn-stream", stubborn_out, started[1]))]
        for t in threads:
            t.start()
        assert all(e.wait(10) for e in started)
        ws = connect(f"ws://127.0.0.1:{port}/ws").__enter__()
        assert ws.recv(timeout=5) == "ready"
        import httpx
        h = httpx.get(f"http://127.0.0.1:{port}/health").json()
        assert h["api"] == 1 and h["active_turns"] == 1 and h["draining"] is False

        t0 = time.time()
        proc.send_signal(signal.SIGTERM)
        with pytest.raises(ConnectionClosed) as closed:
            while True:
                ws.recv(timeout=10)
        assert closed.value.rcvd.code == 1012               # service restart: reconnect at once
        try:
            proc.wait(timeout=40)           # STOP_GRACE_S (30) + 10
        except subprocess.TimeoutExpired:
            killed = True
            proc.kill()
        elapsed = time.time() - t0
        assert not killed, "the process did not stop by itself: the lifespan was never reached"
        assert elapsed < 30                                  # inside the (30 s) grace: that is the claim, not a speed
        for t in threads:
            t.join(10)
        marker = json.loads((tmp_path / "marker.json").read_text())
        assert marker["draining"] is True and marker["summary"]["api"] == 1
        # the stream that works said goodbye itself, with the last chunk and [DONE]
        text = "\n".join(turn_out)
        assert "server.restarting" in text and text.rstrip().endswith("data: [DONE]")
        # the stubborn one was ended by uvicorn's timeout, not left to the SIGKILL
        assert not any(t.is_alive() for t in threads)
        lc = json.loads((tmp_path / "lifecycle.json").read_text())
        assert lc["clean"] is True and lc["running"] is False and lc["restarts"] == 1
    finally:
        if proc.poll() is None:
            proc.kill()


@needs_lock_uvicorn
def test_a_killed_process_is_counted_at_the_next_start(tmp_path):
    proc, _port = _spawn(tmp_path, "drain_app:app")
    proc.kill()
    proc.wait(10)
    proc2, _ = _spawn(tmp_path, "drain_app:app")
    try:
        lc = json.loads((tmp_path / "lifecycle.json").read_text())
        assert lc["restarts"] == 2 and lc["unclean_restarts"] == 1 and lc["previous_clean"] is False
    finally:
        proc2.send_signal(signal.SIGTERM)
        proc2.wait(40)


@needs_lock_uvicorn
def test_the_real_app_stops_on_sigterm_and_reports_active_turns(tmp_path):
    proc, port = _spawn(tmp_path, "assist.main:app")
    try:
        import httpx
        h = httpx.get(f"http://127.0.0.1:{port}/health", timeout=5).json()
        assert h["active_turns"] == 0 and h["draining"] is False
        deep = httpx.get(f"http://127.0.0.1:{port}/health/deep", timeout=10).json()
        assert deep["lifecycle"]["counters"]["restarts"] == 1
        t0 = time.time()
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=40)
        assert time.time() - t0 < 30
        lc = json.loads((tmp_path / "lifecycle.json").read_text())
        assert lc["clean"] is True
    finally:
        if proc.poll() is None:
            proc.kill()
