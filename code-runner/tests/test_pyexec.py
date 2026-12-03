# SPDX-License-Identifier: AGPL-3.0-only
"""ERI Chat's `python` tool on the runner (SPEC §158): the sandbox policy of the
argv, the offline package build, the worker itself (run locally as a
subprocess: the same protocol the container speaks), limits, returned files,
read-only inputs, the scratch, the pool with a fake pipe, the API, and the
`ericalc` helpers. No Docker needed.
"""
import asyncio
import base64
import json
import os
import subprocess
import sys

import pytest

from code_runner import config, pyexec, sandbox
from code_runner.config import Settings

PYFILES = os.path.join(os.path.dirname(pyexec.__file__), "pyfiles")
sys.path.insert(0, PYFILES)
import ericalc  # noqa: E402


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _settings(tmp_path, **kw) -> Settings:
    base = dict(state_dir=str(tmp_path / "state"), host_state_dir="/host/state", file_uid=99,
                file_gid=100, sandbox_image="ghcr.io/example/code-sandbox:sha-1")
    base.update(kw)
    return Settings(**base)


# ── the sandbox policy ──────────────────────────────────────────────────────

def _flag(argv, name):
    return [argv[i + 1] for i, a in enumerate(argv) if a == name]


def test_worker_argv_is_hardened_and_offline(tmp_path):
    s = _settings(tmp_path, py_mem="1g", py_cpus="2", py_pids=64)
    argv = pyexec.worker_argv(s, "eri-py-abc", "/host/state/python/env/k")
    assert argv[:4] == ["docker", "run", "-i", "--rm"]
    assert _flag(argv, "--network") == ["none"]
    assert "--read-only" in argv and _flag(argv, "--cap-drop") == ["ALL"]
    assert _flag(argv, "--security-opt") == ["no-new-privileges"]
    assert _flag(argv, "--memory") == _flag(argv, "--memory-swap") == ["1g"]
    assert _flag(argv, "--cpus") == ["2"] and _flag(argv, "--pids-limit") == ["64"]
    assert _flag(argv, "--user") == ["99:100"]
    assert _flag(argv, "--label") == [f"{sandbox.LABEL}=py-pool"]
    # the only bind: the package env, READ-ONLY; /work and /tmp are tmpfs
    assert _flag(argv, "-v") == ["/host/state/python/env/k:/opt/eri-py:ro"]
    tmpfs = [t.split(":")[0] for t in _flag(argv, "--tmpfs")]
    assert set(tmpfs) == {"/tmp", "/work", sandbox.HOME}
    assert argv[-4:] == ["python3", "-u", "-m", "eri_pyworker"]
    assert s.sandbox_image in argv
    assert not any("TOKEN" in e or "KEY" in e for e in _flag(argv, "-e"))


def test_build_argv_installs_offline_from_the_shared_wheels(tmp_path):
    s = _settings(tmp_path, toolchains_dir="/host/tc")
    argv = pyexec.build_argv(s, "eri-py-build-x", "/host/out", ["numpy", "pandas"])
    assert _flag(argv, "--network") == ["none"]
    assert "/host/tc:/opt/eri-toolchains:ro" in _flag(argv, "-v")
    assert "/host/out:/out:rw" in _flag(argv, "-v")
    cmd = argv[-1]
    assert "--no-index" in cmd and "/opt/eri-toolchains/current/python/wheels" in cmd
    assert cmd.index("numpy") < cmd.index("compileall")
    # no packages: no toolchains mount, only the helpers are compiled
    argv = pyexec.build_argv(s, "eri-py-build-x", "/host/out", [])
    assert not any("eri-toolchains" in v for v in _flag(argv, "-v"))
    assert "pip" not in argv[-1]


def _toolchains(tmp_path, wheels):
    gen = tmp_path / "tc" / "gens" / "g1"
    (gen / "python" / "wheels").mkdir(parents=True)
    (gen / "python" / "3.14").mkdir()
    for w in wheels:
        (gen / "python" / "wheels" / w).write_bytes(b"")
    os.symlink("gens/g1", tmp_path / "tc" / "current")
    return str(tmp_path / "tc")


def test_only_the_packages_the_cache_holds_are_wanted(tmp_path):
    tc = _toolchains(tmp_path, ["numpy-2.5.4-cp314-cp314-manylinux_2_27_x86_64.whl",
                                "python_dateutil-3.0.0-py2.py3-none-any.whl",
                                "pandas-3.1.0-cp314-cp314-manylinux_2_24_x86_64.whl"])
    s = _settings(tmp_path, toolchains_dir=tc)
    have = pyexec.wheel_names(s)
    assert have == ["numpy", "pandas", "python-dateutil"]
    assert pyexec.wanted(s, have) == ["numpy", "pandas", "python-dateutil"]
    k1 = pyexec.env_key(s, "g1", ["numpy"])
    assert k1 == pyexec.env_key(s, "g1", ["numpy"]) != pyexec.env_key(s, "g2", ["numpy"])


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("CODE_PYTHON_MEM", "2g")
    monkeypatch.setenv("CODE_PYTHON_POOL", "9")
    monkeypatch.setenv("CODE_PYTHON_PACKAGES", "numpy, pandas")
    monkeypatch.setenv("CODE_PYTHON", "0")
    s = config.Settings.from_env()
    assert s.py_mem == "2g" and s.py_pool == 4 and s.py_packages == ("numpy", "pandas")
    assert s.py_enabled is False


