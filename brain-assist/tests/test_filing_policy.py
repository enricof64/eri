# SPDX-License-Identifier: MPL-2.0
"""The filing policy of a Files space and the person's filing settings (SPEC §999.2): the schema (strict, versioned, fails closed), the
routes (person-only, owner-only, two writers, off by default), the audit without content. The Files server is a fake with real
`If-Match` / `If-None-Match` semantics; every name is invented."""
import copy
import json

import pytest

from assist import files_session
from assist.files_port import FilesError
from assist.filing import policy as P, routes as R, store as S
from assist.mailclient import filing as MF
from conftest import bearer

A, B, W = bearer("sbmcp_alice"), bearer("sbmcp_bob"), bearer("sbmcp_agent")
UID_HOUSE, UID_BILLS = "1b2d0c11-aaaa-bbbb-cccc-000000000001", "1b2d0c11-aaaa-bbbb-cccc-000000000002"


def good():
    return {"schema": 1, "version": 1, "space_label": "Houses", "locale": "en",
            "roles": {"inbox": {"name": "To sort", "uid": "6f1c0000-0000-0000-0000-000000000001"}, "archive": {"name": "Archive"}},
            "taxonomy": [{"name": "Elm Street", "uid": UID_HOUSE, "role": "per_key", "key": "house:elm-street", "about": "the flat in Elm Street",
                          "children": [{"name": "Bills", "uid": UID_BILLS, "role": "bucket", "about": "electricity, gas, water"},
                                       {"name": "Works", "role": "bucket", "sensitive": "legal", "nobrain": False}]},
                         {"name": "{house}", "role": "per_key_template", "create": "ask"}],
            "rules": [{"id": "r_9f2", "when": {"sender_domain": ["energy.example.org"], "doc_type": ["invoice", "bill"]},
                       "then": {"folder": f"{UID_HOUSE}/Bills"}, "origin": "person", "approved_by": "alice", "since": "2026-12-24"}],
            "sensitive_ok": ["finance"], "filers": ["alice", "bob"]}


# ── the schema ──────────────────────────────────────────────────────────────

def test_a_valid_policy_is_normalised_and_idempotent():
    p = P.validate(good())
    assert P.validate(p) == p
    assert p["naming"]["max_depth"] == 3 and p["naming"]["rename"] == "weekly" and p["archive_rotation"] == []   # no rotation until asked
    assert P.parse(P.dump(p)) == p
    assert P.dump(p) == P.dump(copy.deepcopy(p)), "canonical bytes: a no-op save is a no-op"


def mut(f):
    d = good()
    f(d)
    return d


@pytest.mark.parametrize("bad,code", [
    (mut(lambda d: d.update(extra=1)), "policy.unknown_key"),
    (mut(lambda d: d["taxonomy"][0].update(colour="red")), "policy.unknown_key"),
    (mut(lambda d: d.update(schema=2)), "policy.schema"),
    (mut(lambda d: d.pop("roles")), "policy.missing_key"),
    (mut(lambda d: d["roles"].pop("archive")), "policy.missing_key"),                    # every space has both
    (mut(lambda d: d["taxonomy"][0]["children"][0].update(children=[{"name": "Deep", "children": [{"name": "Deeper"}]}])), "policy.too_deep"),
    (mut(lambda d: d.update(naming={"max_depth": 4})), "policy.bad_depth"),
    (mut(lambda d: d["taxonomy"][0].update(name="a/b")), "policy.bad_name"),
    (mut(lambda d: d["taxonomy"][0].update(name="..")), "policy.bad_name"),
    (mut(lambda d: d["taxonomy"][0].update(name=".eri-filing.json")), "policy.bad_name"),
    (mut(lambda d: d["taxonomy"][0].update(about="x" * 201)), "policy.bad_text"),
    (mut(lambda d: d["taxonomy"][0].update(uid="not a uid")), "policy.bad_uid"),
    (mut(lambda d: d["taxonomy"][0].update(role="per_key", key=None)), "policy.bad_key"),
    (mut(lambda d: d["taxonomy"][1].update(create="auto")), "policy.bad_value"),
    (mut(lambda d: d["rules"][0]["when"].update(filename_glob="(a+)+$")), "policy.bad_glob"),          # a glob, not a regex
    (mut(lambda d: d["rules"][0]["when"].update(pigs=["x"])), "policy.unknown_key"),
    (mut(lambda d: d["rules"][0].update(when={})), "policy.empty_when"),
    (mut(lambda d: d["rules"][0].update(then={})), "policy.empty_then"),
    (mut(lambda d: d["rules"][0].update(origin="learned", approved_by=None)), "policy.bad_person"),
    (mut(lambda d: (d["rules"][0].update(origin="learned"), d["rules"][0].pop("approved_by"))), "policy.unapproved_rule"),
    (mut(lambda d: d["rules"].append(copy.deepcopy(d["rules"][0]))), "policy.duplicate_id"),
    (mut(lambda d: d.update(sensitive_ok=["legal"])), "policy.legal_always_warns"),                    # legal always warns
    (mut(lambda d: d.update(sensitive_ok=["gossip"])), "policy.bad_value"),
    (mut(lambda d: d["taxonomy"][0]["children"][0].update(uid=UID_HOUSE)), "policy.duplicate_uid"),
    (mut(lambda d: d.update(filers="alice")), "policy.bad_list"),
    (mut(lambda d: d.update(archive_rotation=[{"from": "Bills", "older_than_months": 0, "to": "archive"}])), "policy.bad_number"),
    (mut(lambda d: d.update(archive_rotation=[{"from": "Bills", "older_than_months": 24, "to": "other"}])), "policy.bad_value"),   # never across spaces
    ([], "policy.not_object"),
])
def test_every_invalid_shape_is_refused_with_a_code_and_a_path_not_a_value(bad, code):
    with pytest.raises(P.PolicyError) as e:
        P.validate(bad)
    assert e.value.code == code, (e.value.code, e.value.path)
    assert "Elm Street" not in str(e.value) and "energy.example.org" not in str(e.value)


