# SPDX-License-Identifier: MPL-2.0
"""Roadmap C4, photos together: link, list, sync of the days. Invented people and ids; the photo service and eri-pim are stands."""
import logging

import conftest  # noqa: F401  (puts the service on sys.path)
import httpx
import pytest
from conftest import T_ALICE, T_BOB, bearer
from fastapi import HTTPException

from brain_api import people_photos as pp

KEY = "canary-api-key-91d3"  # gitleaks:allow (invented)
URL = "http://photos.example.test:2283"
DORA, GINO = "11111111-aaaa-bbbb-cccc-000000000001", "22222222-aaaa-bbbb-cccc-000000000002"
PATH_CANARY = "/canary/originals/IMG_0001.jpg"


def asset(i, day, *people):
    return {"id": f"asset-{i}", "localDateTime": f"{day}T10:00:00.000Z", "originalPath": PATH_CANARY, "thumbhash": "AAAA",
            "exifInfo": {"description": "a private caption", "city": "Nowhere"},
            "people": [{"id": p, "name": "Someone"} for p in people]}


class World:
    def __init__(self):
        self.photo_calls, self.pim_calls = [], []
        self.assets = []                  # what the photo service holds (all of it: the stand honours the person filter like Immich)
        self.known = {DORA: "Dora Example", GINO: "Gino Example"}
        self.links = {101: [{"provider": "immich", "provider_account": "alice", "provider_person_id": DORA}],
                      102: [{"provider": "immich", "provider_account": "alice", "provider_person_id": GINO}], 103: []}
        self.ignore_filter = False
        self.down = False
        self.page_size = None

    def photo(self, req: httpx.Request) -> httpx.Response:
        self.photo_calls.append((req.method, req.url.path))
        assert req.headers["x-api-key"] == KEY and str(req.url).startswith(URL)
        if self.down:
            raise httpx.ConnectError("boom " + KEY)
        import json
        if req.url.path == "/api/people":
            return httpx.Response(200, json={"people": [{"id": DORA, "name": "Dora Example", "thumbnailPath": "/x"},
                                                        {"id": "33333333-aaaa-bbbb-cccc-000000000003", "name": ""},
                                                        {"id": GINO, "name": "Gino Example"}], "hasNextPage": False, "total": 3})
        if req.url.path.startswith("/api/people/"):
            pid = req.url.path.rsplit("/", 1)[1]
            return httpx.Response(200 if pid in self.known else 404, json={"id": pid, "name": self.known.get(pid, "")})
        if req.url.path == "/api/search/metadata":
            b = json.loads(req.content)
            want = set(b["personIds"])
            rows = [a for a in self.assets if self.ignore_filter or want <= {p["id"] for p in a["people"]}]
            size, page = b["size"], b.get("page", 1)
            chunk = rows[(page - 1) * size: page * size]
            return httpx.Response(200, json={"assets": {"items": chunk, "total": len(rows),
                                                        "nextPage": str(page + 1) if page * size < len(rows) else None}})
        return httpx.Response(500, text=f"leaked {KEY}")

    async def pim(self, act, method, path, params=None, body=None):
        self.pim_calls.append((method, path, dict(params or {}), body))
        if path.endswith("/photo-links") and method == "GET":
            pid = int(path.split("/")[-2])
            return {"person_id": pid, "links": [{"id": 1, **l, "person_id": pid} for l in self.links.get(pid, [])]}
        if path.endswith("/photo-links") and method == "POST":
            return {"created": True, "link": {"id": 5, **body}}
        if path.endswith("/photo-days"):
            return {"person_id": int(path.split("/")[-2]), "days": len(body["days"])}
        return {"deleted": 1}


@pytest.fixture
def w(monkeypatch):
    world = World()
    monkeypatch.setattr(pp, "_client", lambda uid: httpx.AsyncClient(transport=httpx.MockTransport(world.photo)))
    monkeypatch.setattr(pp._pim, "call", world.pim)
    monkeypatch.setattr(pp, "service_config", lambda u, s: {"url": URL, "token": KEY} if (u, s) == ("alice", "immich") else {})
    monkeypatch.setenv("CRM_BACKEND", "pim")
    return world


def post(client, path, body, tok=T_ALICE):
    return client.post(path, json=body, headers=bearer(tok))


