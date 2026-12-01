# SPDX-License-Identifier: AGPL-3.0-only
"""scripts/spec-*.py on a SMALL SYNTHETIC monolith (never the real SPEC.md):
split + round trip, the checker (duplicates, heading/file number, markers,
links, old-monolith guard), new, renumber, rescue."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


S = load("_spec")
split, sections, new, renumber, rescue = (load(n) for n in (
    "spec-split", "spec-sections", "spec-new", "spec-renumber", "spec-rescue"))

MONO = """\
# Contract

Preamble text.

<!-- spec-index:begin (x) -->
- [§0](#0-a) A
<!-- spec-index:end -->

---

## 0. Decisions (2026-10-06)

Zero. See [the ADR](../adr/0001-x.md).

---

## 1. Server (2026-10-06, branch `feat/a`)

One. Refers to §0 and SPEC §2.

```
## 99. not a section, inside a fence
```

### 1.1 Sub

text

---

## 10. Ten

Ten.

## 10-bis. Posizione — strumento `location`

Bis.

## 3. Out of order (merge order)

Three §1.
"""


def write_mono(root, text=MONO):
    p = root / "docs" / "brain-assist" / "SPEC.md"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def run(mod, root, *args):
    return mod.main(["--root", str(root), *args])


@pytest.fixture
def root(tmp_path):
    write_mono(tmp_path)
    (tmp_path / "docs/adr").mkdir()
    (tmp_path / "docs/adr/0001-x.md").write_text("adr\n")
    return tmp_path


def names(root):
    return sorted(p.name for p in (root / "docs/brain-assist/spec").glob("*.md"))


# ---- split ------------------------------------------------------------------

def test_split_roundtrip_and_layout(root, capsys):
    assert run(split, root) == 0
    out = capsys.readouterr().out
    assert "round trip: ok" in out and "('10-bis', '3')" in out  # inversion reported
    assert names(root) == ["0000-decisions.md", "0001-server.md", "0003-out-of-order-merge-order.md",
                           "0010-ten.md", "0010b-posizione-strumento-location.md"]
    one = (root / "docs/brain-assist/spec/0001-server.md").read_text()
    assert "## 99. not a section" in one and one.startswith("## 1. Server")
    assert one.endswith("---\n\n")  # trailing separators belong to the section
    # relative link shifted one level, nothing else touched
    zero = (root / "docs/brain-assist/spec/0000-decisions.md").read_text()
    assert "](../../adr/0001-x.md)" in zero
    assert len((root / "docs/brain-assist/SPEC.md").read_text().splitlines()) < 60


def test_split_is_rerunnable_and_clears_stale_files(root):
    run(split, root)
    mono = MONO.replace("## 3. Out of order (merge order)", "## 4. Renamed")
    write_mono(root, mono)
    assert run(split, root) == 0
    assert "0003-out-of-order-merge-order.md" not in names(root)
    assert "0004-renamed.md" in names(root)


def test_split_refuses_duplicates_and_converted(root, capsys):
    write_mono(root, MONO + "\n## 10. Ten again\n\nx\n")
    assert run(split, root) == 1
    assert "§10 appears 2 times" in capsys.readouterr().out
    assert not (root / "docs/brain-assist/spec").exists()
    write_mono(root, "# short\n")
    assert run(split, root) == 2


def test_split_check_writes_nothing(root):
    assert run(split, root, "--check") == 0
    assert not (root / "docs/brain-assist/spec").exists()


# ---- checker ----------------------------------------------------------------

def test_check_ok_then_problems(root, capsys):
    run(split, root)
    assert run(sections, root) == 0
    d = root / "docs/brain-assist/spec"

    (d / "0001-copy.md").write_text("## 1. Same number, other file\n")
    assert run(sections, root) == 1
    assert "DUPLICATE NUMBER §1" in capsys.readouterr().out
    (d / "0001-copy.md").unlink()

    (d / "0005-x.md").write_text("## 6. Wrong number\n")
    assert run(sections, root) == 1
    assert "differs from the heading number" in capsys.readouterr().out
    (d / "0005-x.md").unlink()

    (d / "0007-m.md").write_text("## 7. M\n\n<<<<<<< main\nx\n")
    (d / "0008-l.md").write_text("## 8. L\n\n[x](../nope.md) and `[y](../fake.md)`\n")
    assert run(sections, root) == 1
    out = capsys.readouterr().out
    assert "conflict marker" in out and "broken relative link: ../nope.md" in out
    assert "fake.md" not in out
    (d / "0007-m.md").unlink()
    (d / "0008-l.md").unlink()

    (d / "bad name.md").write_text("x")
    assert run(sections, root) == 1
    (d / "bad name.md").unlink()

    write_mono(root)  # an old branch took the monolith back
    assert run(sections, root) == 1
    assert "spec-rescue.py" in capsys.readouterr().out


def test_check_gaps_ok_and_find_and_index(root, capsys):
    run(split, root)
    assert run(sections, root) == 0  # gaps (2, 4..9) are fine
    capsys.readouterr()
    assert run(sections, root, "--find", "10-bis") == 0
    assert "0010b-posizione" in capsys.readouterr().out
    assert run(sections, root, "--find", "1.1") == 0
    assert run(sections, root, "--find", "77") == 1
    assert run(sections, root, "--index") == 0
    idx = (root / "docs/brain-assist/spec/INDEX.md").read_text()
    assert "[§10-bis](0010b-" in idx and idx.index("§3]") < idx.index("§10]")
    assert run(sections, root) == 0  # INDEX.md is ignored by the check
    assert run(sections, root, "--write") == 0  # obsolete flag: no-op


# ---- git based tools --------------------------------------------------------

IDENT = ["-c", "user.name=t", "-c", "user.email=t@example.com"]


def sh(root, *a):
    subprocess.run(["git", "-C", str(root), *IDENT, *a], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    sh(tmp_path, "init", "-q", "-b", "main")
    return tmp_path


def commit(repo, msg="c"):
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", msg)


def converted_repo(repo):
    (repo / "docs/adr").mkdir(parents=True)
    (repo / "docs/adr/0001-x.md").write_text("adr\n")
    write_mono(repo)
    run(split, repo)
    commit(repo)
    return repo / "docs/brain-assist/spec"


def test_new_picks_max_plus_one_including_base_ref(repo):
    d = converted_repo(repo)
    sh(repo, "branch", "origin-main-sim")
    sh(repo, "checkout", "-q", "origin-main-sim")
    (d / "0020-other.md").write_text("## 20. Other\n")
    commit(repo)
    sh(repo, "checkout", "-q", "main")
    assert run(new, repo, "--base", "origin-main-sim", "--no-fetch", "lazy-packs") == 0
    f = d / "0021-lazy-packs.md"
    text = f.read_text()
    assert text.startswith("## 21. Lazy packs (") and "branch `main`" in text
    assert run(sections, repo) == 0


def test_same_number_twice_is_caught_then_renumbered(repo):
    d = converted_repo(repo)
    sh(repo, "checkout", "-q", "-b", "origin-main-sim")
    (d / "0011-theirs.md").write_text("## 11. Theirs\n\nTheir §11 and §10.\n")
    (repo / "theirs.py").write_text("# SPEC §11 is theirs\n")
    commit(repo, "theirs")
    sh(repo, "checkout", "-q", "main")
    sh(repo, "checkout", "-q", "-b", "mine")
    (d / "0011-mine.md").write_text(
        "## 11. Mine\n\n### 11.1 Part\n\nsee §11.1 and SPEC 11, §110, §10\n")
    (repo / "code.py").write_text("# SPEC §11 mine\n# SPEC §10 old\n")
    commit(repo, "mine")
    sh(repo, "merge", "-q", "--no-edit", "origin-main-sim")   # what the PR check sees
    assert run(sections, repo) == 1                          # DUPLICATE NUMBER
    assert run(renumber, repo, "11", "--base", "origin-main-sim", "--dry-run") == 0
    assert (d / "0011-mine.md").exists()                     # dry run: nothing moved
    assert run(renumber, repo, "11", "--base", "origin-main-sim") == 0
    assert (d / "0012-mine.md").exists() and not (d / "0011-mine.md").exists()
    text = (d / "0012-mine.md").read_text()
    assert text.startswith("## 12. Mine") and "### 12.1 Part" in text
    assert "§12.1 and SPEC 12, §110, §10" in text           # digit boundary: §110 untouched
    assert (repo / "code.py").read_text() == "# SPEC §12 mine\n# SPEC §10 old\n"
    assert "§11 is theirs" in (repo / "theirs.py").read_text()   # not my line
    assert "Their §11 and" in (d / "0011-theirs.md").read_text()
    assert run(sections, repo) == 0


def test_renumber_duplicate_already_on_main_with_explicit_base(repo):
    d = converted_repo(repo)
    (d / "0011-first.md").write_text("## 11. First\n\nFirst §11.\n")
    commit(repo, "first")
    sh(repo, "branch", "before-second")
    (d / "0011-second.md").write_text("## 11. Second\n\nSecond §11.\n")
    commit(repo, "second")
    assert run(sections, repo) == 1
    with pytest.raises(SystemExit) as e:
        run(renumber, repo, "11", "--base", "main")
    assert "--base <commit before" in str(e.value)
    assert run(renumber, repo, "11", "--base", "before-second") == 0
    assert (d / "0012-second.md").read_text().startswith("## 12. Second")
    assert "First §11" in (d / "0011-first.md").read_text()
    assert run(sections, repo) == 0


OLD_BASE = MONO
BRANCH_ADD = ("\n## 11. Branch section (2026-11-16, branch `feat/old`)\n\nNew. See §11.1 and §1.\n"
              "\n### 11.1 Sub\n\nx\n")


def old_branch_repo(repo, main_takes_11):
    """main: old monolith. branch: appends §11 and edits §0. main then gets
    converted (and optionally takes §11 too). Returns the branch name state
    after `git merge origin-main-sim` with the entry point taken."""
    (repo / "docs/adr").mkdir(parents=True)
    (repo / "docs/adr/0001-x.md").write_text("adr\n")
    write_mono(repo)
    commit(repo, "old")
    sh(repo, "checkout", "-q", "-b", "feature")
    mono = (repo / "docs/brain-assist/SPEC.md")
    mono.write_text(mono.read_text().replace("Zero. See", "Zero edited. See") + BRANCH_ADD)
    (repo / "client.js").write_text("// contract: SPEC §11.1\n")
    commit(repo, "feature")
    sh(repo, "checkout", "-q", "main")
    sh(repo, "checkout", "-q", "-b", "origin-main-sim")
    run(split, repo)
    if main_takes_11:
        (repo / "docs/brain-assist/spec/0011-other.md").write_text("## 11. Other\n\nother\n")
    commit(repo, "split")
    sh(repo, "checkout", "-q", "feature")
    r = subprocess.run(["git", "-C", str(repo), *IDENT, "merge", "--no-edit", "origin-main-sim"],
                       capture_output=True, text=True)
    assert r.returncode != 0                                  # conflict on SPEC.md
    sh(repo, "checkout", "origin-main-sim", "--", "docs/brain-assist/SPEC.md")
    commit(repo, "merge main")
    return repo / "docs/brain-assist/spec"


def test_rescue_new_and_edited_section_keeping_number(repo):
    d = old_branch_repo(repo, main_takes_11=False)
    assert run(sections, repo) == 0                          # entry point is short: gate green
    assert run(rescue, repo, "--base", "origin-main-sim", "--dry-run") == 0
    assert not (d / "0011-branch-section.md").exists()
    assert run(rescue, repo, "--base", "origin-main-sim") == 0   # auto-detects HEAD^1
    assert (d / "0011-branch-section.md").read_text().startswith("## 11. Branch section")
    assert "Zero edited" in (d / "0000-decisions.md").read_text()
    assert "](../../adr/0001-x.md)" in (d / "0000-decisions.md").read_text()
    assert run(sections, repo) == 0


def test_rescue_renumbers_when_main_took_the_number(repo):
    d = old_branch_repo(repo, main_takes_11=True)
    assert run(rescue, repo, "--base", "origin-main-sim") == 0
    mine = d / "0012-branch-section.md"
    assert mine.read_text().startswith("## 12. Branch section")
    assert "See §12.1 and §1." in mine.read_text() and "### 12.1 Sub" in mine.read_text()
    assert (repo / "client.js").read_text() == "// contract: SPEC §12.1\n"
    assert "other" in (d / "0011-other.md").read_text()
    assert run(sections, repo) == 0


def test_rescue_edit_conflict_leaves_markers_and_ci_fails(repo):
    d = old_branch_repo(repo, main_takes_11=False)
    z = d / "0000-decisions.md"
    z.write_text(z.read_text().replace("Zero. See", "Zero changed on main. See"))
    assert run(rescue, repo, "--base", "origin-main-sim") == 0
    assert "<<<<<<<" in z.read_text()
    assert run(sections, repo) == 1


def test_rescue_from_diff_file(repo, tmp_path):
    (repo / "docs/adr").mkdir(parents=True)
    write_mono(repo)
    commit(repo, "old")
    mono = repo / "docs/brain-assist/SPEC.md"
    sh(repo, "checkout", "-q", "-b", "feature")
    mono.write_text(mono.read_text() + BRANCH_ADD)
    commit(repo, "f")
    patch = subprocess.run(["git", "-C", str(repo), "diff", "main...feature", "--", "docs"],
                           capture_output=True, text=True).stdout
    pf = tmp_path / "p.diff"
    pf.write_text(patch)
    run(split, repo)
    assert run(rescue, repo, "--diff", str(pf)) == 0
    assert (repo / "docs/brain-assist/spec/0011-branch-section.md").exists()
