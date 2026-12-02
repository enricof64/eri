# SPDX-License-Identifier: AGPL-3.0-only
"""`/v1/wiki/*` over the real router (SPEC §806): the flag, the write contract (ETag, If-Match, 412, 428),
error shapes, the internal mount, and a second person who is refused. No network, fictional people."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Header
from fastapi.testclient import TestClient

from wikilib.access import AllowAll
from wikilib.index import MemoryWikiIndex
from wikilib.routes import make_router, wiki_enabled
from wikilib.service import WikiService
from wikilib.vault import MemVault

PERSONAL = "personal:alice"


def actor(x_user: str = Header("alice")):
    return SimpleNamespace(user_id=x_user, scopes=[x_user], write_scopes=None)


@pytest.fixture
def env():
    state = {"on": True}
    svc = WikiService(MemVault(), MemoryWikiIndex(), AllowAll({"alice": [PERSONAL], "bob": ["personal:bob"]}),
                      lambda: 1_800_000_000)
    app = FastAPI()
    app.include_router(make_router(get_service=lambda: svc, any_actor=actor, enabled=lambda: state["on"]))
    app.include_router(make_router(get_service=lambda: svc, any_actor=actor, enabled=lambda: state["on"], internal=True))
    c = TestClient(app)
    c.state, c.svc = state, svc
    return c


def H(u):
    return {"X-User": u}


def setup(c):
    r = c.post("/v1/wiki/wikis", json={"space": PERSONAL, "slug": "notes", "title": "Notes"})
    assert r.status_code == 201, r.text
    r = c.post("/v1/wiki/pages", json={"space": PERSONAL, "wiki": "notes", "title": "Doc", "body": "hello [[Other]]"})
    assert r.status_code == 201, r.text
    return r.json()


def test_flag_off_by_default_everywhere():
    assert wiki_enabled({}) is False and wiki_enabled({"WIKI_ENABLED": "0"}) is False
    assert wiki_enabled({"WIKI_ENABLED": "1"}) is True and wiki_enabled({"WIKI_ENABLED": "maybe"}) is False


def test_disabled_answers_404_wiki_disabled(env):
    env.state["on"] = False
    for method, url in (("get", "/v1/wiki/wikis"), ("get", "/v1/wiki/pages"), ("get", "/v1/wiki/search?q=x"),
                        ("get", "/v1/internal/wiki/wikis")):
        r = getattr(env, method)(url)
        assert r.status_code == 404 and r.json()["error"]["code"] == "wiki.disabled"


def test_etag_if_match_412_and_428(env):
    p = setup(env)
    got = env.get(f"/v1/wiki/page/{p['id']}")
    assert got.status_code == 200 and got.headers["ETag"] == '"1"'
    assert env.get(f"/v1/wiki/page/{p['id']}", headers={"If-None-Match": '"1"'}).status_code == 304
    assert env.put(f"/v1/wiki/page/{p['id']}", json={"body": "x"}).status_code == 428
    ok = env.put(f"/v1/wiki/page/{p['id']}", json={"body": "v2"}, headers={"If-Match": '"1"'})
    assert ok.status_code == 200 and ok.headers["ETag"] == '"2"'
    stale = env.put(f"/v1/wiki/page/{p['id']}", json={"body": "v3"}, headers={"If-Match": '"1"'})
    assert stale.status_code == 412 and stale.json()["page"]["rev"] == 2          # the current page, nothing overwritten
    assert env.get(f"/v1/wiki/page/{p['id']}").json()["body"].strip() == "v2"


def test_second_person_gets_plain_404_on_every_route(env):
    p = setup(env)
    pid = p["id"]
    for m, u, kw in (("get", f"/v1/wiki/page/{pid}", {}), ("put", f"/v1/wiki/page/{pid}", {"json": {"body": "x"}, "headers": {"If-Match": '"1"'}}),
                     ("delete", f"/v1/wiki/page/{pid}", {}), ("get", f"/v1/wiki/page/{pid}/backlinks", {}),
                     ("get", f"/v1/wiki/page/{pid}/versions", {}), ("get", f"/v1/wiki/page/{pid}/render", {}),
                     ("post", f"/v1/wiki/page/{pid}/restore", {}), ("get", f"/v1/wiki/wikis/{PERSONAL}/notes/tree", {}),
                     ("get", f"/v1/wiki/wikis/{PERSONAL}/notes", {})):
        kw = {**kw, "headers": {**kw.get("headers", {}), "X-User": "bob"}}
        r = getattr(env, m)(u, **kw)
        assert r.status_code == 404, (m, u, r.status_code)
    assert env.get("/v1/wiki/search?q=hello", headers=H("bob")).json()["hits"] == []
    assert env.get("/v1/wiki/wikis", headers=H("bob")).json()["wikis"] == []


def test_internal_mount_serves_the_same_service(env):
    p = setup(env)
    assert env.get(f"/v1/internal/wiki/page/{p['id']}").json()["title"] == "Doc"
    r = env.post(f"/v1/internal/wiki/page/{p['id']}/edit", json={"op": "append", "text": "added"})
    assert r.status_code == 200 and "added" in r.json()["body"]
    assert env.get(f"/v1/wiki/page/{p['id']}/versions").json()["versions"][0]["source"] == "assistant"


def test_tree_search_backlinks_diff_move_and_delete_over_http(env):
    p = setup(env)
    b = env.post("/v1/wiki/pages", json={"space": PERSONAL, "wiki": "notes", "title": "Other", "body": "target"}).json()
    assert [h["title"] for h in env.get("/v1/wiki/search?q=target").json()["hits"]] == ["Other"]
    assert [x["title"] for x in env.get(f"/v1/wiki/page/{b['id']}/backlinks").json()["backlinks"]] == ["Doc"]
    child = env.post("/v1/wiki/pages", json={"space": PERSONAL, "wiki": "notes", "title": "Kid", "parent": b["id"]}).json()
    tree = env.get(f"/v1/wiki/wikis/{PERSONAL}/notes/tree").json()["tree"]
    assert {n["title"] for n in tree} == {"Doc", "Other"}
    vs = env.get(f"/v1/wiki/page/{p['id']}/versions").json()["versions"]
    assert env.get(f"/v1/wiki/page/{p['id']}/diff", params={"from": vs[0]["id"]}).status_code == 200
    assert env.post(f"/v1/wiki/page/{child['id']}/move", json={"root": True}).json()["path"] == "kid.md"
    assert env.delete(f"/v1/wiki/page/{p['id']}").status_code == 204
    assert env.get(f"/v1/wiki/page/{p['id']}").status_code == 404
    assert env.get("/v1/wiki/projects/pr_" + "0" * 25 + "1/summary").status_code == 200


def test_validation_errors_are_json_with_codes(env):
    setup(env)
    r = env.post("/v1/wiki/wikis", json={"space": PERSONAL, "slug": "Bad Slug", "title": "x"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "wiki.bad_slug"
    r = env.post("/v1/wiki/pages", json={"space": PERSONAL, "wiki": "notes", "title": ""})
    assert r.status_code == 422 and r.json()["error"]["code"] == "wiki.bad_title"


def test_duplicate_page_copies_text_and_place_not_children_or_aliases(env):
    c = env
    c.post("/v1/wiki/wikis", json={"space": PERSONAL, "slug": "notes", "title": "Notes"})
    parent = c.post("/v1/wiki/pages", json={"space": PERSONAL, "wiki": "notes", "title": "Guide", "body": "top"}).json()
    kid = c.post("/v1/wiki/pages", json={"space": PERSONAL, "wiki": "notes", "title": "Setup", "body": "step 1\n\n![x](../_assets/a.png)",
                                          "parent": parent["id"], "tags": ["howto"], "type": "runbook"}).json()
    c.post(f"/v1/wiki/page/{kid['id']}/move", json={"parent": parent["id"]})
    r = c.post(f"/v1/wiki/page/{kid['id']}/duplicate", json={})
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["id"] != kid["id"] and d["title"] == "Setup (copy)" and d["body"].startswith("step 1")
    assert d["tags"] == ["howto"] and d["type"] == "runbook" and d["aliases"] == []
    assert "/" in kid["path"] and d["path"].rsplit("/", 1)[0] == kid["path"].rsplit("/", 1)[0]   # same folder as the original
    assert r.headers["ETag"] == d["etag"]
    # the original is untouched, a named copy is allowed, a second copy gets its own path
    assert c.get(f"/v1/wiki/page/{kid['id']}").json()["title"] == "Setup"
    r2 = c.post(f"/v1/wiki/page/{kid['id']}/duplicate", json={"title": "Setup v2"})
    assert r2.status_code == 201 and r2.json()["title"] == "Setup v2" and r2.json()["path"] != d["path"]
    tree = c.get("/v1/wiki/wikis/" + PERSONAL + "/notes/tree").json()["tree"]
    assert "Setup (copy)" in str(tree) and "Setup v2" in str(tree)


def test_duplicate_page_refuses_a_stranger_and_a_missing_page(env):
    c = env
    page = setup(c)
    assert c.post(f"/v1/wiki/page/{page['id']}/duplicate", json={}, headers=H("bob")).status_code == 404
    assert c.post("/v1/wiki/page/01ARZ3NDEKTSV4RRFFQ69G5FAV/duplicate", json={}).status_code == 404


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 16


def test_upload_stores_a_picture_by_content_and_serves_it_back(env):
    c = env
    setup(c)
    r = c.post(f"/v1/wiki/wikis/{PERSONAL}/notes/assets?filename=My%20Screen%20Shot.PNG", content=PNG)
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["type"] == "image/png" and d["size"] == len(PNG) and d["name"] == "my-screen-shot.png"
    assert d["path"].startswith("uploads/") and d["path"].endswith(".png") and "/my-screen-shot-" in d["path"]
    got = c.get(f"/v1/wiki/wikis/{PERSONAL}/notes/assets/{d['path']}")
    assert got.status_code == 200 and got.content == PNG and got.headers["content-type"] == "image/png"
    # the same bytes land on the same path: a second paste adds nothing
    assert c.post(f"/v1/wiki/wikis/{PERSONAL}/notes/assets?filename=other.png", content=PNG).json()["path"].split("/")[-1][-14:] == d["path"][-14:]
    assert c.post(f"/v1/wiki/wikis/{PERSONAL}/notes/assets?filename=x.jpg", content=JPG).json()["type"] == "image/jpeg"
    assert c.post(f"/v1/wiki/wikis/{PERSONAL}/notes/assets", content=WEBP).json()["path"].endswith(".webp")


def test_upload_judges_the_bytes_not_the_name_and_caps_the_size(env):
    c = env
    setup(c)
    u = f"/v1/wiki/wikis/{PERSONAL}/notes/assets"
    r = c.post(u + "?filename=evil.png", content=b"<svg onload=alert(1)></svg>")
    assert r.status_code == 415 and r.json()["error"]["code"] == "wiki.bad_asset"
    assert c.post(u + "?filename=a.svg", content=b"<svg xmlns='http://www.w3.org/2000/svg'/>").status_code == 415
    assert c.post(u, content=b"").status_code == 422
    big = c.post(u, content=PNG + b"\x00" * (10 * 1024 * 1024))
    assert big.status_code == 413 and big.json()["error"]["code"] == "wiki.too_large"
    # a name cannot steer the path
    p = c.post(u + "?filename=../../etc/passwd.png", content=PNG).json()["path"]
    assert p.startswith("uploads/") and ".." not in p and p.count("/") == 2


def test_upload_needs_write_access_to_that_wiki(env):
    c = env
    setup(c)
    u = f"/v1/wiki/wikis/{PERSONAL}/notes/assets"
    assert c.post(u, content=PNG, headers=H("bob")).status_code == 404            # a stranger sees nothing
    assert c.post(f"/v1/wiki/wikis/{PERSONAL}/missing/assets", content=PNG).status_code == 404
