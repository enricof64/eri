# SPDX-License-Identifier: AGPL-3.0-only
"""«Read my Google Drive» on the Google connection (SPEC §862): the scope, incremental and granular consent, linking
a folder (id or link), the picker, per-person isolation, the internal routes, stop access, read-only pins.
Fake Google, no network."""
import ast
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from conftest import CALLERS, T_SERVICE, bearer

from mem0api import google_api as gapi
from mem0api import google_drive as gd
from test_google_connect import ALL_SCOPES, CAL, RT_BOB, connect, finish, link, world  # noqa: F401,F811  (fixtures)

DRIVE = "https://www.googleapis.com/auth/drive.readonly"
SVC = bearer(T_SERVICE)
FOLDER = "FoLdEr1234567890abc"
FILE = "FiLe1234567890abcde"
BOB = CALLERS["oidc-bob"]
ALICE = CALLERS["oidc-alice"]


def add_drive(client, world, scope=f"{ALL_SCOPES} {DRIVE}", **kw):  # noqa: F811
    acc = world.store.accounts_of("bob")[0]
    r = connect(client, body={"account_id": acc["id"], "features": ["drive_readonly"]})
    assert r.status_code == 200, r.text
    world.plan.update(scope=scope, **kw)
    return r, finish(client, r.json()["state"])


def linked(client, world):  # noqa: F811
    link(client, world)
    _, done = add_drive(client, world)
    assert done.status_code == 200, done.text
    return done.json()["id"]


def base(aid):
    return f"/v1/users/bob/google/accounts/{aid}/drive"


# ── scope and consent ────────────────────────────────────────────────────────

def test_drive_asks_only_the_read_only_restricted_scope():
    assert gapi.FEATURES["drive_readonly"] == (DRIVE,) and "drive_readonly" not in gapi.OPTIONAL_FEATURES
    assert gapi.scopes_for(["drive_readonly"]) == ["openid", "email", DRIVE]
    every = {s for v in gapi.FEATURES.values() for s in v}
    for bad in ("https://www.googleapis.com/auth/drive", "https://www.googleapis.com/auth/drive.file",
                "https://www.googleapis.com/auth/drive.appdata"):
        assert bad not in every


def test_incremental_url_asks_only_drive_and_keeps_the_calendar(client, world):  # noqa: F811
    link(client, world)
    acc = world.store.accounts_of("bob")[0]
    r = connect(client, body={"account_id": acc["id"], "features": ["drive_readonly"]})
    q = parse_qs(urlsplit(r.json()["url"]).query)
    assert q["scope"][0].split() == ["openid", "email", DRIVE]
    assert q["include_granted_scopes"] == ["true"] and q["login_hint"] == ["bob@gmail.example"]


def test_incremental_consent_adds_drive_and_keeps_the_calendar(client, world):  # noqa: F811
    link(client, world)
    _, done = add_drive(client, world)
    body = done.json()
    assert body["features"] == ["calendar_mirror", "drive_readonly"]
    assert body["drive"] == {"enabled": True, "granted": True, "allowed": True} and DRIVE in body["scopes"]
    assert len(world.store.accounts_of("bob")) == 1 and body["drive_folders"] == []


def test_unticked_drive_is_said_clearly_and_changes_nothing(client, world):  # noqa: F811
    link(client, world)
    _, done = add_drive(client, world, scope=ALL_SCOPES, refresh="")
    assert done.status_code == 409 and done.headers["X-Error-Code"] == "google.drive_not_granted"
    assert "Drive" in done.json()["detail"] and world.revoked == []
    acc = world.store.accounts_of("bob")[0]
    assert world.store.features_of(acc["id"]) == ["calendar_mirror"]


def test_drive_only_account_never_asks_for_the_calendar(client, world):  # noqa: F811
    world.plan["scope"] = f"openid https://www.googleapis.com/auth/userinfo.email {DRIVE}"
    r = connect(client, body={"features": ["drive_readonly"]})
    assert parse_qs(urlsplit(r.json()["url"]).query)["scope"][0].split() == ["openid", "email", DRIVE]
    done = finish(client, r.json()["state"])
    assert done.status_code == 200 and done.json()["features"] == ["drive_readonly"]
    assert not [x for x in world.requests if "calendar" in str(x.url)]


# ── folders: parse, link, picker ────────────────────────────────────────────

@pytest.mark.parametrize("ref", [FOLDER, f"https://drive.google.com/drive/folders/{FOLDER}",
                                 f"https://drive.google.com/drive/u/0/folders/{FOLDER}?usp=sharing",
                                 f"https://drive.google.com/open?id={FOLDER}"])
def test_parse_folder_accepts_an_id_or_a_drive_link(ref):
    assert gd.parse_folder(ref) == FOLDER


@pytest.mark.parametrize("ref", ["", "x", "https://evil.example/drive/folders/" + FOLDER,
                                 "http://drive.google.com/drive/folders/" + FOLDER,
                                 "https://user@drive.google.com/drive/folders/" + FOLDER,
                                 "abc' or '1'='1 and trashed=false", FOLDER + "'"])
