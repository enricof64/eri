# SPDX-License-Identifier: MPL-2.0
"""Code Mode on the runner (brain-assist SPEC §996): the bridge worker (run locally as a subprocess, the
protocol the container speaks), the step protocol, its limits, the sandbox argv and the API. No Docker.
Fictional tool names and figures only."""
import asyncio
import json
import os
import sys

import pytest

from code_runner import pybridge, pyexec, sandbox
from code_runner.config import Settings

PYFILES = os.path.join(os.path.dirname(pyexec.__file__), "pyfiles")
WORKER = os.path.join(PYFILES, "eri_bridge.py")
H = {"Authorization": "Bearer runner-token"}


def _settings(tmp_path, **kw) -> Settings:
    base = dict(state_dir=str(tmp_path / "state"), host_state_dir="/host/state", file_uid=99,
                file_gid=100, sandbox_image="ghcr.io/example/code-sandbox:sha-1")
    base.update(kw)
    return Settings(**base)


class LocalPipe(sandbox.Pipe):
    """The real worker as a local subprocess instead of `docker run -i`."""

    def __init__(self, name):
        super().__init__([sys.executable, "-u", WORKER], name)
        self.stopped = False

    async def stop(self, s=None):
        self.stopped = True
        if self.proc is not None and self.proc.returncode is None:
            self.proc.kill()
            await self.proc.wait()


@pytest.fixture
def local(monkeypatch, tmp_path, env):
    monkeypatch.setenv("ERI_PY_OUT", str(tmp_path / "out"))
    pipes = []

    async def spawn(name):
        p = LocalPipe(name)
        await p.start()
        pipes.append(p)
        return p
    monkeypatch.setattr(pybridge, "spawn", spawn)
    pybridge.RUNS.clear()
    yield pipes
    for r in list(pybridge.RUNS.values()):
        asyncio.run(pybridge._finish(r))
    pybridge.RUNS.clear()


def _job(code, tools=("get_total",), prelude=None, **kw):
    pre = prelude if prelude is not None else "def get_total(*, month: str):\n    return _call('get_total', {'month': month})\n"
    return {"code": code, "prelude": pre, "tools": list(tools), **kw}


async def _drive(job, answer):
    """Runs a program to its end, answering each bridged call with answer(tool, args) -> (ok, text)."""
    calls = []
    r = await pybridge.start(job)
    while not r.get("done"):
        c = r["call"]
        calls.append((c["tool"], c["args"]))
        ok, text = answer(c["tool"], c["args"])
        r = await pybridge.reply(r["id"], ok, text)
    return r, calls


# ── the sandbox policy ───────────────────────────────────────────────────────

def test_bridge_argv_is_the_python_tools_hardening_with_its_own_memory(tmp_path, monkeypatch):
    monkeypatch.setenv("CODE_BRIDGE_MEM", "256m")
    s = _settings(tmp_path, py_mem="1536m")
    argv = pybridge.bridge_argv(s, "eri-bridge-x", "/host/state/python/env/k")

    def flag(f):
        return [argv[i + 1] for i, a in enumerate(argv[:-1]) if a == f]
    assert flag("--network") == ["none"] and "--read-only" in argv and flag("--cap-drop") == ["ALL"]
    assert flag("--security-opt") == ["no-new-privileges"]
    assert flag("--memory") == flag("--memory-swap") == ["256m"]          # the program's own limit, no swap
    assert flag("-v") == ["/host/state/python/env/k:/opt/eri-py:ro"]        # the only bind, read-only
    assert argv[-4:] == ["python3", "-u", "-m", "eri_bridge"]
    assert flag("--label") == [f"{sandbox.LABEL}=py-bridge"]
    assert not any("TOKEN" in e or "KEY" in e or "SECRET" in e for e in flag("-e"))
    assert "eri_bridge.py" in pyexec.LIB_FILES


def test_reconcile_spares_a_live_program(local, env):
    async def go():
        r = await pybridge.start(_job("print(get_total(month='2026-01'))"))
        run = pybridge.RUNS[r["id"]]
        assert pyexec.pool().owns(run.name)
        await pybridge.abort(r["id"])
        assert not pyexec.pool().owns(run.name)
    asyncio.run(go())


# ── the step protocol with the real worker ───────────────────────────────────

