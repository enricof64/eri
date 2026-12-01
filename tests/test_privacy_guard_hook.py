# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/privacy-guard/agent-hooks/pretooluse-git.py: the coding-agent hook.

The hook parses a shell command like a shell would and asks the installed
privacy-guard to check every `git commit` / `git push` in it. Here the tool is
replaced by a recorder: these tests cover the parsing and the decisions.
"""
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

HOOK = Path(__file__).resolve().parent.parent / "scripts" / "privacy-guard" / "agent-hooks" / "pretooluse-git.py"
spec = importlib.util.spec_from_file_location("pretooluse_git", HOOK)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)

EOF_MSG = "git commit -F - <<'EOF'\nfix: don't break (the parser\n\nmore \"text\"\nEOF\n"
SUBST_MSG = "git commit -m \"$(cat <<'EOF'\nfix: it's (still) fine\nEOF\n)\" 2>&1 | tail -5"


@pytest.mark.parametrize("cmd,expected", [
    ('git commit -m "x" 2>&1 | tail', [("commit", ["-m", "x"], "/r")]),
    ("git push 2>/dev/null", [("push", [], "/r")]),
    ("git push origin main 2>&1 | tail -3", [("push", ["origin", "main"], "/r")]),
    ("git push -u origin HEAD>/dev/null", [("push", ["-u", "origin", "HEAD"], "/r")]),
    ("git push &> /tmp/log && echo ok", [("push", [], "/r")]),
    ('cd x && git commit -m "a b"', [("commit", ["-m", "a b"], "/r/x")]),
    ("cd /a; cd b && git -C ../c push origin feat:main", [("push", ["origin", "feat:main"], "/a/c")]),
    ("git -C dir commit -am m", [("commit", ["-am", "m"], "/r/dir")]),
    (EOF_MSG, [("commit", ["-F", "-"], "/r")]),
    (SUBST_MSG, [("commit", ["-m", "$(cat <<'EOF'\n)"], "/r")]),
    ('bash -c "cd sub && git push"', [("push", [], "/r/sub")]),
    ("timeout 60 git push origin", [("push", ["origin"], "/r")]),
    ("FOO=1 git commit -m 'fix -n'", [("commit", ["-m", "fix -n"], "/r")]),
    ('echo "git push"', []),
    ("git stash push", []),
    ("git log --grep=commit", []),
    ("cat > notes.md <<EOF\nit's how we git push\nEOF", []),
])
def test_parse(cmd, expected):
    got = [(op, args, d) for op, args, d, _added in hook.parse_only(cmd, "/r")]
    assert got == expected


def test_parse_error_is_reported():
    assert hook.parse_only('git commit -m "unterminated', "/r") is None


def test_push_revs():
    assert hook.push_revs([]) == ["HEAD", "--not", "--remotes"]
    assert hook.push_revs(["origin", "feat:main"]) == ["feat", "--not", "--remotes=origin"]
    assert hook.push_revs(["-o", "ci.skip", "origin", "+x"]) == ["x", "--not", "--remotes=origin"]
    assert hook.push_revs(["--all", "origin"]) == ["--branches", "--not", "--remotes=origin"]


def test_short_flags_skip_values():
    assert hook.short_flags(["-m", "fix -n"]) == ""
    assert hook.short_flags(["-nm", "x"]) == "nm"
    assert hook.short_flags(["-am", "x"]) == "am"


# ── main(): decisions, with the tool replaced by a recorder ────────────────

@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    return r


def run(cmd, cwd, monkeypatch, tmp_path, rc=0, stderr=""):
    calls = []
    engine_file = tmp_path / "privacy-guard"
    engine_file.write_text("")
    monkeypatch.setattr(hook, "ENGINE", str(engine_file))

    def fake_engine(args, d):
        calls.append((args, d))
        return subprocess.CompletedProcess(args, rc, "", stderr)

    monkeypatch.setattr(hook, "engine", fake_engine)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(cwd)})))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    try:
        hook.main()
    except SystemExit:
        pass
    text = out.getvalue().strip()
    return calls, (json.loads(text)["hookSpecificOutput"] if text else None)


def test_redirection_is_not_a_revision(repo, monkeypatch, tmp_path):
    calls, decision = run('git commit -m "x" 2>&1 | tail', repo, monkeypatch, tmp_path)
    assert decision is None and calls == [(["--staged", "--action", "commit"], str(repo))]
    calls, decision = run("git push 2>/dev/null", repo, monkeypatch, tmp_path)
    assert decision is None and calls == [(["--range=HEAD --not --remotes", "--action", "push"], str(repo))]


def test_cd_and_dash_c(repo, monkeypatch, tmp_path):
    calls, _ = run(f"cd {repo} && git add -A && git commit -m x", tmp_path, monkeypatch, tmp_path)
    assert calls == [(["--worktree", "--action", "commit"], str(repo))]
    calls, _ = run(f"git -C {repo} commit -m x", tmp_path, monkeypatch, tmp_path)
    assert calls == [(["--staged", "--action", "commit"], str(repo))]


def test_heredoc_message(repo, monkeypatch, tmp_path):
    calls, decision = run(SUBST_MSG, repo, monkeypatch, tmp_path)
    assert decision is None and len(calls) == 1


def test_findings_deny(repo, monkeypatch, tmp_path):
    _, decision = run("git commit -m x", repo, monkeypatch, tmp_path, rc=1, stderr="privacy-guard: 1 finding(s)")
    assert decision["permissionDecision"] == "deny" and "finding" in decision["permissionDecisionReason"]


def test_engine_error_fails_closed(repo, monkeypatch, tmp_path):
    _, decision = run("git push 2>&1", repo, monkeypatch, tmp_path, rc=2, stderr="internal error")
    assert decision["permissionDecision"] == "deny" and "error" in decision["permissionDecisionReason"]


def test_missing_tool_fails_closed(repo, monkeypatch, tmp_path):
    monkeypatch.setattr(hook, "ENGINE", str(tmp_path / "absent"))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(
        {"tool_name": "Bash", "tool_input": {"command": "git commit -m x"}, "cwd": str(repo)})))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    with pytest.raises(SystemExit):
        hook.main()
    assert json.loads(out.getvalue())["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_unparsable_git_command_fails_closed(repo, monkeypatch, tmp_path):
    calls, decision = run('git commit -m "x', repo, monkeypatch, tmp_path)
    assert decision["permissionDecision"] == "deny" and calls == []


@pytest.mark.parametrize("cmd", [
    "git commit --no-verify -m x", "git commit -nm x", "git commit -n -m x 2>&1",
    "git -c core.hooksPath=/dev/null commit -m x", "PRIVACY_GUARD_HOME=/tmp git commit -m x",
    "cd sub && PRIVACY_GUARD_FINGERPRINTS=/dev/null git push", "GIT_CONFIG_GLOBAL=/dev/null git push",
])
def test_bypass_is_denied(cmd, repo, monkeypatch, tmp_path):
    calls, decision = run(cmd, repo, monkeypatch, tmp_path)
    assert decision["permissionDecision"] == "deny" and "skip the git hooks" in decision["permissionDecisionReason"]
    assert calls == []


def test_message_mentioning_n_is_allowed(repo, monkeypatch, tmp_path):
    calls, decision = run('git commit -m "fix -n handling"', repo, monkeypatch, tmp_path)
    assert decision is None and len(calls) == 1


def test_other_commands_are_ignored(repo, monkeypatch, tmp_path):
    calls, decision = run("ls -la && echo 'git push later'", repo, monkeypatch, tmp_path)
    assert decision is None and calls == []
