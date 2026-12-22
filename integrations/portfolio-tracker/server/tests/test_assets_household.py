# SPDX-License-Identifier: MPL-2.0
"""SPEC 922.3: co-owned assets in the household: counted once, only for owners who agreed, names and share-weighted values only."""
import json

import pytest
from native_fixtures import CAROL
from test_household import DAVE, ERIN, P, SCOPES, run, world
from finance_agent.view import contract as C

from finance_agent import scopes
from finance_agent.assets.store import MemoryAssets
from finance_agent.native.store import MemoryStore

HDR = {"CAROL": CAROL, "DAVE": DAVE}


@pytest.fixture
def hh(client, monkeypatch):
    from finance_agent import app as appmod
    store = run(world(MemoryStore()))
    monkeypatch.setenv("FINANCE_VIEW_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")
    monkeypatch.setenv("FINANCE_NATIVE_USERS", "*")
    monkeypatch.setenv("FINANCE_ASSETS_ENABLED", "1")
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps(SCOPES))
    appmod.app.state.native_store = store
    appmod.app.state.assets_store, appmod.app.state.assets_store_ready = MemoryAssets(), True
    yield client, store
    appmod.app.state.native_store = None
    del appmod.app.state.assets_store
    del appmod.app.state.assets_store_ready
    scopes.bind({})


def get(c, who=CAROL, status=200):
    r = c.get(P + "/assets/household", headers=who)
    assert r.status_code == status, r.text[:300]
    if status == 200:
        C.HouseholdAssets.model_validate(r.json())
    return r.json()


def write(c, who, name, args):
    r = c.post(f"{P}/assets/write", json={"operation": name, "args": args}, headers=who)
    assert r.status_code == 200, r.text
    return r


def consent(c, who, on=True):
    assert c.put(P + "/household/consent", headers=who, json={"include": on}).status_code == 200


def test_a_co_owned_asset_is_counted_once_and_only_for_the_owners_who_agreed(hh):
    c, _ = hh
    write(c, CAROL, "asset_create", {"name": "Family flat", "category": "real_estate", "currency": "EUR", "value": 200000, "value_date": "2026-10-01",
                                     "owners": [{"person": "carol", "share_percent": 60}, {"person": "dave", "share_percent": 40}], "notes": "TOP SECRET NOTE"})
    write(c, CAROL, "asset_create", {"name": "Carol private watch", "category": "watch", "currency": "EUR", "value": 3000})
    assert get(c, CAROL)["assets"] == []                                    # nobody agreed yet: the household learns nothing
    consent(c, CAROL)
    d = get(c, DAVE)
    [a] = d["assets"]
    assert a["name"] == "Family flat" and a["counted"] == 120000.0
    by = {o["person"]: o for o in a["owners"]}
    assert by["carol"]["value"] == 120000.0 and by["dave"] == {"person": "dave", "share_percent": None, "shared": False, "value": None}
    consent(c, DAVE)
    [a] = get(c, CAROL)["assets"]
    assert a["counted"] == 200000.0 and all(o["shared"] for o in a["owners"])           # 60% + 40%: once
    blob = json.dumps(get(c, DAVE))
    assert "private watch" not in blob and "SECRET" not in blob                      # a personal asset, a note: never in the household


def test_the_all_rule_counts_it_only_when_every_owner_agreed(hh, monkeypatch):
    c, _ = hh
    monkeypatch.setenv("FINANCE_ASSETS_HOUSEHOLD_RULE", "all")
    write(c, CAROL, "asset_create", {"name": "Family flat", "category": "real_estate", "currency": "EUR", "value": 100000,
                                     "owners": [{"person": "carol", "share_percent": 50}, {"person": "dave", "share_percent": 50}]})
    consent(c, CAROL)
    [a] = get(c, CAROL)["assets"]
    assert a["counted"] is None and a["owners"][0]["value"] is None
    consent(c, DAVE)
    assert get(c, CAROL)["assets"][0]["counted"] == 100000.0


def test_flag_off_the_household_body_is_what_it_was_and_the_new_route_is_404(hh, monkeypatch):
    c, _ = hh
    consent(c, CAROL)
    monkeypatch.delenv("FINANCE_ASSETS_ENABLED")
    assert "assets" not in c.get(P + "/household", headers=CAROL).json()
    assert get(c, CAROL, 404)["detail"].startswith("assets are off")
    monkeypatch.setenv("FINANCE_ASSETS_ENABLED", "1")
    assert "assets" not in c.get(P + "/household", headers=CAROL).json()           # not even with the flag on: the §917 body never changes
    assert get(c, ERIN, 404)
