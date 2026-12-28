# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M9 slice 5: saved searches. Invented data only."""
import pytest

from assist.mailclient import saved_searches as S
from test_mail_client_routes import env, get  # noqa: F401
from test_mail_client_slices import post


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_SAVED_SEARCHES_STORE", str(tmp_path / "s.sqlite"))


def test_crud_limits_and_per_person_scope():
    a = S.create("erin", "  Invoices  ", "  has:attachment   invoice ")
    assert a["name"] == "Invoices" and a["text"] == "has:attachment invoice" and a["id"].startswith("ss_")
    assert S.create("erin", "", "from:alice@example.org")["name"] == "from:alice@example.org"      # no name: the text names it
    assert [x["text"] for x in S.list_all("erin")] == ["has:attachment invoice", "from:alice@example.org"]
    assert S.list_all("frank") == []
    with pytest.raises(S.SavedSearchError) as e:
        S.delete("frank", a["id"])                                                                   # another person's id is just not found
    assert e.value.status == 404
    for bad in (("n", ""), ("n", "  "), ("n", "x" * 501), ("n" * 81, "x")):
        with pytest.raises(S.SavedSearchError) as e:
            S.create("erin", *bad)
        assert e.value.status == 422
    S.delete("erin", a["id"])
    for i in range(S.MAX_SAVED - 1):
        S.create("erin", f"s{i}", f"q{i}")
    with pytest.raises(S.SavedSearchError) as e:
        S.create("erin", "one more", "q")
    assert e.value.code == "mail.saved_search_limit"
    S.create("frank", "mine", "q")                                                                  # the cap is per person


def test_the_routes_are_off_by_default_and_person_only(client, env, monkeypatch):  # noqa: F811
    r = get(client, "/saved-searches")
    assert r.status_code == 404 and r.json()["error"]["code"] == "mail.saved_searches_disabled"
    assert get(client, "/features").json()["saved_searches"] is False
    monkeypatch.setenv("MAIL_SAVED_SEARCHES_ENABLED", "1")
    assert get(client, "/features").json()["saved_searches"] is True
    c = post(client, "/saved-searches", {"name": "Invoices", "text": "has:attachment invoice"})
    assert c.status_code == 200, c.text
    sid = c.json()["id"]
    assert get(client, "/saved-searches").json()["saved"] == [{"id": sid, "name": "Invoices", "text": "has:attachment invoice"}]
    assert post(client, "/saved-searches", {"text": ""}).status_code == 422
    assert post(client, "/saved-searches", {"text": "q", "extra": 1}).status_code == 422
    assert client.delete("/v1/mail/saved-searches/nope", headers={"Authorization": "Bearer sbmcp_erin"}).status_code == 404
    for tok in ("sbmcp_all", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_bot"):
        assert get(client, "/saved-searches", tok).status_code == 403
        assert post(client, "/saved-searches", {"text": "q"}, tok).status_code == 403
    h = {"Authorization": "Bearer sbmcp_erin"}
    u = client.put(f"/v1/mail/saved-searches/{sid}", json={"name": "Bills", "text": "has:attachment invoice"}, headers=h)
    assert u.status_code == 200 and u.json() == {"id": sid, "name": "Bills", "text": "has:attachment invoice"}
    assert get(client, "/saved-searches").json()["saved"][0]["name"] == "Bills"
    assert client.put(f"/v1/mail/saved-searches/{sid}", json={"text": ""}, headers=h).status_code == 422
    assert client.put("/v1/mail/saved-searches/nope", json={"text": "q"}, headers=h).status_code == 404
    assert client.put(f"/v1/mail/saved-searches/{sid}", json={"text": "q"}, headers={"Authorization": "Bearer sbmcp_frank"}).status_code == 404
    assert client.put(f"/v1/mail/saved-searches/{sid}", json={"text": "q"}, headers={"Authorization": "Bearer sbmcp_all"}).status_code == 403
    d = client.delete(f"/v1/mail/saved-searches/{sid}", headers={"Authorization": "Bearer sbmcp_erin"})
    assert d.status_code == 200 and get(client, "/saved-searches").json()["saved"] == []
    assert client.get("/v1/mail/saved-searches", headers={"Authorization": "Bearer sbmcp_frank"}).json()["saved"] == []
