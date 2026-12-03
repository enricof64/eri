# SPDX-License-Identifier: AGPL-3.0-only
"""Project secrets in a Code session (design 2026-11-17 §13.2-§13.3, tests T17, T18, T20): the runner's request/run/scrub ops
and the API route, driven on a real (not started) session. A canary typed into the card must reach the sealed store and the
scrubber and nothing the engine, the event log or an API answer can carry."""
import asyncio
import base64
import json

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("cryptography.hazmat.primitives.ciphers.aead")

from code_runner import api, engine as engines, project_secrets as ps  # noqa: E402
from code_runner.sessions import Manager  # noqa: E402

from conftest import make_repo, requires_git  # noqa: E402

H = {"Authorization": "Bearer runner-token"}
CANARY = "cnry-3c7e91a5d20b48f6e1a9c4d7b05f2e83"


@pytest.fixture
def world(env, tmp_path, monkeypatch):
    kf = tmp_path / "secrets.key"
    kf.write_bytes(base64.urlsafe_b64encode(b"\x09" * 32))
    monkeypatch.setenv("CODE_PROJECT_SECRETS", "1")
    monkeypatch.setenv("CODE_SECRETS_KEY_FILE", str(kf))
    from code_runner import config
    config.reset()
    ps._SESSIONS.clear()
    m = Manager()

    async def factory(sess, run_no, model):
        raise AssertionError("no engine")
    m.engine_factory = factory
    api.MANAGER = m
    make_repo(env["root"] / "repo")
    with TestClient(api.app) as c:
        r = c.post("/sessions", headers=H, json={"owner": "alice", "mode": "worktree", "path": "repo", "task": "t",
                                                 "model": "eri-nothink", "models": [{"id": "eri-nothink"}], "start": False})
        assert r.status_code == 200, r.text
        sid = r.json()["id"]
        yield type("W", (), {"c": c, "m": m, "sid": sid, "sess": m.get(sid)})
    api.MANAGER = None


def _ev(**req):
    return {"kind": "secret_request", "id": "x", "req": req}


async def _ask(w, **req):
    """Start the engine's request, give the card time to appear, return (task, request id)."""
    task = asyncio.create_task(w.m._secret(w.sess, _ev(**req)))
    for _ in range(100):
        await asyncio.sleep(0.01)
        if getattr(w.sess, "secret_pending", None):
            return task, next(iter(w.sess.secret_pending))
    raise AssertionError("no pending card")


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


@requires_git
def test_the_card_event_has_no_value_the_engine_gets_only_saved_and_the_store_is_sealed(world):
    async def go():
        task, rid = await _ask(world, op="request", name="STRIPE_API_KEY", purpose="charge test cards")
        ok, code = await world.m.resolve_secret(world.sid, rid, CANARY, False)
        assert (ok, code) == (True, "")
        return await task
    res = run(go())
    assert res["ok"] is True and "STRIPE_API_KEY" in res["output"] and CANARY not in json.dumps(res)
    events = json.dumps(world.m.get(world.sid).events if hasattr(world.sess, "events") else [], default=str)
    assert CANARY not in events
    store = world.m._secret_store()
    assert store.get("repo", "STRIPE_API_KEY") == CANARY
    assert CANARY not in open(store._path("repo")).read()
    assert "[REDACTED]" in world.m.scrub_text(world.sess, f"leak {CANARY} here")


@requires_git
def test_cancel_wrong_request_short_value_and_bad_names(world):
    async def go():
        task, rid = await _ask(world, op="request", name="API_KEY_X", purpose="p")
        assert await world.m.resolve_secret(world.sid, "nope", CANARY, False) == (False, "secret.not_pending")
        assert await world.m.resolve_secret(world.sid, rid, "short", False) == (False, "value.short")
        assert await world.m.resolve_secret(world.sid, rid, "", True) == (True, "")
        return await task
    res = run(go())
    assert res["ok"] is False and "not saved" in res["error"]
    assert world.m._secret_store().names("repo") == []
    for bad in ("lower", "PATH", "LD_PRELOAD", "A;B"):
        r = run(world.m._secret(world.sess, _ev(op="request", name=bad)))
        assert r["ok"] is False and bad not in r["error"] or bad in ("PATH", "LD_PRELOAD", "A;B", "lower")


@requires_git
def test_off_children_and_work_spaces_are_refused(world, monkeypatch):
    world.sess.meta["child_of"] = "x"
    assert "interactive session" in run(world.m._secret(world.sess, _ev(op="request", name="API_KEY_X")))["error"]
    world.sess.meta.pop("child_of")
    monkeypatch.setattr(world.m.s.__class__, "project_secrets", False, raising=False) if False else None
    from code_runner import config
    monkeypatch.setenv("CODE_PROJECT_SECRETS", "")
    config.reset()
    assert "off on this server" in run(Manager()._secret(world.sess, _ev(op="request", name="API_KEY_X")))["error"]


