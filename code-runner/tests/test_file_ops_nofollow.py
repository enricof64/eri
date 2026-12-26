# SPDX-License-Identifier: MPL-2.0
"""Runner file operations inside a sandbox-writable workspace never follow symlinks."""
import os

import pytest

from code_runner import openspec, paths, workspace

from conftest import requires_git


def _plan(ws, name="chg"):
    d = os.path.join(ws, "openspec", "changes", name)
    os.makedirs(d)
    return d, {"change": name}


def test_openspec_docs_ignore_a_symlinked_document(tmp_path):
    ws = tmp_path / "w"
    ws.mkdir()
    d, plan = _plan(str(ws))
    secret = tmp_path / "secret.txt"
    secret.write_text("TOPSECRET\n")
    os.symlink(secret, os.path.join(d, "proposal.md"))
    (open(os.path.join(d, "tasks.md"), "w")).write("- [ ] one\n")
    out = openspec.docs(str(ws), plan)
    assert out["proposal"] is None
    assert "one" in out["tasks"]


def test_openspec_docs_ignore_a_symlinked_directory(tmp_path):
    ws = tmp_path / "w"
    ws.mkdir()
    outside = tmp_path / "outside"
    (outside / "changes" / "chg").mkdir(parents=True)
    (outside / "changes" / "chg" / "proposal.md").write_text("LEAK\n")
    os.makedirs(ws / "openspec")
    os.symlink(outside / "changes", ws / "openspec" / "changes")
    assert openspec.docs(str(ws), {"change": "chg"})["proposal"] is None


def test_openspec_tick_refuses_a_symlink_and_leaves_the_target(tmp_path):
    ws = tmp_path / "w"
    ws.mkdir()
    d, plan = _plan(str(ws))
    target = tmp_path / "victim.md"
    target.write_text("- [ ] keep me\n")
    os.symlink(target, os.path.join(d, "tasks.md"))
    with pytest.raises(OSError):
        openspec.tick(str(ws), plan, 1)
    assert target.read_text() == "- [ ] keep me\n"


def test_openspec_tick_on_a_plain_file_still_works(tmp_path):
    ws = tmp_path / "w"
    ws.mkdir()
    d, plan = _plan(str(ws))
    p = os.path.join(d, "tasks.md")
    open(p, "w").write("- [ ] one\n- [ ] two\n")
    openspec.tick(str(ws), plan, 0)
    assert open(p).read().splitlines()[0].startswith("- [x]")


def test_open_inside_rejects_outside_fifo_and_links(tmp_path):
    root = tmp_path / "r"
    (root / "sub").mkdir(parents=True)
    (root / "f").write_text("x")
    os.close(paths.open_inside(str(root), str(root / "f")))
    with pytest.raises(OSError):
        paths.open_inside(str(root), str(tmp_path / "other"))
    os.mkfifo(root / "fifo")
    with pytest.raises(OSError):
        paths.open_inside(str(root), str(root / "fifo"))
    os.symlink(root / "sub", root / "lnk")
    with pytest.raises(OSError):
        paths.open_inside(str(root), str(root / "lnk" / "x"))


@requires_git
def test_exclude_uploads_does_not_write_through_a_symlinked_exclude(env, tmp_path):
    ws = workspace.create_new("a" * 32, "exfile")
    victim = tmp_path / "victim.txt"
    victim.write_text("untouched\n")
    excl = os.path.join(ws.path, ".git", "info", "exclude")
    os.makedirs(os.path.dirname(excl), exist_ok=True)
    if os.path.lexists(excl):
        os.remove(excl)
    os.symlink(victim, excl)
    assert workspace.exclude_uploads(ws) is False
    assert victim.read_text() == "untouched\n"


@requires_git
def test_exclude_uploads_does_not_follow_a_swapped_info_dir(env, tmp_path):
    ws = workspace.create_new("b" * 32, "exdir")
    info = os.path.join(ws.path, ".git", "info")
    other = tmp_path / "otherinfo"
    other.mkdir()
    if os.path.isdir(info):
        import shutil
        shutil.rmtree(info)
    os.symlink(other, info)
    assert workspace.exclude_uploads(ws) is False
    assert not (other / "exclude").exists()


@requires_git
def test_exclude_uploads_still_works_for_a_plain_workspace(env):
    ws = workspace.create_new("c" * 32, "exok")
    assert workspace.exclude_uploads(ws) is True
    text = open(os.path.join(ws.path, ".git", "info", "exclude")).read()
    assert workspace.UPLOAD_DIR + "/" in text
