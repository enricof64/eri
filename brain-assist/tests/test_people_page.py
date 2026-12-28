# SPDX-License-Identifier: MPL-2.0
"""The person page's door (`/v1/app/people`): the allowlist, the scope, the forwarding and what a part that is off looks like. Invented people."""
import json

import httpx
import pytest

from conftest import bearer

TOK = "sbmcp_nova"


@pytest.fixture(autouse=True)
def _tok(fake):
    fake.add_token(TOK, "erin", ["erin", "family"], name="phone")
    fake.add_token("sbmcp_svc", "all", ["all"], name="svc")


H = bearer(TOK)


def _route(fake, key, answer=None, status=200, seen=None):
    def h(r):
        if seen is not None:
            seen.append(r)
        return httpx.Response(status, json=answer if answer is not None else {})
    fake.routes[key] = h


def test_card_is_forwarded_for_the_own_scope(client, fake):
    seen = []
    _route(fake, "GET mem0/v1/people/7/card", {"person_id": 7, "is_self": False}, seen=seen)
    r = client.get("/v1/app/people/7/card?today=2026-12-28", headers=H)
    assert r.status_code == 200 and r.json()["person_id"] == 7
    q = dict(seen[0].url.params)
    assert q["user_id"] == "erin" and q["today"] == "2026-12-28"


def test_other_scope_is_refused_and_not_forwarded(client, fake):
    seen = []
    _route(fake, "GET mem0/v1/people/7/card", {}, seen=seen)
    r = client.get("/v1/app/people/7/card?user_id=cleo", headers=H)
    assert r.status_code == 403 and seen == []