def test_parse_folder_refuses_everything_else(ref):
    with pytest.raises(Exception) as e:
        gd.parse_folder(ref)
    assert e.value.headers["X-Error-Code"] == "google.drive_bad_folder"


def test_link_a_folder_to_a_project_and_show_it(client, world):  # noqa: F811
    aid = linked(client, world)
    r = client.post(base(aid) + "/folders", headers=BOB,
                    json={"folder": f"https://drive.google.com/drive/folders/{FOLDER}", "project": "Launch"})
    assert r.status_code == 201, r.text
    assert r.json()["name"] == "Acme Contracts" and r.json()["project"] == "launch" and r.json()["folder_id"] == FOLDER
    st = client.get(base(aid), headers=BOB).json()
    assert st["allowed"] is True and [f["folder_id"] for f in st["folders"]] == [FOLDER]
    assert client.get("/v1/users/bob/google", headers=BOB).json()["accounts"][0]["drive_folders"][0]["name"] == "Acme Contracts"


def test_a_file_is_not_a_folder_and_a_bad_project_is_refused(client, world):  # noqa: F811
    aid = linked(client, world)
    r = client.post(base(aid) + "/folders", headers=BOB, json={"folder": FILE})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "google.drive_not_a_folder"
    r = client.post(base(aid) + "/folders", headers=BOB, json={"folder": FOLDER, "project": "../x y"})
    assert r.status_code == 422 and r.headers["X-Error-Code"] == "google.drive_bad_project"
    missing = client.post(base(aid) + "/folders", headers=BOB, json={"folder": "Mi55ingFolder1234567"})
    assert missing.status_code == 404 and missing.headers["X-Error-Code"] == "google.drive_not_found"
    assert client.get(base(aid), headers=BOB).json()["folders"] == []


def test_link_needs_drive_access_on_the_account(client, world):  # noqa: F811
    link(client, world)
    aid = world.store.accounts_of("bob")[0]["id"]
    r = client.post(base(aid) + "/folders", headers=BOB, json={"folder": FOLDER})
    assert r.status_code == 403 and r.headers["X-Error-Code"] == "google.drive_not_enabled"


def test_the_picker_lists_only_folders_of_that_persons_drive(client, world):  # noqa: F811
    aid = linked(client, world)
    r = client.get(base(aid) + "/folders", headers=BOB)
    assert r.status_code == 200 and r.json() == {"parent": "root", "folders": [{"id": FOLDER, "name": "Acme Contracts"}],
                                                 "more": False}
    assert "'root' in parents" in world.drive_queries[-1] and "trashed=false" in world.drive_queries[-1]
    r = client.get(base(aid) + f"/folders?parent={FOLDER}", headers=BOB)
    assert f"'{FOLDER}' in parents" in world.drive_queries[-1]
    bad = client.get(base(aid) + "/folders?parent=x'%20or%20'1'='1", headers=BOB)
    assert bad.status_code == 422                                           # never put into the query


def test_unlink(client, world):  # noqa: F811
    aid = linked(client, world)
    client.post(base(aid) + "/folders", headers=BOB, json={"folder": FOLDER})
    assert client.delete(base(aid) + f"/folders/{FOLDER}", headers=BOB).status_code == 200
    assert client.get(base(aid), headers=BOB).json()["folders"] == []
    assert client.delete(base(aid) + f"/folders/{FOLDER}", headers=BOB).status_code == 404


# ── a second person ─────────────────────────────────────────────────────────

def test_a_second_person_reaches_nothing_of_bobs_drive(client, world):  # noqa: F811
    aid = linked(client, world)
    client.post(base(aid) + "/folders", headers=BOB, json={"folder": FOLDER})
    for method, url, body in (("get", base(aid), None), ("get", base(aid) + "/folders", None),
                              ("post", base(aid) + "/folders", {"folder": FOLDER}),
                              ("delete", base(aid) + f"/folders/{FOLDER}", None), ("delete", base(aid), None)):
        r = getattr(client, method)(url, headers=ALICE, **({"json": body} if body is not None else {}))
        assert r.status_code == 403, (method, url, r.status_code)
    # alice speaking as herself about bob's account id: no such account for her
    for method, url in (("get", f"/v1/users/alice/google/accounts/{aid}/drive"),
                        ("get", f"/v1/users/alice/google/accounts/{aid}/drive/folders")):
        assert getattr(client, method)(url, headers=ALICE).status_code == 404
    assert len(world.store.drive_folders("bob")) == 1


# ── stop, internal routes ───────────────────────────────────────────────────

def test_stop_drive_access_forgets_the_folders_keeps_the_calendar_and_is_self_only(client, world):  # noqa: F811
    aid = linked(client, world)
    client.post(base(aid) + "/folders", headers=BOB, json={"folder": FOLDER})
    assert client.delete(base(aid), headers=ALICE).status_code == 403
    r = client.delete(base(aid), headers=BOB)
    assert r.status_code == 200 and r.json()["permission_remains_at_google"] is True
    assert r.json()["features"] == ["calendar_mirror"] and r.json()["drive"]["enabled"] is False
    assert world.store.drive_folders("bob") == [] and world.revoked == []
    t = client.post(f"/v1/internal/google/drive/bob/{aid}/token", headers=SVC)
    assert t.status_code == 403 and t.headers["X-Error-Code"] == "google.drive_not_enabled"


