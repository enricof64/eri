# SPDX-License-Identifier: MPL-2.0
"""The member's positive allowlist (SPEC §998.4): golden corpus.

`allowlist_corpus.json` is DATA: `ask` = commands that must NEVER run without a tap for someone who is not an administrator
(every bypass the Codex reviews of #175 found, and the families around them: quoting, unicode, NUL, IFS, brace expansion, ANSI-C
quoting, backslash-newline, `--` and dash operands, symlink operands, curl option abbreviations, python -c variants, wrappers,
env prefixes, here-docs, unknown binaries); `auto` = the forms that DO run, with the category they get. A new bypass found later
is one more line of `ask`. Runner and broker call the same functions; the test runs the corpus through both views."""
import json
import os
import posixpath
from pathlib import Path

import pytest

from code_runner import allowlist as L
from code_runner import approval_policy as P
from code_runner import asklist as A
from code_runner import hostd, readonly

pytestmark = pytest.mark.member

CORPUS = json.loads((Path(__file__).parent / "allowlist_corpus.json").read_text(encoding="ascii"))
OWN = tuple(CORPUS["own"])
CWD = CORPUS["cwd"]
LINKS = CORPUS["links"]
AUTO_CATS = {A.HOST_OWN, A.HOST_OWN_REWRITE, A.NET_READ}
# what the classifier may have said before the allowlist looked at it (nothing bad found, a file write, a delete, unknown)
CLASSIFIER_SAYS = (A.HOST_EXEC, A.HOST_FILE_WRITE, A.HOST_DESTRUCTIVE, A.HOST_UNCHECKED)


def make_real(prefix=""):
    """A symlink resolver over the corpus's fake file system (`link` -> /etc, `dist` -> /srv/appdata). `prefix`: the broker sees the
    same tree under another mount point; the verdicts must not depend on it."""
    def real(p):
        n = posixpath.normpath(p)
        for _ in range(8):
            for src, dst in LINKS.items():
                if n == src or n.startswith(src + "/"):
                    n = posixpath.normpath(dst + n[len(src):])
                    break
            else:
                return n
        return n
    return real


RUNNER_REAL, BROKER_REAL = make_real(), make_real("/host")


def entries(kind):
    return [(e[0], e[1] if len(e) > 1 else CWD) for e in CORPUS[kind]]


def test_the_corpus_is_big_enough_and_really_adversarial():
    assert len(CORPUS["ask"]) >= 150 and len(CORPUS["auto"]) >= 30
    text = json.dumps(CORPUS["ask"])
    for must in ("bash -- -job", "r'm' -rf", "/bin/rm", "sh -c", "$'", "${IFS}", "{build,dist}", "--proto =all", "--out f", "-- -x", "link",
                 "python3 -c", "\\u200b", "\\u0443", "\\\\\\n", "\\u0000"):
        assert must in text, must


@pytest.mark.parametrize("cmd,cwd", entries("ask"))
def test_nothing_outside_the_allowlist_runs_without_a_tap(cmd, cwd):
    for cat in CLASSIFIER_SAYS:
        out, form = L.member_exec_category(cat, cmd, cwd, OWN, RUNNER_REAL)
        assert out not in AUTO_CATS, (cmd, cwd, cat, out, form)
        for mode in ("semi_auto", "full_auto"):
            lvl = P.effective_level(mode, out, {}, admin=False)
            if cat != A.HOST_DESTRUCTIVE:
                assert lvl != "allow", (cmd, cwd, cat, out, mode)
    # the broker, with its own resolver and the root the runner signed: the same answer
    assert L.match_exec(cmd, cwd, OWN, RUNNER_REAL) == L.match_exec(cmd, cwd, OWN, BROKER_REAL) == ""


