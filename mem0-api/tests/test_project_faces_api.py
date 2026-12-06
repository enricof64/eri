# SPDX-License-Identifier: AGPL-3.0-only
"""Project faces API (design 2026-12-05-business-projects): set faces, idempotent template
application, permissions, goal cap, legacy capabilities, internal door. Offline."""
from __future__ import annotations

import docs_harness as dh
import faces_harness as fh
import project_faces as pf
import spaces_harness as shx
import tickets_harness as hx
from tickets_harness import H, code


def _world(faces: bool = True):
    reg = shx.base_registry()
    reg["users"]["erin"] = shx.U(name="Erin")
    store = shx.MemorySpaceStore(reg)
    for u in ("alice", "bob", "carol", "erin"):
        store.ensure_personal(u)
    tickets = hx.MemoryTicketStore(store)
    docs = dh.MemoryDocStore(store)
    fs = fh.MemoryFaceStore(store, tickets, docs) if faces else None
    c = hx.build_client(store, tickets, lambda: reg, doc_store=docs, faces_store=fs)
    return store, tickets, docs, fs, c


def _url(w, name="Acme Care"):
    return f"/v1/spaces/{w['ws']}/projects/{w[name]}/faces"


def test_catalog_lists_every_face():
    _s, _t, _d, _f, c = _world()
    r = c.get("/v1/project-faces", headers=H("bob")).json()
    assert [f["face"] for f in r["faces"]][0] == "code" and len(r["faces"]) == 8


def test_set_faces_applies_templates_once():
    _s, tickets, docs, fs, c = _world()
    w = hx.setup_world(c)
    r = c.put(_url(w), headers=H("bob"), json={"faces": ["launch", "code"]})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["faces"] == ["code", "launch"]                       # canonical order
    assert set(d["applied_now"]) == {"code", "launch"}             # code has no seeds but is claimed too
    assert d["applied_now"]["code"] == {"docs": [], "goals": []}
    assert d["applied"] == ["code", "launch"]
    assert len(d["applied_now"]["launch"]["docs"]) == 4 and len(d["applied_now"]["launch"]["goals"]) == 2
    assert {m["key"] for m in d["suggestions"]["milestones"]} == {"kickoff", "beta", "launch", "retro"}
    assert docs.doc_count(w["Acme Care"]) == 4
    # a retry and a re-submit are no-ops: nothing is created twice
    r2 = c.put(_url(w), headers=H("bob"), json={"faces": ["launch", "code"]}).json()
    assert r2["applied_now"] == {} and docs.doc_count(w["Acme Care"]) == 4
    # removing and re-adding a face does not re-seed either
    c.put(_url(w), headers=H("bob"), json={"faces": []})
    r3 = c.put(_url(w), headers=H("bob"), json={"faces": ["launch"]}).json()
    assert r3["applied_now"] == {} and docs.doc_count(w["Acme Care"]) == 4
    assert d["capabilities"]["launch_checklist"] is True and d["capabilities"]["code"] is True


def test_adding_a_face_later_applies_only_that_face():
    _s, _t, docs, _f, c = _world()
    w = hx.setup_world(c)
    c.put(_url(w), headers=H("bob"), json={"faces": ["launch"]})
    r = c.put(_url(w), headers=H("bob"), json={"faces": ["launch", "comms"]}).json()
    assert list(r["applied_now"]) == ["comms"] and len(r["applied_now"]["comms"]["docs"]) == 1
    assert docs.doc_count(w["Acme Care"]) == 5


def test_goal_cap_counts_existing_goals():
    _s, tickets, _d, _f, c = _world()
    w = hx.setup_world(c)
    sid, acme = w["ws"], w["Acme Care"]
    for i in range(4):
        assert c.post(f"/v1/spaces/{sid}/projects/{acme}/goals", headers=H("bob"),
                      json={"title": f"G{i}"}).status_code == 201
    r = c.put(_url(w), headers=H("bob"), json={"faces": ["launch"]}).json()
    assert len(r["applied_now"]["launch"]["goals"]) == 1
    assert tickets.goal_count_active(acme) == 5


def test_unknown_face_writes_nothing():
    _s, _t, docs, fs, c = _world()
    w = hx.setup_world(c)
    r = c.put(_url(w), headers=H("bob"), json={"faces": ["launch", "wizard"]})
    assert r.status_code == 422 and code(r) == "project.bad_face"
    assert fs.faces(w["Acme Care"]) == [] and docs.doc_count(w["Acme Care"]) == 0


