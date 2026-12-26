# SPDX-License-Identifier: MPL-2.0
"""Regenerates the tax goldens of the finance agent from the REAL engine (invented taxpayers only).

    ERI_FINANCE_ENGINE_BIN=<path to eri-finance-engine> python3 gen.py [--check]

Each `cases/<name>.json` has the INPUT of an invented taxpayer (`input`) and three things this script records: the `request` the caller builds for the engine, the
`engine_result` the engine answered, and the `expect` the caller shapes from it (and, for `candidates`, the answer of the proposal flow). `--check` fails when a file would
change: the request drifted from what the engine accepts, the engine changed its numbers, or the shaping changed. The numbers themselves are owned by the Rust goldens
(`rust/crates/eri-finance-engine/tests/data/tax_estimate`); these files pin the SEAM between the two."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))                       # integrations/portfolio-tracker/server

from finance_agent.tax import model as M, proposals, service  # noqa: E402
from finance_agent.tax.store import MemoryTax  # noqa: E402

ENV = {"FINANCE_ENGINE_URL": "http://127.0.0.1:8802"}


async def build(inp: dict) -> MemoryTax:
    """The store of an invented taxpayer from its JSON input."""
    st, who = MemoryTax(), inp.get("person", "alice")
    p = inp["profile"]
    await st.set_profile(M.Profile(who, p["country"], p.get("filing_mode", "individual"), p.get("situation", "single"), p.get("members", 1), p.get("region", ""),
                                   p.get("municipality", ""), p.get("zone", "")))
    for i in inp.get("incomes", []):
        await st.put_income(who, M.Income(**{"gross_low_cents": None, "gross_high_cents": None, "costs_cents": 0, "withheld_cents": 0, "regime": "", **i}))
    for i in inp.get("payments", []):
        await st.put_payment(who, M.Payment(i["id"], inp["tax_year"], date.fromisoformat(i["paid_on"]), i["kind"], i["cents"]))
    for i in inp.get("items", []):
        conf = i["state"] == "confirmed"
        await st.put_item(who, M.Item(i["id"], inp["tax_year"], i["kind"], i["base_cents"], date.fromisoformat(i["paid_on"]), i["state"], i.get("proposed_by", "person"), i.get("rule_ref", ""),
                                      confirmed_by=who if conf else "", confirmed_on=date(inp["tax_year"], 12, 1) if conf else None))
    for o in inp.get("overrides", []):
        await st.put_override(who, M.Override(p["country"], inp["tax_year"], o["rule"], o["field"], o["value"], o.get("text", "")))
    return st


class Recorder:
    """A transport that records the request and answers `reply` (a callable of the body) - the engine itself in `gen.py`, a canned answer in the test."""

    def __init__(self, reply):
        self.reqs, self.replies, self.reply = [], [], reply

    def __call__(self, req):
        body = json.loads(req.content)
        self.reqs.append(body["params"])
        doc = self.reply(body)
        self.replies.append(doc)
        return httpx.Response(200, json=doc)

    @property
    def transport(self):
        return httpx.MockTransport(self)


def real_engine(binary: str):
    def reply(body):
        out = subprocess.run([binary, "run"], input=json.dumps(body).encode(), capture_output=True, timeout=120)
        return json.loads(out.stdout)
    return reply


async def record(case: dict, reply) -> dict:
    inp = case["input"]
    st = await build(inp)
    rec = Recorder(reply)
    today = date.fromisoformat(inp["today"])
    got = await service.read(st, inp.get("person", "alice"), inp["tax_year"], today, env=ENV, transport=rec.transport)
    out = {"name": case["name"], "input": inp, "request": describe(rec.reqs[0], {o["rule"] for o in inp.get("overrides", [])}), "engine_result": rec.replies[0]["result"] if rec.replies[0].get("ok") else rec.replies[0], "expect": got}
    if "candidates" in case:
        rec2 = Recorder(reply)
        req = proposals.clean(case["candidates"])
        out["candidates"] = case["candidates"]
        out["expect_candidates"] = await proposals.candidates(st, inp.get("person", "alice"), req, today, env=ENV, transport=rec2.transport)
        out["candidates_replies"] = [r["result"] if r.get("ok") else r for r in rec2.replies]       # the engine's answers in order: the base run, then one per «what if»
    return out


def describe(params: dict, overridden=()) -> dict:
    """The request as the golden pins it: a shipped pack by its identity (its contents are the packs' own business and have their own tests), a custom set by its identity,
    owner, mode, flat tax and the rules the person changed. Everything else, exactly."""
    out = dict(params)
    out["packs"] = [({k: p[k] for k in ("country", "tax_year", "version", "origin")} if p["origin"] == "pack" else
                     {**{k: p[k] for k in ("country", "tax_year", "version", "origin", "owner", "mode", "currency") if k in p},
                      **({"flat_tax": p["flat_tax"]} if "flat_tax" in p else {}),
                      "rules_changed": [r for r in p.get("rules", []) if r["id"] in set(overridden)],
                      "unverified_only": not [r for r in p.get("rules", []) if r.get("confidence") in ("verified", "secondary")]}) for p in params["packs"]]
    return out


def dump(doc: dict) -> str:
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    binary = os.environ.get("ERI_FINANCE_ENGINE_BIN", "")
    if not binary:
        print("ERI_FINANCE_ENGINE_BIN is not set", file=sys.stderr)
        return 2
    check, bad = "--check" in sys.argv, 0
    for f in sorted((HERE / "cases").glob("*.json")):
        old = json.loads(f.read_text())
        new = asyncio.run(record({k: old[k] for k in ("name", "input", "candidates") if k in old}, real_engine(binary)))
        if dump(new) != f.read_text():
            bad += 1
            if check:
                print(f"stale: {f.name}", file=sys.stderr)
            else:
                f.write_text(dump(new))
                print(f"wrote {f.name}")
    return 1 if (check and bad) else 0


if __name__ == "__main__":
    sys.exit(main())
