# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC 807 H1: temporal/entity recall and the derived `network` label. Synthetic data only."""
from __future__ import annotations

import pytest

from conftest import CALLERS, patch_server, srv  # noqa: F401  (importing conftest wires the mem0api package)
from mem0api import ask, ask_recall as rc

LAYERS = ("memory", "journal", "coding_session", "document", "knowledge", "task", "crm", "finance", "graph", "calendar")


def _layers():
    return {k: [] for k in LAYERS}


def _m(i, text, day, layer="memory", valid_from=None, **meta):
    m = dict(meta)
    if valid_from:
        m["valid_from"] = valid_from
    return {"layer": layer, "id": i, "user_id": "u", "text": text, "score": 0.9, "date": day, "meta": m}


def test_window_and_parse():
    assert rc.parse_day("2026-03-04T10:00:00Z") == "2026-03-04"
    assert rc.parse_day("yesterday") is None
    assert rc.window(None, None) is None
    assert rc.window("2026-03-01", None) == ("0000-01-01", "2026-03-01")
    assert rc.window(None, ["2026-01-01", ""]) == ("2026-01-01", "9999-12-31")
    assert rc.window("2026-02-01", ["2026-01-01", "2026-03-01"]) == ("2026-01-01", "2026-02-01")


def test_filter_window_keeps_other_layers_and_drops_undated():
    ly = _layers()
    ly["memory"] = [_m("a", "x", "2026-01-10"), _m("b", "y", "2026-06-10"), _m("c", "z", "")]
    ly["journal"] = [_m("j", "w", "2026-01-20", layer="journal")]
    ly["document"] = [{"layer": "document", "id": "d", "user_id": "u", "text": "t", "score": 1, "date": "", "meta": {}}]
    assert rc.filter_window(ly, ("2026-01-01", "2026-02-01")) == 2
    assert [i["id"] for i in ly["memory"]] == ["a"] and [i["id"] for i in ly["journal"]] == ["j"]
    assert len(ly["document"]) == 1


def test_valid_from_beats_the_stored_date():
    it = _m("a", "x", "2026-06-10", valid_from="2025-01-02")
    assert rc.item_day(it) == "2025-01-02"


def test_as_of_prefers_the_fact_in_force_at_that_day():
    ly = _layers()
    old = _m("old", "the flat rent is 800", "2025-01-01", valid_from="2025-01-01")
    new = _m("new", "the flat rent is 900", "2026-01-01", valid_from="2026-01-01")
    ly["memory"] = [old, new]            # semantic order puts the older one first
    win = rc.window("2026-06-01", None)
    rc.filter_window(ly, win)
    assert rc.fuse(ly, as_of="2026-06-01") is True
    assert [i["id"] for i in ly["memory"]] == ["new", "old"]
    ly2 = _layers()
    ly2["memory"] = [dict(old), dict(new)]
    rc.filter_window(ly2, rc.window("2025-06-01", None))
    assert [i["id"] for i in ly2["memory"]] == ["old"]      # the newer fact did not exist yet


def test_entity_boosts_without_hiding():
    ly = _layers()
    ly["memory"] = [_m("a", "bought bread", "2026-01-01"), _m("b", "Maria Rossi likes tea", "2026-01-02"),
                    _m("c", "the park near Lucia's school", "2026-01-03")]
    direct, near = rc.entity_terms("maria", {"Maria": "Maria Rossi"}, ["Lucia"])
    assert "maria rossi" in direct and "lucia" in near
    rc.fuse(ly, direct, near)
    assert [i["id"] for i in ly["memory"]] == ["b", "c", "a"]   # named first, neighbour second, rest kept
    assert ly["memory"][0]["_norm"] == 1.0 and all("_norm" in i for i in ly["memory"])


def test_no_parameters_changes_nothing():
    ly = _layers()
    ly["memory"] = [_m("a", "x", "2026-01-01"), _m("b", "y", "2026-01-02")]
    assert rc.fuse(ly) is False and "_norm" not in ly["memory"][0]


def test_network_label():
    n = rc.network_of
    assert n({"layer": "memory", "meta": {}}) == "world"
    assert n({"layer": "journal", "meta": {}}) == "experience"
    assert n({"layer": "coding_session", "meta": {}}) == "experience"
    assert n({"layer": "memory", "meta": {"kind": "belief"}}) == "belief"
    assert n({"layer": "knowledge", "meta": {"kind": "entity"}}) == "entity"
    assert n({"layer": "graph", "meta": {}}) == "entity"
    assert n({"layer": "task", "meta": {}}) is None


@pytest.fixture
def stub_ask(monkeypatch):
    async def fan_out(query, user, users, layers, timings):
        layers["memory"] += [_m("old", "rent is 800", "2025-01-01", valid_from="2025-01-01"),
                             _m("new", "rent is 900", "2026-01-01", valid_from="2026-01-01")]
        layers["journal"] += [_m("j", "walked", "2026-02-02", layer="journal")]
        return None

    async def noop(*a, **k):
        return None
    patch_server(monkeypatch, "_fan_out", fan_out)
    patch_server(monkeypatch, "_collect_graph", noop)
    patch_server(monkeypatch, "_rerank_memories", noop)
    patch_server(monkeypatch, "_neighbour_names", lambda e, u: [])


def test_route_default_is_unchanged_plus_network(client, stub_ask):
    r = client.post("/v1/ask", headers=CALLERS["oidc-alice"], json={"query": "rent", "user_id": "alice"})
    assert r.status_code == 200, r.text[:300]
    body = r.json()
    assert "recall" not in body
    nets = {i["id"]: i.get("network") for i in body["results"]}
    assert nets == {"old": "world", "new": "world", "j": "experience"}


def test_route_as_of_and_between(client, stub_ask):
    r = client.post("/v1/ask", headers=CALLERS["oidc-alice"],
                    json={"query": "rent", "user_id": "alice", "as_of": "2025-06-01"})
    body = r.json()
    assert [i["id"] for i in body["results"]] == ["old"] and body["recall"]["as_of"] == "2025-06-01"
    r = client.post("/v1/ask", headers=CALLERS["oidc-alice"],
                    json={"query": "rent", "user_id": "alice", "between": ["2026-02-01", "2026-03-01"]})
    assert [i["id"] for i in r.json()["results"]] == ["j"]


def test_route_rejects_a_bad_date(client, stub_ask):
    for bad in ({"as_of": "tomorrow"}, {"between": ["2026-01-01"]}, {"between": ["x", "2026-01-01"]}):
        r = client.post("/v1/ask", headers=CALLERS["oidc-alice"], json={"query": "q", "user_id": "alice", **bad})
        assert r.status_code == 422, bad