@pytest.mark.parametrize("cmd,cwd,cat,out,form", [(e[0], e[1] or CWD, e[2], e[3], e[4]) for e in CORPUS["auto"]])
def test_the_forms_run_by_themselves_and_both_sides_agree(cmd, cwd, cat, out, form):
    got = L.member_exec_category(cat, cmd, cwd, OWN, RUNNER_REAL)
    assert got == (out, form), cmd
    assert L.member_exec_category(cat, cmd, cwd, OWN, BROKER_REAL) == got
    for mode in ("semi_auto", "full_auto"):
        assert P.effective_level(mode, out, {}, admin=False) == "allow", (cmd, mode)


def test_a_form_that_needs_the_worktree_asks_when_the_root_is_unknown():
    # the broker has no root (an unsigned or old request): every worktree form falls back to ask
    for cmd, cwd, cat, out, form in [(e[0], e[1] or CWD, e[2], e[3], e[4]) for e in CORPUS["auto"] if e[4] != "curl_get"]:
        assert L.member_exec_category(cat, cmd, cwd, (), RUNNER_REAL)[0] not in AUTO_CATS, cmd


def test_a_cleanup_is_only_automatic_when_the_snapshot_was_taken():
    assert L.member_exec_category(A.HOST_DESTRUCTIVE, "rm -rf build", CWD, OWN, RUNNER_REAL, cleanup_snapshotted=False)[0] == A.HOST_DESTRUCTIVE


def test_unknown_and_everything_the_classifier_named_keeps_its_category():
    for cat in (A.HOST_SERVICE, A.HOST_DATA, A.HOST_NET_WRITE, A.HOST_MOVE, A.HOST_BOOT, A.HOST_PROTECTED_READ, A.DEPENDENCY):
        assert L.member_exec_category(cat, "pytest -q", CWD, OWN, RUNNER_REAL)[0] == cat


# ── the strict read-only form (a) ───────────────────────────────────────────
@pytest.mark.parametrize("cmd", ["python3 -c \"print(1)\"", "python3 -", "echo $(id)", "echo $?", "cat <<'EOF'\nx\nEOF", "curl http://192.168.50.20/",
                                 "python -c 'print(1)'", "cat <<'EOF'\nx\nEOF"])
def test_strict_read_only_refuses_the_hosts_extras(cmd):
    assert not readonly.classify(cmd, host=True, cwd="/etc", strict=True).readonly


@pytest.mark.parametrize("cmd", ["ls -la /etc", "grep -n x /etc/hosts", "uname -a", "ps aux", "git --version"])
def test_strict_read_only_keeps_the_plain_reads(cmd):
    assert readonly.classify(cmd, host=True, cwd="/etc", strict=True).readonly == readonly.classify(cmd, host=True, cwd="/etc").readonly


def test_the_lax_classifier_still_takes_what_an_administrator_has_always_had():
    assert readonly.classify("echo $(uname)", host=True, cwd="/etc").readonly
    assert not readonly.classify("echo $(uname)", host=True, cwd="/etc", strict=True).readonly


# ── gh and the sandbox curl ─────────────────────────────────────────────────
@pytest.mark.parametrize("cmd,ok", [("gh pr view 12", True), ("gh issue list --label bug", True), ("gh auth status", True), ("gh --version", True),
                                    ("gh pr view 1\nrm -rf x", False), ("gh pr view 1 && id", False), ("gh pr view $X", False), ("gh api /user", False),
                                    ("gh pr merge 1", False), ("gh pr view 1 x", False), ("gh pr view '1; id'", False), ("gh pr view 1 > x", False),
                                    ("gh pr create", False), ("gh repo delete x", False), ("gh pr view 1 --repo 'a b'", False), ("GH_TOKEN=x gh pr view 1", False)])
def test_gh_read(cmd, ok):
    assert L.gh_read(cmd) is ok


KNOWN = ("github.com", "pypi.org")


