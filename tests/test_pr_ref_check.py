# SPDX-License-Identifier: MPL-2.0
"""scripts/pr-ref-check.py: old-numbering `#NNN` references are rewritten only when the mapping is certain."""
import importlib.util
import subprocess
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "pr_ref_check", Path(__file__).resolve().parents[1] / "scripts" / "pr-ref-check.py")
prc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prc)


def _git(repo, *a):
    subprocess.run(["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *a], cwd=repo,
                   check=True, capture_output=True)


def _repo(tmp_path, monkeypatch):
    monkeypatch.setattr(prc, "ROOT", tmp_path)
    monkeypatch.setattr(prc, "RENUMBER_TS", 4102444800)      # year 2100: the commits below are «old», not live
    _git(tmp_path, "init", "-q")
    (tmp_path / "old.md").write_text("carried from the old repo (#450) and also #460\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "initial squash")
    (tmp_path / "a.txt").write_text("x")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "feat: the thing (#450)")
    (tmp_path / "new.md").write_text(
        "see PR #450 and (#450), a missing #777, the old #120, colour: #222; and\n"
        "```css\ncolor: #333\n```\n")
    (tmp_path / "style.md").write_text("background: #450;\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "docs: mention it")
    return subprocess.run(["git", "log", "--format=%h", "--grep", "the thing"], cwd=tmp_path,
                          capture_output=True, text=True, check=True).stdout.strip()


def test_classification(tmp_path, monkeypatch):
    h = _repo(tmp_path, monkeypatch)
    got = {(f, n, st) for f, _i, n, st, _h, _l in prc.scan(prc.commit_map())}
    assert ("new.md", 450, "resolvable") in got
    assert ("new.md", 777, "unknown") in got
    assert ("new.md", 120, "unknown") in got
    # written by the initial squash: refers to the previous repository, never rewritten
    assert ("old.md", 450, "ambiguous") in got
    assert not any(f == "style.md" for f, _n, _s in got)          # colour lines are ignored
    assert not any(n in (222, 333) for _f, n, _s in got)


def test_fix_rewrites_only_resolvable(tmp_path, monkeypatch):
    h = _repo(tmp_path, monkeypatch)
    prc.fix(list(prc.scan(prc.commit_map())))
    new = (tmp_path / "new.md").read_text()
    assert f"PR `{h}` and (`{h}`)" in new
    assert "#777" in new and "#120" in new and "#222" in new
    assert "(#450)" in (tmp_path / "old.md").read_text()


def test_a_reference_written_after_the_restart_is_live(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    monkeypatch.setattr(prc, "RENUMBER_TS", 0)               # the commits below now count as written after the restart
    found = {(f, n) for f, _i, n, _s, _h, _l in prc.scan(prc.commit_map())}
    assert not any(f == "new.md" for f, _n in found)          # current numbering: not dead, not rewritten
    assert ("old.md", 450) in found                           # the initial squash is never live


def test_unlink_writes_old_pr_without_a_hash_sign(tmp_path, monkeypatch):
    _repo(tmp_path, monkeypatch)
    prc.unlink(list(prc.scan(prc.commit_map())))
    new = (tmp_path / "new.md").read_text()
    assert "old PR 777" in new and "old old" not in new and "#777" not in new
    assert "colour: #222" in new