def test_a_corrupt_file_fails_closed():
    for data in (b"", b"{not json", b"\xff\xfe", b"[]", b'{"schema": 1}', b"x" * (P.MAX_BYTES + 1)):
        with pytest.raises(P.PolicyError):
            P.parse(data)


def test_a_role_is_found_by_uid_after_a_rename_in_files():
    p = P.validate(good())
    assert P.role_uid(p, "inbox") == "6f1c0000-0000-0000-0000-000000000001" and P.role_uid(p, "archive") is None   # planned until it exists
    live = {"6f1c0000-0000-0000-0000-000000000001": "Da sistemare", UID_HOUSE: "Elm St (flat)", UID_BILLS: "Bollette"}
    q, gone = P.refresh_names(p, live)
    assert q["roles"]["inbox"]["name"] == "Da sistemare" and q["taxonomy"][0]["name"] == "Elm St (flat)" and q["taxonomy"][0]["children"][0]["name"] == "Bollette"
    assert gone == [] and p["taxonomy"][0]["name"] == "Elm Street", "the input is not changed"
    q2, gone2 = P.refresh_names(p, {UID_HOUSE: "Elm Street"})                              # a folder deleted in Files: drift, not a crash
    assert gone2 == ["6f1c0000-0000-0000-0000-000000000001", UID_BILLS]
    assert P.find(p, UID_BILLS)[0] == ("Elm Street", "Bills")
    assert P.rules_in_words(p)[0]["then"] == "Houses / Elm Street / Bills"


def test_the_names_of_the_roles_are_locale_defaults():
    assert P.default("Casa", "it")["roles"]["inbox"]["name"] == "Da sistemare" and P.default("Home", "en")["roles"]["archive"]["name"] == "Archive"


# ── the routes ──────────────────────────────────────────────────────────────

class FakeFiles:
    """Spaces, a root listing and ONE policy file with a revision: `If-Match` / create-only like the real server."""

    def __init__(self):
        self.spaces_ = [{"name": "houses", "kind": "personal", "scope": "alice", "writable": True, "manage": True, "role": "owner", "root": "root-h"},
                        {"name": "family", "kind": "shared", "scope": "family", "writable": True, "manage": False, "role": "write", "root": "root-f"}]
        self.dirs = {"root-h": [(UID_HOUSE, "Elm St (flat)"), ("6f1c0000-0000-0000-0000-000000000001", "Da sistemare")], UID_HOUSE: [(UID_BILLS, "Bollette")], UID_BILLS: []}
        self.file = {}        # space -> (bytes, rev)
        self.rev = 0
        self.log = []

    async def spaces(self):
        return self.spaces_

    async def children(self, space, parent, after=None):
        items = [{"id": u, "name": n, "is_dir": True} for u, n in self.dirs.get(parent, [])]
        if parent == "root-h":
            items.append({"id": "f1", "name": ".eri-filing.json", "is_dir": False})
        return {"items": items, "next": None}

    async def get(self, space, folder, name):
        self.log.append(("get", space, folder, name))
        return self.file.get(space)

    async def put(self, space, folder, name, data, op_id, if_match=None):
        self.log.append(("put", space, folder, name, if_match))
        cur = self.file.get(space)
        if (if_match is None and cur is not None) or (if_match is not None and (cur is None or cur[1] != if_match)):
            raise FilesError("files_conflict")
        self.rev += 1
        self.file[space] = (data, f"{self.rev}-abcd")
        return {}


