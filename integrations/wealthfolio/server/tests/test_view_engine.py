# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §900: the arithmetic of the read contract, against the SHARED vectors.

The same `golden_vectors.json` feeds the Kotlin `commonTest` and the web tests:
a client that disagrees with these numbers is wrong, whichever language it is in.
"""
import json
import os
from datetime import date

import pytest

from finance_agent import cashflow
from finance_agent.view import contract, engine

HERE = os.path.dirname(os.path.abspath(__file__))
CONTRACT_DIR = os.path.join(HERE, "..", "..", "contract", "finance-read-v1")
VEC = json.load(open(os.path.join(CONTRACT_DIR, "golden_vectors.json"), encoding="utf-8"))["vectors"]
D = date.fromisoformat
TOL = 1e-6


def close(a, b):
    if b is None:
        return a is None
    return a is not None and abs(a - b) <= TOL


def test_vectors_cover_every_function():
    assert set(VEC) == {"twr", "mwr", "annualise", "modified_dietz", "allocation", "period_start", "on_track",
                        "month_flows", "sankey"}
    assert all(VEC[k] for k in VEC)


@pytest.mark.parametrize("v", VEC["twr"], ids=lambda v: v["name"])
def test_twr(v):
    got = engine.twr([(D(d), val, fl) for d, val, fl in v["points"]])
    assert close(got, v["expected"])


@pytest.mark.parametrize("v", VEC["mwr"], ids=lambda v: v["name"])
def test_mwr(v):
    got = engine.mwr([(D(d), a) for d, a in v["flows"]], v["end_value"], D(v["end"]))
    assert close(got, v["expected"])


def test_twr_and_mwr_answer_different_questions():
    """The point of showing both: a deposit just before a fall costs the investor more than the strategy."""
    twr = next(v for v in VEC["twr"] if v["name"].startswith("deposit"))["expected"]
    m = next(v for v in VEC["mwr"] if v["name"].startswith("deposit"))
    mwr = engine.mwr([(D(d), a) for d, a in m["flows"]], m["end_value"], D(m["end"]))
    assert twr == pytest.approx(-0.01) and mwr < twr * 3     # over two years: -1 % cumulative, about -3.7 % a year for the money


@pytest.mark.parametrize("v", VEC["annualise"], ids=lambda v: v["name"])
def test_annualise(v):
    assert close(engine.annualise(v["ratio"], v["days"]), v["expected"])


@pytest.mark.parametrize("v", VEC["modified_dietz"], ids=lambda v: v["name"])
def test_modified_dietz(v):
    got = engine.modified_dietz(v["start_value"], v["end_value"], [(D(d), a) for d, a in v["flows"]],
                                D(v["start"]), D(v["end"]))
    assert close(got, v["expected"])


@pytest.mark.parametrize("v", VEC["allocation"], ids=lambda v: v["name"])
def test_allocation(v):
    got = engine.allocation([tuple(i) for i in v["items"]], top=v["top"])
    assert got == v["expected"]
    assert abs(sum(s["ratio"] for s in got) - 1.0) < 1e-9


@pytest.mark.parametrize("v", VEC["period_start"], ids=lambda v: f"{v['today']}-{v['period']}")
def test_period_start(v):
    assert engine.period_start(v["period"], D(v["today"])).isoformat() == v["expected"]


def test_period_start_rejects_unknown_code():
    with pytest.raises(ValueError):
        engine.period_start("2W", date(2026, 1, 1))


@pytest.mark.parametrize("v", VEC["on_track"], ids=lambda v: v["name"])
def test_on_track(v):
    got = engine.on_track(D(v["start"]) if v["start"] else None, D(v["target_date"]), D(v["today"]), v["progress"])
    assert got is v["expected"]


def _txs(movs, account="acc"):
    tipo = {"income": "entrata", "expense": "uscita", "transfer": "trasferimento", "investment": "investimento"}
    return [cashflow.Tx(date=D(d), amount=a, account=account, desc=c, source="t", merchant=c, categoria=c, tipo=tipo[t])
            for d, a, c, t in movs]


@pytest.mark.parametrize("v", VEC["month_flows"], ids=lambda v: v["name"])
def test_month_flows(v):
    got = engine.month_flows(_txs(v["movements"]), D(v["start"]), D(v["end"]))
    assert len(got) == len(v["expected"])
    for g, e in zip(got, v["expected"]):
        assert g["month"] == e["month"] and g["count"] == e["count"]
        for k in ("income", "expenses", "net", "invested", "savings_ratio"):
            assert close(g[k], e[k]), k


@pytest.mark.parametrize("v", VEC["sankey"], ids=lambda v: v["name"])
def test_sankey(v):
    got = engine.sankey(_txs(v["movements"]), top=v["top"])
    assert close(got["income"], v["expected"]["income"]) and close(got["outflow"], v["expected"]["outflow"])
    links = [[ln["source"], ln["target"], ln["value"]] for ln in got["links"]]
    assert links == v["expected"]["links"]
    assert engine.balanced(got["links"])
    ids = {n["id"] for n in got["nodes"]}
    assert all(ln["source"] in ids and ln["target"] in ids for ln in got["links"])


def test_sankey_ignores_transfers_between_own_accounts():
    got = engine.sankey(_txs([["2026-01-02", 100, "Salary", "income"], ["2026-01-03", -900, "Own", "transfer"],
                              ["2026-01-03", 900, "Own", "transfer"]]))
    assert got["income"] == 100.0 and got["outflow"] == 0.0


def test_the_schema_file_is_the_models():
    """schema.json is generated: change the models, regenerate (python3 -m finance_agent.view.contract)."""
    on_disk = json.load(open(os.path.join(CONTRACT_DIR, "schema.json"), encoding="utf-8"))
    assert on_disk == json.loads(json.dumps(contract.json_schema(), sort_keys=True)), \
        "schema.json is stale: python3 -m finance_agent.view.contract > ../contract/finance-read-v1/schema.json"
    assert on_disk["contract_version"] == contract.CONTRACT_VERSION == "1"
