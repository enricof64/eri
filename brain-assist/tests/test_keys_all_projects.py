# SPDX-License-Identifier: AGPL-3.0-only
"""«Usa in tutti i progetti» (SPEC §73.9): an administrator extends a Personal key to every project, work spaces
included, for the key owner's own turns. Fictional people only: `erin` (administrator, owns the key), `bob` (member of
the work space). No real key, no network."""
from assist import brain, model_registry, paid_models  # noqa: F401
from test_byok_models import BOB, WS, work  # noqa: F401  (fixture)
from test_code import code_env  # noqa: F401  (fixture)
from test_code_p3 import KEY, WEB, _add_model, _add_provider, paid_env  # noqa: F401  (fixture)
from test_shared_keys import _chat_ids, _share, team  # noqa: F401  (fixture)

ERIN_WS = {**WEB, "X-Brain-Space": WS}
BOB_WS = {**BOB, "X-Brain-Space": WS}


def _key(client):
    pid = _add_provider(client).json()["id"]
    assert _add_model(client, pid).status_code == 200
    return pid, f"{pid}/claude-test-1"


def _flag(client, pid, on, headers=WEB):
    return client.put(f"/v1/models/paid/providers/{pid}/all-projects", headers=headers, json={"enabled": on})


def test_flag_off_keeps_the_old_rule(client, team, work):  # noqa: F811
    pid, mid = _key(client)
    assert mid not in _chat_ids(client, ERIN_WS)
    r = client.get("/v1/models/registry?use=chat", headers=ERIN_WS).json()
    assert r["space_scoped"] is True
    assert mid in _chat_ids(client, WEB)


def test_flag_on_offers_the_key_in_a_work_space_to_its_owner_only(client, team, work):  # noqa: F811
    pid, mid = _key(client)
    r = _flag(client, pid, True)
    assert r.status_code == 200 and r.json()["all_projects"] is True
    row = _chat_ids(client, ERIN_WS)[mid]
    assert row["key"] == "own" and row["cloud"] is True
    # the picker note is not true any more
    assert client.get("/v1/models/registry?use=chat", headers=ERIN_WS).json()["space_scoped"] is False
    # a member of the space is not given the key (not shared by §200), nor is it in Personal for Bob
    assert mid not in _chat_ids(client, BOB_WS)
    assert model_registry.chat_model_ok("erin", mid, "w-7k2m9q4z") is True
    assert model_registry.chat_model_ok("bob", mid, "w-7k2m9q4z") is False
    # switching it off restores the old behaviour at once
    assert _flag(client, pid, False).json()["all_projects"] is False
    assert mid not in _chat_ids(client, ERIN_WS)
    assert client.get("/v1/models/registry?use=chat", headers=ERIN_WS).json()["space_scoped"] is True


def test_extending_does_not_share_with_members_even_when_shared_elsewhere(client, team, work):  # noqa: F811
    pid, mid = _key(client)
    _flag(client, pid, True)
    _share(client, pid, ["bob"])                      # §200: Bob uses it in Personal ...
    m = model_registry.load().models[mid]
    assert model_registry.may_use(m, "bob", "bob") is True
    assert model_registry.may_use(m, "bob", "w-7k2m9q4z") is False       # ... never in a work space (the flag is erin's)
    assert model_registry.may_use(m, "erin", "w-7k2m9q4z") is True


def test_only_an_administrator_sets_it_and_not_from_a_space(client, team, work):  # noqa: F811
    pid, mid = _key(client)
    r = _flag(client, pid, True, BOB)
    assert r.status_code in (403, 404)
    assert _flag(client, pid, True, BOB_WS).status_code == 403
    assert client.put("/v1/models/paid/all-projects", headers=BOB, json={"enabled": True}).status_code in (403, 404)
    # an administrator inside the space cannot flip a personal key either
    assert _flag(client, pid, True, ERIN_WS).status_code == 403
    assert mid not in _chat_ids(client, ERIN_WS)


