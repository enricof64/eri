# SPDX-License-Identifier: MPL-2.0
"""SPEC §124: the session publishes through the runner's tools.

The 2026-10-29 incident («remove my screenshots from GitHub»): the runner's
commit dropped the removal the sandbox had staged, the chat attachments
(`.uploads/`) were committed, the agent then improvised the publish through
host_exec (hand-made commit objects, the remote branch deleted and recreated,
`gh pr merge`) and reported «done» with the file still on main. These tests
pin the tools that replace all of that: git_publish, pr_verify, the
`.uploads` exclusion and guard, the files of pr_status, a merge with no CI,
the commit author, and the refusal of git plumbing through the server."""
import asyncio
import os
import pathlib
import subprocess

import pytest

from code_runner import asklist, autorules, engine, forges, workspace

from conftest import make_repo, requires_git, sh
from test_sessions import MODELS, ScriptPipe, manager_with
from test_sessions import full_env  # noqa: F401  (the full-access fixture)


@pytest.fixture
def fa(full_env, monkeypatch):  # noqa: F811
    from code_runner import config
    monkeypatch.setenv("CODE_PERMISSION_BYPASS", "1")       # Full-auto allowed on this «server»
    config.reset()
    yield full_env
    config.reset()


def _git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, check=True).stdout


def _setup(root, tmp_path, files=None):
    """The project repo (origin on a neutral GitHub slug) and a bare «forge»
    reached over file:// that already holds its main."""
    repo = make_repo(root / "repo", files)
    sh("git", "-C", repo, "remote", "add", "origin", "https://github.com/acme/app.git")
    bare = tmp_path / "forge" / "acme" / "app.git"
    bare.parent.mkdir(parents=True)
    sh("git", "init", "-q", "--bare", "-b", "main", str(bare))
    sh("git", "-C", repo, "push", "-q", str(bare), "main:main")
    f = forges.Forge(provider="github", api_url="https://api.github.com", git_url=f"file://{tmp_path}/forge",
                     token="fake", owner="acme", repo="app")
    return repo, bare, f


def _manager(f, approve=True):
    m = manager_with([ScriptPipe([])])
    asked = []

    async def ask(sess, tool, reason, args, remember_key=None, **_kw):
        asked.append((tool, reason, args))
        return approve, "rid-phone", ""

    async def forge(sess):
        return f

    m._ask_owner = ask
    m._session_forge = forge
    m.asked = asked
    return m


async def _session(m, mode="full_auto", perm=None):
    kw = {"permission_mode": perm} if perm else {"code_mode": mode,
                                                 "full_auto_approval": "ap" if mode == "full_auto" else ""}
    return await m.create("owner", "worktree", "drop the screenshots", "eri-nothink", MODELS, path="repo",
                          start=False, **kw)


def _publish(m, sess, **req):
    return asyncio.run(m._forge(sess, {"req": {"op": "publish", **req}}))


# ── `.uploads` stays out of git ─────────────────────────────────────────────

@requires_git
def test_uploads_excluded_at_session_start_even_when_the_worktree_is_not_ours(fa, tmp_path):
    """The runner is root and the worktree belongs to the share's user: git
    refused the «dubious ownership» and the exclusion was never written."""
    _setup(fa["root"], tmp_path)
    m = _manager(None)
    sess = asyncio.run(_session(m))
    excl = pathlib.Path(fa["root"], "repo", ".git", "info", "exclude").read_text()
    assert ".uploads/" in excl.split()
    if os.geteuid() == 0:
        sh("chown", "-R", "99:100", sess.ws.path)
        os.remove(pathlib.Path(fa["root"], "repo", ".git", "info", "exclude"))
        assert workspace.exclude_uploads(sess.ws) is True
    pathlib.Path(sess.ws.path, ".uploads").mkdir(exist_ok=True)
    pathlib.Path(sess.ws.path, ".uploads", "shot.png").write_bytes(b"png")
    assert ".uploads" not in _git(sess.ws.path, "-c", "safe.directory=*", "status", "--porcelain", "-uall")
    assert not pathlib.Path(sess.ws.path, ".gitignore").exists()          # the repo's own files untouched


