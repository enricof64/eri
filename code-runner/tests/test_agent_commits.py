# SPDX-License-Identifier: AGPL-3.0-only
"""The agent writes its own commits and PRs (SPEC §83.3, §97.6).

In a worktree session the sandbox cannot commit (the worktree's git dir lives
in the main repository, outside the sandbox, on purpose): the runner performs
the agent's `git commit -m` on the session branch, with the agent's message,
and `open_pr(title, body)` pushes the branch and opens/updates the PR."""
import asyncio
import json
import os
import pathlib
import subprocess

import pytest

from code_runner import autorules, forges, workspace

from conftest import make_repo, requires_git
from test_sessions import MODELS, SETTLED, ScriptPipe, finished_run, llm_end, manager_with, policy, text, until
from test_sessions import full_env  # noqa: F401  (the full-access fixture)


@pytest.fixture
def fa(full_env):  # noqa: F811
    return full_env


# ── the grammar (pure) ──────────────────────────────────────────────────────

@pytest.mark.parametrize("cmd,stage,paths,message", [
    ('git commit -m "fix(api): clamp the page size; refuse 0"', "default", (), "fix(api): clamp the page size; refuse 0"),
    ("git commit -m 'feat: x' -m 'Why: y'", "default", (), "feat: x\n\nWhy: y"),
    ("git add -A && git commit -m 'feat: x'", "all", (), "feat: x"),
    ("git add src/a.py /work/b.py && git commit -qm wip", "paths", ("src/a.py", "b.py"), "wip"),
    ("git commit -am 'fix: y'", "update", (), "fix: y"),
    ("git commit --message='docs: z'", "default", (), "docs: z"),
    ("git commit -m 'chore: mention docker and ssh in the message'", "default", (),
     "chore: mention docker and ssh in the message"),
])
def test_commit_forms_accepted(cmd, stage, paths, message):
    req, err = autorules.git_commit_request(cmd)
    assert err == "" and req is not None and req.kind == "commit"
    assert (req.stage, req.paths, req.message) == (stage, paths, message)


@pytest.mark.parametrize("cmd", [
    "git commit --amend -m x", "git commit --no-verify -m x", "git commit -n -m x", "git commit --fixup HEAD",
    "git -c core.hooksPath=/tmp/h commit -m x", "git -C /elsewhere commit -m x", "git commit --author=x -m y",
    "git commit -F msg.txt", "git commit", "git commit -m ''", "git commit x.py -m y",
    "git commit -m x && git push", "pytest -q && git commit -m x", "git commit -m x; rm -rf /",
    "git commit -m x | cat", "git add -f secret && git commit -m x", "git add ../outside && git commit -m x",
    "git add :/ && git commit -m x", "git commit -m \"$(cat <<'EOF'\nfeat: x\nEOF\n)\"", "git commit -m 'open",
    "git rebase -i HEAD~2 && git commit -m x",
])
def test_commit_forms_refused(cmd):
    req, err = autorules.git_commit_request(cmd)
    assert req is None and err


@pytest.mark.parametrize("cmd", ["git status", "git log --grep commit", "git diff --cached", "git commit-tree x",
                                 "ls add commit", "git add -A && git push"])
def test_other_commands_untouched(cmd):
    assert autorules.git_commit_request(cmd) == (None, "")


def test_lone_add_is_recorded():
    req, err = autorules.git_commit_request("git add src/a.py")
    assert err == "" and req.kind == "add" and req.paths == ("src/a.py",)


# ── the runner commits (real git) ───────────────────────────────────────────

def _gh_repo(root):
    make_repo(root / "repo")
    subprocess.run(["git", "-C", str(root / "repo"), "remote", "add", "origin", "https://github.com/acme/app.git"],
                   check=True)


def _git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, check=True).stdout


def _writing(m, files, then):
    """A script segment that first writes `files` into the session worktree."""
    def seg(_pipe):
        sess = next(iter(m.sessions.values()))
        for rel, content in files.items():
            p = pathlib.Path(sess.ws.path, rel)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
        return then
    return seg


def _run(fa, segs_of, perm="ask", **kw):
    _gh_repo(fa["root"])
    pipe = ScriptPipe([])
    m = manager_with([pipe])
    pipe.segments = segs_of(m)

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo",
                              permission_mode=perm, **kw)
        await finished_run(sess)
        return sess

    return pipe, m, asyncio.run(go())


