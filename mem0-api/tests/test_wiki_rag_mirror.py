# SPDX-License-Identifier: AGPL-3.0-only
"""The `wiki` RAG source, the semantic mentions, the daily blocks and the folder mirror (SPEC §806). Synthetic text only."""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from wikilib import mirror as M
from wikilib.access import AllowAll
from wikilib.index import MemoryWikiIndex
from wikilib.rag import RagSync, rag_scope
from wikilib.service import WikiError, WikiService
from wikilib.vault import FsVault, MemVault

ALICE = SimpleNamespace(user_id="alice", scopes=["alice"], write_scopes=None)
BOB = SimpleNamespace(user_id="bob", scopes=["bob"], write_scopes=None)
SP = "personal:alice"


class FakeRag:
    def __init__(self):
        self.calls = []
        self.hits = []

    def __call__(self, method, path, json=None, params=None):
        self.calls.append((method, path, json, params))
        if path == "/v1/search":
            return {"results": [{"doc_id": i} for i in self.hits]}
        return {"status": "ok"}


@pytest.fixture
def env():
    rag = FakeRag()
    s = WikiService(MemVault(), MemoryWikiIndex(),
                    AllowAll({"alice": [SP, "shared:family"], "bob": ["personal:bob", "shared:family"]}),
                    lambda: 1_800_000_000, rag=RagSync(rag, background=False),
                    daily_blocks=lambda act, d: [{"kind": "journal", "lines": [f"entry of {act.user_id} on {d}"]}])
    s.create_wiki(ALICE, SP, "notes", "Notes")
    s.fake = rag
    return s


def test_scope_mapping_work_spaces_are_not_pushed():
    assert rag_scope("personal:alice") == "alice" and rag_scope("shared:family") == "family"
    assert rag_scope("ws_" + "0" * 25 + "1") is None


def test_pages_are_pushed_dropped_and_flagged(env):
    p = env.create_page(ALICE, {"space": SP, "wiki": "notes", "title": "Kettle", "body": "descale monthly", "tags": ["home"]})
    push = [c for c in env.fake.calls if c[1] == "/v1/ingest"][-1][2]
    assert push["source"] == "wiki" and push["doc_id"] == p["id"] and push["user_id"] == "alice"
    assert push["content_hash"] and push["meta"]["graph"] is True and "descale" in push["text"]
    h = env.create_page(ALICE, {"space": SP, "wiki": "notes", "title": "Manual", "body": "x", "graph": False})
    assert [c for c in env.fake.calls if c[1] == "/v1/ingest"][-1][2]["meta"]["graph"] is False   # indexed, but never a graph node
    env.delete_page(ALICE, p["id"])
    assert ("DELETE", f"/v1/source/{p['id']}", None, {"user_id": "alice"}) in env.fake.calls
    del h


def test_a_failing_rag_never_fails_a_write(env):
    def boom(*a, **k):
        raise RuntimeError("down")
    env.rag = RagSync(boom, background=False)
    assert env.create_page(ALICE, {"space": SP, "wiki": "notes", "title": "Still saved", "body": "x"})["title"] == "Still saved"


def test_semantic_hits_are_refiltered_by_access(env):
    mine = env.create_page(ALICE, {"space": SP, "wiki": "notes", "title": "Private plan", "body": "alpha"})
    env.fake.hits = [mine["id"]]
    assert [h["id"] for h in env.search(ALICE, "unrelated words")] == [mine["id"]]
    assert env.search(BOB, "unrelated words") == []                    # RAG knew it; the wiki's own rule says no


def test_semantic_mentions_are_opt_in_and_permission_checked(env):
    a = env.create_page(ALICE, {"space": SP, "wiki": "notes", "title": "Boiler service", "body": "yearly"})
    b = env.create_page(ALICE, {"space": SP, "wiki": "notes", "title": "Heating checklist", "body": "radiators"})
    env.fake.hits = [b["id"], a["id"]]
    assert env.unlinked_mentions(ALICE, a["id"]) == []
    got = env.unlinked_mentions(ALICE, a["id"], semantic=True)
    assert [m["id"] for m in got] == [b["id"]] and got[0]["semantic"] is True      # never itself