def test_candidates_are_names_and_ids_only(client, w):
    r = client.get("/v1/people/photos/candidates?user_id=alice&name=dor", headers=bearer(T_ALICE))
    assert r.status_code == 200, r.text
    assert r.json()["candidates"] == [{"id": DORA, "name": "Dora Example"}]
    allp = client.get("/v1/people/photos/candidates?user_id=alice", headers=bearer(T_ALICE)).json()["candidates"]
    assert [c["name"] for c in allp] == ["Dora Example", "Gino Example"]          # a person with no name is not offered
    assert "thumbnailPath" not in r.text


def test_linking_asks_the_photo_service_then_eri_pim_and_stores_only_the_link(client, w):
    r = post(client, "/v1/people/103/photo-link", {"user_id": "alice", "provider_person_id": DORA})
    assert r.status_code == 200, r.text
    assert ("GET", f"/api/people/{DORA}") in w.photo_calls
    m, path, _, body = [c for c in w.pim_calls if c[0] == "POST"][0]
    assert path == "/v1/pim/people/103/photo-links"
    assert body == {"user_id": "alice", "provider": "immich", "provider_account": "alice", "provider_person_id": DORA}
    # a person the service does not know is not linked, and eri-pim is not asked
    w.pim_calls.clear()
    r = post(client, "/v1/people/103/photo-link", {"user_id": "alice", "provider_person_id": "99999999-aaaa-bbbb-cccc-000000000009"})
    assert r.status_code == 404 and r.headers["X-Error-Code"] == "people.photo_person_unknown" and w.pim_calls == []
    # an id that could change the path is refused before any call
    w.photo_calls.clear()
    for bad in ("../admin", "a b", "x" * 65, ""):
        r = post(client, "/v1/people/103/photo-link", {"user_id": "alice", "provider_person_id": bad})
        assert r.status_code == 422, bad
    assert w.photo_calls == [] and w.pim_calls == []


def test_recent_photos_are_ids_and_dates_and_only_the_ones_the_service_says_are_theirs(client, w):
    w.assets = [asset(1, "2026-12-20", DORA), asset(2, "2026-12-19", DORA, GINO), asset(3, "2026-12-18", GINO)]
    r = client.get("/v1/people/101/photos?user_id=alice", headers=bearer(T_ALICE))
    assert r.status_code == 200, r.text
    assert [a["id"] for a in r.json()["assets"]] == ["asset-1", "asset-2"]
    assert r.json()["assets"][0] == {"id": "asset-1", "taken_at": "2026-12-20"}
    for leak in (PATH_CANARY, "thumbhash", "a private caption", "Nowhere", "Someone", KEY):
        assert leak not in r.text
    # together with another contact
    r = client.get("/v1/people/101/photos?user_id=alice&with_person=102", headers=bearer(T_ALICE))
    assert [a["id"] for a in r.json()["assets"]] == ["asset-2"]
    # a service that ignores the filter cannot make us list anybody's photos
    w.ignore_filter = True
    r = client.get("/v1/people/101/photos?user_id=alice", headers=bearer(T_ALICE))
    assert [a["id"] for a in r.json()["assets"]] == ["asset-1", "asset-2"]


def test_a_contact_that_is_not_linked_has_no_photos_and_the_service_is_not_asked(client, w):
    r = client.get("/v1/people/103/photos?user_id=alice", headers=bearer(T_ALICE))
    assert r.json() == {"person_id": 103, "with": None, "linked": False, "assets": [], "more": False}
    r = client.get("/v1/people/101/photos?user_id=alice&with_person=103", headers=bearer(T_ALICE))
    assert r.json()["linked"] is False and w.photo_calls == []
    assert post(client, "/v1/people/103/photos/sync", {"user_id": "alice"}).status_code == 409


def test_sync_counts_a_day_once_and_hands_eri_pim_counts_only(client, w, monkeypatch):
    monkeypatch.setattr(pp, "PAGE", 2)
    w.assets = [asset(i, "2026-12-20" if i < 3 else "2026-12-21", DORA) for i in range(1, 6)] + [asset(9, "2026-12-22", GINO)]
    r = post(client, "/v1/people/101/photos/sync", {"user_id": "alice"})
    assert r.status_code == 200, r.text
    assert r.json() == {"person_id": 101, "photos": 5, "days": 2}
    put = [c for c in w.pim_calls if c[0] == "PUT"]
    assert len(put) == 1 and put[0][1] == "/v1/pim/people/101/photo-days"
    assert sorted(put[0][3]["days"], key=lambda d: d["day"]) == [{"day": "2026-12-20", "n": 2}, {"day": "2026-12-21", "n": 3}]
    assert set(put[0][3]) == {"user_id", "days"}                           # no asset id, no path: counts
    assert "asset-" not in str(put[0][3])