# ── the worker (same protocol as in the container) ─────────────────────────

def _work(tmp_path, job, timeout=60):
    work, out = tmp_path / "work", tmp_path / "out"
    env = dict(os.environ, ERI_PY_WORK=str(work), ERI_PY_OUT=str(out), PYTHONPATH=PYFILES)
    p = subprocess.run([sys.executable, "-u", "-m", "eri_pyworker"], input=json.dumps(job) + "\n",
                       capture_output=True, text=True, env=env, timeout=timeout, cwd=str(tmp_path))
    lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
    ready = json.loads(lines[0])
    assert ready["ready"] is True and "ericalc" in ready["have"]
    return json.loads(lines[1])


def test_worker_prints_and_shows_the_final_expression(tmp_path):
    r = _work(tmp_path, {"code": "import os, subprocess\nprint('a')\nos.write(1, b'fd\\n')\n"
                                 "subprocess.run(['echo', 'child'])\n2 + 3"})
    assert r["ok"] is True and r["error"] == ""
    # whatever the code prints (even a child on fd 1) is captured: never the protocol line
    assert r["stdout"].split() == ["a", "fd", "child", "5"]


def test_worker_error_is_a_short_traceback(tmp_path):
    r = _work(tmp_path, {"code": "def f():\n    return 1/0\nf()"})
    assert r["ok"] is False
    assert "ZeroDivisionError" in r["error"] and 'File "<python>", line 2' in r["error"]
    assert "eri_pyworker" not in r["error"]


def test_worker_time_limit(tmp_path):
    r = _work(tmp_path, {"code": "while True:\n    pass", "timeout_s": 1})
    assert r["ok"] is False and r["error"].startswith("TimeoutError")


def test_worker_output_is_capped(tmp_path):
    r = _work(tmp_path, {"code": "print('x' * 5000)", "max_output": 100})
    assert len(r["stdout"]) == 100 and r["truncated"] is True


def test_worker_inputs_are_read_only_and_files_come_back(tmp_path):
    csv = b"part,amount\nbase,2000\nbonus,300\n"
    code = ("import csv\nrows = list(csv.DictReader(open('inputs/pay.csv')))\n"
            "total = sum(float(r['amount']) for r in rows)\n"
            "open('total.txt', 'w').write(str(total))\n"
            "try:\n    open('inputs/pay.csv', 'w')\nexcept PermissionError:\n    print('read-only')\n")
    r = _work(tmp_path, {"code": code, "inputs": [{"name": "../pay.csv", "data": _b64(csv)}],
                         "scratch": [{"name": "old.txt", "data": _b64(b"kept")}]})
    assert r["ok"] is True, r
    if os.geteuid() != 0:                       # root ignores file modes
        assert "read-only" in r["stdout"]
    # only what the run wrote: not the input, not the unchanged scratch file
    assert [(f["name"], base64.b64decode(f["data"])) for f in r["files"]] == [("total.txt", b"2300.0")]


def test_worker_file_limits(tmp_path):
    code = "for i in range(4):\n    open(f'f{i}.txt', 'w').write('x' * 100)\nopen('big.bin', 'wb').write(b'0' * 5000)"
    r = _work(tmp_path, {"code": code, "max_files": 2, "max_file_bytes": 1000})
    assert len(r["files"]) == 2
    assert {s["name"] for s in r["skipped"]} >= {"big.bin"}


def test_worker_syntax_error(tmp_path):
    r = _work(tmp_path, {"code": "print(("})
    assert r["ok"] is False and "SyntaxError" in r["error"]


# ── results, scratch, validation ────────────────────────────────────────────

def test_parse_result():
    assert pyexec.parse_result(None, True, 30, "1g")["error"].startswith("TimeoutError")
    gone = pyexec.parse_result(None, False, 30, "1g", "WARNING: x\n")
    assert gone["ok"] is False and "memory limit (1g)" in gone["error"]
    assert pyexec.parse_result(b'{"ok": true}', False, 30, "1g") == {"ok": True}
    assert pyexec.parse_result(b"garbage", False, 30, "1g")["ok"] is False