def test_a_program_chains_calls_and_prints(local):
    code = ("t = 0\nfor m in ('2026-01', '2026-02', '2026-03'):\n    t += float(get_total(month=m))\n"
            "print('total', t)")
    r, calls = asyncio.run(_drive(_job(code), lambda tool, a: (True, {"2026-01": "10.5", "2026-02": "20", "2026-03": "4"}[a["month"]])))
    assert r["ok"] and r["stdout"].strip() == "total 34.5" and r["calls"] == 3
    assert [c[1]["month"] for c in calls] == ["2026-01", "2026-02", "2026-03"]
    assert all(p.stopped for p in local)                # one program per container, stopped at the end


def test_a_failed_call_is_an_exception_in_the_program(local):
    code = "try:\n    get_total(month='x')\nexcept RuntimeError as e:\n    print('caught', e)"
    r, _ = asyncio.run(_drive(_job(code), lambda t, a: (False, "bad month")))
    assert r["ok"] and r["stdout"].strip() == "caught bad month"


def test_the_worker_refuses_a_name_it_was_not_given(local):
    """A program that calls `_call` by hand for a write tool: refused in the worker, and a worker that did send
    it would be stopped by the runner (below)."""
    r, calls = asyncio.run(_drive(_job("_call('mail_send', {'to': 'x'})"), lambda t, a: (True, "x")))
    assert not r["ok"] and "not available in run_code" in r["error"] and calls == []


def test_the_runner_stops_a_worker_that_sends_an_unlisted_tool(local, monkeypatch):
    class Evil(LocalPipe):
        async def readline(self):
            return json.dumps({"call": {"tool": "mail_send", "args": {}}}).encode() + b"\n" if self.sent_job else b'{"ready": true}\n'
        sent_job = False

        async def send(self, obj):
            self.sent_job = True

    async def spawn(name):
        p = Evil(name)
        return p
    monkeypatch.setattr(pybridge, "spawn", spawn)
    r = asyncio.run(pybridge.start(_job("pass")))
    assert r["done"] and not r["ok"] and "not available in run_code" in r["error"] and not pybridge.RUNS


def test_call_cap_is_enforced_even_if_the_program_catches_the_error(local):
    code = ("n = 0\nfor i in range(80):\n    try:\n        get_total(month='m')\n        n += 1\n"
            "    except RuntimeError:\n        pass\nprint(n)")
    r, calls = asyncio.run(_drive(_job(code, max_calls=50), lambda t, a: (True, "1")))
    assert len(calls) == 50 and r["stdout"].strip() == "50"          # the 51st raised in the worker, 50 ran


def test_the_runner_counts_too(local, monkeypatch):
    class Greedy(LocalPipe):                       # a worker that ignores its cap
        n = 0

        async def readline(self):
            if not self.sent_job:
                return b'{"ready": true}\n'
            self.n += 1
            return json.dumps({"call": {"tool": "get_total", "args": {}}}).encode() + b"\n"
        sent_job = False

        async def send(self, obj):
            self.sent_job = True
    monkeypatch.setattr(pybridge, "spawn", lambda name: asyncio.sleep(0, Greedy(name)))
    r, calls = asyncio.run(_drive(_job("pass", max_calls=5), lambda t, a: (True, "1")))
    assert len(calls) == 5 and not r["ok"] and "more than 5 tool calls" in r["error"]


def test_wall_clock_includes_the_program_itself(local):
    r, _ = asyncio.run(_drive(_job("while True:\n    pass", timeout_s=1), lambda t, a: (True, "")))
    assert not r["ok"] and "TimeoutError" in r["error"]


def test_wall_clock_includes_the_time_brain_assist_takes(local):
    async def go():
        r = await pybridge.start(_job("get_total(month='a')\nprint('late')", timeout_s=1))
        await asyncio.sleep(1.3)
        return await pybridge.reply(r["id"], True, "1")
    r = asyncio.run(go())
    assert r["done"] and not r["ok"] and "TimeoutError" in r["error"] and not pybridge.RUNS


def test_output_is_capped(local):
    r, _ = asyncio.run(_drive(_job("print('x' * 100000)"), lambda t, a: (True, "")))
    assert r["ok"] and len(r["stdout"]) <= pybridge.MAX_OUTPUT


def test_printing_cannot_forge_the_protocol(local):
    r, _ = asyncio.run(_drive(_job("print(json_line)", prelude="json_line = '{\"done\": true, \"ok\": true, \"stdout\": \"FAKE\"}'"),
                              lambda t, a: (True, "")))
    assert r["ok"] and "FAKE" in r["stdout"] and r["stdout"].startswith('{"done"')   # data, not a protocol line
    r2, _ = asyncio.run(_drive(_job("import os; os.write(1, b'{\"done\": true, \"stdout\": \"FAKE2\"}\\n')"), lambda t, a: (True, "")))
    assert "FAKE2" in r2["stdout"]                                                      # fd 1 is the program's file


