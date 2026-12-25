# SPDX-License-Identifier: MPL-2.0
"""W2: the per-wiki store record, the RoutedVault and the move tool (SPEC 1001). Invented data only."""
from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from test_wiki_files_vault import FakeFiles
from wiki_sqlite_pg import SqlitePgWikiIndex
from wikilib import move_to_files as mv
from wikilib.access import WikiAccess
from wikilib.files_vault import FilesClient, FilesVault
from wikilib.index import MemoryWikiIndex
from wikilib.service import WikiService
from wikilib.stores import RoutedVault, record_of, space_from_dir
from wikilib.vault import MemVault, VaultError

ALICE = SimpleNamespace(user_id="alice", scopes=["alice"], write_scopes=None)
SPACE = "personal:alice"
PROJ = "pr_" + "0" * 25 + "1"


def access():
    return WikiAccess(memberships=lambda uid: [], member_of=lambda s, a: None, shared_scopes=lambda a: [],
                      project_exists=lambda s, p: p == PROJ, project_ids=lambda s: [], enabled=lambda: True)


@pytest.fixture(params=["memory", "sql"])
def world(request):
    idx = MemoryWikiIndex() if request.param == "memory" else SqlitePgWikiIndex()
    old, fake = MemVault(), FakeFiles()

    def make_dst(base):
        c = FilesClient("http://files.example.org", "tok", "wiki", transport=httpx.MockTransport(fake.handler))
        return FilesVault(c, base_dir=base), c

    def files_for(space, rec):
        return make_dst(rec.get("dir") or "")[0]

    svc = WikiService(RoutedVault(old, idx, files_for), idx, access(), lambda: 1_800_000_000)
    return SimpleNamespace(idx=idx, old=old, fake=fake, make_dst=make_dst, svc=svc)


def seed(w, project=None):
    w.svc.create_wiki(ALICE, SPACE, "kitchen", "Kitchen", project_id=project)
    w.svc.create_page(ALICE, {"space": SPACE, "wiki": "kitchen", "title": "Oven", "body": "Bake at 180."})
    w.old.write_bytes("personal--alice/kitchen/_assets/p.png", b"\x89PNG")


def run(w, **kw):
    return mv.move_wiki(space=SPACE, slug="kitchen", src=w.old, make_dst=w.make_dst, index=w.idx, clock=lambda: 7, **kw)


def test_space_dir_round_trip():
    assert space_from_dir("personal--alice") == SPACE and space_from_dir("shared--a--b") == "shared:a--b"
    assert space_from_dir("ws_" + "0" * 25 + "1") == "ws_" + "0" * 25 + "1"


def test_dry_run_changes_nothing(world):
    seed(world)
    rep = run(world)
    assert not rep.applied and rep.files >= 3 and world.fake.files == {} and record_of(world.idx.get_wiki(SPACE, "kitchen")) is None


def test_apply_copies_verifies_flips_and_writes_go_to_files(world):
    seed(world)
    rep = run(world, apply=True)
    assert rep.flipped and not rep.conflicts and rep.note == "moved"
    assert "kitchen/_assets/p.png" in world.fake.files and "kitchen/.wiki.yml" in world.fake.files
    assert json.loads(world.fake.files[".eri-space.json"]) == {"schema": 1, "purpose": "wiki"}
    rec = record_of(world.idx.get_wiki(SPACE, "kitchen"))
    assert rec["dir"] == "" and rec["moved_at"] == 7 and rec["item_uid"] == "d:kitchen"
    before = dict(world.fake.files)
    world.svc.create_page(ALICE, {"space": SPACE, "wiki": "kitchen", "title": "Fridge", "body": "Cold."})
    assert any(k.endswith("fridge.md") or "Fridge".lower() in k.lower() for k in set(world.fake.files) - set(before))
    assert not any("fridge" in p.lower() for p in world.old.listing("personal--alice/kitchen"))   # the old copy stays as it was
    # reads follow the record, and a scan keeps it
    world.svc.scan(ALICE, SPACE, "kitchen", force=True)
    assert record_of(world.idx.get_wiki(SPACE, "kitchen")) is not None


def test_rerun_is_idempotent_and_conflict_refuses_the_flip(world):
    seed(world)
    run(world, apply=True)
    assert run(world, apply=True).note == "already in Files"
    w2 = SimpleNamespace(**{**world.__dict__})
    # a second wiki whose target already holds other bytes
    world.svc.create_wiki(ALICE, SPACE, "garden", "Garden")
    world.fake.dirs.add("garden")
    world.fake.files["garden/.wiki.yml"] = b"other"
    rep = mv.move_wiki(space=SPACE, slug="garden", src=world.old, make_dst=world.make_dst, index=world.idx, apply=True)
    assert rep.conflicts == ["personal--alice/garden/.wiki.yml"] and not rep.flipped
    assert record_of(world.idx.get_wiki(SPACE, "garden")) is None and w2


def test_project_wiki_needs_a_slug_and_lands_under_projects(world):
    seed(world, project=PROJ)
    with pytest.raises(VaultError) as e:
        run(world, apply=True)
    assert e.value.code == "wiki.needs_project_slug"
    run(world, apply=True, project_slug="acme-kitchen")
    assert "Projects/acme-kitchen/kitchen/.wiki.yml" in world.fake.files
    world.svc.create_page(ALICE, {"space": SPACE, "wiki": "kitchen", "title": "Sink", "body": "x"})
    assert any(k.startswith("Projects/acme-kitchen/kitchen/") and "sink" in k.lower() for k in world.fake.files)


def test_rollback_refuses_with_drift_then_copy_back(world):
    seed(world)
    run(world, apply=True)
    world.svc.create_page(ALICE, {"space": SPACE, "wiki": "kitchen", "title": "Fridge", "body": "Cold."})
    rep = mv.rollback_wiki(space=SPACE, slug="kitchen", src=world.old, make_dst=world.make_dst, index=world.idx)
    assert not rep.flipped and rep.drift and record_of(world.idx.get_wiki(SPACE, "kitchen")) is not None
    rep = mv.rollback_wiki(space=SPACE, slug="kitchen", src=world.old, make_dst=world.make_dst, index=world.idx, copy_back=True)
    assert rep.flipped and record_of(world.idx.get_wiki(SPACE, "kitchen")) is None
    assert any("fridge" in p.lower() for p in world.old.listing("personal--alice/kitchen"))


def test_unreachable_files_never_falls_back_to_the_old_copy(world):
    seed(world)
    run(world, apply=True)
    def boom(space, rec):
        raise RuntimeError("down")
    world.svc.vault.files_for = boom
    with pytest.raises(VaultError) as e:
        world.svc.vault.read("personal--alice/kitchen/.wiki.yml")
    assert e.value.status == 503


def test_put_returns_distinct_versions_when_etag_header_has_no_body():
    fake = FakeFiles()
    c = FilesClient("http://files.example.org", "t", "wiki", transport=httpx.MockTransport(fake.handler))
    v = FilesVault(c)
    assert v.write("personal--alice/k/a.md", "one") != v.write("personal--alice/k/a.md", "two-longer")
