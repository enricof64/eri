# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/word-guard.py: the former name cannot come back or spread."""
from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "word-guard.py"
W = "jar" + "vis"


@pytest.fixture()
def guard(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("word_guard", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "ROOT", tmp_path)
    monkeypatch.setattr(mod, "BASELINE", tmp_path / "baseline.txt")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "docs/history").mkdir(parents=True)
    mod.repo = tmp_path

    def add(rel, text):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        subprocess.run(["git", "add", rel], cwd=tmp_path, check=True)

    mod.add = add
    return mod


def run(guard, *argv, monkeypatch=None):
    import sys
    old = sys.argv
    sys.argv = ["word-guard.py", *argv]
    try:
        return guard.main()
    finally:
        sys.argv = old


def test_clean_repo_passes(guard):
    guard.add("a.txt", "nothing here\n")
    assert run(guard) == 0


def test_a_new_occurrence_fails_in_any_case(guard, capsys):
    guard.add("a.py", f"x = '{W.upper()}'\n")
    assert run(guard) == 1
    assert "a.py: 1 line(s), allowed 0" in capsys.readouterr().out


def test_the_rename_note_is_the_only_free_place(guard):
    guard.add("docs/history/rename.md", f"The project was called {W}.\n" * 5)
    assert run(guard) == 0


def test_a_file_name_with_the_word_counts(guard):
    guard.add(f"docs/{W}-notes.md", "clean content\n")
    assert run(guard) == 1


def test_baseline_is_a_ceiling_that_cannot_grow(guard, capsys):
    guard.add("old.py", f"# {W}\n# {W} again\n")
    (guard.repo / "baseline.txt").write_text("[shrinking]\nold.py:2\n", encoding="utf-8")
    assert run(guard) == 0
    guard.add("old.py", f"# {W}\n# {W} again\n# {W} third\n")
    assert run(guard) == 1


def test_fewer_lines_pass_with_a_notice_and_update_lowers_the_ceiling(guard, capsys):
    guard.add("old.py", f"# {W}\n")
    (guard.repo / "baseline.txt").write_text("# note kept\n\n[permanent]\n\n[shrinking]\nold.py:3\ngone.py:2\n", encoding="utf-8")
    assert run(guard) == 0
    assert "below their ceiling" in capsys.readouterr().out
    assert run(guard, "--update") == 0
    text = (guard.repo / "baseline.txt").read_text()
    assert "old.py:1" in text and "gone.py" not in text and text.startswith("# note kept")


def test_update_refuses_to_raise(guard):
    guard.add("old.py", f"# {W}\n# {W}\n")
    (guard.repo / "baseline.txt").write_text("[shrinking]\nold.py:1\n", encoding="utf-8")
    assert run(guard, "--update") == 1


def test_strict_fails_only_while_something_is_left_to_rename(guard):
    guard.add("mig.sql", f"-- {W}\n")
    (guard.repo / "baseline.txt").write_text("[permanent]\nmig.sql:1\n[shrinking]\n", encoding="utf-8")
    assert run(guard, "--strict") == 0
    (guard.repo / "baseline.txt").write_text("[permanent]\n[shrinking]\nmig.sql:1\n", encoding="utf-8")
    assert run(guard, "--strict") == 1


def test_the_real_repository_is_within_its_baseline():
    r = subprocess.run(["python3", str(SCRIPT)], cwd=SCRIPT.parent.parent, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def _commit(repo):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "base"],
                   cwd=repo, check=True)


def test_base_rule_stops_a_shrunk_file_from_growing_back(guard, capsys):
    guard.add("old.py", f"# {W}\n")
    (guard.repo / "baseline.txt").write_text("[shrinking]\nold.py:3\n", encoding="utf-8")
    _commit(guard.repo)
    assert run(guard, "--base", "HEAD") == 0                      # same as the base
    guard.add("old.py", f"# {W}\n# {W}\n")                        # within the ceiling (3) but above the base (1)
    assert run(guard) == 0
    assert run(guard, "--base", "HEAD") == 1
    assert "old.py: 2 line(s), allowed 1" in capsys.readouterr().out


def test_base_rule_ignores_permanent_files_and_missing_refs(guard, capsys):
    guard.add("mig.sql", f"-- {W}\n")
    (guard.repo / "baseline.txt").write_text("[permanent]\nmig.sql:2\n[shrinking]\n", encoding="utf-8")
    _commit(guard.repo)
    guard.add("mig.sql", f"-- {W}\n-- {W}\n")
    assert run(guard, "--base", "HEAD") == 0
    assert run(guard, "--base", "no-such-ref") == 0
    assert "skipped" in capsys.readouterr().out
