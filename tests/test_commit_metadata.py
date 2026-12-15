# SPDX-License-Identifier: MPL-2.0
"""scripts/privacy-guard/commit-metadata.py: author/committer identities of the whole graph, refs only.

Every value is INVENTED and assembled at run time, so no realistic address sits in this diff.
"""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

DIR = Path(__file__).resolve().parent.parent / "scripts" / "privacy-guard"


def _load(name, file=None):
    spec = importlib.util.spec_from_file_location(name, DIR / (file or f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


pg = _load("privacy_guard")
bf = _load("build_fingerprints")
cm = _load("commit_metadata", "commit-metadata.py")

SALT = b"0123456789abcdef-test-salt-not-real"
REAL_MAIL = "jane" + ".roe" + "@" + "mail" + "box.com"
NOREPLY = "12345+octo" + "@users.noreply." + "github.com"
OWNER = "Zelda Quartermaine"


def git(repo, *args, env=None):
    e = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", **(env or {})}
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=e)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def commit(repo, name, email, cname=None, cemail=None):
    (Path(repo) / "f.txt").write_text(f"{name}{email}{os.urandom(4).hex()}\n")
    env = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
           "GIT_COMMITTER_NAME": cname or name, "GIT_COMMITTER_EMAIL": cemail or email}
    git(repo, "add", "-A", env=env)
    git(repo, "commit", "-q", "-m", "work", env=env)
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIVACY_GUARD_HOME", str(tmp_path / "no-blocklist-here"))
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    commit(r, "Octo", NOREPLY)
    return r


def test_clean_graph_is_go(repo, capsys):
    assert cm.main(["--repo", str(repo)]) == 0
    assert "GO:" in capsys.readouterr().out


def test_flagged_commit_only_on_a_pull_ref_is_found_and_never_printed(repo, capsys):
    git(repo, "checkout", "-q", "-b", "side")
    sha = commit(repo, "Jane R", REAL_MAIL)
    git(repo, "update-ref", "refs/pull/7/head", sha)
    git(repo, "checkout", "-q", "main")
    git(repo, "branch", "-D", "side")
    assert cm.main(["--repo", str(repo)]) == 1
    out = capsys.readouterr().out
    assert "refs/pull/7/head" in out and "email-not-noreply" in out
    assert REAL_MAIL not in out and "Jane" not in out and "mailbox" not in out
    # the default main-only view of the same clone would have missed it
    assert cm.main(["--repo", str(repo), "--revs", "main"]) == 0


def test_committer_is_checked_too(repo, capsys):
    commit(repo, "Octo", NOREPLY, cname="Jane R", cemail=REAL_MAIL)
    assert cm.main(["--repo", str(repo)]) == 1
    assert "committer" in capsys.readouterr().out


def test_blocklist_hit_on_a_name_is_reported_by_category(repo, tmp_path, capsys):
    fp = tmp_path / "fp.txt"
    entries, _, _ = bf.fingerprint(SALT, (("contact", OWNER),))
    bf.write_out(str(fp), entries, pg.salt_check(SALT))
    (tmp_path / "salt").write_text(SALT.decode() + "\n")
    commit(repo, OWNER, NOREPLY)
    rc = cm.main(["--repo", str(repo), "--fingerprints", str(fp), "--salt-file", str(tmp_path / "salt")])
    out = capsys.readouterr().out
    assert rc == 1 and "fingerprint:contact" in out and "Quartermaine" not in out


def test_require_fingerprints_fails_without_a_blocklist(repo, capsys):
    assert cm.main(["--repo", str(repo), "--require-fingerprints"]) == 2


ROLE = "team-role" + "@" + "acme-widgets" + ".io"            # invented public role address


def _owner_blocklist(tmp_path, text):
    fp = tmp_path / "fp.txt"
    entries, _, _ = bf.fingerprint(SALT, (("contact", text),))
    bf.write_out(str(fp), entries, pg.salt_check(SALT))
    (tmp_path / "salt").write_text(SALT.decode() + "\n")
    return ["--fingerprints", str(fp), "--salt-file", str(tmp_path / "salt")]


def test_accept_email_exempts_and_counts_without_printing(repo, capsys, monkeypatch):
    monkeypatch.setattr(cm.pp, "ACCEPT_FILE", "/nonexistent")
    commit(repo, "Octo", ROLE, cname="GitHub", cemail=ROLE)
    assert cm.main(["--repo", str(repo)]) == 1                      # not accepted yet
    capsys.readouterr()
    assert cm.main(["--repo", str(repo), "--accept-email", ROLE.upper()]) == 0
    out = capsys.readouterr().out
    assert "accepted 1 commits" in out and ROLE not in out and "acme" not in out


def test_accept_via_env_and_file(repo, tmp_path, monkeypatch, capsys):
    f = tmp_path / "acc.txt"
    f.write_text(f"# comment\n\n{ROLE}  # role\n")
    commit(repo, "Octo", ROLE)
    monkeypatch.setenv("COMMIT_METADATA_ACCEPT", "other" + "@" + "acme-widgets.io")
    assert cm.pp.load_accepted(path=str(f)) == {ROLE, "other" + "@" + "acme-widgets.io"}
    monkeypatch.setattr(cm.pp, "ACCEPT_FILE", str(f))
    monkeypatch.delenv("COMMIT_METADATA_ACCEPT")
    assert cm.main(["--repo", str(repo)]) == 0
    assert "accepted 1 commits" in capsys.readouterr().out


def test_accept_is_narrow_other_address_still_flagged(repo, monkeypatch, capsys):
    monkeypatch.setattr(cm.pp, "ACCEPT_FILE", "/nonexistent")
    commit(repo, "Octo", ROLE)
    commit(repo, "Jane R", REAL_MAIL)
    assert cm.main(["--repo", str(repo), "--accept-email", ROLE]) == 1
    out = capsys.readouterr().out
    assert "email-not-noreply" in out and "commits with a flagged identity: 1" in out


def test_accepted_address_name_is_still_checked(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cm.pp, "ACCEPT_FILE", "/nonexistent")
    bl = _owner_blocklist(tmp_path, OWNER)
    commit(repo, OWNER, ROLE)
    assert cm.main(["--repo", str(repo), "--accept-email", ROLE, *bl]) == 1
    out = capsys.readouterr().out
    assert "fingerprint:contact" in out and "Quartermaine" not in out


def test_blocklisted_address_accepted_wins_unless_strict(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cm.pp, "ACCEPT_FILE", "/nonexistent")
    bl = _owner_blocklist(tmp_path, ROLE)
    commit(repo, "Octo", ROLE)
    assert cm.main(["--repo", str(repo), "--accept-email", ROLE, *bl]) == 0
    capsys.readouterr()
    assert cm.main(["--repo", str(repo), "--accept-email", ROLE, "--strict-accept", *bl]) == 1
    out = capsys.readouterr().out
    assert "fingerprint:contact" in out and "email-not-noreply" not in out and ROLE not in out