def test_service_token_is_refused(client, fake):
    seen = []
    _route(fake, "GET mem0/v1/people/7/card", {}, seen=seen)
    r = client.get("/v1/app/people/7/card", headers=bearer("sbmcp_svc"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "people_page.person_only" and seen == []


def test_a_part_that_is_off_answers_unavailable(client, fake):
    _route(fake, "GET mem0/v1/pim/people/7/tree", {}, status=404)
    r = client.get("/v1/app/people/7/tree", headers=H)
    assert r.status_code == 404 and r.json()["error"]["code"] == "people_page.unavailable"


def test_summary_text_is_pinned_and_empty_is_not_a_put(client, fake):
    seen = []
    _route(fake, "PUT mem0/v1/people/7/summary", {"person_id": 7, "text": "Friend.", "pinned": True}, seen=seen)
    r = client.put("/v1/app/people/7/summary", headers=H, json={"text": "Friend."})
    assert r.status_code == 200
    assert json.loads(seen[0].content) == {"text": "Friend.", "user_id": "erin"}
    assert client.put("/v1/app/people/7/summary", headers=H, json={}).status_code == 422


def test_regenerate_and_delete(client, fake):
    seen = []
    _route(fake, "POST mem0/v1/people/7/summary/regenerate", {"status": "written"}, seen=seen)
    _route(fake, "DELETE mem0/v1/people/7/summary", {"deleted": True})
    assert client.post("/v1/app/people/7/summary/regenerate", headers=H, json={"lang": "it"}).status_code == 200
    assert json.loads(seen[0].content) == {"lang": "it", "force": False, "user_id": "erin"}
    assert client.delete("/v1/app/people/7/summary", headers=H).json() == {"deleted": True}


def test_relation_is_validated_before_it_leaves(client, fake):
    seen = []
    _route(fake, "POST mem0/v1/pim/relations", {"id": 1}, seen=seen)
    bad = [{"person_id": 1, "other_id": 1, "type": "friend"}, {"person_id": 1, "other_id": 2, "type": "boss"},
           {"person_id": 1, "other_id": 2, "type": "friend", "side": "left"}]
    for b in bad:
        assert client.post("/v1/app/people/relations", headers=H, json=b).status_code == 422
    assert seen == []
    ok = client.post("/v1/app/people/relations", headers=H, json={"person_id": 2, "other_id": 1, "type": "grandparent", "side": "maternal"})
    assert ok.status_code == 200
    assert json.loads(seen[0].content) == {"person_id": 2, "other_id": 1, "type": "grandparent", "side": "maternal", "user_id": "erin"}


def test_confirm_and_remove_relation(client, fake):
    seen = []
    _route(fake, "PATCH mem0/v1/pim/relations/9", {"id": 9}, seen=seen)
    _route(fake, "DELETE mem0/v1/pim/relations/9", {"ok": True}, seen=seen)
    assert client.post("/v1/app/people/relations/9/confirm", headers=H, json={}).status_code == 200
    assert client.delete("/v1/app/people/relations/9", headers=H).status_code == 200
    assert [r.method for r in seen] == ["PATCH", "DELETE"]


def test_interactions_heatmap_photos_commitments_read(client, fake):
    got = {}
    for k in ("pim/people/7/interactions", "pim/people/7/heatmap", "people/7/photos", "pim/people/7/commitments"):
        _route(fake, f"GET mem0/v1/{k}", {"k": k}, seen=got.setdefault(k, []))
    assert client.get("/v1/app/people/7/interactions?kind=call&limit=50", headers=H).status_code == 200
    assert client.get("/v1/app/people/7/heatmap?year=2026&kind=call,mail", headers=H).status_code == 200
    assert client.get("/v1/app/people/7/photos", headers=H).status_code == 200
    assert client.get("/v1/app/people/7/commitments", headers=H).status_code == 200
    q = dict(got["pim/people/7/interactions"][0].url.params)
    assert q["kind"] == "call" and q["limit"] == "50"
    assert dict(got["pim/people/7/heatmap"][0].url.params)["kind"] == "call,mail"
    assert client.get("/v1/app/people/7/heatmap", headers=H).status_code == 422   # a year is needed


def test_commitment_status_is_a_closed_set(client, fake):
    seen = []
    _route(fake, "PATCH mem0/v1/pim/commitments/3", {"id": 3}, seen=seen)
    assert client.patch("/v1/app/people/commitments/3", headers=H, json={"status": "weird"}).status_code == 422
    assert client.patch("/v1/app/people/commitments/3", headers=H, json={"status": "done"}).status_code == 200
    assert json.loads(seen[0].content) == {"status": "done", "user_id": "erin"}


def test_self_mark(client, fake):
    seen = []
    _route(fake, "POST mem0/v1/pim/people/7/self", {"is_self": True}, seen=seen)
    _route(fake, "DELETE mem0/v1/pim/people/7/self", {"is_self": False}, seen=seen)
    assert client.post("/v1/app/people/7/self", headers=H, json={}).status_code == 200
    assert client.delete("/v1/app/people/7/self", headers=H).status_code == 200


def test_merge_previews_by_default_and_refuses_itself(client, fake):
    seen = []
    _route(fake, "POST mem0/v1/pim/people/merge", {"dry_run": True}, seen=seen)
    assert client.post("/v1/app/people/merge", headers=H, json={"winner_id": 4, "loser_id": 4}).status_code == 422
    r = client.post("/v1/app/people/merge", headers=H, json={"winner_id": 4, "loser_id": 8})
    assert r.status_code == 200
    assert json.loads(seen[0].content) == {"winner_id": 4, "loser_id": 8, "confirm": False, "user_id": "erin"}
    assert client.post("/v1/app/people/merge", headers=H, json={"winner_id": 4, "loser_id": 8, "confirm": "yes"}).status_code == 422


def test_a_refused_merge_is_a_clean_409(client, fake):
    _route(fake, "POST mem0/v1/pim/people/merge", {}, status=409)
    r = client.post("/v1/app/people/merge", headers=H, json={"winner_id": 4, "loser_id": 8, "confirm": True})
    assert r.status_code == 409 and r.json()["error"]["code"] == "people_page.refused"


def test_no_token_no_door(client, fake):
    assert client.get("/v1/app/people/7/card").status_code in (401, 403)


def test_relation_rows_and_proposals(client, fake):
    seen = []
    _route(fake, "GET mem0/v1/pim/relations", {"relations": [{"id": 3}]}, seen=seen)
    _route(fake, "POST mem0/v1/pim/relations/suggestions", {"proposed": 1}, seen=seen)
    r = client.get("/v1/app/people/relations?scope=mine", headers=H)
    assert r.status_code == 200 and dict(seen[0].url.params)["scope"] == "mine"
    assert client.get("/v1/app/people/relations?scope=weird", headers=H).status_code == 422
    assert client.post("/v1/app/people/relations/propose", headers=H, json={}).json() == {"proposed": 1}
