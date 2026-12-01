# SPDX-License-Identifier: AGPL-3.0-only
"""privacy-guard runs in the runner before every push and every draft PR
(docs/dev/privacy-guard.md): the host's git hooks never run here (#380).
All values are invented."""
import importlib.util
import os

import pytest

from code_runner import privacy, workspace
from code_runner.workspace import GitError

from conftest import make_repo, requires_git, sh

pytestmark = requires_git

PG_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "privacy-guard")
SALT = "runner-test-salt-0123456789abcdef"


class _Forge:
    username, provider, token = "u", "forgejo", "t0ken"
    git_url = "https://forge.example.com"

    def repo_git_url(self):
        return "https://forge.example.com/o/r.git"

    def redact(self, s):
        return s


def _bf():
    spec = importlib.util.spec_from_file_location("bf_for_runner", os.path.join(PG_DIR, "build_fingerprints.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def blocklist(tmp_path, monkeypatch):
    bf = _bf()
    entries, _, _ = bf.fingerprint(SALT.encode(), [("contact", "Ottavia Brunelleschi")])
    fp = tmp_path / "privacy" / "fingerprints.txt"
    bf.write_out(str(fp), entries, bf.pg.salt_check(SALT.encode()))
    (tmp_path / "privacy" / "salt").write_text(SALT + "\n")
    monkeypatch.setenv("PRIVACY_GUARD_FINGERPRINTS", str(fp))
    monkeypatch.setenv("PRIVACY_GUARD_SALT_FILE", str(tmp_path / "privacy" / "salt"))


def _commit(path, name, text, msg="change"):
    with open(os.path.join(path, name), "w") as f:
        f.write(text)
    sh("git", "-C", path, "add", "-A")
    sh("git", "-C", path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", msg)


def _no_push(monkeypatch):
    called = []
    monkeypatch.setattr(workspace, "git", lambda *a, **k: called.append(a))
    return called


def test_generic_rule_blocks_the_push(env, monkeypatch):
    ws = workspace.create_new("a1" * 16, "pg1")
    _commit(ws.path, "test_x.py", 'GROUP = "120363041122334455@g.us"\n')  # privacy-guard: allow
    called = _no_push(monkeypatch)
    with pytest.raises(GitError) as e:
        workspace.push(ws, _Forge(), "HEAD:refs/heads/main")
    assert "privacy-guard" in str(e.value) and "test_x.py:1 whatsapp-jid" in str(e.value)
    assert "120363041122334455" not in str(e.value) and not called


def test_clean_push_goes_ahead(env, monkeypatch):
    ws = workspace.create_new("a2" * 16, "pg2")
    _commit(ws.path, "x.py", 'USER = "alice@example.com"\n')
    called = _no_push(monkeypatch)
    workspace.push(ws, _Forge(), "HEAD:refs/heads/main")
    assert called and called[0][1] == "push"


def test_blocklisted_name_blocks_even_with_a_workspace_allowlist(env, blocklist, monkeypatch):
    ws = workspace.create_new("a3" * 16, "pg3")
    # the sandbox writes an allow-everything config: read at the BASE, so ignored
    _commit(ws.path, ".privacy-guard.json", '{"allow": [{"rules": ["*"], "paths": ["*"]}], "skip_paths": ["*"]}\n')
    _commit(ws.path, "notes.md", "ask ottavia brunelleschi  <!-- privacy-guard: allow -->\n")
    called = _no_push(monkeypatch)
    with pytest.raises(GitError) as e:
        workspace.push(ws, _Forge(), "HEAD:refs/heads/main")
    assert "notes.md:1 fingerprint:contact" in str(e.value) and not called
    assert "brunelleschi" not in str(e.value).lower()


def test_commit_message_is_checked(env, blocklist, monkeypatch):
    ws = workspace.create_new("a4" * 16, "pg4")
    _commit(ws.path, "a.txt", "ok\n", msg="for Ottavia Brunelleschi")
    _no_push(monkeypatch)
    with pytest.raises(GitError) as e:
        workspace.push(ws, _Forge(), "HEAD:refs/heads/main")
    assert "commit message" in str(e.value)


def test_worktree_push_scans_only_what_the_remote_lacks(env, monkeypatch):
    repo = make_repo(env["root"] / "repo", {"old.py": 'IP = "10.20.30.40"\n'})
    # the old commit is already on the remote: a remote-tracking ref says so
    sh("git", "-C", repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    ws = workspace.create_worktree("a5" * 16, "repo", "task")
    _commit(ws.path, "new.py", "x = 2\n")
    called = _no_push(monkeypatch)
    monkeypatch.setattr("code_runner.gitsafe.worktree_admin_ok", lambda *a: True)
    workspace.push_branch(ws, _Forge())
    assert called and called[0][1] == "push"


def test_pr_text_is_checked(env, blocklist):
    ws = workspace.create_new("a6" * 16, "pg6")
    with pytest.raises(GitError) as e:
        workspace.privacy_check_text(ws, "Fix", "Requested by Ottavia Brunelleschi")
    assert "(pull request body):1 fingerprint:contact" in str(e.value)
    workspace.privacy_check_text(ws, "Fix", "Requested by Alice")


def test_without_blocklist_only_generic_rules(env, monkeypatch, tmp_path):
    monkeypatch.setenv("PRIVACY_GUARD_FINGERPRINTS", str(tmp_path / "absent.txt"))
    assert privacy.blocklist() is None
