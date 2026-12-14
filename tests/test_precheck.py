# SPDX-License-Identifier: MPL-2.0
"""scripts/precheck.py: picks the right checks for the touched files and says red when a check is red.

Everything runs in a throw-away git repository (a fake `origin/main`, fake check
scripts that print and exit with the code we want), so no network, no real CI
script and no dependency beyond git and python.
"""
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
PRECHECK = os.path.join(os.path.dirname(HERE), "scripts", "precheck.py")


def git(cwd, *args):
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "1+t@users.noreply.github.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "1+t@users.noreply.github.com"}
    return subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True).stdout


def write(root, rel, text="", mode=None):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return p


def commit(root, msg="x"):
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", msg + "\n\nAssisted-by: AI")


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "1+t@users.noreply.github.com")
    write(root, "README.md", "hi\n")
    commit(root, "base")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")  # a fake origin/main
    git(root, "checkout", "-q", "-b", "feature")
    return root


def run(root, *args):
    p = subprocess.run([sys.executable, PRECHECK, *args], cwd=root, capture_output=True, text=True,
                       env={**os.environ, "PATH": os.environ["PATH"]})
    return p.returncode, p.stdout + p.stderr


def fake_script(root, rel, rc, text="boom"):
    write(root, rel, f"import sys\nprint({text!r})\nsys.exit({rc})\n")


def test_no_change_is_green_and_only_cheap_always_checks_run(repo):
    rc, out = run(repo, "--fast")
    assert rc == 0, out
    assert "conflict-main" in out and "privacy-guard" in out
    assert "ruff" not in out and "spec-sections" not in out  # nothing touched, nothing relevant


def test_outside_a_repo_exits_2(tmp_path):
    rc, out = run(tmp_path)
    assert rc == 2 and "not inside a git repository" in out


def test_missing_base_exits_2(repo):
    rc, out = run(repo, "--base", "nope/ref")
    assert rc == 2


def test_spec_check_runs_only_when_spec_touched_and_failure_is_exit_1(repo):
    fake_script(repo, "scripts/spec-sections.py", 1, "DUPLICATE NUMBER 12")
    commit(repo, "scripts")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    write(repo, "src/a.txt", "a")
    commit(repo, "unrelated")
    rc, out = run(repo, "--fast")
    assert rc == 0 and "spec-sections" not in out
    write(repo, "docs/brain-assist/spec/0001-x.md", "# 1 x\n")
    commit(repo, "spec")
    rc, out = run(repo, "--fast")
    assert rc == 1, out
    assert "FAIL spec-sections" in out and "DUPLICATE NUMBER 12" in out and "NOT ready" in out


def test_conflict_with_main_names_the_files(repo):
    write(repo, "a.txt", "one\n")
    commit(repo, "a on main")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "-b", "other", "HEAD~1")
    write(repo, "a.txt", "two\n")
    commit(repo, "a on branch")
    rc, out = run(repo, "--fast")
    assert rc == 1, out
    assert "FAIL conflict-main" in out and "a.txt" in out


def test_clean_merge_reports_how_far_behind(repo):
    write(repo, "m.txt", "m\n")
    commit(repo, "main moves")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    git(repo, "checkout", "-q", "-b", "other", "HEAD~1")
    write(repo, "b.txt", "b\n")
    commit(repo, "b")
    rc, out = run(repo, "--fast")
    assert rc == 0, out
    assert "1 commit(s)" in out


def test_commit_hygiene_rejects_a_session_link_and_co_authored_by(repo):
    write(repo, "f.txt", "f")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "feat: x\n\nCo-Authored-By: Claude <noreply@anthropic.com>")
    # the check imports the repo's own commit-check.py; give it the real one
    real = os.path.join(os.path.dirname(HERE), ".github", "scripts", "commit-check.py")
    write(repo, ".github/scripts/commit-check.py", open(real).read())
    commit(repo, "add dco")
    rc, out = run(repo, "--fast", "--only", "commit-hygiene")
    assert rc == 1 and "FAIL commit-hygiene" in out


def test_skips_when_a_tool_or_script_is_missing_and_never_pretends_green(repo):
    write(repo, "docs/brain-assist/spec/0001-x.md", "# 1 x\n")  # spec-sections.py absent in this repo
    commit(repo, "spec")
    rc, out = run(repo, "--fast")
    assert rc == 0
    assert "skip spec-sections" in out and "not in this checkout" in out


def test_ruff_flags_a_real_error_when_ruff_is_available(repo):
    probe = subprocess.run([sys.executable, "-m", "ruff", "--version"], capture_output=True)
    if probe.returncode != 0:
        pytest.skip("ruff not installed")
    write(repo, ".github/ruff.toml", '[lint]\nselect = ["F821"]\n')
    write(repo, "m.py", "print(undefined_name)\n")  # no ruff.toml touched: the .py itself must trigger
    commit(repo, "bad py")
    rc, out = run(repo, "--fast", "--only", "ruff")
    assert rc == 1 and "FAIL ruff" in out and "F821" in out


def test_android_ratchet_catches_new_literal_and_stale_baseline(repo):
    app = "apps/brain-android/androidApp"
    write(repo, f"{app}/src/test/resources/i18n-baseline.txt", "# baseline\nOld.kt:Gone sentence here\n")
    write(repo, f"{app}/src/main/kotlin/A.kt", 'fun f() { Text("Brand new sentence") }\n')
    commit(repo, "kt")
    rc, out = run(repo, "--fast", "--only", "android-ratchet")
    assert rc == 1, out
    assert "Brand new sentence" in out and "Gone sentence here" in out
    # fixed: mark the line, drop the stale entry
    write(repo, f"{app}/src/test/resources/i18n-baseline.txt", "# baseline\n")
    write(repo, f"{app}/src/main/kotlin/A.kt", 'fun f() { Text("Brand new sentence") } // i18n-ok: test\n')
    commit(repo, "fix")
    rc, out = run(repo, "--fast", "--only", "android-ratchet")
    assert rc == 0, out


def test_android_ratchet_ignored_when_no_kotlin_touched(repo):
    write(repo, "x.txt", "x")
    commit(repo, "x")
    rc, out = run(repo, "--fast", "--list")
    assert "android-ratchet" not in out


def test_pytest_runs_the_touched_test_and_reports_its_failure(repo):
    write(repo, "svc/tests/test_a.py", "def test_a():\n    assert 1 == 2\n")
    write(repo, "svc/tests/test_b.py", "def test_b():\n    assert True\n")
    commit(repo, "tests")
    rc, out = run(repo)
    assert rc == 1, out
    assert "FAIL pytest" in out and "test_a" in out
    rc, out = run(repo, "--fast")
    assert "pytest" not in out  # --fast never runs it


def test_pytest_maps_a_touched_source_to_its_test(repo):
    write(repo, "svc/tests/test_mod.py", "def test_m():\n    assert False\n")
    commit(repo, "t")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    write(repo, "svc/mod.py", "x = 1\n")
    commit(repo, "src")
    rc, out = run(repo)
    assert rc == 1 and "test_m" in out


def test_list_changes_nothing_and_all_includes_everything(repo):
    rc, out = run(repo, "--all", "--list")
    assert rc == 0
    for name in ("ruff", "i18n-lint", "pytest", "eri-pi", "pin-check"):
        assert name in out
    rc, out = run(repo, "--list")
    assert "i18n-lint" not in out


def test_uncommitted_and_untracked_files_count(repo):
    write(repo, "docs/brain-assist/spec/0002-y.md", "# 2 y\n")  # untracked, not committed
    rc, out = run(repo, "--list")
    assert "spec-sections" in out