@requires_git
def test_commit_all_never_commits_uploads_even_without_the_exclusion(fa, tmp_path):
    _setup(fa["root"], tmp_path)
    sess = asyncio.run(_session(_manager(None)))
    pathlib.Path(fa["root"], "repo", ".git", "info", "exclude").write_text("")
    pathlib.Path(sess.ws.path, ".uploads").mkdir(exist_ok=True)
    pathlib.Path(sess.ws.path, ".uploads", "shot.png").write_bytes(b"png")
    pathlib.Path(sess.ws.path, "app.py").write_text("x = 2\n")
    sha = workspace.commit_all(sess.ws, "WIP: x")
    assert _git(sess.ws.path, "show", "--name-only", "--format=", sha).split() == ["app.py"]


# ── the runner's commit keeps what the sandbox staged ───────────────────────

@requires_git
def test_staged_removal_survives_the_runner_commit(fa, tmp_path):
    """The incident: `git rm --cached shots/a.png` + a .gitignore line, then
    `git commit -m`: the runner reset the index and committed only .gitignore."""
    _setup(fa["root"], tmp_path, {"README.md": "hi\n", "shots/a.png": "png\n"})
    sess = asyncio.run(_session(_manager(None)))
    wt = sess.ws.path
    _git(wt, "-c", "safe.directory=*", "rm", "-q", "--cached", "shots/a.png")     # what the sandbox can do
    pathlib.Path(wt, ".gitignore").write_text("shots/\n")
    sha, n = workspace.commit_staged(sess.ws, "chore: stop tracking the screenshots")
    files = {(x["status"], x["path"]) for x in workspace.committed_files(sess.ws, sha)}
    assert files == {("D", "shots/a.png"), ("A", ".gitignore")} and n == 2
    assert pathlib.Path(wt, "shots", "a.png").exists()                            # --cached: kept on disk


@requires_git
def test_remove_param_untracks_and_warns_when_it_would_come_back(fa, tmp_path):
    _setup(fa["root"], tmp_path, {"README.md": "hi\n", "shots/a.png": "png\n"})
    sess = asyncio.run(_session(_manager(None)))
    sha, n = workspace.commit_staged(sess.ws, "chore: untrack", "none", (), None, ["shots/a.png"])
    assert [(x["status"], x["path"]) for x in workspace.committed_files(sess.ws, sha)] == [("D", "shots/a.png")]
    assert workspace.would_come_back(sess.ws, ["shots/a.png"]) == ["shots/a.png"]


# ── git_publish ─────────────────────────────────────────────────────────────

@requires_git
def test_publish_commits_pushes_exactly_head_and_verifies(fa, tmp_path):
    _repo, bare, f = _setup(fa["root"], tmp_path, {"README.md": "hi\n", "shots/a.png": "png\n"})
    m = _manager(f)
    sess = asyncio.run(_session(m, "full_auto"))
    os.remove(os.path.join(sess.ws.path, "shots", "a.png"))
    out = _publish(m, sess, message="chore: remove the screenshots")
    assert out["ok"], out
    head = _git(sess.ws.path, "rev-parse", "HEAD").strip()
    assert _git(bare, "rev-parse", sess.ws.branch).strip() == head
    assert _git(bare, "rev-parse", "main").strip() != head                       # never main
    assert "D shots/a.png" in out["output"] and "verified" in out["output"]
    assert m.asked == []                                                          # Full-auto: no tap
    assert _git(sess.ws.path, "log", "-1", "--format=%an").strip() == "Alice"     # never «ERI Code»


@requires_git
@pytest.mark.parametrize("approve", [True, False])
def test_publish_asks_in_classic(fa, tmp_path, approve):
    _repo, bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f, approve)
    sess = asyncio.run(_session(m, "classic"))
    pathlib.Path(sess.ws.path, "app.py").write_text("x = 3\n")
    out = _publish(m, sess, message="fix: x is 3")
    assert [a[0] for a in m.asked] == ["git_publish"] and "push the session branch" in m.asked[0][1]
    pushed = subprocess.run(["git", "-C", str(bare), "rev-parse", "-q", "--verify", sess.ws.branch],
                            capture_output=True, text=True).stdout.strip()
    if approve:
        assert out["ok"] and pushed == _git(sess.ws.path, "rev-parse", "HEAD").strip()
    else:
        assert not out["ok"] and "Committed" in out["error"] and "not approved" in out["error"] and not pushed