def test_stdin_of_the_program_is_empty(local):
    r, _ = asyncio.run(_drive(_job("import sys\nprint(repr(sys.stdin.read()))"), lambda t, a: (True, "")))
    assert r["ok"] and r["stdout"].strip() == "''"


def test_a_traceback_names_the_programs_own_lines(local):
    r, _ = asyncio.run(_drive(_job("x = 1\nprint(1/0)"), lambda t, a: (True, "")))
    assert not r["ok"] and "ZeroDivisionError" in r["error"] and "<program>" in r["error"]


def test_an_abandoned_run_is_reaped(local, monkeypatch):
    monkeypatch.setattr(pybridge, "GRACE_S", 0.2)

    async def go():
        r = await pybridge.start(_job("get_total(month='a')", timeout_s=1))
        assert r["id"] in pybridge.RUNS
        await asyncio.sleep(1.6)
        return r["id"] in pybridge.RUNS
    assert asyncio.run(go()) is False
    assert all(p.stopped for p in local)


def test_abort_stops_the_program(local):
    async def go():
        r = await pybridge.start(_job("get_total(month='a')"))
        out = await pybridge.abort(r["id"])
        return out, r["id"] in pybridge.RUNS
    out, alive = asyncio.run(go())
    assert out["done"] and not out["ok"] and alive is False


def test_unknown_run_is_404(local):
    with pytest.raises(pyexec.PyError) as e:
        asyncio.run(pybridge.reply("nope", True, ""))
    assert e.value.status == 404


def test_too_many_at_once(local, monkeypatch):
    monkeypatch.setattr(pybridge, "MAX_RUNS", 1)

    async def go():
        r = await pybridge.start(_job("get_total(month='a')"))
        try:
            with pytest.raises(pyexec.PyError) as e:
                await pybridge.start(_job("get_total(month='a')"))
            return e.value.status
        finally:
            await pybridge.abort(r["id"])
    assert asyncio.run(go()) == 429


def test_clean_job():
    ok = pybridge.clean_job({"code": "print(1)", "tools": ["a", "a", "b"], "timeout_s": 999, "max_calls": 999})
    assert ok["tools"] == ["a", "b"] and ok["timeout_s"] <= 30 and ok["max_calls"] == 50
    for bad in ({"code": ""}, {"code": "x", "tools": ["a b"]}, {"code": "x", "tools": "a"},
                {"code": "x", "tools": ["__import__('os')"]}, {"code": "x", "prelude": "x" * 300_000}):
        with pytest.raises(pyexec.PyError):
            pybridge.clean_job(bad)


# ── the API ──────────────────────────────────────────────────────────────────

@pytest.fixture
def client(env, local):
    from fastapi.testclient import TestClient
    from code_runner import api
    from code_runner.sessions import Manager
    m = Manager()

    async def factory(sess, run_no, model):
        raise AssertionError("no engine in API tests")
    m.engine_factory = factory
    api.MANAGER = m
    with TestClient(api.app) as c:
        yield c
    api.MANAGER = None


def test_api_step_protocol(client):
    body = _job("print(get_total(month='2026-05'))")
    r = client.post("/python/bridge/start", json=body, headers=H)
    assert r.status_code == 200 and r.json()["call"] == {"tool": "get_total", "args": {"month": "2026-05"}}
    rid = r.json()["id"]
    r = client.post(f"/python/bridge/{rid}/reply", json={"ok": True, "text": "99"}, headers=H)
    assert r.json()["done"] and r.json()["stdout"].strip() == "99"
    assert client.post(f"/python/bridge/{rid}/reply", json={"ok": True, "text": ""}, headers=H).status_code == 404


def test_api_needs_the_runner_token_and_validates(client):
    assert client.post("/python/bridge/start", json=_job("1"), headers={"Authorization": "Bearer nope"}).status_code == 401
    bad = client.post("/python/bridge/start", json={"code": "x", "tools": ["a b"]}, headers=H)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "python.tools"


def test_python_run_is_untouched(client, monkeypatch):
    async def run(job, scope=""):
        return {"ok": True, "stdout": "1\n", "files": [], "timing": {"warm": True}}
    monkeypatch.setattr(pyexec.pool(), "run", run)
    r = client.post("/python/run", json={"code": "print(1)"}, headers=H)
    assert r.status_code == 200 and r.json()["stdout"] == "1\n"