def test_a_person_with_too_many_photos_is_refused_not_cut(client, w, monkeypatch):
    monkeypatch.setattr(pp, "PAGE", 1)
    monkeypatch.setattr(pp, "MAX_PAGES", 2)
    w.assets = [asset(i, "2026-12-20", DORA) for i in range(1, 6)]
    r = post(client, "/v1/people/101/photos/sync", {"user_id": "alice"})
    assert r.status_code == 413 and r.headers["X-Error-Code"] == "people.photos_too_many"
    assert not [c for c in w.pim_calls if c[0] == "PUT"]


def test_it_only_reads_the_photo_service(client, w):
    w.assets = [asset(1, "2026-12-20", DORA)]
    client.get("/v1/people/photos/candidates?user_id=alice", headers=bearer(T_ALICE))
    post(client, "/v1/people/103/photo-link", {"user_id": "alice", "provider_person_id": DORA})
    client.get("/v1/people/101/photos?user_id=alice", headers=bearer(T_ALICE))
    post(client, "/v1/people/101/photos/sync", {"user_id": "alice"})
    assert w.photo_calls
    for m, path in w.photo_calls:
        assert (m, path.split("/")[1:3]) in [("GET", ["api", "people"]), ("POST", ["api", "search"])], (m, path)


def test_failures_are_codes_and_never_the_address_the_key_or_what_the_service_said(client, w, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    w.down = True
    r = client.get("/v1/people/photos/candidates?user_id=alice", headers=bearer(T_ALICE))
    assert r.status_code == 502 and r.headers["X-Error-Code"] == "people.photos_unreachable"
    w.down = False
    orig = w.photo
    w.photo = lambda req: httpx.Response(500, text=f"leaked {KEY} {URL}")
    monkeypatch.setattr(pp, "_client", lambda uid: httpx.AsyncClient(transport=httpx.MockTransport(w.photo)))
    r = client.get("/v1/people/photos/candidates?user_id=alice", headers=bearer(T_ALICE))
    assert r.status_code == 502 and r.headers["X-Error-Code"] == "people.photos_error"
    for text in (r.text, caplog.text):
        assert KEY not in text and "photos.example.test" not in text
    w.photo = orig


def test_not_connected_and_the_backend_off(client, w, monkeypatch):
    monkeypatch.setattr(pp, "service_config", lambda u, s: {})
    monkeypatch.setattr("brain_api.services._with_env", lambda s, c: {})
    r = client.get("/v1/people/photos/candidates?user_id=alice", headers=bearer(T_ALICE))
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "people.photos_not_connected"
    monkeypatch.setenv("CRM_BACKEND", "external")
    r = client.get("/v1/people/101/photos?user_id=alice", headers=bearer(T_ALICE))
    assert r.status_code == 503 and r.headers["X-Error-Code"] == "people.pim_required"


def test_another_persons_photos_are_refused(client, w):
    for r in (client.get("/v1/people/101/photos?user_id=alice", headers=bearer(T_BOB)),
              client.get("/v1/people/photos/candidates?user_id=alice", headers=bearer(T_BOB)),
              post(client, "/v1/people/101/photos/sync", {"user_id": "alice"}, T_BOB),
              post(client, "/v1/people/101/photo-link", {"user_id": "alice", "provider_person_id": DORA}, T_BOB)):
        assert r.status_code == 403
    assert w.photo_calls == [] and w.pim_calls == []


def test_the_key_and_the_ids_are_never_logged(client, w, caplog):
    caplog.set_level(logging.DEBUG)
    w.assets = [asset(1, "2026-12-20", DORA)]
    post(client, "/v1/people/103/photo-link", {"user_id": "alice", "provider_person_id": DORA})
    client.get("/v1/people/101/photos?user_id=alice", headers=bearer(T_ALICE))
    post(client, "/v1/people/101/photos/sync", {"user_id": "alice"})
    for c in (KEY, DORA, "asset-1", PATH_CANARY, "Dora Example", "a private caption"):
        assert c not in caplog.text, c