@pytest.fixture
def world(fake, tmp_path, monkeypatch):
    fake.users = [{"user_id": "alice", "display_name": "Alice", "kind": "human", "is_admin": True, "memberships": []},
                  {"user_id": "bob", "display_name": "Bob", "kind": "human", "memberships": []}]
    fake.add_token("sbmcp_alice", "alice", ["alice"], name="app-alice-phone")
    fake.add_token("sbmcp_bob", "bob", ["bob"], name="app-bob-phone")
    fake.add_token("sbmcp_agent", "alice", ["alice"], name="pi-agent")
    monkeypatch.setenv("FILING_SETTINGS_STORE", str(tmp_path / "filing.json"))
    monkeypatch.setenv("FILING_MODE", "propose")
    monkeypatch.setenv("FILING_FILES_URL", "http://files.example:8795")
    ff = FakeFiles()
    monkeypatch.setattr(R, "port_factory", lambda person, token: ff)
    monkeypatch.setattr(files_session, "mint", lambda p, tok, now: {"token": "session-jwt-not-real"})
    return ff


def test_everything_is_off_by_default(client, world, monkeypatch):
    monkeypatch.delenv("FILING_MODE")
    assert client.get("/v1/app/settings/filing", headers=A).status_code == 409
    assert client.get("/v1/app/settings/filing", headers=A).json()["error"]["code"] == "filing.off"
    assert client.get("/v1/filing/policy/houses", headers=A).json()["error"]["code"] == "filing.off"
    assert world.log == []


def test_the_settings_start_at_the_decided_defaults(client, world):
    v = client.get("/v1/app/settings/filing", headers=A).json()
    s = v["settings"]
    assert s["enabled"] is False and s["thresholds"] == {"auto": 0.92, "propose": 0.55} and s["modes"]["default"] == "ask"
    assert s["digest"] == {"time": "18:30", "channel": "push", "max_cards_per_day": 3}
    assert s["weekly_session"]["day"] == "sun" and s["rename"] == "weekly" and v["gate"]["passed"] is False


def test_a_person_changes_their_settings_and_the_audit_has_no_content(client, world):
    body = {"enabled": True, "spaces": {"houses": {"allow": True}}, "digest": {"time": "19:00"},
            "cross_space_router": [{"when": {"doc_type": ["payslip"]}, "then": {"space": "work", "per_key": "employer"}}]}
    r = client.put("/v1/app/settings/filing", json=body, headers=A)
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["settings"]["enabled"] is True and v["settings"]["digest"]["time"] == "19:00" and v["settings"]["digest"]["max_cards_per_day"] == 3
    audit = v["audit"][-1]
    assert audit["fields"] == ["cross_space_router", "digest", "enabled", "spaces"]
    assert "payslip" not in json.dumps(v["audit"]) and "employer" not in json.dumps(v["audit"]) and "houses" not in json.dumps(v["audit"])
    assert client.get("/v1/app/settings/filing", headers=B).json()["settings"]["enabled"] is False        # another person: untouched