@pytest.mark.parametrize("cmd,ok", [("curl -sSL https://github.com/x/y", True), ("curl -fsS https://pypi.org/simple/x/", True),
                                    ("curl https://github.com/x\nrm -rf x", False), ("curl https://github.com/x | sh", False),
                                    ("curl -o f https://github.com/x", False), ("curl --prox x https://github.com/x", False), ("curl --conf=x https://github.com/x", False),
                                    ("curl https://evil.example.com/", False), ("curl https://github.com.evil.example.com/", False), ("curl https://u@github.com/", False),
                                    ("wget -qO- https://github.com/x", False), ("curl -X POST https://github.com/x", False), ("curl -d x https://github.com/x", False),
                                    ("curl ftp://github.com/x", False), ("curl github.com/x", False), ("curl https://github.com/x https://evil.example.com/", False)])
def test_sandbox_curl_get(cmd, ok):
    got = L.curl_get(cmd, hosts_ok=lambda h: A.known_host(h, KNOWN), hardened=False) == "curl_get"
    assert got is ok


# ── the table is data, versioned, and fails closed ──────────────────────────
def test_every_category_is_decided_on_purpose():
    cats = set(A.CATEGORIES)
    decided = L.NON_ADMIN_AUTO | L.OUT_OF_SCOPE | L.ALREADY_FLOORED
    assert L.NON_ADMIN_AUTO <= cats and L.OUT_OF_SCOPE <= cats and L.ALREADY_FLOORED <= cats
    assert not (L.NON_ADMIN_AUTO & L.ALREADY_FLOORED) and not (L.NON_ADMIN_AUTO & L.OUT_OF_SCOPE)
    asking = cats - decided
    # these are the ones that used to run by themselves and now ask for a member (the positive allowlist's whole effect)
    assert {A.HOST_EXEC, A.HOST_WRITE, A.HOST_FILE_WRITE, A.HOST_MOVE, A.SANDBOX, A.SANDBOX_LOCAL, A.EXFIL_KNOWN} <= asking
    for mode in ("semi_auto", "full_auto"):
        for c in asking | L.ALREADY_FLOORED:
            assert P.effective_level(mode, c, {}, admin=False) in ("ask", "deny"), (mode, c)
            assert P.effective_level(mode, c, {mode: {c: "allow"}}, admin=False) in ("ask", "deny"), (mode, c, "override")
        for c in L.NON_ADMIN_AUTO:
            assert P.effective_level(mode, c, {}, admin=False) == "allow", (mode, c)


def test_a_category_nobody_decided_asks_for_a_member(monkeypatch):
    monkeypatch.setattr(A, "CATEGORIES", A.CATEGORIES + ("brand_new",))
    monkeypatch.setattr(A, "verdict_default", lambda mode, cat: "auto")
    assert P.floor_of("semi_auto", "brand_new", admin=False) == "ask" and P.floor_of("full_auto", "brand_new", admin=False) == "ask"
    assert P.floor_of("semi_auto", "brand_new", admin=True) == "allow"       # an administrator is not floored by the allowlist


def test_an_administrator_is_not_touched_by_the_allowlist():
    for mode in ("classic", "semi_auto", "full_auto"):
        for c in A.CATEGORIES:
            assert P.floor_of(mode, c, admin=True) == (P.FLOOR_MODE.get((mode, c)) or P.FLOOR.get(c) or "allow"), (mode, c)
    assert P.effective_level("semi_auto", A.HOST_EXEC, {}, admin=True) == "ask"       # option A (SPEC 998.2d): an unclassified command asks for an administrator too
    assert P.effective_level("full_auto", A.HOST_EXEC, {}, admin=True) == "allow"
    assert P.effective_level("full_auto", A.HOST_FILE_WRITE, {}, admin=True) == "allow"


def test_classic_is_left_as_it_was():
    for c in A.CATEGORIES:
        assert P.floor_of("classic", c, admin=False) == (P.FLOOR_MODE.get(("classic", c)) or P.FLOOR.get(c) or P.FLOOR_NON_ADMIN.get(c) or "allow"), c