def test_a_space_key_cannot_be_extended(client, team, work):  # noqa: F811
    r = client.post("/v1/models/paid/providers", headers=ERIN_WS, json={
        "kind": "anthropic", "api_key": KEY, "monthly_budget": 5})
    assert r.status_code == 200, r.text
    assert _flag(client, r.json()["id"], True, ERIN_WS).status_code == 403    # not from inside a space


def test_bulk_extends_every_personal_key_and_the_note_goes(client, team, work):  # noqa: F811
    p1, m1 = _key(client)
    p2, m2 = _key(client)
    r = client.put("/v1/models/paid/all-projects", headers=WEB, json={"enabled": True})
    assert r.status_code == 200 and all(x["all_projects"] for x in r.json()["providers"])
    ids = set(_chat_ids(client, ERIN_WS))
    assert {m1, m2} <= ids
    assert client.get("/v1/models/registry?use=chat", headers=ERIN_WS).json()["space_scoped"] is False
    # one key withdrawn: the other still shows, and the note applies again (a personal key is out)
    _flag(client, p1, False)
    assert set(_chat_ids(client, ERIN_WS)) == {m2}
    assert client.get("/v1/models/registry?use=chat", headers=ERIN_WS).json()["space_scoped"] is True
    assert client.put("/v1/models/paid/all-projects", headers=WEB, json={"enabled": False}).status_code == 200
    assert not (set(_chat_ids(client, ERIN_WS)) & {m1, m2})


def test_budget_and_confirmation_stay_on_the_owner(client, team, work):  # noqa: F811
    pid, mid = _key(client)
    _flag(client, pid, True)
    row = _chat_ids(client, ERIN_WS)[mid]
    assert row["paid"] is True and row["cost_note"]                   # the paid confirmation still has what it needs
    # the budget check is the key's, whoever's project the turn runs in
    paid_models.ensure_budget(mid, "erin")


# ── SPEC §53.11: a project nobody else reads needs no switch ─────────────────

def test_solo_project_serves_the_owners_own_key_without_the_switch(client, team, work, monkeypatch):  # noqa: F811
    from assist import spaces
    pid, mid = _key(client)
    m = model_registry.load().models[mid]
    sc = "w-7k2m9q4z"
    assert model_registry.may_use(m, "erin", sc) is False                  # off, nothing learnt
    spaces._scope_solo[sc] = True
    assert model_registry.may_use(m, "erin", sc) is False                  # learnt, but the flag is off
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "read")
    assert model_registry.may_use(m, "erin", sc) is True                   # the owner's own turn
    assert model_registry.may_use(m, "bob", sc) is False                   # a member is never given the key
    spaces._scope_solo[sc] = False                                          # somebody was invited
    assert model_registry.may_use(m, "erin", sc) is False
    spaces.reset_cache()
    assert spaces.scope_is_solo(sc) is False                                # unknown = not solo


def test_scope_solo_is_learnt_from_the_principal_and_fails_closed(monkeypatch):
    from assist import spaces
    from assist.auth import Principal
    monkeypatch.setenv("SPACE_PERSONAL_TOOLS", "read")
    sc = "w-7k2m9q4z"

    def build(**extra):
        spaces.reset_cache()
        base = Principal(user_id="erin", scopes=("erin",), token_name="t", declared_scope="erin")
        spaces.space_principal(base, {
            "personal": False, "role": "owner", "project_scope": extra.pop("scope", "all"), "projects": [],
            "project_ids": ["pr_1"], "space": {"id": "ws_01JABCDEFGHJKMNPQRSTVWXYZ0", "kind": "work", "scope_id": sc,
                                               "agent_scope": sc + "-agents", "name": "Orto", "instructions": "",
                                               "status": "active"}, "readable": [sc], "writable": [sc], **extra})
        return spaces.scope_is_solo(sc)
    assert build(shared=False) is True
    assert build(shared=True) is False
    assert build() is False                                    # an older mem0-api: unknown = shared
    assert build(shared=False, scope="selected") is False      # a project-scoped member
