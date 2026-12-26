# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M9 slice 5: reply templates and their closed set of variables. Invented data only."""
from datetime import datetime, timezone

import pytest

from assist.mailclient import templates as T
from test_mail_client_routes import env, get  # noqa: F401
from test_mail_client_slices import post


@pytest.fixture(autouse=True)
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_TEMPLATES_STORE", str(tmp_path / "t.sqlite"))


def test_fill_replaces_exactly_three_variables_and_nothing_else():
    now = datetime(2026, 12, 24, 23, 30, tzinfo=timezone.utc)
    out = T.fill("Hello {{ name }}, today is {{date}}. -- {{me}} {{secret}} {{ name }}{{x}} {name} ${HOME} {{{name}}}", name="Ada\nExample", me="Erin", tz="Europe/Paris", now=now)
    assert out == "Hello Ada Example, today is 2026-12-25. -- Erin {{secret}} Ada Example{{x}} {name} ${HOME} {Ada Example}"
    assert T.fill("{{date}}", tz="Not/AZone", now=now) == "2026-12-24"                          # an unknown zone falls back to UTC
    assert T.fill("{{name}}", name="{{me}}", me="Erin") == "{{me}}"                              # a value is never substituted again
    assert T.variables_in("a {{date}} b {{ name }} {{nope}}") == ["date", "name"]


def test_crud_and_the_limits():
    a = T.create("erin", "  Thanks  ", "Re: {{name}}", "Thank you,\r\n{{me}}")
    assert a["name"] == "Thanks" and a["body"] == "Thank you,\n{{me}}" and a["id"].startswith("tp_")
    assert [x["name"] for x in T.list_all("erin")] == ["Thanks"] and T.list_all("frank") == []
    b = T.update("erin", a["id"], "Thanks!", "", "Body")
    assert b["name"] == "Thanks!" and b["subject"] == ""
    with pytest.raises(T.TemplateError) as e:
        T.get("frank", a["id"])                                                               # another person's id is just not found
    assert e.value.status == 404
    with pytest.raises(T.TemplateError):
        T.update("frank", a["id"], "x", "", "y")
    for bad in (("", "", "b"), ("n", "", ""), ("n" * 81, "", "b"), ("n", "s" * 201, "b"), ("n", "", "b" * 8001)):
        with pytest.raises(T.TemplateError) as e:
            T.create("erin", *bad)
        assert e.value.status == 422
    T.delete("erin", a["id"])
    assert T.list_all("erin") == []
    for i in range(T.MAX_TEMPLATES):
        T.create("erin", f"t{i}", "", "b")
    with pytest.raises(T.TemplateError) as e:
        T.create("erin", "one more", "", "b")
    assert e.value.code == "mail.template_limit"
    T.create("frank", "mine", "", "b")                                                       # the cap is per person


def test_the_routes_are_off_by_default_person_only_and_never_send(client, env, monkeypatch):  # noqa: F811
    r = get(client, "/templates")
    assert r.status_code == 404 and r.json()["error"]["code"] == "mail.templates_disabled"
    assert get(client, "/features").json()["templates"] is False
    monkeypatch.setenv("MAIL_TEMPLATES_ENABLED", "1")
    assert get(client, "/features").json()["templates"] is True
    c = post(client, "/templates", {"name": "Thanks", "subject": "Re: {{name}}", "body": "Hi {{name}}, {{date}}. {{me}}"})
    assert c.status_code == 200, c.text
    tid = c.json()["id"]
    assert get(client, "/templates").json()["variables"] == ["date", "name", "me"]
    f = post(client, f"/templates/{tid}/fill", {"name": "Ada", "me": "Erin", "tz": "UTC"}).json()
    assert f["subject"] == "Re: Ada" and f["body"].startswith("Hi Ada, 20") and f["body"].endswith(". Erin")
    put = client.put(f"/v1/mail/templates/{tid}", json={"name": "Thanks 2", "subject": "", "body": "b"}, headers={"Authorization": "Bearer sbmcp_erin"})
    assert put.status_code == 200 and put.json()["name"] == "Thanks 2"
    assert post(client, "/templates", {"name": "", "body": "b"}).status_code == 422
    assert post(client, "/templates", {"name": "n", "body": "b", "extra": 1}).status_code == 422
    assert get(client, "/templates/nope").status_code in (404, 405)
    assert post(client, "/templates/tp_0000000000000000/fill", {}).status_code == 404
    for tok in ("sbmcp_all", "sbmcp_lan", "sbmcp_x_pi", "sbmcp_bot"):
        assert get(client, "/templates", tok).status_code == 403
        assert post(client, "/templates", {"name": "n", "body": "b"}, tok).status_code == 403
    d = client.delete(f"/v1/mail/templates/{tid}", headers={"Authorization": "Bearer sbmcp_erin"})
    assert d.status_code == 200 and get(client, "/templates").json()["templates"] == []
    frank = client.get("/v1/mail/templates", headers={"Authorization": "Bearer sbmcp_frank"}).json()
    assert frank["templates"] == []