def test_scratch_round_trip_and_expiry(tmp_path):
    s = _settings(tmp_path, py_scratch_days=1)
    d = pyexec.scratch_dir(s, "alice:conv-1")
    assert d != pyexec.scratch_dir(s, "bob:conv-1")
    pyexec.save_scratch(s, d, [{"name": "out/a.csv", "data": _b64(b"a\n1\n")},
                               {"name": "../../etc/x", "data": _b64(b"no")}])
    assert sorted(os.listdir(d)) == ["v2~etc%2Fx", "v2~out%2Fa.csv"]
    got = {f["name"]: base64.b64decode(f["data"]) for f in pyexec.load_scratch(d)}
    assert got["out/a.csv"] == b"a\n1\n"
    assert pyexec.gc_scratch(s, now=os.path.getmtime(d) + 2 * 86400) == 1
    assert not os.path.exists(d)


def test_scratch_names_round_trip_with_double_underscores(tmp_path):
    """V2-H1b: `__` inside a name is not a separator, and `a__..__b` is not a path."""
    s = _settings(tmp_path)
    d = pyexec.scratch_dir(s, "alice:conv-2")
    names = ["report__2026.csv", "a__..__b", "dir/sub__x/y__z.txt", "100%/x.csv"]
    pyexec.save_scratch(s, d, [{"name": n, "data": _b64(n.encode())} for n in names])
    got = {f["name"]: base64.b64decode(f["data"]).decode() for f in pyexec.load_scratch(d)}
    assert got["report__2026.csv"] == "report__2026.csv"
    assert got["a__..__b"] == "a__..__b"
    assert got["dir/sub__x/y__z.txt"] == "dir/sub__x/y__z.txt"
    assert got["100_/x.csv"] == "100%/x.csv"            # `%` is sanitised like any odd character
    assert not any(".." in n.split("/") for n in got)


def test_legacy_scratch_still_reads_and_a_rewrite_replaces_it(tmp_path):
    s = _settings(tmp_path)
    d = pyexec.scratch_dir(s, "alice:conv-3")
    os.makedirs(d)
    for n, body in (("out__a.csv", b"old"), ("x__..__evil", b"e"), ("plain.txt", b"p")):
        with open(os.path.join(d, n), "wb") as f:
            f.write(body)
    got = {f["name"]: base64.b64decode(f["data"]) for f in pyexec.load_scratch(d)}
    assert got["out/a.csv"] == b"old" and got["plain.txt"] == b"p"
    assert got["x/evil"] == b"e"                         # a `..` segment is dropped, never followed
    pyexec.save_scratch(s, d, [{"name": "out/a.csv", "data": _b64(b"new")}])
    assert "out__a.csv" not in os.listdir(d)
    got = {f["name"]: base64.b64decode(f["data"]) for f in pyexec.load_scratch(d)}
    assert got["out/a.csv"] == b"new"


def test_clean_job():
    ok = pyexec.clean_job({"code": "print(1)", "inputs": [{"name": "a.csv", "data": _b64(b"x")}]})
    assert ok["inputs"][0]["name"] == "a.csv"
    for bad in ({"code": " "}, {"code": "x", "inputs": [{"name": "a"}]},
                {"code": "x", "inputs": [{"name": "a", "data": "@@@"}]},
                {"code": "x", "timeout_s": -1}):
        with pytest.raises(pyexec.PyError):
            pyexec.clean_job(bad)


# ── the pool, with a fake pipe ──────────────────────────────────────────────

class FakePipe:
    def __init__(self, argv, name, reply=None):
        self.argv, self.name = argv, name
        self.sent, self.stopped, self.stderr_tail = [], False, ""
        self.reply = reply
        self.lines = [b'{"ready": true, "have": ["numpy"]}\n']
        self.proc = type("P", (), {"returncode": None})()

    async def start(self):
        pass

    async def send(self, obj):
        self.sent.append(obj)
        self.lines.append(self.reply if self.reply is not None else
                          (json.dumps({"ok": True, "stdout": "2\n", "exec_ms": 1.0,
                                       "files": [{"name": "o.csv", "size": 2, "data": _b64(b"ok")}]})
                           + "\n").encode())

    async def readline(self):
        return self.lines.pop(0) if self.lines else None

    async def stop(self, s=None):
        self.stopped = True
        self.proc.returncode = 0


@pytest.fixture
def fake_pool(tmp_path, monkeypatch):
    s = _settings(tmp_path, py_pool=1)
    pipes = []

    def mk(argv, name):
        p = FakePipe(argv, name, reply=getattr(mk, "reply", None))
        pipes.append(p)
        return p
    monkeypatch.setattr(sandbox, "Pipe", mk)
    pool = pyexec.PyPool(s)

    async def env():
        return pyexec.Env(key="k1", path=str(tmp_path / "state" / "python" / "env" / "k1"))
    pool.ensure_env = env
    pool.pipes, pool.mk = pipes, mk
    return pool