@requires_git
def test_publish_refuses_uploads_paths_and_uploads_in_history(fa, tmp_path):
    _repo, bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m))
    out = _publish(m, sess, message="add shot", paths=[".uploads/shot.png"])
    assert not out["ok"] and "chat" in out["error"] and ".uploads/shot.png" in out["error"]
    out = _publish(m, sess, message="x", remove=["/work/.uploads"])
    assert not out["ok"] and ".uploads" in out["error"]
    # a commit that carries .uploads (made before the fix): the push is refused, with why
    pathlib.Path(sess.ws.path, ".uploads").mkdir(exist_ok=True)
    pathlib.Path(sess.ws.path, ".uploads", "shot.png").write_bytes(b"png")
    _git(sess.ws.path, "-c", "safe.directory=*", "add", "-f", ".uploads/shot.png")
    _git(sess.ws.path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "oops")
    out = _publish(m, sess)
    assert not out["ok"] and "Push refused" in out["error"] and "approval" in out["error"]
    assert subprocess.run(["git", "-C", str(bare), "rev-parse", "-q", "--verify", sess.ws.branch],
                          capture_output=True).returncode != 0
    with pytest.raises(workspace.GitError, match="uploads"):
        workspace.push_to(sess.ws, f, sess.ws.branch)                           # the low-level guard too


@requires_git
def test_publish_never_targets_main_and_is_refused_in_plan(fa, tmp_path):
    _repo, _bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m))
    sess.ws.branch = "main"
    out = _publish(m, sess, message="x")
    assert not out["ok"] and "not a session branch" in out["error"]
    sess2 = asyncio.run(_session(m, perm="plan"))
    out = _publish(m, sess2, message="x")
    assert not out["ok"] and "git_publish is refused" in out["error"]


@requires_git
def test_force_publish_is_a_rewrite_of_the_ask_list(fa, tmp_path, monkeypatch):
    _repo, _bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    seen = []
    real = workspace.push_to
    monkeypatch.setattr(workspace, "push_to", lambda ws, fo, b, force=False: seen.append((b, force))
                        or real(ws, fo, b, force))
    sess = asyncio.run(_session(m, "semi_auto"))
    pathlib.Path(sess.ws.path, "app.py").write_text("x = 4\n")
    out = _publish(m, sess, message="fix: four", force=True)
    want = asklist.verdict("semi_auto", asklist.FORCE_PUSH)
    assert seen == ([] if want == "block" else [(sess.ws.branch, True)])
    assert (out["ok"] if want != "block" else "refused" in out["error"].lower())
    assert bool(m.asked) == (want == "ask")


@requires_git
def test_publish_uses_the_connection_author(fa, tmp_path):
    _repo, _bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m))
    forges.remember_author(sess.id, {"name": "Bob", "email": "123+bob@users.noreply.github.com"})
    pathlib.Path(sess.ws.path, "app.py").write_text("x = 5\n")
    assert _publish(m, sess, message="fix: five")["ok"]
    assert _git(sess.ws.path, "log", "-1", "--format=%an <%ae>").strip() == \
        "Bob <123+bob@users.noreply.github.com>"
    assert sess.meta["author"] == ["Bob", "123+bob@users.noreply.github.com"]
    forges.AUTHORS.pop(sess.id, None)


def test_author_parsing():
    assert forges.clean_author("Ann Example <ann@example.com>") == ("Ann Example", "ann@example.com")
    assert forges.clean_author({"name": "x", "email": "not-an-email"}) is None
    assert forges.clean_author({"name": "<x>", "email": "a@b"}) is None
    assert forges.clean_author(None) is None


def test_author_from_the_token_answers(monkeypatch):
    import httpx
    from code_runner import forges as F
    monkeypatch.setattr(F, "ASSIST_TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(
        200, json={"token": "t-1", "author": {"name": "Cy", "email": "9+cy@users.noreply.github.com"}})))
    assert asyncio.run(F.github_app_token("http://a", "rt", "s-gh", "o", "r")) == "t-1"
    assert F.AUTHORS.pop("s-gh") == ("Cy", "9+cy@users.noreply.github.com")
    monkeypatch.setattr(F, "ASSIST_TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(
        200, json={"forge": {"provider": "forgejo", "token": "t", "author": {"name": "Di", "email": "di@forge.example"}}})))
    assert asyncio.run(F.forge_token("http://a", "rt", "s-fj", []))["provider"] == "forgejo"
    assert F.AUTHORS.pop("s-fj") == ("Di", "di@forge.example")


# ── pr_verify ───────────────────────────────────────────────────────────────