@pytest.mark.parametrize("body,status,code", [
    ({"nope": 1}, 422, "filing.unknown"),
    ({"enabled": "yes"}, 422, "filing.invalid"),
    ({"thresholds": {"auto": 0.3}}, 422, "filing.thresholds"),
    ({"thresholds": {"auto": 0.9, "propose": 0.95}}, 422, "filing.thresholds"),
    ({"digest": {"channel": "whatsapp"}}, 422, "filing.invalid"),                          # push only
    ({"digest": {"max_cards_per_day": 50}}, 422, "filing.invalid"),
    ({"weekly_session": {"day": "someday"}}, 422, "filing.invalid"),
    ({"rename": "always"}, 422, "filing.invalid"),
    ({"modes": {"default": "auto"}}, 422, "filing.default_mode"),
    ({"modes": {"by_space_source": {"houses:inbox": "auto"}}}, 409, "filing.gate_not_passed"),   # any space, but only after the gate
    ({"modes": {"by_space_source": {"houses:inbox": "silent"}}}, 409, "filing.gate_not_passed"),
    ({"modes": {"by_space_source": {"houses:telepathy": "ask"}}}, 422, "filing.invalid"),
    ({"cross_space_router": [{"when": {"doc_type": ["x"]}, "then": {"space": "../etc"}}]}, 422, "filing.invalid"),
])
def test_what_the_settings_refuse(client, world, body, status, code):
    r = client.put("/v1/app/settings/filing", json=body, headers=A)
    assert r.status_code == status and r.json()["error"]["code"] == code, r.text
    assert client.get("/v1/app/settings/filing", headers=A).json()["audit"] == []


def test_only_the_persons_own_client_changes_anything(client, world):
    assert client.get("/v1/app/settings/filing", headers=W).status_code == 403                 # an agent's token is not the person
    assert client.put("/v1/app/settings/filing", json={"enabled": True}, headers=W).status_code == 403
    assert client.put("/v1/filing/policy/houses", json={"policy": good(), "etag": None}, headers=W).status_code == 403


def test_a_stored_record_that_cannot_be_read_is_an_error_never_the_defaults(client, world, tmp_path):
    (tmp_path / "filing.json").write_text("{broken")
    assert client.get("/v1/app/settings/filing", headers=A).json()["error"]["code"] == "filing.unavailable"
    assert client.put("/v1/app/settings/filing", json={"enabled": True}, headers=A).status_code == 503
    assert (tmp_path / "filing.json").read_text() == "{broken", "nothing was replaced"


def test_a_missing_policy_is_offered_as_a_default_and_created_create_only(client, world):
    v = client.get("/v1/filing/policy/houses", headers=A).json()
    assert v["state"] == "missing" and v["etag"] is None and v["space"]["owner"] is True
    assert v["policy"]["roles"]["inbox"]["name"] == "To sort" and v["policy"]["filers"] == ["alice"]
    r = client.put("/v1/filing/policy/houses", json={"policy": v["policy"], "etag": None}, headers=A)
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "ok" and r.json()["etag"] and r.json()["policy"]["version"] == 1
    assert world.log[-2][:4] == ("put", "houses", "", ".eri-filing.json") and world.log[-2][4] is None


def test_the_version_counts_up_on_every_write_and_the_client_cannot_rewind_it(client, world):
    p = good()
    v1 = client.put("/v1/filing/policy/houses", json={"policy": p}, headers=A).json()
    p["version"] = 99
    p["space_label"] = "Houses and flats"
    v2 = client.put("/v1/filing/policy/houses", json={"policy": p, "etag": v1["etag"]}, headers=A).json()
    assert v1["policy"]["version"] == 1 and v2["policy"]["version"] == 2 and v2["policy"]["space_label"] == "Houses and flats"
    got = client.get("/v1/filing/policy/houses", headers=A).json()
    assert got["state"] == "ok" and got["etag"] == v2["etag"]
    assert got["rules"] == [{"id": "r_9f2", "when": "doc type invoice, bill and sender domain energy.example.org", "then": "Houses and flats / Elm St (flat) / Bills", "origin": "person"}]
    assert got["drift"] == []


