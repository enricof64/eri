# SPDX-License-Identifier: MPL-2.0
"""SPEC §856: the parameters of what Classic does without asking, shared with ERI Chat and QuERI.

One definition (`classic_params.py`); `apps/eri-cli/core/policy/classic.json` and `classic_golden.jsonl` are generated from it and
read by the CLI's TypeScript port, so this file and `apps/eri-cli/core/test/classic.test.ts` fail together when the two drift."""
import asyncio
import json
from pathlib import Path

import pytest

from code_runner import asklist, autorules, classic_params as C, config
from code_runner.sessions import Manager

from conftest import requires_git
from test_code_modes_matrix import _gh_repo, _wire, full_env, manager_with, ScriptPipe, MODELS  # noqa: F401

POLICY = Path(__file__).resolve().parents[2] / "apps" / "eri-cli" / "core" / "policy"


def test_the_shipped_json_is_the_python_definition():
    assert json.loads((POLICY / "classic.json").read_text()) == json.loads(json.dumps(C.shipped(), sort_keys=True)), \
        "run: PYTHONPATH=code-runner python3 apps/eri-cli/core/policy/gen_classic.py"


def test_the_golden_rows_are_current():
    """What the generator would write today is what is committed (so the TypeScript side runs what Python decides now)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("gen_classic", POLICY / "gen_classic.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    committed = [json.loads(line) for line in (POLICY / "classic_golden.jsonl").read_text().splitlines()]
    assert committed == [json.loads(json.dumps(r, sort_keys=True)) for r in gen.rows()], \
        "run: PYTHONPATH=code-runner python3 apps/eri-cli/core/policy/gen_classic.py"
    assert len(committed) > 100


def test_validation_is_bounded():
    ok = C.validate({"known_hosts_extra": ["Docs.Python.org", "docs.python.org"], "own_toolchain": ["pytest", "go"], "relaxed": False,
                     "default_autonomy": "semi_auto", "human_gate_default": False})
    assert ok.known_hosts_extra == ("docs.python.org",) and ok.own_toolchain == frozenset({"pytest", "go"}) and not ok.relaxed
    for bad, code in [({"x": 1}, "unknown"), ({"known_hosts_extra": ["localhost"]}, "known_hosts_extra"), ({"known_hosts_extra": ["10.0.0.1"]}, "known_hosts_extra"),
                      ({"known_hosts_extra": ["nas.local"]}, "known_hosts_extra"), ({"known_hosts_extra": ["a.example"]}, "known_hosts_extra"),
                      ({"known_hosts_extra": [f"h{i}.example.org" for i in range(C.MAX_HOSTS + 1)]}, "known_hosts_extra"),
                      ({"own_toolchain": ["rm"]}, "own_toolchain"), ({"own_toolchain": "pytest"}, "own_toolchain"), ({"default_autonomy": "yolo"}, "default_autonomy"),
                      ({"relaxed": "yes"}, "relaxed"), ({"human_gate_default": 1}, "human_gate_default")]:
        with pytest.raises(C.ParamError) as e:
            C.validate(bad)
        assert e.value.code == code, bad
    # nothing in the catalogue can lower a hard deny: the catalogue only names toolchain calls of the worktree
    assert set(C.HARD_DENIES) == {"deny_list", "secret_scan", "protected_paths", "remote_machine_rules", "privacy_guard"}
    assert C.from_meta({"classic_params": {"known_hosts_extra": ["localhost"]}}) == C.DEFAULTS         # an invalid value is never applied
    assert C.from_meta(None) == C.DEFAULTS and C.from_meta({"classic_params": 5}) == C.DEFAULTS


def test_the_toolchain_entries_switch_whole_families_off():
    W = ("/w",)
    on = lambda c: autorules.host_own_exec(c, "/w", W)
    for cmd in ("pytest -q", "ruff check .", "npm test", "npm run build", "go test ./...", "git status", "git commit -m x", "make test", "cargo test"):
        assert on(cmd), cmd
    tok = C.use(C.validate({"own_toolchain": ["pytest", "git_read"]}))
    try:
        assert on("pytest -q") and on("git status")
        for cmd in ("ruff check .", "npm test", "npm run build", "go test ./...", "git commit -m x", "make test", "cargo test", "python3 -m ruff check ."):
            assert not on(cmd), cmd
    finally:
        C.restore(tok)
    tok = C.use(C.validate({"own_toolchain": []}))
    try:
        assert not on("pytest -q") and not on("git status")
        assert on("ls") and on("cat a")                       # the plain reads are not a toolchain entry
    finally:
        C.restore(tok)


@requires_git
def test_a_persons_params_reach_the_decision(full_env, monkeypatch):  # noqa: F811
    """`meta.classic_params` (set by brain-assist from the person's Settings) is what one session is decided under."""
    monkeypatch.setenv("CODE_KNOWN_HOSTS", "")
    config.reset()
    _gh_repo(full_env["root"])
    m = manager_with([ScriptPipe([])])
    calls = []
    _wire(m, calls)

    async def go(params):
        sess = await m.create("owner", "worktree", "", "eri-nothink", MODELS, path="repo", start=False, code_mode="classic",
                              meta={"classic_params": params} if params is not None else {})
        out = []
        for cmd in ("pip install requests", "curl https://docs.example.org/x", "git reset --hard HEAD"):
            sess.loop = type(sess.loop)()
            before = len(calls)
            await m._decide(sess, {"tool": "bash", "args": {"command": cmd}})
            out.append("phone" if len(calls) > before else "auto")
        return out

    assert asyncio.run(go(None)) == ["auto", "phone", "auto"]                                   # shipped defaults: installs and resets are free, an unknown host asks
    assert asyncio.run(go({"known_hosts_extra": ["docs.example.org"]})) == ["auto", "auto", "auto"]  # + the person's own host
    assert asyncio.run(go({"relaxed": False})) == ["phone", "phone", "phone"]                    # the person's switch: the old Classic
    assert asyncio.run(go({"known_hosts_extra": ["localhost"]})) == ["auto", "phone", "auto"]    # an invalid value is ignored, not half applied
    config.reset()