@requires_git
def test_verify_after_merge_and_history_note(fa, tmp_path):
    _repo, bare, f = _setup(fa["root"], tmp_path, {"README.md": "hi\n", "shots/a.png": "png\n"})
    m = _manager(f)
    sess = asyncio.run(_session(m))
    os.remove(os.path.join(sess.ws.path, "shots", "a.png"))
    pathlib.Path(sess.ws.path, "README.md").write_text("hello\n")
    assert _publish(m, sess, message="chore: drop the screenshot")["ok"]
    before = asyncio.run(m._forge(sess, {"req": {"op": "verify"}}))
    assert before["ok"] and "NOT VERIFIED" in before["output"] and "FAIL removed shots/a.png" in before["output"]
    sh("git", "-C", str(bare), "update-ref", "refs/heads/main", f"refs/heads/{sess.ws.branch}")   # «merged»
    after = asyncio.run(m._forge(sess, {"req": {"op": "verify"}}))
    assert "VERIFIED: the branch has the intended result." in after["output"]
    assert "OK removed shots/a.png" in after["output"] and "OK changed README.md" in after["output"]
    assert "still in the history" in after["output"] and "owner" in after["output"]
    out = asyncio.run(m._forge(sess, {"req": {"op": "verify", "changed": ["../etc/passwd"]}}))
    assert not out["ok"] and "invalid path" in out["error"]


# ── pr_status: files changed, a repository with no CI ───────────────────────

def _status(blockers, ci_state="none"):
    return {"available": True, "merge_ready": not blockers, "blockers": list(blockers),
            "pr": {"number": 3, "title": "t", "state": "open", "head": "eri/code/x", "base": "main",
                   "head_sha": "abc", "mergeable_state": "clean", "changed_files": 1},
            "ci": {"state": ci_state, "total": 0, "passed": 0, "failed": 0, "pending": 0, "failed_checks": []}}


@requires_git
@pytest.mark.parametrize("has_ci", [False, True])
def test_no_ci_configured_is_not_waiting_for_ci(fa, tmp_path, monkeypatch, has_ci):
    files = {"README.md": "hi\n", **({".github/workflows/ci.yml": "on: push\n"} if has_ci else {})}
    _repo, _bare, f = _setup(fa["root"], tmp_path, files)
    m = _manager(f)
    sess = asyncio.run(_session(m))

    async def status(fo, branch, number=None, client=None):
        return _status(["ci_none"])

    async def pr_files(fo, number, client=None):
        return [{"path": "shots/a.png", "status": "removed"}]
    monkeypatch.setattr(forges, "pr_status", status)
    monkeypatch.setattr(forges, "pr_files", pr_files)
    st = asyncio.run(m._pr_status(sess))
    assert st["merge_ready"] is (not has_ci)
    assert ("ci_none" in st["blockers"]) is has_ci
    out = asyncio.run(m._forge(sess, {"req": {"op": "status"}}))
    assert "files changed (1):" in out["output"] and "- removed shots/a.png" in out["output"]


@requires_git
def test_required_checks_still_block_without_ci(fa, tmp_path, monkeypatch):
    _repo, _bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m))

    async def status(fo, branch, number=None, client=None):
        return _status(["ci_none", "not_clean"])
    monkeypatch.setattr(forges, "pr_status", status)
    st = asyncio.run(m._pr_status(sess))
    assert st["blockers"] == ["not_clean"] and st["merge_ready"] is False


def test_pr_files_both_forges(monkeypatch):
    seen = []

    async def req(f, method, path, body=None, params=None, client=None):
        seen.append((path, params))
        return 200, [{"filename": "a.png", "status": "removed"}, {"filename": "b.py", "status": "deleted"},
                     {"nope": 1}]
    monkeypatch.setattr(forges, "_request", req)
    for prov, params in (("github", {"per_page": 100}), ("forgejo", {"limit": 100})):
        f = forges.Forge(provider=prov, api_url="https://forge.example/api", git_url="https://forge.example",
                         token="t", owner="acme", repo="app")
        assert asyncio.run(forges.pr_files(f, 7)) == [{"path": "a.png", "status": "removed"},
                                                        {"path": "b.py", "status": "removed"}]
        assert seen[-1] == ("/repos/acme/app/pulls/7/files", params)


# ── no git plumbing through the server ──────────────────────────────────────

