# SPDX-License-Identifier: MPL-2.0
"""SPEC §998.5: fewer taps for ordinary work, the same floor. The friction corpus (`approval_friction_corpus.json`) is the ordinary
work of a coding session by class; it must run without a tap in Semi-auto for an administrator AND a member, except the
unclassified commands and the floor, which keep asking. The numbers here are the ones in `docs/dev/eri-code-approval-friction.md`."""
import asyncio
import json
import posixpath
from pathlib import Path

import pytest

from code_runner import allowlist as L
from code_runner import approval_policy as P
from code_runner import asklist as A
from code_runner import autorules, fullauto, hostd, readonly

from test_allowlist_session import _drive  # noqa: F401
from test_hostops import host  # noqa: F401  (fixture)

CORPUS = json.loads((Path(__file__).parent / "approval_friction_corpus.json").read_text(encoding="ascii"))
CWD = CORPUS["cwd"]
OWN = L.own_roots(CORPUS["own"][0], CORPUS["session"])
AUTO = (A.HOST_OWN, A.HOST_OWN_REWRITE, A.NET_READ)


def real(p):
    return posixpath.normpath(p)


def decide(cmd, admin, mode="semi_auto"):
    """run | ask in `mode`, for the way the runner decides a server command (the same functions, in the same order)."""
    if readonly.classify(cmd, host=True, cwd=CWD, strict=not admin).readonly:
        return "run"
    cmd = fullauto.harden_curl(cmd)
    cat, _ = fullauto.host_exec_class(cmd, [], cwd=CWD, session=CORPUS["session"])
    if admin and cat in (A.HOST_EXEC, A.HOST_FILE_WRITE, A.HOST_DESTRUCTIVE, A.HOST_NET_WRITE):
        c2 = L.member_exec_category(cat, cmd, CWD, OWN, real)[0]
        if c2 in AUTO:
            cat = c2
    if not admin:
        cat, _ = L.member_exec_category(cat, cmd, CWD, OWN, real)
    elif cat == A.HOST_EXEC and autorules.host_own_exec(cmd, CWD, OWN):
        cat = A.HOST_OWN
    elif cat == A.HOST_FILE_WRITE and autorules.host_own_file_write(cmd, CWD, OWN):
        cat = A.HOST_OWN
    elif cat == A.HOST_DESTRUCTIVE and autorules.host_own_rewrite(cmd, CWD, OWN, real=real):
        cat = A.HOST_OWN_REWRITE
    return "run" if P.effective_level(mode, cat, {}, admin) == "allow" else "ask"


@pytest.mark.parametrize("cls,cmd,admin_runs,member_runs", CORPUS["cases"])
def test_ordinary_work_runs_and_the_rest_asks(cls, cmd, admin_runs, member_runs):
    assert (decide(cmd, True) == "run") is admin_runs, (cls, cmd, "admin")
    assert (decide(cmd, False) == "run") is member_runs, (cls, cmd, "member")


def test_the_numbers_of_the_friction_doc():
    cases = CORPUS["cases"]
    asks = [sum(decide(c[1], adm) == "ask" for c in cases) for adm in (True, False)]
    assert len(cases) == 69 and asks == [21, 21]                    # before this change: 42 (administrator) and 39 (member)
    ordinary = [c for c in cases if c[0] not in ("unclassified", "floor")]
    assert sum(decide(c[1], True) == "ask" for c in ordinary) == 0 and sum(decide(c[1], False) == "ask" for c in ordinary) == 0


def test_the_floor_and_the_unclassified_never_run_in_semi_auto():
    for cls, cmd, _a, _m in CORPUS["cases"]:
        if cls in ("floor", "unclassified"):
            assert decide(cmd, True) == "ask" and decide(cmd, False) == "ask", cmd
            assert decide(cmd, False, "full_auto") == "ask", cmd          # a member in Full-auto too


# ── the runner, end to end (an administrator) ───────────────────────────────
def test_an_administrator_runs_the_forms_and_is_asked_for_the_rest(env, host, monkeypatch):  # noqa: F811
    known = ["pytest -q tests", "touch notes.txt", "cp a b", "mv a c", "npm ci", "git fetch origin", "git pull --ff-only", "rm -rf build",
             ".venv/bin/pip install -q pytest==8.0.0", "./gradlew test"]
    other = ["make deploy", "python3 script.py", "cp a /srv/x", "npm install left-pad", "git fetch https://x.example.com/y",
             ".venv/bin/pip install --target /srv x", "pip install x", "docker restart app"]
    asked, seen, snaps = _drive(env, host, monkeypatch, "semi_auto", known + other, admin=True)
    assert [s[0] for s in seen] == known, seen
    assert len(asked) == len(other)
    assert all(s[1].startswith("semiauto-admin:") for s in seen)
    assert all(s[2] for s in seen if not s[0].startswith("pytest"))      # the worktree root travels signed
    assert len(snaps) == 3                                              # cp, mv, rm: an overwrite must be undoable


