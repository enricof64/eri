# SPDX-License-Identifier: MPL-2.0
"""W3: sharing a Files-backed wiki (SPEC 1001.5). A fake of the Files folder-member routes; invented people only."""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_wiki_files_vault import FakeFiles
from wiki_sqlite_pg import SqlitePgWikiIndex
from wikilib import move_to_files as mv
from wikilib import routes as wr
from wikilib.access import WikiAccess
from wikilib.files_vault import FilesClient, FilesVault
from wikilib.index import MemoryWikiIndex
from wikilib.service import WikiError, WikiService
from wikilib.share import FilesGrants, SharedWikis, WikiShare
from wikilib.stores import RoutedVault
from wikilib.vault import MemVault

ALICE = SimpleNamespace(user_id="alice", scopes=["alice"], write_scopes=None)
BOB = SimpleNamespace(user_id="bob", scopes=["bob"], write_scopes=None)
SPACE = "personal:alice"
PROJ = "pr_" + "0" * 25 + "1"


class FilesWithGrants(FakeFiles):
    def __init__(self):
        super().__init__()
        self.grants = {}                                   # (uid, member) -> {role, granted_by}

    def handler(self, req):
        sm = re.search(r"/items/(.+?)/service-members/([^/]+)$", req.url.path)
        if sm:                                             # the Files service route: tagged, never replaces another tag
            uid, member = sm.group(1), sm.group(2)
            cur = self.grants.get((uid, member))
            if req.method == "PUT":
                b = json.loads(req.content)
                if cur and cur["granted_by"] != b["granted_by"]:
                    return httpx.Response(409, json={"error": "held_by_other"})
                self.grants[(uid, member)] = {"role": b["role"], "granted_by": b["granted_by"]}
                return httpx.Response(200, json={})
            tag = req.url.params.get("granted_by")
            if cur is None:
                return httpx.Response(404)
            if cur["granted_by"] != tag:
                return httpx.Response(409, json={"error": "held_by_other"})
            del self.grants[(uid, member)]
            return httpx.Response(204)
        m = re.search(r"/items/(.+?)/members(?:/([^/]+))?$", req.url.path)
        if m:
            uid, member = m.group(1), m.group(2)
            if req.method == "GET":
                rows = [{"member": k[1], "role": v["role"], "granted_by": v["granted_by"], "ts": 1}
                        for k, v in self.grants.items() if k[0] == uid]
                return httpx.Response(200, json={"members": rows, "inherited": []})
            if req.method == "PUT":
                b = json.loads(req.content)
                self.grants[(uid, member)] = {"role": b["role"], "granted_by": b.get("granted_by", "alice")}
                return httpx.Response(200, json={})
            if req.method == "DELETE":
                self.grants.pop((uid, member), None)
                return httpx.Response(204)
        return super().handler(req)


@pytest.fixture(params=["memory", "sql"])
def world(request):
    idx = MemoryWikiIndex() if request.param == "memory" else SqlitePgWikiIndex()
    old, fake = MemVault(), FilesWithGrants()
    state = {"with_me": []}

    def client():
        return FilesClient("http://files.example.org", "tok", "wiki", transport=httpx.MockTransport(fake.handler))

    def make_dst(base):
        c = client()
        return FilesVault(c, base_dir=base), c

    shared = SharedWikis(lambda act: state["with_me"] if act.user_id == "bob" else [], lambda owner: f"personal:{owner}",
                         ttl=0)
    acc = WikiAccess(memberships=lambda uid: [], member_of=lambda s, a: None, shared_scopes=lambda a: [],
                     project_exists=lambda s, p: p == PROJ, project_ids=lambda s: [], enabled=lambda: True)
    svc = WikiService(RoutedVault(old, idx, lambda sp, rec: make_dst(rec.get("dir") or "")[0]), idx, acc,
                      lambda: 1_800_000_000, shared=shared)
    members = {PROJ: {"bob": "member", "carol": "guest_readonly"}}
    sh = WikiShare(svc, lambda sp, rec: FilesGrants(client()), lambda pid: members[pid])
    return SimpleNamespace(idx=idx, old=old, fake=fake, svc=svc, sh=sh, make_dst=make_dst, state=state, members=members)


def moved(w, slug="kitchen", project=None, pslug=""):
    w.svc.create_wiki(ALICE, SPACE, slug, "Kitchen", project_id=project)
    w.svc.create_page(ALICE, {"space": SPACE, "wiki": slug, "title": "Oven", "body": "Bake."})
    mv.move_wiki(space=SPACE, slug=slug, src=w.old, make_dst=w.make_dst, index=w.idx, apply=True, project_slug=pslug)


def err(fn, *a):
    with pytest.raises(WikiError) as e:
        fn(*a)
    return e.value