@requires_git
@pytest.mark.parametrize("perm", ["ask", "auto"])
def test_agent_commit_is_performed_by_the_runner(fa, perm):
    cmd = 'git add -A && git commit -m "feat(core): add the widget" -m "The widget replaces the old helper."'
    pipe, m, sess = _run(fa, lambda m: [
        [policy("q0", "bash", {"command": "ls"})],
        _writing(m, {"widget.py": "W = 1\n", ".uploads/shot.png": "png"}, [policy("q1", "bash", {"command": cmd})]),
        [llm_end(), text("ok"), SETTLED]], perm=perm)
    ans = pipe.answers[1]
    assert ans["allow"] is False and "Done by the runner: committed" in ans["reason"]
    assert '"feat(core): add the widget"' in ans["reason"] and "(1 file)" in ans["reason"]
    assert "approval_pending" not in [e["type"] for e in sess.events]
    wt = sess.ws.path
    assert _git(wt, "rev-parse", "--abbrev-ref", "HEAD").strip() == sess.ws.branch
    assert _git(wt, "log", "-1", "--format=%s%n%b").strip() == \
        "feat(core): add the widget\nThe widget replaces the old helper."
    assert _git(wt, "show", "--name-only", "--format=", "HEAD").split() == ["widget.py"]   # never .uploads/
    # SPEC §124.4: the person's identity (here CODE_GITHUB_USER_*), not «ERI Code»
    assert _git(wt, "log", "-1", "--format=%an <%ae>|%cn").strip() == "Alice <e@x>|Alice"
    assert _git(fa["root"] / "repo", "log", "-1", "--format=%s", "main").strip() == "init"   # main untouched


@requires_git
def test_lone_add_then_commit_stages_only_those_paths(fa):
    pipe, m, sess = _run(fa, lambda m: [
        [policy("q0", "bash", {"command": "ls"})],
        _writing(m, {"a.py": "a\n", "b.py": "b\n"}, [policy("q1", "bash", {"command": "git add a.py"})]),
        [policy("q2", "bash", {"command": "git commit -m 'fix: only a'"})],
        [llm_end(), text("ok"), SETTLED]])
    assert "Noted by the runner" in pipe.answers[1]["reason"]
    assert "committed" in pipe.answers[2]["reason"]
    assert _git(sess.ws.path, "show", "--name-only", "--format=", "HEAD").split() == ["a.py"]
    assert "b.py" in _git(sess.ws.path, "status", "--porcelain")


@requires_git
@pytest.mark.parametrize("cmd", ["git commit --amend -m x", "git commit --no-verify -m 'fix: x'",
                                 "git -c core.hooksPath=/tmp commit -m x"])
def test_amend_and_overrides_refused(fa, cmd):
    pipe, m, sess = _run(fa, lambda m: [[policy("q1", "bash", {"command": cmd})], [llm_end(), text("ok"), SETTLED]])
    assert pipe.answers[0]["allow"] is False and pipe.answers[0]["reason"].startswith("Not committed")
    assert _git(sess.ws.path, "rev-list", "--count", "HEAD").strip() == "1"


@requires_git
def test_commit_on_another_branch_refused(fa):
    def switch_then_commit(m):
        def seg(_pipe):
            sess = next(iter(m.sessions.values()))
            pathlib.Path(sess.ws.path, "x.py").write_text("x\n")
            subprocess.run(["git", "-C", sess.ws.path, "checkout", "-q", "-b", "other"], check=True)
            return [policy("q1", "bash", {"command": "git commit -am 'fix: x'"})]
        return [[policy("q0", "bash", {"command": "ls"})], seg, [llm_end(), text("ok"), SETTLED]]
    pipe, m, sess = _run(fa, switch_then_commit)
    assert "could not commit" in pipe.answers[1]["reason"] and "session branch" in pipe.answers[1]["reason"]
    assert _git(sess.ws.path, "rev-list", "--count", "HEAD").strip() == "1"


@requires_git
def test_commit_refused_in_plan_permission(fa):
    pipe, m, sess = _run(fa, lambda m: [[policy("q1", "bash", {"command": "git commit -am 'fix: x'"})],
                                        [llm_end(), text("ok"), SETTLED]], perm="plan")
    assert pipe.answers[0]["allow"] is False and "Plan" in pipe.answers[0]["reason"]


@requires_git
def test_commit_message_privacy_checked(fa, monkeypatch):
    seen = []

    def fake_check(ws, message):
        seen.append(message)
        raise workspace.GitError("commit refused by privacy-guard: 1 finding(s)")
    monkeypatch.setattr(workspace, "privacy_check_commit", fake_check)
    pipe, m, sess = _run(fa, lambda m: [
        [policy("q0", "bash", {"command": "ls"})],
        _writing(m, {"app.py": "x = 2\n"}, [policy("q1", "bash", {"command": "git commit -am 'fix: x' -m 'body'"})]),
        [llm_end(), text("ok"), SETTLED]])
    assert seen == ["fix: x\n\nbody"]
    assert "privacy-guard" in pipe.answers[1]["reason"]
    assert _git(sess.ws.path, "rev-list", "--count", "HEAD").strip() == "1"
    assert _git(sess.ws.path, "diff", "--cached", "--name-only").strip() == ""     # unstaged again


# ── open_pr ─────────────────────────────────────────────────────────────────