def test_daily_blocks_are_own_diary_only(env):
    d = env.daily_page(ALICE, SP, "notes", "2026-12-01")
    assert env.daily_view(ALICE, d["id"])[0]["lines"] == ["entry of alice on 2026-12-01"]
    env.create_wiki(ALICE, "shared:family", "house", "House", kind="home")
    other = env.create_page(ALICE, {"space": "shared:family", "wiki": "house", "title": "2026-12-02", "type": "daily"})
    assert env.daily_view(ALICE, other["id"]) == []                     # a shared daily page never shows a private diary
    assert env.daily_view(BOB, other["id"]) == []


# ── mirror ────────────────────────────────────────────────────────────────────

PLAIN = "tmpfs /run tmpfs rw 0 0\n/dev/sda1 /mnt/disk ext4 rw 0 0\nshfs /mnt/user fuse.shfs rw 0 0\n"


def vault_with(tmp_path):
    v = FsVault(str(tmp_path / "vault"))
    v.write("personal--alice/notes/a.md", "---\nid: 01JABCDEFGHJKMNPQRSTVWXYZ0\n---\nA one")
    v.write("personal--alice/notes/sub/b.md", "B one")
    return v


def test_dry_run_is_the_default_and_changes_nothing(tmp_path):
    v = vault_with(tmp_path)
    r = M.mirror(v, SP, "notes", str(tmp_path / "mirror"), mounts=PLAIN)
    assert r["dry_run"] and sorted(r["to_folder"]) == ["a.md", "sub/b.md"]
    assert not os.path.exists(tmp_path / "mirror" / "personal--alice" / "notes" / "a.md")


def test_two_way_sync_and_no_deletions(tmp_path):
    v = vault_with(tmp_path)
    mir = str(tmp_path / "mirror")
    M.mirror(v, SP, "notes", mir, dry_run=False, mounts=PLAIN)
    t = tmp_path / "mirror" / "personal--alice" / "notes"
    assert (t / "a.md").read_text().endswith("A one")
    (t / "c.md").write_text("made in the folder")                       # folder-side change → vault
    v.write("personal--alice/notes/sub/b.md", "B two")                  # vault-side change → folder
    os.remove(t / "a.md")                                              # a missing file is copied back, never deleted from the vault
    r = M.mirror(v, SP, "notes", mir, dry_run=False, mounts=PLAIN)
    assert r["to_vault"] == ["c.md"] and "sub/b.md" in r["to_folder"] and "a.md" in r["to_folder"]
    assert v.read("personal--alice/notes/c.md")[0] == "made in the folder"
    assert (t / "sub" / "b.md").read_text() == "B two" and (t / "a.md").exists()
    assert v.read("personal--alice/notes/a.md") is not None


def test_conflict_keeps_both_versions(tmp_path):
    v = vault_with(tmp_path)
    mir = str(tmp_path / "mirror")
    M.mirror(v, SP, "notes", mir, dry_run=False, mounts=PLAIN)
    t = tmp_path / "mirror" / "personal--alice" / "notes"
    (t / "sub" / "b.md").write_text("folder edit")
    v.write("personal--alice/notes/sub/b.md", "vault edit")
    r = M.mirror(v, SP, "notes", mir, dry_run=False, mounts=PLAIN)
    assert r["conflicts"] == ["sub/b.md"]
    names = sorted(os.listdir(t / "sub"))
    assert "b.md" in names and any(n.startswith("b.conflict-") for n in names)
    assert (t / "sub" / "b.md").read_text() == "vault edit"
    assert any((t / "sub" / n).read_text() == "folder edit" for n in names if "conflict" in n)
    assert v.read("personal--alice/notes/sub/b.md")[0] == "vault edit"
    r2 = M.mirror(v, SP, "notes", mir, mounts=PLAIN)                     # the conflict copy is not read back as a page
    assert r2["conflicts"] == [] and r2["to_vault"] == []


def test_refuses_fuse_and_unconfigured(tmp_path):
    v = vault_with(tmp_path)
    with pytest.raises(WikiError) as e:
        M.mirror(v, SP, "notes", "/mnt/user/backups/wiki", mounts=PLAIN)
    assert e.value.code == "wiki.mirror_fuse"
    with pytest.raises(WikiError) as e2:
        M.mirror(v, SP, "notes", "", mounts=PLAIN)
    assert e2.value.code == "wiki.mirror_off"
    assert M.is_fuse("/mnt/user/x", PLAIN) and not M.is_fuse("/mnt/disk/x", PLAIN)
