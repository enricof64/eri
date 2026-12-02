# SPDX-License-Identifier: AGPL-3.0-only
"""Interactions: curated rules, brand names, openFDA (mocked, cached)."""
import asyncio
import json

import httpx

from health_agent import interazioni as I


def test_brands_resolve_to_ingredients():
    assert I.risolvi("Tachipirina 1000").key == "paracetamolo"
    assert I.risolvi("Doliprane").key == "paracetamolo"
    assert I.risolvi("Eutirox 75 mcg").key == "levotiroxina"
    assert I.risolvi("Vitamina D3 2000 UI").key == "vitamina_d"
    assert I.risolvi("Omega 3").key == "omega3"
    assert I.risolvi("Cardioaspirina").key == "aspirina"
    assert I.risolvi("boh") is None


def test_known_pairs():
    res, avvisi, unk = I.controlla(["Coumadin", "Moment", "iperico", "Eutirox", "calcio", "biotina", "xyz"])
    pairs = {(e.a, e.b, e.gravita) for e in res}
    assert any({"Coumadin", "Moment"} == {a, b} and g == "alta" for a, b, g in pairs)
    assert any({"Coumadin", "iperico"} == {a, b} and g == "alta" for a, b, g in pairs)
    assert any({"Eutirox", "calcio"} == {a, b} for a, b, _ in pairs)
    assert res[0].gravita == "alta"
    assert any("Biotina" in a for a in avvisi) and unk == ["xyz"]


def test_no_false_pairs():
    res, _, _ = I.controlla(["vitamina D", "magnesio", "omega 3"])
    assert res == []
    res, _, _ = I.controlla(["ibuprofene"])
    assert res == []


def test_openfda_mocked_and_cached(tmp_path, monkeypatch):
    monkeypatch.setenv("HEALTH_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("HEALTH_OPENFDA", "on")
    calls = []

    def h(req):
        calls.append(str(req.url))
        return httpx.Response(200, json={"results": [{"drug_interactions": [
            "7 DRUG INTERACTIONS. Botanical products such as St. John's wort may decrease the effect. "
            "Fish oil may increase bleeding."]}]})
    I.TRANSPORT = httpx.MockTransport(h)
    try:
        t = asyncio.run(I.label_interactions("warfarin"))
        t2 = asyncio.run(I.label_interactions("warfarin"))
    finally:
        I.TRANSPORT = None
    assert t == t2 and len(calls) == 1 and "generic_name" in calls[0]
    assert I.snippets(t, ["fish oil"]) == ["Fish oil may increase bleeding."]
    monkeypatch.setenv("HEALTH_OPENFDA", "off")
    assert asyncio.run(I.label_interactions("aspirin")) is None
    assert json.loads(next((tmp_path / "cache" / "openfda").glob("*.json")).read_text())["name"] == "warfarin"


def test_openfda_is_opt_in(tmp_path, monkeypatch):
    """V3-M2: a person's drug names must not leave the server (from its public IP)
    unless the operator asked for it with HEALTH_OPENFDA=on."""
    monkeypatch.setenv("HEALTH_DATA_DIR", str(tmp_path))
    calls = []
    I.TRANSPORT = httpx.MockTransport(lambda req: calls.append(str(req.url)) or httpx.Response(200, json={}))
    try:
        for value in (None, "", "off", "no", "banana"):
            if value is None:
                monkeypatch.delenv("HEALTH_OPENFDA", raising=False)
            else:
                monkeypatch.setenv("HEALTH_OPENFDA", value)
            assert I.openfda_enabled() is False, value
            assert asyncio.run(I.label_interactions("warfarin")) is None
        assert calls == []
        for value in ("on", "1", "true", "YES"):
            monkeypatch.setenv("HEALTH_OPENFDA", value)
            assert I.openfda_enabled() is True, value
    finally:
        I.TRANSPORT = None