def _forge_req(i, req):
    return {"type": "extension_ui_request", "id": i, "method": "input", "title": "eri.forge",
            "placeholder": json.dumps(req)}


def _fake_forge(monkeypatch, existing=None):
    calls = []
    monkeypatch.setattr(workspace, "push_branch", lambda ws, f: calls.append(("push", ws.branch)))

    async def find(f, branch, number=None, client=None):
        calls.append(("find", branch))
        return existing

    async def open_(f, head, base, title, body, client=None, draft=True):
        calls.append(("open", head, base, title, body, draft))
        return "https://github.com/acme/app/pull/5"

    async def update(f, number, title, body, draft=True, client=None):
        calls.append(("update", number, title, body, draft))
        return "https://github.com/acme/app/pull/4"
    monkeypatch.setattr(forges, "find_pr", find)
    monkeypatch.setattr(forges, "open_pr", open_)
    monkeypatch.setattr(forges, "update_pr", update)
    return calls


BODY = "## What changed\nThe widget.\n\n## Why\nSimpler.\n\n## How tested\npytest.\n\n## Risks\nNone."


@requires_git
def test_open_pr_passes_the_agents_title_and_body(fa, monkeypatch):
    calls = _fake_forge(monkeypatch)
    pipe, m, sess = _run(fa, lambda m: [
        [_forge_req("f1", {"op": "open", "title": "feat(core): add the widget", "body": BODY})],
        [llm_end(), text("ok"), SETTLED]], perm="auto")
    out = pipe.answers[0]
    assert out["ok"] is True and "opened the pull request" in out["output"] and "/pull/5" in out["output"]
    assert ("push", sess.ws.branch) in calls
    assert ("open", sess.ws.branch, "main", "feat(core): add the widget", BODY, True) in calls
    assert sess.pr_url == "https://github.com/acme/app/pull/5"
    assert "approval_pending" not in [e["type"] for e in sess.events]       # Auto: the session branch is free


@requires_git
def test_open_pr_updates_the_open_pr_and_asks_in_ask_mode(fa, monkeypatch):
    calls = _fake_forge(monkeypatch, existing={"number": 4, "state": "open", "draft": True})
    _gh_repo(fa["root"])
    pipe = ScriptPipe([[_forge_req("f1", {"op": "open", "title": "fix: y", "body": "b", "draft": True})],
                       [llm_end(), text("ok"), SETTLED]])
    m = manager_with([pipe])

    async def go():
        sess = await m.create("owner", "worktree", "x", "eri-nothink", MODELS, path="repo")
        p = await until(sess, "approval_pending")
        assert p["tool"] == "open_pr" and "fix: y" in p["args"]
        await m.resolve_approval(sess.id, p["request_id"], True)
        await finished_run(sess)
        return sess

    asyncio.run(go())
    assert pipe.answers[0]["ok"] is True and "updated pull request #4" in pipe.answers[0]["output"]
    assert ("update", 4, "fix: y", "b", True) in calls and not [c for c in calls if c[0] == "open"]


@requires_git
def test_open_pr_title_and_body_are_privacy_checked(fa, monkeypatch):
    calls = _fake_forge(monkeypatch)
    seen = []

    def fake_check(ws, title, body):
        seen.append((title, body))
        raise workspace.GitError("pull request refused by privacy-guard: 1 finding(s)")
    monkeypatch.setattr(workspace, "privacy_check_text", fake_check)
    pipe, m, sess = _run(fa, lambda m: [
        [_forge_req("f1", {"op": "open", "title": "fix: z", "body": "details"})],
        [llm_end(), text("ok"), SETTLED]], perm="auto")
    assert seen == [("fix: z", "details")]
    assert pipe.answers[0]["ok"] is False and "privacy-guard" in pipe.answers[0]["error"]
    assert calls == []                                                       # nothing pushed, nothing opened


@requires_git
def test_open_pr_refused_in_plan_and_needs_a_title(fa, monkeypatch):
    calls = _fake_forge(monkeypatch)
    pipe, m, sess = _run(fa, lambda m: [[_forge_req("f1", {"op": "open", "title": "t", "body": "b"})],
                                        [llm_end(), text("ok"), SETTLED]], perm="plan")
    assert pipe.answers[0]["ok"] is False and "open_pr is refused" in pipe.answers[0]["error"]
    pipe2 = ScriptPipe([[_forge_req("f1", {"op": "open", "title": " ", "body": "b"})],
                        [llm_end(), text("ok"), SETTLED]])
    m2 = manager_with([pipe2])

    async def go():
        sess = await m2.create("owner", "worktree", "y", "eri-nothink", MODELS, path="repo", permission_mode="auto")
        await finished_run(sess)

    asyncio.run(go())
    assert pipe2.answers[0]["ok"] is False and "title is required" in pipe2.answers[0]["error"]
    assert calls == [] and os.path.isdir(fa["root"] / "repo")