def test_internal_routes_need_the_service_token_and_carry_no_secret(client, world):  # noqa: F811
    aid = linked(client, world)
    client.post(base(aid) + "/folders", headers=BOB, json={"folder": FOLDER, "project": "launch"})
    for url in ("/v1/internal/google/drive/accounts", "/v1/internal/google/drive/folders"):
        assert client.get(url, headers=SVC).status_code == 200
        for who in ("no-token", "bob-token"):
            assert client.get(url, headers=CALLERS[who]).status_code in (401, 403)
    a = client.get("/v1/internal/google/drive/accounts", headers=SVC)
    assert a.json() == {"users": {"bob": [{"id": aid, "email": "bob@gmail.example", "needs_reauth": False}]}}
    f = client.get("/v1/internal/google/drive/folders", headers=SVC).json()["folders"]
    assert [(x["user_id"], x["folder_id"], x["project"], x["active"]) for x in f] == [("bob", FOLDER, "launch", True)]
    assert client.get("/v1/internal/google/drive/folders", headers=SVC).json()["accounts"] == [
        {"id": aid, "user_id": "bob", "active": True}]
    for secret in (RT_BOB, "ya29", "sbenc:"):
        assert secret not in a.text and secret not in str(f)


def test_unconfigured_google_is_an_error_not_an_empty_work_list(client, world, monkeypatch):  # noqa: F811
    monkeypatch.delenv("GOOGLE_OAUTH_CLIENT_ID")                            # an empty list would mean «remove everything»
    r = client.get("/v1/internal/google/drive/folders", headers=SVC)
    assert r.status_code == 503 and r.headers["X-Error-Code"] == "google.unavailable"


def test_a_calendar_only_account_is_not_a_drive(client, world):  # noqa: F811
    link(client, world)
    assert client.get("/v1/internal/google/drive/accounts", headers=SVC).json() == {"users": {}}
    assert client.get("/v1/internal/google/drive/folders", headers=SVC).json() == {"folders": [], "accounts": []}


def test_token_route_is_short_lived_scoped_and_per_owner(client, world):  # noqa: F811
    aid = linked(client, world)
    r = client.post(f"/v1/internal/google/drive/bob/{aid}/token", headers=SVC)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert r.json()["access_token"] == "ya29.fresh" and RT_BOB not in r.text
    assert client.post(f"/v1/internal/google/drive/alice/{aid}/token", headers=SVC).status_code == 403
    form = [dict(parse_qs(x.content.decode())) for x in world.requests if x.url.path == "/token" and b"refresh_token" in x.content]
    assert form[-1]["scope"] == [DRIVE]                                      # a token that holds only drive.readonly


def test_revoked_grant_flags_needs_reauth(client, world):  # noqa: F811
    aid = linked(client, world)
    world.refresh_error = "invalid_grant"
    gapi._ACCESS.clear()
    r = client.post(f"/v1/internal/google/drive/bob/{aid}/token", headers=SVC)
    assert r.status_code == 409 and r.headers["X-Error-Code"] == "google.needs_reauth"
    # kept in the work list as INACTIVE: the ingest waits, it does not delete what it had indexed
    assert client.get("/v1/internal/google/drive/folders", headers=SVC).json()["accounts"] == [
        {"id": aid, "user_id": "bob", "active": False}]


def test_ingest_reports_status_and_it_shows_to_the_person(client, world):  # noqa: F811
    aid = linked(client, world)
    client.post(base(aid) + "/folders", headers=BOB, json={"folder": FOLDER})
    url = f"/v1/internal/google/drive/bob/{aid}/folders/{FOLDER}/status"
    assert client.post(url, headers=BOB, json={"state": "ok"}).status_code in (401, 403)
    r = client.post(url, headers=SVC, json={"state": "ok", "files": 12, "indexed": 9})
    assert r.status_code == 200
    f = client.get(base(aid), headers=BOB).json()["folders"][0]
    assert (f["state"], f["files"], f["indexed"]) == ("ok", 12, 9) and f["last_sync"]
    assert client.post(url, headers=SVC, json={"state": "weird"}).status_code == 422
    assert client.post(f"/v1/internal/google/drive/alice/{aid}/folders/{FOLDER}/status", headers=SVC,
                       json={"state": "ok"}).status_code == 404


# ── read only ───────────────────────────────────────────────────────────────

def test_the_module_issues_only_gets_and_names_no_write_verb():
    src = Path(gd.__file__).read_text()
    tree = ast.parse(src)
    # the HTTP client of the module is `cl` (the `router.post(...)` decorators are our own routes)
    calls = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
             and isinstance(n.func.value, ast.Name) and n.func.value.id == "cl"}
    assert calls == {"get"}, calls
    for word in ("files.create", "files.update", "/upload", "/copy", "trash", "permissions", "emptyTrash"):
        assert word not in src.replace("trashed", "")
