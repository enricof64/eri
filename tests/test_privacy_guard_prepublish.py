# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/privacy-guard/prepublish.py: the whole-history audit before a repository goes public.

Every value is INVENTED and assembled at run time, so no realistic address or name sits in this
file's diff (the generic rules would rightly flag it).
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

DIR = Path(__file__).resolve().parent.parent / "scripts" / "privacy-guard"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


pg = _load("privacy_guard")
bf = _load("build_fingerprints")
pp = _load("prepublish")

SALT = b"0123456789abcdef-test-salt-not-real"
# invented, assembled at run time
REAL_MAIL = "jane" + ".roe" + "@" + "mail" + "box.com"
NOREPLY = "12345+octo" + "@users.noreply." + "github.com"
OWNER = "Zelda Quartermaine"


def git(repo, *args, env=None, input=None):
    e = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", **(env or {})}
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, env=e, input=input)
    assert r.returncode == 0, r.stderr
    return r.stdout


def commit(repo, path, text, msg="work", name="Octo", email=NOREPLY, tag=None):
    f = Path(repo) / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text)
    env = {"GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email, "GIT_COMMITTER_NAME": name,
           "GIT_COMMITTER_EMAIL": email}
    git(repo, "add", "-A", env=env)
    git(repo, "commit", "-q", "-m", msg, env=env)
    if tag:
        git(repo, "tag", "-a", tag, "-m", f"release {tag}", env=env)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("PRIVACY_GUARD_HOME", str(tmp_path / "no-blocklist-here"))
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    for f in ("LICENSE", "SECURITY.md", "CONTRIBUTING.md"):
        (r / f).write_text("x\n")
    commit(r, "README.md", "hello\n", "first")
    return r


def audit(repo, *extra):
    return pp.main(["audit", "--repo", str(repo), "--no-gitleaks", *extra])


def checks(repo, **kw):
    return {c.id: c for c in pp.run_audit(str(repo), ["--branches", "--tags"], use_gitleaks=False, **kw)}


def test_clean_repository_is_go(repo, capsys):
    assert audit(repo) == 0
    out = capsys.readouterr().out
    assert "GO: no blocker found" in out


def test_real_author_email_is_a_blocker_and_is_never_printed(repo, capsys):
    commit(repo, "a.txt", "1\n", "second", name="Jane R", email=REAL_MAIL)
    assert audit(repo) == 1
    out = capsys.readouterr().out
    assert "NO-GO" in out and "identity" in out
    assert REAL_MAIL not in out and "mailbox" not in out
    assert "1 commit" in out


def test_noreply_example_and_bot_identities_are_fine():
    for email in (NOREPLY, "noreply@github.com", "a@example.com", "ci@ci.example", "x@host.local", ""):
        assert pp._safe_email(email)
    assert pp._identity_ok("github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com")
    assert not pp._safe_email(REAL_MAIL)


def test_tagger_identity_is_checked(repo):
    commit(repo, "b.txt", "2\n", "tagged", tag="v1", name="Jane R", email=REAL_MAIL)
    # the commit author is the real address too: remove it from the commit view by checking the tagger alone
    ids = pp.identities(str(repo), ["--branches", "--tags"])
    assert any("tagger" in d["roles"] for d in ids.values())


def test_a_value_added_then_removed_is_still_caught_in_the_history(repo, capsys):
    commit(repo, "conf.txt", 'HOST = "192.168.7.42"\n', "add host")
    commit(repo, "conf.txt", "HOST = unset\n", "remove host")
    assert audit(repo) == 1
    out = capsys.readouterr().out
    assert "history" in out and "private-ip" in out
    assert "192.168.7.42" not in out


def test_personal_blocklist_hits_identity_and_history(repo, tmp_path, monkeypatch, capsys):
    fp = tmp_path / "fp.txt"
    entries, _, _ = bf.fingerprint(SALT, (("contact", OWNER),))
    bf.write_out(str(fp), entries, pg.salt_check(SALT))
    (tmp_path / "salt").write_text(SALT.decode() + "\n")
    commit(repo, "n.txt", f"written by {OWNER}\n", "note", name=OWNER)
    rc = audit(repo, "--fingerprints", str(fp), "--salt-file", str(tmp_path / "salt"))
    out = capsys.readouterr().out
    assert rc == 1
    assert "fingerprint:contact" in out and OWNER not in out and "Quartermaine" not in out


def test_missing_blocklist_is_said_not_hidden(repo, capsys):
    audit(repo)
    assert "blocklist" in capsys.readouterr().out.lower()


def test_big_blob_is_a_warning_only(repo, capsys):
    commit(repo, "big.bin", "x" * 5000, "blob")
    assert audit(repo, "--max-blob-mb", "0.001") == 0
    out = capsys.readouterr().out
    assert "[warning] blobs" in out and "big.bin" in out


def test_many_branches_warn(repo, capsys):
    for i in range(4):
        git(repo, "branch", f"topic-{i}")
    assert audit(repo, "--max-branches", "2") == 0
    assert "[warning] refs.count" in capsys.readouterr().out


def test_missing_project_files_warn(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PRIVACY_GUARD_HOME", str(tmp_path / "none"))
    r = tmp_path / "bare"
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    commit(r, "a.txt", "1\n")
    assert audit(r) == 0
    assert "missing a licence file" in capsys.readouterr().out


def test_gitleaks_missing_is_a_warning_and_fatal_when_required(repo, monkeypatch):
    monkeypatch.setattr(pg, "find_gitleaks", lambda env=None: None)
    c = {x.id: x for x in pp.run_audit(str(repo), ["--branches"], use_gitleaks=True)}
    assert c["secrets"].level == pp.WARN and not c["secrets"].ok
    c = {x.id: x for x in pp.run_audit(str(repo), ["--branches"], use_gitleaks=True, require_gitleaks=True)}
    assert c["secrets"].level == pp.BLOCKER


def test_json_output(repo, capsys):
    commit(repo, "a.txt", "1\n", "second", name="Jane R", email=REAL_MAIL)
    assert audit(repo, "--json") == 1
    data = json.loads(capsys.readouterr().out)
    assert data["go"] is False and any(c["id"] == "identity" and not c["ok"] for c in data["checks"])
    assert REAL_MAIL not in json.dumps(data)


def test_revs_limit_what_is_audited(repo, capsys):
    git(repo, "checkout", "-q", "-b", "side")
    commit(repo, "s.txt", "1\n", "side", name="Jane R", email=REAL_MAIL)
    git(repo, "checkout", "-q", "main")
    assert audit(repo, "--revs", "main") == 0          # the side branch is not published
    assert audit(repo) == 1                             # all branches: it is