def test_pool_runs_cold_then_warm_and_keeps_the_scratch(fake_pool, tmp_path):
    async def go():
        r1 = await fake_pool.run({"code": "1+1"}, scope="alice:c1")
        await asyncio.sleep(0.05)                # the refill
        r2 = await fake_pool.run({"code": "1+1"}, scope="alice:c1")
        return r1, r2
    r1, r2 = asyncio.run(go())
    assert r1["ok"] and r1["timing"]["warm"] is False and r2["timing"]["warm"] is True
    # one job per worker, each stopped after its job
    used = [p for p in fake_pool.pipes if p.sent]
    assert len(used) == 2 and all(p.stopped for p in used)
    # the second run got the first run's file back as scratch
    assert used[1].sent[0]["scratch"] == [{"name": "o.csv", "data": _b64(b"ok")}]
    assert fake_pool.status()["runs"] == 2


def test_pool_a_dead_worker_is_an_error_not_a_hang(fake_pool):
    fake_pool.mk.reply = b""                      # EOF: the container was killed
    r = asyncio.run(fake_pool.run({"code": "x = bytearray(10**12)"}))
    assert r["ok"] is False and "memory limit" in r["error"]
    assert r["stdout"] == "" and r["files"] == []


def test_pool_off(fake_pool, tmp_path):
    fake_pool._s = _settings(tmp_path, py_enabled=False)
    with pytest.raises(pyexec.PyError):
        asyncio.run(fake_pool.run({"code": "1"}))


def test_reconcile_spares_the_pool_workers():
    pool = pyexec.pool()
    w = pyexec.Worker(name="eri-py-x", pipe=None, key="k", started=0)
    pool.spare.append(w)
    try:
        assert pool.owns("eri-py-x") and not pool.owns("eri-py-other")
    finally:
        pool.spare.remove(w)


# ── the API ─────────────────────────────────────────────────────────────────

H = {"Authorization": "Bearer runner-token"}


@pytest.fixture
def client(env):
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


def test_api_run_and_status(client, monkeypatch):
    seen = {}

    async def run(job, scope=""):
        seen.update(job=job, scope=scope)
        return {"ok": True, "stdout": "1\n", "files": [], "timing": {"warm": True}}
    monkeypatch.setattr(pyexec.pool(), "run", run)
    r = client.post("/python/run", json={"code": "print(1)", "scope": "alice:c"}, headers=H)
    assert r.status_code == 200 and r.json()["stdout"] == "1\n"
    assert seen["scope"] == "alice:c" and seen["job"]["code"] == "print(1)"
    assert client.get("/python/status", headers=H).json()["enabled"] is True
    bad = client.post("/python/run", json={"code": "x", "inputs": [{"name": "a", "data": "@@"}]},
                      headers=H)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "python.inputs"


def test_api_needs_the_runner_token(client):
    r = client.post("/python/run", json={"code": "print(1)"}, headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


# ── ericalc ─────────────────────────────────────────────────────────────────

def test_ericalc_amortisation():
    pay = ericalc.payment(100000, 3, 20)
    assert round(pay, 2) == 554.6
    rows = ericalc.schedule(100000, 3, 20)
    assert len(rows) == 240 and rows[-1]["balance"] == pytest.approx(0, abs=1e-6)
    assert sum(r["capital"] for r in rows) == pytest.approx(100000)
    assert ericalc.remaining(100000, 3, 20, paid=60) == pytest.approx(rows[59]["balance"])
    assert ericalc.payment(1200, 0, 1) == 100
    # a prepayment shortens the plan
    assert len(ericalc.schedule(100000, 3, 20, extra={12: 20000})) < 240


def test_ericalc_dates_and_checks():
    import datetime as dt
    assert ericalc.add_months(dt.date(2024, 1, 31), 1) == dt.date(2024, 2, 29)
    assert ericalc.months_between(dt.date(2020, 3, 15), dt.date(2026, 3, 14)) == 71
    assert ericalc.check_total({"base": 2000, "bonus": 300}, 2300).startswith("OK")
    miss = ericalc.check_total({"base": 2000, "bonus": 300}, 2250)
    assert miss.startswith("MISMATCH") and "-50.00" in miss
    assert ericalc.table([{"a": 1, "b": 2.5}]).splitlines()[2] == "| 1 | 2.50 |"


def test_pool_empty_scope_writes_no_scratch(fake_pool, tmp_path):
    """SPEC §713: a temporary chat sends no scope; nothing of the run may stay on disk."""
    r = asyncio.run(fake_pool.run({"code": "1+1"}, scope=""))
    assert r["ok"] and r["files"]
    assert not os.path.exists(pyexec.scratch_root(fake_pool.s))
