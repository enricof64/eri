# SPDX-License-Identifier: MPL-2.0
"""ERI Mail M0: the Gmail WRITE token on the shared Google client (SPEC §824, §941.2.1).

One Google client, one grant per person: the sign-in already asks for every Gmail permission the owner approved.
What was missing is the token: the internal route always narrowed to `gmail.readonly`, so an organise call could
only fail with `insufficientPermissions`, and `GMAIL_WRITE_FEATURES` was read by nobody. These tests pin the three
gates (operator release, the person's feature, Google's grant), the narrowing to ONE scope, the cache separation
and the extra «the person unticked the box» refusal. Fake Google, invented people, no network."""
from conftest import CALLERS, T_SERVICE, bearer
from brain_api import google_api as gapi
from test_google_connect import ALL_SCOPES, connect, finish, link, world  # noqa: F401,F811  (fixtures)
from test_google_gmail import BOTH, GMAIL, SVC, WRITE, _refresh_forms, add_mail  # noqa: F401,F811

MODIFY, SEND = WRITE["gmail_modify"], WRITE["gmail_send"]
ALL_MAIL = f"{BOTH} {MODIFY} {SEND} {WRITE['gmail_compose']} {WRITE['gmail_settings']}"


def _all_features(client, world):  # noqa: F811
    """Bob links the calendar, then the dashboard's one consent for every Gmail capability."""
    link(client, world)
    acc = world.store.accounts_of("bob")[0]
    r = connect(client, body={"account_id": acc["id"],
                              "features": ["gmail_readonly", "gmail_modify", "gmail_compose", "gmail_send", "gmail_settings"]})
    assert r.status_code == 200, r.text
    world.plan.update(scope=ALL_MAIL)
    done = finish(client, r.json()["state"])
    assert done.status_code == 200, done.text
    return done.json()["id"]


def _tok(client, aid, use=None):
    return client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=SVC, json={"use": use} if use else None)


def test_a_write_token_is_refused_until_the_operator_releases_it(client, world, monkeypatch):  # noqa: F811
    monkeypatch.delenv("GMAIL_WRITE_FEATURES", raising=False)
    aid = _all_features(client, world)
    n = len(_refresh_forms(world))
    r = _tok(client, aid, "modify")
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "google.write_not_released"
    assert len(_refresh_forms(world)) == n, "no token was even asked from Google"
    assert _tok(client, aid, "read").status_code == 200 and _tok(client, aid).status_code == 200      # reading is unchanged


def test_a_released_write_gets_a_token_narrowed_to_that_one_scope_and_cached_apart(client, world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GMAIL_WRITE_FEATURES", "gmail_modify")
    aid = _all_features(client, world)
    assert _tok(client, aid, "read").status_code == 200
    r = _tok(client, aid, "modify")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store" and r.json()["access_token"]
    forms = _refresh_forms(world)
    assert [f["scope"] for f in forms if f.get("scope")][-2:] == [GMAIL, MODIFY]      # read and write are two different tokens
    n = len(forms)
    _tok(client, aid, "modify")
    _tok(client, aid, "read")
    assert len(_refresh_forms(world)) == n                                           # each cached under its own key
    assert gapi.access_expiry(aid, MODIFY) > gapi.access_expiry(aid, "")


def test_releasing_modify_does_not_release_send(client, world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GMAIL_WRITE_FEATURES", "gmail_modify")
    aid = _all_features(client, world)
    for use in ("send", "compose"):
        r = _tok(client, aid, use)
        assert r.status_code == 403 and r.headers["X-Error-Code"] == "google.write_not_released", use
    assert _tok(client, aid, "modify").status_code == 200


def test_the_person_who_never_ticked_the_write_box_gets_no_write_token(client, world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GMAIL_WRITE_FEATURES", "gmail_modify,gmail_send")
    link(client, world)
    _, done = add_mail(client, world)                    # read only: the other boxes were never ticked
    aid = done.json()["id"]
    r = _tok(client, aid, "modify")
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "google.write_not_granted"
    st = done.json()["mail"]["write"]
    assert st["gmail_modify"] == {"released": True, "enabled": False, "granted": False, "allowed": False}


def test_a_stopped_mail_access_stops_the_write_token_too(client, world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GMAIL_WRITE_FEATURES", "gmail_modify")
    aid = _all_features(client, world)
    assert _tok(client, aid, "modify").status_code == 200
    assert client.delete(f"/v1/users/bob/google/accounts/{aid}/mail", headers=CALLERS["oidc-bob"]).status_code == 200
    r = _tok(client, aid, "modify")
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "google.mail_not_enabled"


def test_an_unknown_use_is_a_422_and_the_accounts_list_says_what_can_be_minted(client, world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GMAIL_WRITE_FEATURES", "gmail_modify")
    aid = _all_features(client, world)
    assert _tok(client, aid, "delete").status_code == 422
    lst = client.get("/v1/internal/google/mail/accounts", headers=SVC).json()["users"]["bob"][0]
    assert lst["can"] == ["modify"]
    monkeypatch.delenv("GMAIL_WRITE_FEATURES")
    assert client.get("/v1/internal/google/mail/accounts", headers=SVC).json()["users"]["bob"][0]["can"] == []


def test_the_write_token_route_is_service_only(client, world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GMAIL_WRITE_FEATURES", "gmail_modify")
    aid = _all_features(client, world)
    for who in ("no-token", "bob-token", "oidc-bob"):
        r = client.post(f"/v1/internal/google/mail/bob/{aid}/token", headers=CALLERS[who], json={"use": "modify"})
        assert r.status_code in (401, 403), who


def test_the_view_tells_the_screen_what_to_offer(client, world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GMAIL_WRITE_FEATURES", "gmail_modify")
    link(client, world)
    aid = _all_features(client, world)
    v = client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()
    w = next(a for a in v["accounts"] if a["id"] == aid)["mail"]["write"]
    assert w["gmail_modify"]["allowed"] is True
    assert w["gmail_send"] == {"released": False, "enabled": True, "granted": True, "allowed": False}
    assert "refresh" not in str(v) and "ya29" not in str(v)


def test_an_incremental_consent_that_gets_none_of_the_extra_boxes_changes_nothing(client, world):  # noqa: F811
    link(client, world)
    _, done = add_mail(client, world)
    aid = done.json()["id"]
    r = connect(client, body={"account_id": aid, "features": ["gmail_modify"]})
    assert r.status_code == 200
    world.plan.update(scope=BOTH)                        # Google's screen: the person unticked the new box
    d = finish(client, r.json()["state"])
    assert d.status_code == 409 and d.headers["X-Error-Code"] == "google.write_not_granted"
    after = client.get("/v1/users/bob/google", headers=CALLERS["oidc-bob"]).json()["accounts"][0]
    assert after["mail"]["allowed"] is True and after["mail"]["write"]["gmail_modify"]["enabled"] is False