def test_vault_wiki_is_not_shareable(world):
    world.svc.create_wiki(ALICE, SPACE, "kitchen", "Kitchen")
    v = world.sh.view(ALICE, SPACE, "kitchen")
    assert v["store"] == "vault" and not v["shareable"] and v["sentence"]["key"] == "wiki.share.vault"
    assert err(world.sh.grant, ALICE, SPACE, "kitchen", "bob", "read").code == "wiki.not_in_files"


def test_share_one_by_one_and_revoke(world):
    moved(world)
    v = world.sh.view(ALICE, SPACE, "kitchen")
    assert v["shareable"] and v["sentence"]["key"] == "wiki.share.only_you" and v["people"] == []
    pv = world.sh.preview(ALICE, SPACE, "kitchen", "add", "bob", "read")
    assert pv["key"] == "wiki.share.preview_add" and world.fake.grants == {}      # nothing written by a preview
    v = world.sh.grant(ALICE, SPACE, "kitchen", "bob", "write")
    assert [(p["member"], p["role"], p["via"]) for p in v["people"]] == [("bob", "write", "direct")]
    assert v["sentence"]["params"]["names"] == ["bob"]
    v = world.sh.revoke(ALICE, SPACE, "kitchen", "bob")
    assert v["people"] == [] and world.fake.grants == {}


def test_only_the_owner_manages_and_inputs_are_checked(world):
    moved(world)
    assert err(world.sh.grant, BOB, SPACE, "kitchen", "carol", "read").code == "wiki.not_found"   # not visible: 404
    for member, role, code in (("alice", "read", "wiki.bad_member"), ("Bad Name", "read", "wiki.bad_member"),
                               ("bob", "admin", "wiki.bad_role")):
        assert err(world.sh.grant, ALICE, SPACE, "kitchen", member, role).code == code


def test_recipient_sees_and_edits_through_the_wiki_api_only_while_granted(world):
    moved(world)
    assert world.svc.list_wikis(BOB) == []
    world.sh.grant(ALICE, SPACE, "kitchen", "bob", "read")
    world.state["with_me"] = [{"space": "wiki", "item": "d:kitchen", "name": "kitchen", "role": "read", "owner": "alice"}]
    w = world.svc.list_wikis(BOB)
    assert [(x["slug"], x["writable"], x["store"]) for x in w] == [("kitchen", False, "files")]
    assert err(world.svc.create_page, BOB, {"space": SPACE, "wiki": "kitchen", "title": "Sink"}).status == 403
    world.state["with_me"][0]["role"] = "write"
    world.svc.create_page(BOB, {"space": SPACE, "wiki": "kitchen", "title": "Sink", "body": "x"})
    world.state["with_me"] = []                                        # revoked: gone at the next request
    assert world.svc.list_wikis(BOB) == [] and err(world.svc.get_wiki, BOB, SPACE, "kitchen").status == 404


def test_a_grant_does_not_open_a_vault_wiki(world):
    world.svc.create_wiki(ALICE, SPACE, "garden", "Garden")
    world.state["with_me"] = [{"space": "wiki", "item": "d:garden", "name": "garden", "role": "write", "owner": "alice"}]
    assert world.svc.list_wikis(BOB) == []


def test_files_failure_means_no_access(world):
    moved(world)
    def boom(act):
        raise RuntimeError("down")
    world.svc.shared.with_me = boom
    assert world.svc.list_wikis(BOB) == []


def test_project_wiki_is_managed_by_the_project(world):
    moved(world, project=PROJ, pslug="acme-kitchen")
    v = world.sh.view(ALICE, SPACE, "kitchen")
    assert v["managed_by_project"] and not v["shareable"] and v["sentence"]["key"] == "wiki.share.project"
    assert err(world.sh.grant, ALICE, SPACE, "kitchen", "dave", "read").code == "wiki.share_managed"
    r = world.sh.reconcile(ALICE, SPACE, "kitchen")
    assert r["added"] == ["bob", "carol"] and r["conflicts"] == []
    g = {k[1]: v for k, v in world.fake.grants.items()}
    assert g["bob"] == {"role": "write", "granted_by": f"project:{PROJ}"} and g["carol"]["role"] == "read"
    assert world.sh.reconcile(ALICE, SPACE, "kitchen") == {"added": [], "changed": [], "removed": [], "conflicts": []}
    assert err(world.sh.revoke, ALICE, SPACE, "kitchen", "bob").code == "wiki.share_managed"
    v = world.sh.view(ALICE, SPACE, "kitchen")
    assert {p["member"]: p["via"] for p in v["people"]} == {"bob": "project", "carol": "project"}
    world.members[PROJ] = {"bob": "guest_readonly"}                     # carol left, bob is read-only now
    r = world.sh.reconcile(ALICE, SPACE, "kitchen")
    assert r["changed"] == ["bob"] and r["removed"] == ["carol"]