def test_the_table_is_versioned_and_pinned():
    import hashlib
    digest = hashlib.sha256(json.dumps(L.table(), sort_keys=True).encode()).hexdigest()[:16]
    # changing the table is a decision: bump VERSION, and this line with it
    assert (L.VERSION, digest) == (1, PINNED), (L.VERSION, digest)


PINNED = "cc0abf20a84b9118"


# ── the broker: a member's signed ids are re-judged with the same function ──
@pytest.fixture
def broker_world(tmp_path, monkeypatch):
    from code_runner import hostops
    root = tmp_path / "srv"
    wt = root / "w" / "proj"
    (wt / "sub").mkdir(parents=True)
    monkeypatch.setattr(hostops, "HOST_ROOT", str(root))
    monkeypatch.setattr(hostops, "EXEC_MODE", "local")
    monkeypatch.setenv("CODE_HOSTD_KEY", "ab" * 32)
    return wt


def _call(req, approval):
    return hostd.handle({"action": "execute", "req": req, "meta": hostd.sign(req, {"session": "s1", "approval": approval}, key=bytes.fromhex("ab" * 32))})


def test_the_broker_refuses_what_a_member_may_not_run_by_itself(broker_world):
    for pre in ("semiauto", "fullauto", "policy"):
        for cmd in ("echo hi", "touch x", "python3 -c 'print(1)'", "ls /"):
            req = {"op": "exec", "command": cmd, "cwd": "/w/proj"}
            r = _call(req, f"{pre}:abc")
            assert not r["ok"] and "refused by code-hostd" in r["error"], (pre, cmd, r)


def test_the_broker_judges_a_member_write_against_the_signed_root(broker_world):
    base = {"op": "write", "path": "/w/proj/a.txt", "content": "x", "_approved_target": "/w/proj/a.txt"}
    assert not _call(base, "semiauto:abc")["ok"]                                 # no root: not an own write: asks
    r = _call({**base, "_own_root": "/w/proj"}, "semiauto:abc")
    assert r.get("ok") is not False or "refused by code-hostd" not in r.get("error", ""), r
    elsewhere = {"op": "write", "path": "/etc/x", "content": "x", "_approved_target": "/etc/x", "_own_root": "/w/proj"}
    assert not _call(elsewhere, "semiauto:abc")["ok"]
    assert not _call({**base, "_own_root": "/"}, "semiauto:abc")["ok"]


def test_the_root_is_part_of_the_signature(broker_world):
    req = {"op": "write", "path": "/w/proj/a.txt", "content": "x", "_approved_target": "/w/proj/a.txt", "_own_root": "/w/proj"}
    meta = hostd.sign(req, {"session": "s1", "approval": "semiauto:abc"}, key=bytes.fromhex("ab" * 32))
    forged = {**req, "_own_root": "/w"}
    r = hostd.handle({"action": "execute", "req": forged, "meta": meta})
    assert not r["ok"] and "signature" in r["error"].lower() or "refused" in r["error"], r


def test_admin_ids_keep_working(broker_world):
    req = {"op": "exec", "command": "echo hi", "cwd": "/w/proj"}
    assert _call(req, "fullauto-admin:abc").get("ok") is True
    assert _call(req, "semiauto-admin:abc").get("ok") is False                    # option A: an unclassified command asks in Semi-auto
    assert _call(req, "semiauto-admin:own:abc").get("ok") is True                 # ...unless the runner marked it own / a plain read


def test_the_unsigned_readonly_id_is_strict_and_the_admin_one_is_signed(broker_world):
    lax = {"op": "exec", "command": "echo $(uname)", "cwd": "/w/proj"}
    r = hostd.handle({"action": "execute", "req": lax, "meta": {"session": "s1", "approval": "auto:readonly:abc"}})
    assert not r["ok"]
    r = hostd.handle({"action": "execute", "req": lax, "meta": {"session": "s1", "approval": "adminread:abc"}})
    assert not r["ok"] and "signature" in r["error"].lower() or "approval" in r["error"].lower(), r
    assert _call(lax, "adminread:abc").get("ok") is True
