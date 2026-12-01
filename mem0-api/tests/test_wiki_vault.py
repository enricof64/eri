# SPDX-License-Identifier: AGPL-3.0-only
"""Vault safety (SPEC §806.3): traversal, symlinks, atomic writes, caps. Real files in tmp_path."""
from __future__ import annotations

import os

import pytest

from wikilib.vault import FsVault, MemVault, VaultError, clean_rel, pages_in


@pytest.mark.parametrize("bad", ["", "/abs", "a//b", "a/../b", "../x", "a/./b", "a\\b", ".hidden/x", "a/\x00b", "x" * 130])
def test_clean_rel_refuses(bad):
    with pytest.raises(VaultError):
        clean_rel(bad)


def test_clean_rel_allows_owned_dot_names():
    assert clean_rel("w/.wiki.yml") == "w/.wiki.yml" and clean_rel("w/.trash/x.md") == "w/.trash/x.md"


@pytest.mark.parametrize("make", [lambda p: FsVault(str(p / "vault")), lambda p: MemVault()])
def test_roundtrip_move_delete_listing(tmp_path, make):
    v = make(tmp_path)
    v.write("a/b/c.md", "hello")
    assert v.read("a/b/c.md")[0] == "hello" and v.read("a/none.md") is None
    v.move("a/b/c.md", "a/d.md")
    assert v.read("a/b/c.md") is None and v.listing("a") == ["a/d.md"]
    with pytest.raises(VaultError):
        v.move("a/d.md", "a/d.md")
    assert v.delete("a/d.md") and not v.delete("a/d.md")


def test_symlinks_are_never_followed(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("top secret")
    v = FsVault(str(tmp_path / "vault"))
    v.write("w/ok.md", "fine")
    os.symlink(str(outside), str(tmp_path / "vault" / "w" / "link"))
    os.symlink(str(outside / "secret.md"), str(tmp_path / "vault" / "w" / "file.md"))
    with pytest.raises(VaultError):
        v.read("w/link/secret.md")
    with pytest.raises(VaultError):
        v.write("w/link/new.md", "x")
    with pytest.raises(VaultError):
        v.read("w/file.md")
    assert "w/file.md" not in v.listing("w") and not any("link" in p for p in v.listing("w"))
    assert not (outside / "new.md").exists()


def test_atomic_write_leaves_no_temp_files_and_caps(tmp_path):
    v = FsVault(str(tmp_path / "vault"), max_files=2)
    v.write("w/a.md", "1")
    v.write("w/a.md", "2")
    assert [n for n in os.listdir(tmp_path / "vault" / "w") if n.startswith(".tmp")] == []
    v.write("w/b.md", "x")
    with pytest.raises(VaultError) as e:
        v.write("w/c.md", "x")
    assert e.value.status == 507
    with pytest.raises(VaultError) as e2:
        v.write("w/a.md", "z" * (600 * 1024))
    assert e2.value.status == 413


def test_pages_in_skips_assets_templates_dotfolders():
    lst = ["s/w/a.md", "s/w/_assets/x.md", "s/w/_templates/t.md", "s/w/.trash/1.md", "s/w/.obsidian/c.md", "s/w/n/_index.md",
           "s/w/pic.png", "s/w/_views/v.view.yml"]
    assert pages_in(lst, "s/w") == ["a.md", "n/_index.md"]
