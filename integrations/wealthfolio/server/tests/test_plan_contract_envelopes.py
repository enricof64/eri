# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.10: additive contract changes only: typed optional Envelope, capability names, schema.json in step."""
import json
import os
from datetime import date

from finance_agent.view import contract as C

META = C.Meta(provider="p", as_of=date(2026, 3, 1))
BASIS = C.TotalBasis(includes=[], excludes=[], source="s")


def budget(envs):
    return C.Budget(meta=META, month="2026-03", money_in=0, money_out=0, recurring=0, savings=0, envelopes=envs, basis=BASIS)


def test_capabilities_are_absent_which_means_false_and_named():
    assert set(C.PLAN_CAPABILITIES) == {"transfer_links", "plan_rules", "envelopes", "subscriptions", "affordability", "daily_spend", "cashflow"}
    assert not any(META.capabilities.get(k, False) for k in C.PLAN_CAPABILITIES)


def test_old_dict_envelopes_and_typed_ones_both_validate_and_round_trip():
    e = C.Envelope(id="1", name="Food", target=400, spent=120, available=280, pace=-0.1, projected=250.5, category_ids=["food"])
    b = budget([e, {"anything": 1}])
    j = json.loads(b.model_dump_json())
    assert j["envelopes"][0]["name"] == "Food" and j["envelopes"][1] == {"anything": 1}
    assert C.Budget.model_validate(j).envelopes[0].name == "Food"
    assert budget([]).envelopes == []


def test_a_v1_client_that_ignores_envelopes_still_reads_the_rest():
    j = json.loads(budget([C.Envelope(name="x", target=1, spent=0, available=1)]).model_dump_json())
    j.pop("envelopes")
    assert C.Budget.model_validate(j).month == "2026-03"


def test_envelope_rejects_unknown_fields_and_schema_json_is_current():
    import pytest
    with pytest.raises(Exception):
        C.Envelope(name="x", target=1, spent=0, available=1, oops=1)
    p = os.path.join(os.path.dirname(__file__), "..", "..", "contract", "finance-read-v1", "schema.json")
    assert json.load(open(p, encoding="utf-8")) == json.loads(json.dumps(C.json_schema()))
    assert "Envelope" in C.json_schema()["$defs"]