def test_an_unsnapshotted_copy_does_not_run(env, host, monkeypatch):  # noqa: F811
    asked, seen, _ = _drive(env, host, monkeypatch, "semi_auto", ["cp a b"], admin=True, snapshot=False)
    assert seen == []                                                   # refused (no snapshot, no automatic overwrite): never run


# ── the broker re-judges an administrator's forms with the signed root ───────
@pytest.fixture
def broker_world(tmp_path, monkeypatch):
    from code_runner import hostops
    root = tmp_path / "srv"
    wt = root / "w" / "proj"
    (wt / "sub").mkdir(parents=True)
    (wt / "a").write_text("x")
    monkeypatch.setattr(hostops, "HOST_ROOT", str(root))
    monkeypatch.setattr(hostops, "EXEC_MODE", "local")
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    return wt


def _call(req, approval):
    return hostd.handle({"action": "execute", "req": req, "meta": hostd.sign(req, {"session": "s1", "approval": approval}, key=bytes.fromhex("ab" * 32))})


def test_the_broker_runs_an_administrator_form_only_with_the_signed_root(broker_world):
    req = {"op": "exec", "command": "touch x", "cwd": "/w/proj"}
    assert not _call(req, "semiauto-admin:abc")["ok"]                              # no root signed: no worktree form, an unclassified command asks
    assert _call({**req, "_own_root": "/w/proj"}, "semiauto-admin:abc").get("ok") is True
    cp = {"op": "exec", "command": "cp a b", "cwd": "/w/proj", "_own_root": "/w/proj"}
    assert not _call(cp, "semiauto-admin:abc")["ok"]                               # an overwrite without the snapshot marker is refused
    assert _call(cp, "semiauto-admin:ownrw:abc").get("ok") is True
    out = {"op": "exec", "command": "cp a /etc/x", "cwd": "/w/proj", "_own_root": "/w/proj"}
    assert not _call(out, "semiauto-admin:ownrw:abc")["ok"]                        # outside the worktree


# ── the readonly additions ───────────────────────────────────────────────────
@pytest.mark.parametrize("cmd,ok", [("docker compose logs --tail 100 app", True), ("docker compose -f x.yml logs -n 5 --no-color", True),
                                    ("docker compose logs -f", False), ("docker compose logs --follow", False), ("docker compose logs --foo", False),
                                    ("docker compose config -q", True), ("docker compose config --quiet", True), ("docker compose config", False),
                                    ("docker compose up", False), ("docker compose pull", False)])
def test_compose_reads(cmd, ok):
    for strict in (True, False):
        assert readonly.classify(cmd, host=True, cwd="/w/proj", strict=strict).readonly is ok, cmd


# ── presets ──────────────────────────────────────────────────────────────────
def test_the_presets_are_data_and_quiet_is_the_default():
    assert P.PRESETS == ("quiet", "strict") and P.PRESET_DEFAULT == "quiet"
    sh = P.shipped()
    assert sh["presets"] == {n: P.preset_overrides(n) for n in P.PRESETS} and sh["preset_default"] == "quiet"
    P.validate(P.preset_overrides("quiet")) and P.validate(P.preset_overrides("strict"))
    with pytest.raises(ValueError):
        P.preset_overrides("loud")


def test_quiet_asks_an_administrator_for_the_floor_the_unclassified_and_three_owner_calls():
    ov = P.preset_overrides("quiet")
    asking = {c for c in A.CATEGORIES if P.effective_level("semi_auto", c, ov, True) != "allow"}
    assert asking == set(P.FLOOR) | {A.HOST_EXEC, A.HOST_UNCHECKED, A.MCP_WRITE, A.HOST_MOVE, A.HOST_FILE_WRITE}, asking
    # not a default: an overwrite in a service folder (production data) and a write with no .bak outside the worktree (authorized_keys,
    # sudoers) are the owner's call; they are NOT lowered by the preset
    assert ov == {}


def test_strict_asks_like_classic_for_what_is_not_a_read_or_own_work():
    ov = P.preset_overrides("strict")
    for mode in ("semi_auto", "full_auto"):
        for c in A.CATEGORIES:
            lvl = P.effective_level(mode, c, ov, True)
            if c in P.NEVER_ASK_IN_AUTO or c in P.STRICT_KEEPS_FREE or c in (A.GIT_REWRITE, A.HOST_OWN):
                assert lvl == "allow" or c in P.FLOOR, (mode, c)
            elif P.default_level("classic", c) == "ask" and mode == "semi_auto":
                assert lvl != "allow", (mode, c)
    assert P.effective_level("semi_auto", A.SANDBOX, ov, False) == "ask" and P.effective_level("semi_auto", A.PUSH_BRANCH, ov, True) == "ask"
