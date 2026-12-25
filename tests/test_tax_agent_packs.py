# SPDX-License-Identifier: MPL-2.0
"""The tax agents' catalogues (tax-packs/agents/<CC>/<year>-v<n>.json, schema eri.fiscale.agent-pack/1) are valid against their JSON Schema and agree with the parameter
pack they point at: every entry that the engine can compute names a real relief rule that reads the same kind, every entry the engine cannot compute says so, no entry is
surer than the rule behind it, and no source is left unused. A catalogue is data a tax agent PROPOSES from: it files nothing and is never applied without a person."""
import json
import re
from pathlib import Path

import jsonschema
import pytest

REPO = Path(__file__).resolve().parent.parent
SCHEMA = REPO / "tax-packs/agents/schema/agent-pack-1.schema.json"
AGENTS = sorted((REPO / "tax-packs/agents").glob("[A-Z][A-Z]/*.json"))
RANK = {"unknown": 0, "unverified": 1, "secondary": 2, "verified": 3}
PERSONAL = [re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), re.compile(r"\b[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]\b"), re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"), re.compile(r"\+\d[\d ]{8,}")]


def test_there_is_a_catalogue_for_each_country_with_a_shipped_pack():
    assert {p.parent.name for p in AGENTS} >= {"IT", "FR"}
    for c in {p.parent.name for p in AGENTS}:
        assert (REPO / "tax-packs" / c).is_dir(), f"{c}: a catalogue needs the parameter pack of its country"
    assert (REPO / "tax-packs/agents/README.md").is_file()


@pytest.mark.parametrize("path", AGENTS, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_catalogue_is_valid_and_agrees_with_its_parameter_pack(path):
    schema = json.loads(SCHEMA.read_text())
    jsonschema.Draft202012Validator.check_schema(schema)
    doc = json.loads(path.read_text())
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(doc), key=lambda e: list(e.path))
    assert not errors, "\n".join(f"{'/'.join(map(str, e.path))}: {e.message}" for e in errors)
    assert doc["country"] == path.parent.name and path.name == f"{doc['tax_year']}-v{doc['version']}.json"

    ref = doc["pack"]
    pack_file = REPO / "tax-packs" / ref["country"] / f"{ref['tax_year']}-v{ref['version']}.json"
    assert (ref["country"], ref["tax_year"]) == (doc["country"], doc["tax_year"]) and pack_file.is_file(), "points at a parameter pack that is not shipped"
    pack = json.loads(pack_file.read_text())
    rules = {r["id"]: r for r in pack["rules"]}
    reliefs = {r["rule"]["base"] for r in pack["rules"] if r["rule"]["primitive"] == "relief"}
    gaps = {g["id"] for g in pack.get("gaps", [])}

    source_ids = [s["id"] for s in doc["sources"]]
    assert len(source_ids) == len(set(source_ids))
    tag_ids = {t["id"] for t in doc["tags"]}
    ids = [e["id"] for e in doc["catalogue"]]
    assert len(ids) == len(set(ids)), "duplicate entry id"
    pit_ids = {p["id"] for p in doc["pitfalls"]}
    assert len(pit_ids) == len(doc["pitfalls"])
    used_sources, used_tags, used_pits = set(), set(), set()
    for e in doc["catalogue"]:
        who = f"{path.parent.name}/{e['id']}"
        assert e["source"] in source_ids, f"{who}: names a source the catalogue does not list"
        used_sources |= {e["source"], *e.get("see_also", [])}
        assert set(e.get("see_also", [])) <= set(source_ids), f"{who}: a supporting source that is not listed"
        assert set(e["matches"]) <= tag_ids, f"{who}: a tag that is not declared"
        used_tags |= set(e["matches"])
        assert set(e.get("pitfalls", [])) <= pit_ids, f"{who}: a pitfall that does not exist"
        used_pits |= set(e.get("pitfalls", []))
        assert e["not_modelled"] == (e["modelled_by"] is None), f"{who}: not_modelled must say whether the engine has a rule"
        if e["modelled_by"] is not None:
            rule = rules.get(e["modelled_by"])
            assert rule is not None and rule["rule"]["primitive"] == "relief", f"{who}: modelled_by is not a relief rule of the pack"
            assert rule["rule"]["base"] == e["kind"], f"{who}: the kind is not what the rule reads, so a confirmed item would count for nothing"
            assert RANK[e["confidence"]] <= RANK[rule.get("confidence", "unknown")], f"{who}: surer than the rule that computes it"
        else:
            assert e["kind"] not in reliefs, f"{who}: the pack has a rule for this kind: name it in modelled_by"
        if "pack_gap" in e:
            assert e["pack_gap"] in gaps, f"{who}: names a gap the pack does not list"
        if "alternative_to" in e:
            assert e["alternative_to"] in set(ids) | set(rules), f"{who}: an alternative that does not exist"
        assert e["effect"] != "refundable_credit" or e["timing"], f"{who}: a credit says when it comes back"
    assert used_sources == set(source_ids), f"sources listed and never used: {sorted(set(source_ids) - used_sources)}"
    assert used_tags == tag_ids, f"tags declared and never used: {sorted(tag_ids - used_tags)}"
    general = {p["id"] for p in doc["pitfalls"] if p.get("general")}
    assert pit_ids - used_pits == general - used_pits and not (pit_ids - used_pits - general), f"pitfalls listed and never used (and not general): {sorted(pit_ids - used_pits - general)}"
    for r in doc["pitfalls"]:
        assert r["text"].strip()


@pytest.mark.parametrize("path", AGENTS, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_catalogue_is_in_english_and_names_no_person(path):
    text = path.read_text()
    assert text.isascii(), "write the catalogue in English, plain characters"
    for rx in PERSONAL:
        assert not rx.search(text), "a catalogue is generic law: no e-mail, tax code, bank account or phone number"