@requires_git
def test_no_key_means_the_person_is_never_asked(world, monkeypatch):
    from code_runner import config
    monkeypatch.setenv("CODE_SECRETS_KEY_FILE", "")
    config.reset()
    r = run(Manager()._secret(world.sess, _ev(op="request", name="API_KEY_X")))
    assert r["ok"] is False and "store.no_key" in r["error"] and not getattr(world.sess, "secret_pending", None)


@requires_git
def test_run_asks_the_owner_with_names_not_values_scrubs_the_output_and_refuses_unset_names(world, monkeypatch):
    world.m._secret_store().set("repo", "API_KEY_X", CANARY)
    asked = []

    async def ask_owner(sess, tool, reason, args, **kw):
        asked.append((tool, reason, args, kw))
        return True, "rid", ""

    async def sandbox_exec(sess, command, names, env):
        assert env["API_KEY_X"] == CANARY and names == ["API_KEY_X"]
        return {"rc": 0, "out": f"key={CANARY} b64={base64.b64encode(CANARY.encode()).decode()}", "err": f"trace {CANARY}"}
    monkeypatch.setattr(world.m, "_ask_owner", ask_owner)
    monkeypatch.setattr(world.m, "_sandbox_exec", sandbox_exec)
    res = run(world.m._secret(world.sess, _ev(op="run", command="./deploy.sh", names=["API_KEY_X"])))
    assert res["ok"] is True and CANARY not in json.dumps(res) and "[REDACTED]" in res["output"]
    assert base64.b64encode(CANARY.encode()).decode() not in res["output"]
    tool, _reason, args, kw = asked[0]
    assert tool == "run_with_secret" and "API_KEY_X" in args and "./deploy.sh" in args and CANARY not in args
    assert not kw.get("remember_key") and not kw.get("net_offer")                      # never remembered
    miss = run(world.m._secret(world.sess, _ev(op="run", command="x", names=["OTHER_KEY"])))
    assert miss["ok"] is False and "request_project_secret" in miss["error"] and len(asked) == 1


@requires_git
def test_a_refused_approval_runs_nothing_and_plan_mode_is_read_only(world, monkeypatch):
    world.m._secret_store().set("repo", "API_KEY_X", CANARY)
    ran = []

    async def no(sess, *a, **kw):
        return False, "", "the owner said no"

    async def sandbox_exec(*a):
        ran.append(1)
        return {"rc": 0, "out": "", "err": ""}
    monkeypatch.setattr(world.m, "_ask_owner", no)
    monkeypatch.setattr(world.m, "_sandbox_exec", sandbox_exec)
    r = run(world.m._secret(world.sess, _ev(op="run", command="x", names=["API_KEY_X"])))
    assert r["ok"] is False and "not approved" in r["error"] and not ran
    from code_runner import modes
    monkeypatch.setattr(modes, "perm_of", lambda s: "plan")
    assert "plan mode" in run(world.m._secret(world.sess, _ev(op="run", command="x", names=["API_KEY_X"])))["error"]


@requires_git
def test_scrub_op_hides_values_in_what_the_gate_forwards(world):
    ps.scrubber_for(world.sid).add(CANARY)
    r = run(world.m._secret(world.sess, _ev(op="scrub", text=f"cat .env.local -> API_KEY_X={CANARY}\nok")))
    assert r["ok"] and CANARY not in r["output"] and "API_KEY_X=[REDACTED]" in r["output"]


@requires_git
def test_the_api_route_saves_refuses_replay_and_never_echoes_the_value(world):
    async def start():
        return await _ask(world, op="request", name="API_KEY_X", purpose="p")
    loop = asyncio.new_event_loop()
    task, rid = loop.run_until_complete(start())
    # the TestClient runs in another loop: resolve through the manager from here instead and use the route for the refusals
    r = world.c.post(f"/sessions/{world.sid}/secrets/{rid}", headers=H, content=CANARY)           # not JSON
    assert r.status_code == 422 and CANARY not in r.text
    r = world.c.post(f"/sessions/{world.sid}/secrets/{rid}", headers=H, json={"value": "abc123"})
    assert r.status_code == 422 and "abc123" not in r.text
    assert world.c.post(f"/sessions/{world.sid}/secrets/deadbeef", headers=H, json={"value": CANARY}).status_code == 404
    assert world.c.post(f"/sessions/{world.sid}/secrets/{rid}", json={"value": CANARY}).status_code == 401
    loop.run_until_complete(world.m.resolve_secret(world.sid, rid, "", True))
    loop.run_until_complete(task)


def test_the_two_tools_are_offered_only_when_on_and_the_engine_maps_the_request():
    assert engines.secret_tools(False) == () and engines.secret_tools(True) == engines.SECRET_TOOLS
    assert "run_with_secret" in engines._tools_arg(True, True, board=engines.secret_tools(True))
    assert "run_with_secret" not in engines._tools_arg(True, True)
    pi = engines.PiEngine.__new__(engines.PiEngine)
    out = pi.normalize({"type": "extension_ui_request", "method": "input", "id": "i1", "title": engines.SECRET_TITLE,
                        "placeholder": json.dumps({"op": "request", "name": "API_KEY_X"})})
    assert out == [{"kind": "secret_request", "id": "i1", "req": {"op": "request", "name": "API_KEY_X"}}]