def test_two_writers_one_wins_and_the_other_gets_a_409_and_re_reads(client, world):
    v = client.put("/v1/filing/policy/houses", json={"policy": good()}, headers=A).json()
    mine, theirs = good(), good()
    mine["space_label"], theirs["space_label"] = "Mine", "Theirs"
    assert client.put("/v1/filing/policy/houses", json={"policy": theirs, "etag": v["etag"]}, headers=A).status_code == 200
    r = client.put("/v1/filing/policy/houses", json={"policy": mine, "etag": v["etag"]}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "filing.policy_conflict"
    assert client.put("/v1/filing/policy/houses", json={"policy": mine}, headers=A).status_code == 409        # «create» over an existing file
    assert P.parse(world.file["houses"][0])["space_label"] == "Theirs"


def test_a_lost_race_at_the_server_is_also_a_409(client, world, monkeypatch):
    v = client.put("/v1/filing/policy/houses", json={"policy": good()}, headers=A).json()
    orig = world.put

    async def racing(space, folder, name, data, op_id, if_match=None):
        world.file[space] = (b"{}", "9-other")                   # somebody wrote between our read and our write
        return await orig(space, folder, name, data, op_id, if_match)
    monkeypatch.setattr(world, "put", racing)
    r = client.put("/v1/filing/policy/houses", json={"policy": good(), "etag": v["etag"]}, headers=A)
    assert r.status_code == 409 and r.json()["error"]["code"] == "filing.policy_conflict"


def test_only_the_space_owner_changes_the_policy(client, world):
    r = client.put("/v1/filing/policy/family", json={"policy": good()}, headers=A)
    assert r.status_code == 403 and r.json()["error"]["code"] == "filing.owner_only"           # a write member is not enough
    assert "family" not in world.file
    assert client.get("/v1/filing/policy/family", headers=A).json()["space"]["owner"] is False   # but may read it
    assert client.put("/v1/filing/policy/nowhere", json={"policy": good()}, headers=A).status_code == 404


def test_an_invalid_policy_is_not_written_and_says_which_field(client, world):
    bad = good()
    bad["taxonomy"][0]["children"][0]["children"] = [{"name": "Deep", "children": [{"name": "Deeper"}]}]
    r = client.put("/v1/filing/policy/houses", json={"policy": bad}, headers=A)
    assert r.status_code == 422 and r.json()["error"]["code"] == "policy.too_deep"
    assert "Elm Street" not in r.text and "houses" not in world.file


def test_a_corrupt_file_in_the_space_fails_closed_and_the_owner_can_replace_it(client, world):
    world.file["houses"] = (b'{"schema": 1, "oops": true}', "5-bad")
    v = client.get("/v1/filing/policy/houses", headers=A).json()
    assert v["state"] == "invalid" and v["policy"] is None and v["error"] == {"code": "policy.unknown_key", "path": "oops"}
    assert v["rules"] == [], "no policy: the filer does nothing here, it does not fall back to «no rules»"
    r = client.put("/v1/filing/policy/houses", json={"policy": good(), "etag": v["etag"]}, headers=A)
    assert r.status_code == 200 and r.json()["state"] == "ok"


def test_names_follow_a_rename_in_files_and_a_vanished_folder_is_reported_as_drift(client, world):
    client.put("/v1/filing/policy/houses", json={"policy": good()}, headers=A)
    v = client.get("/v1/filing/policy/houses", headers=A).json()
    assert v["policy"]["taxonomy"][0]["name"] == "Elm St (flat)" and v["policy"]["taxonomy"][0]["children"][0]["name"] == "Bollette"
    assert v["policy"]["roles"]["inbox"]["name"] == "Da sistemare" and v["drift"] == []
    world.dirs[UID_HOUSE] = []                                   # Bills deleted in Files
    assert client.get("/v1/filing/policy/houses", headers=A).json()["drift"] == [UID_BILLS]


def test_the_hidden_file_is_never_in_the_listing_the_filer_walks(client, world):
    import asyncio
    world.spaces_[0]["writable"] = True
    tree = asyncio.run(MF.load_tree("alice", world, force=True))
    assert not any(".eri-" in "/".join(f.path) for f in tree.folders)
    assert all(not it["name"].startswith(".eri-") for it in asyncio.run(world.children("houses", "root-h"))["items"] if it["is_dir"])


def test_hints_written_for_the_mail_filer_are_offered_once_as_about_proposals(client, world, monkeypatch):
    monkeypatch.setattr(MF, "load_prefs", lambda person: {"hints": {"d-ins": {"text": "home insurance papers", "off": False}, "d-x": {"text": ""}}, "rules": []})
    v = client.get("/v1/app/settings/filing", headers=A).json()
    assert v["legacy_hints"] == [{"uid": "d-ins", "text": "home insurance papers"}]
    assert client.get("/v1/filing/policy/houses", headers=A).json()["state"] == "missing", "nothing was copied silently"


def test_the_settings_store_is_private(client, world, tmp_path):
    client.put("/v1/app/settings/filing", json={"enabled": True}, headers=A)
    import os
    assert oct(os.stat(tmp_path / "filing.json").st_mode & 0o777) == "0o600"