def test_non_member_404_and_guest_readonly_refused():
    _s, _t, docs, fs, c = _world()
    w = hx.setup_world(c)
    assert c.get(_url(w), headers=H("erin")).status_code == 404
    assert c.put(_url(w), headers=H("erin"), json={"faces": ["launch"]}).status_code == 404
    # carol shares ONE project with erin as guest_readonly
    micro = w["Gamma"]
    r = c.put(f"/v1/spaces/{w['ws']}/projects/{micro}/members/erin", headers=H("bob"),
              json={"role": "guest_readonly", "join": True})
    assert r.status_code in (200, 201), r.text
    assert c.get(f"/v1/spaces/{w['ws']}/projects/{micro}/faces", headers=H("erin")).status_code == 200
    r = c.put(f"/v1/spaces/{w['ws']}/projects/{micro}/faces", headers=H("erin"),
              json={"faces": ["launch"]})
    assert r.status_code in (403, 404) and fs.faces(micro) == [] and docs.doc_count(micro) == 0
    # and erin sees nothing of Acme through the other project
    assert c.get(_url(w), headers=H("erin")).status_code == 404


def test_unavailable_until_the_migration_is_present():
    _s, _t, _d, _f, c = _world(faces=False)
    w = hx.setup_world(c)
    r = c.put(_url(w), headers=H("bob"), json={"faces": ["launch"]})
    assert r.status_code == 404                                   # the route is not even mounted
    r = c.post(f"/v1/spaces/{w['ws']}/projects", headers=H("bob"),
               json={"name": "Zeta", "faces": ["launch"]})
    assert r.status_code == 503 and code(r) == "project.faces_unavailable"
    ok = c.post(f"/v1/spaces/{w['ws']}/projects", headers=H("bob"), json={"name": "Eta"})
    assert ok.status_code == 201 and "faces" not in ok.json()     # old behaviour, untouched


def test_faces_flag_off_answers_503():
    _s, _t, _d, _f, c = _world()
    w = hx.setup_world(c)
    pf.FACES["on"] = False
    try:
        r = c.get(_url(w), headers=H("bob"))
        assert r.status_code == 503 and code(r) == "project.faces_unavailable"
    finally:
        pf.FACES["on"] = True


def test_create_with_faces_and_project_view():
    _s, _t, docs, _f, c = _world()
    w = hx.setup_world(c)
    r = c.post(f"/v1/spaces/{w['ws']}/projects", headers=H("bob"),
               json={"name": "Launch Eta", "faces": ["launch", "comms"]})
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["faces"] == ["launch", "comms"] and p["capabilities"]["editorial_calendar"] is True
    assert docs.doc_count(p["id"]) == 5
    got = c.get(f"/v1/spaces/{w['ws']}/projects/{p['id']}", headers=H("bob")).json()
    assert got["faces"] == ["launch", "comms"]
    lst = c.get(f"/v1/spaces/{w['ws']}/projects", headers=H("bob")).json()["projects"]
    assert {x["name"]: x["faces"] for x in lst if "faces" in x}["Launch Eta"] == ["launch", "comms"]
    bad = c.post(f"/v1/spaces/{w['ws']}/projects", headers=H("bob"), json={"name": "X1", "faces": ["nope"]})
    assert bad.status_code == 422 and code(bad) == "project.bad_face"
    # nothing was created for the rejected request
    assert all(x["name"] != "X1" for x in c.get(f"/v1/spaces/{w['ws']}/projects",
                                                headers=H("bob")).json()["projects"])


def test_legacy_code_project_reads_as_code_face_without_rows():
    _s, _t, _d, fs, c = _world()
    w = hx.setup_world(c)
    sid, acme = w["ws"], w["Acme Care"]
    r = c.post(f"/v1/spaces/{sid}/projects/{acme}/links", headers=H("bob"),
               json={"kind": "repo", "ref": "https://git.example/acme/app"})
    assert r.status_code == 201, r.text
    d = c.get(_url(w), headers=H("bob")).json()
    assert d["faces"] == [] and d["effective_faces"] == ["code"] and d["capabilities"]["code"] is True
    assert fs.faces(acme) == []                                   # no backfill


def test_internal_door_acts_as_the_person():
    _s, _t, docs, _f, c = _world()
    w = hx.setup_world(c)
    base = f"/v1/internal/spaces/{w['ws']}/projects/{w['Acme Care']}/faces"
    assert c.put(base, params={"as_user": "bob"}, json={"faces": ["research"]}).status_code == 403
    hs = {"X-Test-Service": "1"}
    r = c.put(base, params={"as_user": "bob"}, headers=hs, json={"faces": ["research"]})
    assert r.status_code == 200 and r.json()["faces"] == ["research"]
    assert c.put(base, params={"as_user": "erin"}, headers=hs, json={"faces": ["launch"]}).status_code == 404


def test_cascade_double_drops_bookkeeping_with_the_project():
    _s, _t, _d, fs, c = _world()
    w = hx.setup_world(c)
    c.put(_url(w), headers=H("bob"), json={"faces": ["research"]})
    assert fs.runs(w["Acme Care"])
    fs.drop_project(w["Acme Care"])
    assert fs.faces(w["Acme Care"]) == [] and fs.runs(w["Acme Care"]) == []