def test_project_reconcile_never_touches_a_manual_grant(world):
    moved(world, project=PROJ, pslug="acme-kitchen")
    uid = FilesGrants(FilesClient("http://files.example.org", "t", "wiki", transport=httpx.MockTransport(world.fake.handler))
                      ).folder_uid("Projects/acme-kitchen", "kitchen")
    world.fake.grants[(uid, "carol")] = {"role": "write", "granted_by": "alice"}
    r = world.sh.reconcile(ALICE, SPACE, "kitchen")
    assert r["added"] == ["bob"] and r["conflicts"] == [] and world.fake.grants[(uid, "carol")]["granted_by"] == "alice"


def test_routes(world):
    moved(world)
    app = FastAPI()
    app.include_router(wr.make_router(get_service=lambda: world.svc, any_actor=lambda: ALICE, enabled=lambda: True,
                                      get_share=lambda: world.sh))
    c = TestClient(app)
    P = f"/v1/wiki/wikis/{SPACE}/kitchen/share"
    assert c.get(P).json()["shareable"] is True
    r = c.post(P + "/preview", json={"action": "add", "member": "bob", "role": "read"})
    assert r.status_code == 200 and r.json()["params"]["member"] == "bob"
    assert c.put(P + "/members/bob", json={"role": "read"}).json()["people"][0]["member"] == "bob"
    assert c.put(P + "/members/bob", json={"role": "nope"}).status_code == 422
    assert c.delete(P + "/members/bob").json()["people"] == []
    assert c.post(P + "/reconcile").json()["error"]["code"] == "wiki.no_project"


def test_a_grant_on_a_same_named_folder_opens_nothing(world):
    """M3: the match is on the folder id recorded for the wiki, never on the name."""
    moved(world)
    world.state["with_me"] = [{"space": "wiki", "item": "d:other/kitchen", "name": "kitchen", "role": "write", "owner": "alice"}]
    assert world.svc.list_wikis(BOB) == []
    assert err(world.svc.get_wiki, BOB, SPACE, "kitchen").status == 404
    world.state["with_me"] = [{"space": "wiki", "item": "d:kitchen", "name": "kitchen", "role": "read", "owner": "alice"}]
    assert [x["slug"] for x in world.svc.list_wikis(BOB)] == ["kitchen"]
    # the same id from another owner's space is not this wiki either
    world.state["with_me"][0]["owner"] = "carol"
    assert world.svc.list_wikis(BOB) == []


def test_a_wiki_without_a_recorded_id_is_closed_then_healed_by_the_sheet(world):
    moved(world)
    from wikilib.stores import with_record, record_of
    w = world.idx.get_wiki(SPACE, "kitchen")
    world.idx.put_wiki(with_record(w, {k: v for k, v in record_of(w).items() if k != "item_uid"}))
    world.state["with_me"] = [{"space": "wiki", "item": "d:kitchen", "name": "kitchen", "role": "read", "owner": "alice"}]
    assert world.svc.list_wikis(BOB) == []                       # fail closed
    world.sh.view(ALICE, SPACE, "kitchen")
    assert record_of(world.idx.get_wiki(SPACE, "kitchen"))["item_uid"] == "d:kitchen"
    assert len(world.svc.list_wikis(BOB)) == 1


def test_project_grants_use_the_service_route_and_leave_with_the_member(world):
    """M2: project-derived grants carry the project tag (so the planner sees them as ours) and go when the person leaves."""
    moved(world, project=PROJ, pslug="acme-kitchen")
    world.sh.reconcile(ALICE, SPACE, "kitchen")
    tags = {k[1]: v["granted_by"] for k, v in world.fake.grants.items()}
    assert tags == {"bob": f"project:{PROJ}", "carol": f"project:{PROJ}"}
    world.members[PROJ] = {"bob": "member"}                              # carol leaves the project
    r = world.sh.reconcile(ALICE, SPACE, "kitchen")
    assert r["removed"] == ["carol"] and {k[1] for k in world.fake.grants} == {"bob"}


def test_a_manual_grant_survives_project_removal_and_is_not_overwritten(world):
    moved(world, project=PROJ, pslug="acme-kitchen")
    uid = "d:Projects/acme-kitchen/kitchen"
    world.fake.grants[(uid, "carol")] = {"role": "read", "granted_by": "alice"}   # manual, weaker than the project's write
    world.members[PROJ] = {"carol": "member"}
    world.sh.reconcile(ALICE, SPACE, "kitchen")
    assert world.fake.grants[(uid, "carol")] == {"role": "read", "granted_by": "alice"}
    g = FilesGrants(FilesClient("http://files.example.org", "t", "wiki", transport=httpx.MockTransport(world.fake.handler)))
    assert g.put(uid, "carol", "write", granted_by=f"project:{PROJ}") is False     # 409 held_by_other, reported not raised
    assert g.delete(uid, "carol", granted_by=f"project:{PROJ}") is False
    assert (uid, "carol") in world.fake.grants