@pytest.mark.parametrize("cmd", [
    "git -C /srv/x commit-tree 4b825dc -p HEAD -m x",
    "printf 'tree x\\n' | git hash-object -t commit -w --stdin",
    "git update-ref refs/heads/eri/code/x abc",
    "docker cp eri-code-sbx:/work/.git/objects /tmp/objs",
    "gh api -X DELETE repos/acme/app/git/refs/heads/eri/code/x",
    "gh api repos/acme/app/git/refs -f ref=refs/heads/x -f sha=abc",
    "gh pr merge 12 --squash -R acme/app",
    "cd /projects/repo && git push origin HEAD:main",
])
def test_host_git_workarounds_refused(cmd):
    why = autorules.host_git_workaround(cmd, "/", ("/projects/repo", "/projects/eri-code-repo-x"), "acme/app")
    assert why and "git_publish" in why


@pytest.mark.parametrize("cmd,cwd", [
    ("docker restart web", "/"), ("git -C /srv/other push", "/"), ("gh pr merge 3 -R other/thing", "/"),
    ("git status", "/projects/repo"), ("docker cp web:/etc/app.conf /tmp/app.conf", "/"),
])
def test_other_host_commands_untouched(cmd, cwd):
    assert autorules.host_git_workaround(cmd, cwd, ("/projects/repo",), "acme/app") == ""


def test_the_agent_is_told_to_use_the_tools():
    assert {"git_publish", "pr_verify"} <= set(engine.FORGE_TOOLS)
    argv = engine.PiEngine.command("m", "a" * 32)
    assert engine.GIT_NOTE in argv
    for want in ("git_publish", "pr_verify", "VERIFIED", "host_exec", ".uploads/", "history", "force-push"):
        assert want in engine.GIT_NOTE, want
    assert all("+" + t in engine._tools_arg(True, True) for t in ("git_publish", "pr_verify"))


def test_a_chained_git_rm_points_to_git_publish():
    req, err = autorules.git_commit_request("git rm --cached shots/a.png && git commit -m 'chore: x'")
    assert req is None and "git_publish" in err and "remove" in err
    assert autorules.git_commit_request("git rm --cached shots/a.png") == (None, "")   # runs in the sandbox


# ── CI / workflow files never go out without a tap ──────────────────────────

@pytest.mark.parametrize("rel,expected", [
    (".github/workflows/build.yml", True), (".github/dependabot.yml", True), (".gitlab-ci.yml", True),
    (".woodpecker/test.yml", True), ("ci/Jenkinsfile", True), ("src/github/app.py", False),
    ("docs/.github.md", False), ("app.py", False),
])
def test_is_ci_path(rel, expected):
    assert workspace.is_ci_path(rel) is expected


@requires_git
@pytest.mark.parametrize("mode", ["semi_auto", "full_auto"])
def test_publish_with_a_workflow_file_asks_and_lists_it(fa, tmp_path, mode):
    _repo, bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f, approve=True)
    sess = asyncio.run(_session(m, mode))
    wf = pathlib.Path(sess.ws.path, ".github", "workflows")
    wf.mkdir(parents=True)
    (wf / "build.yml").write_text("on: push\njobs: {}\n")
    out = _publish(m, sess, message="ci: add a build job")
    assert out["ok"], out
    assert [a[0] for a in m.asked] == ["git_publish"]
    assert ".github/workflows/build.yml" in m.asked[0][2]


@requires_git
def test_publish_without_ci_files_stays_automatic_in_auto(fa, tmp_path):
    _repo, bare, f = _setup(fa["root"], tmp_path)
    m = _manager(f)
    sess = asyncio.run(_session(m, "full_auto"))
    pathlib.Path(sess.ws.path, "app.py").write_text("x = 9\n")
    assert _publish(m, sess, message="fix: nine")["ok"]
    assert m.asked == []


@requires_git
def test_ci_files_in_push_lists_only_ci_paths(fa, tmp_path):
    _setup(fa["root"], tmp_path)
    sess = asyncio.run(_session(_manager(None), "full_auto"))
    pathlib.Path(sess.ws.path, "app.py").write_text("x = 1\n")
    wf = pathlib.Path(sess.ws.path, ".forgejo", "workflows")
    wf.mkdir(parents=True)
    (wf / "t.yml").write_text("on: push\n")
    workspace.commit_all(sess.ws, "x")
    assert workspace.ci_files_in_push(sess.ws) == [".forgejo/workflows/t.yml"]
