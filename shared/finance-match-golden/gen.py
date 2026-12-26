#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerates cases.jsonl: the shared cases of the ERI Finance matching cores.

    python3 shared/finance-match-golden/gen.py          # rewrite
    python3 shared/finance-match-golden/gen.py --check  # exit 1 when the file is stale

The Python reference is `integrations/portfolio-tracker/server/finance_agent` (`cashflow`, `plan.merchants`,
`plan.transfers`, `plan.subscriptions`, `plan.rules`); the Rust port is `rust/crates/eri-finance-match`
(`cargo test -p eri-finance-match --test golden`). Expectations are OBSERVED from the Python, never typed.
Every transaction here is invented (noisy card descriptions, weekends, fees, price steps, trials).
Floats are compared with a tolerance by the readers; money in the cases is integer cents.

The FX weekend test (a Saturday or a Sunday inside the booking range loosens the tolerance) is held by the
`fx_transfers` cases. The other documented differences are covered by explicit tests, see
"Held to Python" in docs/dev/eri-finance-match.md.
"""
from __future__ import annotations

import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "integrations" / "portfolio-tracker" / "server"))
from finance_agent import cashflow  # noqa: E402
from finance_agent.plan import cashflow_annual as CA, cashflow_expected as CE, cashflow_coverage as CV, cashflow_distribute as CDI, cashflow_forecast as CF, cashflow_report as CRP, cashflow_reserve as CR, cashflow_period as CP, cashflow_appendix as AP, merchants, rules as R, subscriptions as S, transfers as T  # noqa: E402
from finance_agent.plan.types import PlanAccount, PlanTx  # noqa: E402

OUT = HERE / "cases.jsonl"
SEED = 20261222

SHOPS = ["EXAMPLEMART", "SAMPLE MARKET", "DEMO PHARMACY", "TESTBAKERY", "ACME FUEL", "FICTIVE BOOKS", "NOWHERE CAFE", "SPECIMEN GARAGE"]
SUBS = ["STREAMCO", "CLOUDBOX", "GYMDEMO", "NEWSLETTERCO", "MUSICDEMO", "INSURANCEDEMO"]
DESCS = [
    "FACTURE CARTE DU 010126 EXAMPLEMART PARIS 99 CARTE 4000XXXX",
    "PRLV SEPA STREAMCO MDT/ABC123 ECH/010226",
    "VIR SEPA RECU /DE EXAMPLE EMPLOYER /MOTIF salary",
    "VIR SEPA INST EMIS /MOTIF rent",
    "PAYPAL *EXAMPLEMART 35314369001",
    "PAGAMENTO POS NEGOZIO ESEMPIO MILANO IT",
    "ADDEBITO SDD UTILITA DEMO",
    "GOOGLE *DEMOAPP",
    "GOOGLE *",
    "SQ *TESTCAFE CITY FR",
    "Café Déjà Vu   SARL",
    "CARTE 4000XXXX 12/01 TESTBAKERY",
    "BONIFICO A JOHN EXAMPLE",
    "TRANSFER TO SAVINGS 2222",
    "STRIPE DEMOSHOP 99",
    "1234",
    "",
    "AMAZON PAYMENTS EUROPE PARIS",
    "VIR CPTE A CPTE EMIS /DE OWN ACCOUNT",
    "  multiple   spaces  &  AND CO  ",
]


def d(x: date) -> str:
    return x.isoformat()


def merchant_cases() -> list[dict]:
    out = []
    for desc in DESCS:
        m = merchants.normalise(desc)
        out.append({"kind": "merchant", "desc": desc, "fold": cashflow.fold(desc), "merchant": cashflow.merchant(desc),
                    "mkey": cashflow.mkey(cashflow.merchant(desc)), "key": m.key, "display": m.display, "person_like": m.person_like})
    return out


def next_business(x: date, n: int) -> date:
    while n > 0:
        x += timedelta(days=1)
        if x.weekday() < 5:
            n -= 1
    return x


def transfer_cases(rng: random.Random) -> list[dict]:
    cases = []
    accounts = [PlanAccount("cur", "Current", "bank", "1111"), PlanAccount("sav", "Savings", "savings", "2222"),
                PlanAccount("cc", "Card", "bank", "3333", is_card=True)]
    acc_json = [{"id": a.id, "name": a.name, "kind": a.kind, "mask": a.mask, "currency": "EUR", "is_card": a.is_card} for a in accounts]
    for n in range(40):
        base = date(2026, 10, 1) + timedelta(days=rng.randint(0, 40))
        txs, k = [], 0

        def add(day, cents, acct, desc):
            nonlocal k
            k += 1
            t = PlanTx(id=f"t{k:03d}", day=day, cents=cents, account=acct, desc=desc, tipo="")
            txs.append(t)
            return t

        for _ in range(rng.randint(2, 7)):  # real transfers with noise
            amt = rng.choice([5000, 10000, 25000, 123456, 70000, 9990]) + rng.choice([0, 0, 0, 37, 1])
            day = base + timedelta(days=rng.randint(0, 25))
            kind = rng.random()
            lag = rng.choice([0, 0, 1, 1, 2, 3])
            out_acct, in_acct = rng.choice([("cur", "sav"), ("sav", "cur"), ("cur", "cc")])
            do = rng.choice(["VIR VERS 2222", "TRANSFER TO SAVINGS", "VIREMENT PERMANENT", "Virement interne", "payment"])
            di = rng.choice(["VIR DE 1111", "TRANSFER FROM CURRENT", "VIREMENT RECU", "credit", "giroconto"])
            o = add(day, -amt, out_acct, do)
            fee = rng.choice([0, 0, 0, 150, 350]) if kind < 0.25 else 0
            add(next_business(day, lag) if lag else day, amt - fee, in_acct, di)
        for _ in range(rng.randint(0, 5)):  # unrelated noise, sometimes the same amount (round, rent-sized)
            amt = rng.choice([10000, 5000, 70000, 1299, 2599, 42000])
            add(base + timedelta(days=rng.randint(0, 25)), rng.choice([-1, 1]) * amt, rng.choice(["cur", "sav"]), rng.choice(DESCS[:6]))
        today = max(t.day for t in txs)
        auto_on = bool(n % 2)
        pairs = T.candidate_pairs(txs, {a.id: a for a in accounts}, today)
        res = T.resolve(pairs, auto_on=auto_on)
        rows = lambda ps: sorted([[p.out.id, p.inn.id, p.score, p.kind, p.fee_cents] for p in ps])
        review = []
        for c in res.review:
            if c.why:
                review.append({"why": c.why, "options": sorted([rows(o) for o in c.options])})
            else:
                review.append({"why": "", "pairs": rows(c.pairs)})
        review.sort(key=lambda r: json.dumps(r))
        cases.append({"kind": "transfers", "auto_on": auto_on, "today": d(today), "accounts": acc_json,
                      "txs": [{"id": t.id, "date": d(t.day), "cents": t.cents, "account": t.account, "desc": t.desc} for t in txs],
                      "expect": {"auto": rows(res.auto), "review": review, "candidates": len(pairs)}})
    return cases


def sub_txs(rng: random.Random, today: date):
    txs, k = [], 0

    def add(day, cents, desc, acct="cur", direction=-1):
        nonlocal k
        k += 1
        txs.append(PlanTx(id=f"s{k:04d}", day=day, cents=direction * cents, account=acct, desc=desc, tipo="uscita" if direction < 0 else "entrata"))

    for name in rng.sample(SUBS, rng.randint(2, 4)):
        cad = rng.choice([30, 30, 30, 7, 91, 365])
        n = {7: 12, 30: rng.randint(3, 8), 91: 4, 365: 2}[cad]
        price = rng.choice([499, 899, 999, 1299, 2999, 5900])
        start = today - timedelta(days=cad * (n - 1) + rng.randint(0, cad // 2))
        step_at = rng.choice([None, None, n - 1])
        for i in range(n):
            day = start + timedelta(days=cad * i + rng.randint(-2, 2) * (cad >= 30))
            if cad == 30 and rng.random() < 0.3:
                day = date(day.year, day.month, 1) + timedelta(days=min(27, start.day - 1))
            p = price + (300 if step_at is not None and i >= step_at and cad != 365 else 0)
            fmt = rng.choice(["PRLV SEPA {n} MDT/ABC ECH/010226", "FACTURE CARTE DU 010126 {n} PARIS CARTE 4000XXXX", "PAYPAL *{n} 35314369001"])
            add(day, p, fmt.format(n=name))
    if rng.random() < 0.5:  # a trial that turns paid
        s = today - timedelta(days=100)
        add(s, 100, "PRLV SEPA TRIALDEMO")
        for i in range(3):
            add(s + timedelta(days=20 + 30 * i), 899, "PRLV SEPA TRIALDEMO")
    for _ in range(rng.randint(5, 25)):  # one-off noise
        add(today - timedelta(days=rng.randint(0, 200)), rng.randint(300, 9000), rng.choice([f"FACTURE CARTE DU 010126 {s} PARIS CARTE 4000XXXX" for s in SHOPS]))
    add(today - timedelta(days=40), 250000, "VIR SEPA RECU /DE EXAMPLE EMPLOYER /MOTIF salary", direction=1)
    return txs


def sub_cases(rng: random.Random) -> list[dict]:
    cases = []
    for n in range(30):
        today = date(2026, 12, 1) + timedelta(days=rng.randint(0, 20))
        txs = sub_txs(rng, today)
        streams = S.detect(txs, today)
        ev = S.events(streams, today)
        cases.append({"kind": "subs", "today": d(today),
                      "txs": [{"id": t.id, "date": d(t.day), "cents": t.cents, "account": t.account, "desc": t.desc, "tipo": t.tipo} for t in txs],
                      "expect": {"streams": [{"sid": s.sid, "key": s.key, "direction": s.direction, "cadence": s.cadence, "n": s.n,
                                              "first_seen": d(s.first_seen), "last_seen": d(s.last_seen), "next_due": d(s.next_due) if s.next_due else None,
                                              "confidence": s.confidence, "tier": s.tier, "last_cents": round(s.last_amount * 100),
                                              "yearly_cents": round(s.yearly * 100), "trial_from": d(s.trial_from) if s.trial_from else None}
                                             for s in streams],
                                 "events": sorted([[e.kind, e.sid] for e in ev])}})
    return cases


def rule_cases(rng: random.Random) -> list[dict]:
    cats = ["Groceries", "Home", "Car", "Health", "Leisure"]
    leaves = [lambda: {"merchant": rng.choice(SHOPS)}, lambda: {"text": {"contains": rng.choice(["MART", "FUEL", "CAFE", "GARAGE", "PHARM"])}},
              lambda: {"text": {"regex": rng.choice(["^FACTURE", "MART$", "^CARTE.*CAFE"])}}, lambda: {"amount": {"min": rng.choice([0, 5, 20]), "max": rng.choice([30, 100, 500])}},
              lambda: {"account": rng.choice(["cur", "sav"])}, lambda: {"direction": rng.choice(["in", "out"])},
              lambda: {"day_of_month": rng.choice([5, [1, 10], [15, 31]])}]

    def tree(depth=0):
        if depth < 2 and rng.random() < 0.5:
            return {rng.choice(["all", "any"]): [tree(depth + 1) for _ in range(rng.randint(1, 3))]}
        return rng.choice(leaves)()

    cases = []
    for n in range(40):
        rs = [R.Rule(id=i + 1, person="p", category=rng.choice(cats), conditions=R.validate(tree()), priority=rng.choice([50, 100, 100, 200]),
                     origin=rng.choice(["person", "person", "learned", "accepted_llm"]), mode=rng.choice(["apply", "apply", "apply", "ask"]),
                     enabled=rng.random() > 0.1) for i in range(rng.randint(1, 8))]
        txs = []
        for i in range(25):
            desc = f"FACTURE CARTE DU 010126 {rng.choice(SHOPS)} PARIS 99 CARTE 4000XXXX"
            txs.append(PlanTx(id=f"x{i:02d}", day=date(2026, 11, rng.randint(1, 28)), cents=rng.choice([-1, -1, 1]) * rng.randint(100, 60000),
                              account=rng.choice(["cur", "sav"]), desc=desc, merchant=cashflow.merchant(desc)))
        own = {txs[0].id: "Gifts"} if n % 3 == 0 else {}
        linked = [txs[1].id] if n % 4 == 0 else []
        exp = []
        for t in txs:
            r = R.categorise(t, rs, own, linked)
            exp.append([t.id, r.category, r.source, r.rule_id])
        cases.append({"kind": "rules", "rules": [{"id": r.id, "person": r.person, "category": r.category, "conditions": r.conditions, "priority": r.priority,
                                                  "origin": r.origin, "mode": r.mode, "enabled": r.enabled} for r in rs],
                      "txs": [{"id": t.id, "date": d(t.day), "cents": t.cents, "account": t.account, "desc": t.desc, "merchant": t.merchant} for t in txs],
                      "own": own, "linked": linked, "expect": exp})
    return cases


EMPLOYER = "VIR SEPA RECU /DE EXAMPLE EMPLOYER /MOTIF salary"
TENANT = "VIR SEPA RECU /DE SAMPLE TENANT /MOTIF rent"
CAFE = ["CARTE 4000XXXX 12/01 TESTBAKERY", "FACTURE CARTE DU 010126 EXAMPLEMART PARIS 99 CARTE 4000XXXX", "SQ *TESTCAFE CITY FR", "NOWHERE CAFE PARIS"]
DIM = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]


def _month(y: int, m: int, k: int) -> tuple[int, int]:
    n = y * 12 + m - 1 + k
    return n // 12, n % 12 + 1


def _cx(rng: random.Random, desc: str, days: list[date], base: int, acc: str = "cur", jitter: int = 0) -> list[dict]:
    return [{"id": f"{acc}-{desc[-6:]}-{i}", "date": d(x), "cents": base + (rng.randint(-jitter, jitter) if jitter else 0), "account": acc,
             "desc": desc} for i, x in enumerate(days)]


def _plan_txs(rows: list[dict]) -> list:
    return [PlanTx(r["id"], date.fromisoformat(r["date"]), r["cents"], r["account"], r.get("desc", ""), r.get("merchant", ""), tipo=r.get("tipo", ""),
                   pending=bool(r.get("pending")), currency=r.get("currency", "EUR"), manual_spend=bool(r.get("manual_spend"))) for r in rows]


def _plan_accts(rows: list[dict]) -> list:
    return [PlanAccount(a["id"], a.get("name", ""), a.get("kind", "bank"), is_card=a.get("is_card", False), holders=tuple(a.get("holders", ()))) for a in rows]


def _monthly(rule_day, y0: int, m0: int, n: int) -> list[date]:
    return [rule_day(*_month(y0, m0, k)) for k in range(n)]


def _lbd(y: int, m: int, hol=()) -> date:
    x = date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
    while x.weekday() >= 5 or x in hol:
        x -= timedelta(days=1)
    return x


def _shift(y: int, m: int, day: int, hol=()) -> date:
    x = date(y, m, min(day, DIM[m - 1]))
    while x.weekday() >= 5 or x in hol:
        x -= timedelta(days=1)
    return x


def cashflow_cases() -> list[dict]:
    """Pay period and account roles (docs/dev/eri-finance-cashflow.md 3.1, 3.9, 4): month-end clamp, weekend shift, listed holiday,
    14-day cycle, irregular income, two incomes, a late payday, refunds and own transfers that are not income. Appended AFTER the
    other kinds with its own random stream, so every earlier case stays byte-identical."""
    rng = random.Random(SEED + 7)
    accts = [{"id": "cur", "name": "Current"}, {"id": "spend", "name": "Everyday"}]
    sc: list[tuple[str, date, list[dict], dict]] = []
    sal = _cx(rng, EMPLOYER, _monthly(lambda y, m: _shift(y, m, 27), 2026, 1, 11), 210000, jitter=300)
    cafe = [{"id": f"sp-{i}", "date": d(date(2026, 11, 1) + timedelta(days=i)), "cents": -rng.randint(250, 1800), "account": "spend", "desc": CAFE[i % 4]} for i in range(30)]
    sc.append(("shifted-27th-weekend", date(2026, 12, 10), sal + cafe, {}))
    sc.append(("late-within-window", date(2026, 12, 26), sal, {}))
    sc.append(("late-extended", date(2027, 1, 6), sal, {}))
    sc.append(("late-then-fallback", date(2027, 1, 25), sal, {}))
    sc.append(("manual-day-15", date(2026, 12, 10), sal, {"mode": "manual_day", "day": 15}))
    sc.append(("manual-day-31-clamp", date(2027, 2, 10), sal, {"mode": "manual_day", "day": 31}))
    sc.append(("calendar-month", date(2026, 12, 10), sal, {"mode": "calendar_month"}))
    sc.append(("day-of-month-15", date(2026, 12, 3), _cx(rng, EMPLOYER, _monthly(lambda y, m: date(y, m, 15), 2026, 1, 11), 190000), {}))
    sc.append(("month-end-31", date(2026, 12, 3), _cx(rng, EMPLOYER, _monthly(lambda y, m: date(y, m, DIM[m - 1]), 2026, 1, 11), 200000), {}))
    sc.append(("last-business-day", date(2026, 12, 3), _cx(rng, EMPLOYER, _monthly(lambda y, m: _lbd(y, m), 2026, 1, 11), 205000), {}))
    hol = [date(2026, 5, 1), date(2026, 12, 25)]
    sc.append(("shifted-holiday", date(2026, 12, 3), _cx(rng, EMPLOYER, _monthly(lambda y, m: _shift(y, m, 1 if m != 12 else 28, hol), 2026, 1, 11), 198000),
               {"holidays": [x.isoformat() for x in hol]}))

    def second_friday(y: int, m: int) -> date:
        x = date(y, m, 1)
        return x + timedelta(days=(4 - x.weekday()) % 7 + 7)
    sc.append(("nth-weekday-second-friday", date(2026, 12, 3), _cx(rng, EMPLOYER, _monthly(second_friday, 2026, 1, 11), 150000), {}))
    base = date(2026, 6, 5)
    sc.append(("every-14-days", date(2026, 12, 3), _cx(rng, EMPLOYER, [base + timedelta(days=14 * k) for k in range(14)], 85000, jitter=200), {}))
    xs, cur = [], date(2026, 1, 9)
    for g in (12, 41, 19, 33, 8, 27, 52, 15):
        cur += timedelta(days=g)
        xs.append(cur)
    sc.append(("irregular-self-employed", date(2026, 11, 10), _cx(rng, "VIR SEPA RECU /DE FICTIVE CLIENT /MOTIF invoice", xs, 120000, jitter=40000), {}))
    rent = _cx(rng, TENANT, _monthly(lambda y, m: date(y, m, 5), 2026, 1, 11), 62000)
    sc.append(("two-incomes", date(2026, 12, 10), sal + rent, {}))
    sc.append(("two-incomes-person-pick", date(2026, 12, 10), sal + rent, {"primary": CP._sid(merchants.normalise(TENANT).key, "cur")}))
    shop = "FACTURE CARTE DU 010126 EXAMPLEMART PARIS 99 CARTE 4000XXXX"
    decoys = [{"id": f"rf-{k}", "date": d(date(2026, 1 + k, 8)), "cents": -4500, "account": "cur", "desc": shop} for k in range(6)] + \
             [{"id": f"rr-{k}", "date": d(date(2026, 1 + k, 20)), "cents": 4500, "account": "cur", "desc": shop} for k in range(6)] + \
             [{"id": f"tt-{k}", "date": d(date(2026, 1 + k, 12)), "cents": 30000, "account": "cur", "desc": "VIR CPTE A CPTE EMIS /DE OWN ACCOUNT", "tipo": "trasferimento"} for k in range(6)]
    sc.append(("refunds-and-transfers-are-not-income", date(2026, 7, 1), decoys, {}))
    sc.append(("no-history", date(2026, 12, 10), [], {}))
    both = sal + _cx(rng, "VIR SEPA RECU /DE OTHER EMPLOYER /MOTIF salary", _monthly(lambda y, m: date(y, m, 3), 2026, 1, 11), 90000, acc="spend")
    sc.append(("income-accounts-pick", date(2026, 12, 10), both, {"income_accounts": ["spend"]}))
    cases = []
    for name, today, rows, p in sc:
        req = {"today": d(today), "txs": rows, "accounts": accts, "params": p}
        got = CP.pay_period(_plan_txs(rows), _plan_accts(accts), today, holidays=[date.fromisoformat(x) for x in p.get("holidays", [])],
                            mode=p.get("mode", "auto"), day=p.get("day"), primary=p.get("primary", ""), income=p.get("income_accounts", ()))
        cases.append({"kind": "pay_period", "name": name, "request": req, "expect": got})
    r_accts = [{"id": "cur", "name": "Salary"}, {"id": "spend", "name": "Everyday"}, {"id": "joint", "name": "Home", "holders": ["ALICE EXAMPLE", "BOB EXAMPLE"]},
               {"id": "sav", "name": "Reserve", "kind": "savings"}, {"id": "card", "name": "Card", "is_card": True}, {"id": "side", "name": "Let flat"}]
    spend_rows = [{"id": f"sp-{i}", "date": d(date(2026, 11, 1) + timedelta(days=i)), "cents": -rng.randint(250, 1800), "account": "spend", "desc": CAFE[i % 4]} for i in range(40)]
    rows = sal + spend_rows
    today = date(2026, 12, 10)
    streams = CP.pay_period(_plan_txs(rows), _plan_accts(r_accts), today)["streams"]
    for name, p in (("roles-default", {}), ("roles-flagged", {"side_activity": ["side"]})):
        req = {"today": d(today), "txs": rows, "accounts": r_accts, "streams": streams, "params": p}
        got = CP.account_roles(_plan_accts(r_accts), _plan_txs(rows), streams, today, flagged=p.get("side_activity", ()), joint=p.get("joint", ()))
        cases.append({"kind": "account_roles", "name": name, "request": req, "expect": {"suggestions": got}})
    return cases


INS, TAXV, GARAGE = "PRLV SEPA INSURANCEDEMO MDT/AB1 ECH/010326", "PRLV SEPA VEHICLETAXDEMO ECH/010126", "FACTURE CARTE DU 010126 GARAGEDEMO PARIS CARTE 4000XXXX"
PROFILES = {"INSURANC": {"id": 1, "name": "Insurance Demo", "kind": "insurance"}, "VEHICLET": {"id": 2, "name": "Vehicle Tax Demo", "kind": "finance"},
            "GARAGEDE": {"id": 3, "name": "Garage Demo", "kind": "other", "service_group": "car"}, "STOREDEM": {"id": 4, "name": "Store Demo", "kind": "retail"},
            "OLDCLUBD": {"id": 5, "name": "Old Club Demo", "kind": "subscription"}}


def _rows(desc: str, days: list[date], cents: list[int], acc: str = "cur", sign: int = -1, tipo: str = "") -> list[dict]:
    return [{"id": f"{acc}-{desc[:14]}-{x.isoformat()}-{sign}", "date": d(x), "cents": sign * c, "account": acc, "desc": desc, "tipo": tipo} for x, c in zip(days, cents)]


def drift_cases() -> list[dict]:
    """The annual and irregular tier and the regularity profile (docs/dev/eri-finance-cashflow.md 5.3-5.8, 19): three real recurring costs
    among decoys, and one monthly item of each regularity class. Appended AFTER every other kind, so the earlier cases stay byte-identical."""
    today = date(2026, 12, 10)
    real = (_rows(INS, [date(2024, 3, 12), date(2025, 3, 18), date(2026, 4, 14)], [52000, 54080, 56243]) +
            _rows(TAXV, [date(2024, 6, 2), date(2025, 6, 2), date(2026, 6, 1)], [18900] * 3) +
            _rows(GARAGE, [date(2024, 1, 20), date(2024, 2, 14), date(2024, 12, 2), date(2025, 1, 10), date(2025, 10, 25), date(2026, 7, 2)],
                  [23000, 8500, 41000, 6000, 30000, 12000]))
    decoys = (_rows("FACTURE CARTE DU 010126 BIGSHOPDEMO PARIS CARTE 4000XXXX", [date(2025, 11, 20)], [240000]) +
              _rows("FACTURE CARTE DU 010126 GIFTSHOPDEMO PARIS CARTE 4000XXXX", [date(2023, 12, 14), date(2024, 12, 15), date(2025, 12, 13)], [8000, 31000, 12000]) +
              _rows("FACTURE CARTE DU 010126 STOREDEMO PARIS CARTE 4000XXXX", [date(2024, 12, 14), date(2025, 12, 16)], [10000, 12000]) +
              _rows("FACTURE CARTE DU 010126 REFUNDDEMO PARIS CARTE 4000XXXX", [date(2024, 5, 10), date(2025, 5, 12)], [4500, 4500]) +
              _rows("FACTURE CARTE DU 010126 REFUNDDEMO PARIS CARTE 4000XXXX", [date(2024, 5, 25), date(2025, 5, 27)], [4500, 4500], sign=1) +
              _rows("PRLV SEPA TAXINSTDEMO ECH/010126", [date(2024, 1, 15), date(2024, 7, 15), date(2025, 1, 15), date(2025, 7, 15), date(2026, 1, 15), date(2026, 7, 15)], [30000] * 6) +
              _rows("PRLV SEPA OLDCLUBDEMO ECH/010125", [date(2024, 1, 15), date(2025, 1, 17)], [12000, 12000]) +
              _rows("BONIFICO A JOHN EXAMPLE", [date(2024, 8, 2), date(2025, 8, 4), date(2026, 8, 3)], [50000] * 3) +
              _rows("VIR CPTE A CPTE EMIS /DE OWN ACCOUNT", [date(2024, 9, 9), date(2025, 9, 8), date(2026, 9, 7)], [80000] * 3, tipo="trasferimento"))
    other = _rows("FACTURE CARTE EXAMPLEMART PARIS 99 CARTE 4000XXXX", [date(2023, 12, 20) + timedelta(days=9 * k) for k in range(100)], [2300 + 37 * (k % 7) for k in range(100)])
    sc: list[tuple[str, date, list[dict], dict, dict]] = []
    sc.append(("real-and-decoys", today, real + decoys + other, PROFILES, {"annual_mode": "drift", "irregular": True}))
    sc.append(("real-and-decoys-no-irregular", today, real + decoys + other, PROFILES, {"annual_mode": "drift"}))
    sc.append(("short-history-no-annual", date(2025, 2, 1), _rows(INS, [date(2024, 3, 12), date(2025, 1, 18)], [52000, 54080]), PROFILES, {"annual_mode": "drift"}))
    sc.append(("two-occurrences-wide-band", today, _rows(INS, [date(2025, 3, 12), date(2026, 3, 20)], [52000, 58000]) + other, PROFILES, {"annual_mode": "drift"}))
    sc.append(("narrow-band-refuses-the-step", today, _rows(INS, [date(2025, 3, 12), date(2026, 3, 20)], [52000, 58000]) + other, PROFILES,
               {"annual_mode": "drift", "drift_band_bp": 600}))
    sc.append(("short-window", today, real, PROFILES, {"annual_mode": "drift", "history_months": 24, "irregular": True}))
    sc.append(("person-defined-with-two-years", date(2026, 12, 10), _rows("PRLV SEPA CLUBPERSON ECH/010326", [date(2025, 11, 3), date(2026, 11, 2)], [9000, 9000]),
               {"CLUBPERS": {"id": 9, "name": "Club", "kind": "subscription", "person_defined": True}}, {"annual_mode": "drift"}))
    ya = lambda y, m: _month(y, m, 0)   # noqa: E731
    sc.append(("january-monthly-is-not-annual", date(2027, 1, 12), _rows("PRLV SEPA STREAMCO ECH/010126",
               [date(*ya(2025 + (k + 10) // 12, (k + 10) % 12 + 1), 14) for k in range(15)], [999] * 15) + other, {}, {"annual_mode": "drift", "irregular": True}))
    cloud = [date(*_month(2024, 7, k), 3) for k in range(30)]
    sc.append(("monthly-plus-yearly-fee", date(2026, 12, 10), _rows("PRLV SEPA CLOUDBOX ECH/010126", cloud, [999] * 30) +
               _rows("PRLV SEPA CLOUDBOX ECH/010126", [date(2025, 3, 5), date(2026, 3, 6)], [4900, 5500]), {"CLOUDBOX": {"id": 6, "name": "Cloudbox", "kind": "subscription"}},
               {"annual_mode": "drift"}))
    sc.append(("falling-price", today, _rows(INS, [date(2024, 3, 12), date(2025, 3, 14), date(2026, 3, 13)], [52000, 51001, 49996]), PROFILES, {"annual_mode": "drift"}))
    months = [date(2026, k, 1) for k in range(1, 11)]
    first = lambda x, dd: date(x.year, x.month, dd)   # noqa: E731
    reg = (_rows("PRLV SEPA GYMDEMO ECH/010126", [first(m, 5) for m in months], [2990] * 10) +
           _rows("PRLV SEPA MUSICDEMO ECH/010126", [first(m, 8) for m in months], [999, 999, 999, 999, 1049, 1099, 1149, 1199, 1249, 1299]) +
           _rows("PRLV SEPA NEWSLETTERCO ECH/010126", [first(m, 12 if k in (2, 5, 8) else 5) for k, m in enumerate(months)], [1500] * 10) +
           _rows("PRLV SEPA BOXCO ECH/010126", [first(m, 10) for k, m in enumerate(months) if k != 6], [3500] * 9) +
           _rows("PRLV SEPA NEWSVC ECH/010126", [date(2026, 9, 18), date(2026, 10, 18)], [1990] * 2))
    sc.append(("regularity-classes", date(2026, 10, 25), reg, {"NEWSVC": {"id": 7, "name": "New Service", "kind": "subscription", "person_defined": True}},
               {"annual_mode": "drift"}))
    cases = []
    for name, tday, rows, merchants, params in sc:
        txs = _plan_txs(rows)
        info = {k: S.MerchantInfo(v.get("id", 0), v.get("name", ""), v.get("kind", "other"), v.get("service_group", ""), v.get("category", ""), v.get("person_defined", False))
                for k, v in merchants.items()}
        strict = S.detect(txs, tday, info)
        got = CA.annual_block(txs, tday, info, strict, params)
        cases.append({"kind": "subs_drift", "name": name, "request": {"today": d(tday), "txs": rows, "merchants": merchants, **params}, "expect": got})
    return cases


def pair_cases() -> list[dict]:
    """Transfers between the person's OWN accounts (docs/dev/eri-finance-cashflow.md 24.1, CF1b): a lone pair, two candidates, a 2x2 component, the
    window, the exclusions (same account, rejected, linked, pending, already a transfer, real spend, another currency) and the pool class and sweep kind
    from the roles. Appended AFTER every other kind, so the earlier cases stay byte-identical."""
    accts = [{"id": "cur", "name": "Salary"}, {"id": "spend", "name": "Everyday"}, {"id": "joint", "name": "Home", "holders": ["ALICE EXAMPLE", "BOB EXAMPLE"]},
             {"id": "sav", "name": "Reserve", "kind": "savings"}, {"id": "side", "name": "Let flat"}]
    t = lambda i, day, c, a, **k: {"id": i, "date": day, "cents": c, "account": a, "desc": k.pop("desc", "VIR EXAMPLE"), **k}   # noqa: E731
    base = [t("sal", "2026-12-01", 250000, "cur", desc="VIR SEPA RECU /DE EXAMPLE EMPLOYER"), t("shop", "2026-12-03", -4210, "spend", desc="CARTE EXAMPLEMART")]
    sc: list[tuple[str, list[dict], dict]] = [
        ("lone-topup", base + [t("o1", "2026-12-02", -30000, "cur"), t("i1", "2026-12-02", 30000, "spend")], {}),
        ("credit-before-debit", [t("o1", "2026-12-04", -12000, "cur"), t("i1", "2026-12-02", 12000, "spend")], {}),
        ("two-candidates-for-one-debit", [t("o1", "2026-12-01", -5000, "cur"), t("i1", "2026-12-02", 5000, "spend"), t("i2", "2026-12-03", 5000, "sav")], {}),
        ("two-by-two", [t("o1", "2026-12-01", -7000, "cur"), t("o2", "2026-12-01", -7000, "spend"), t("i1", "2026-12-01", 7000, "sav"), t("i2", "2026-12-02", 7000, "joint")], {}),
        ("window-edge", [t("o1", "2026-12-01", -9000, "cur"), t("i1", "2026-12-04", 9000, "spend"), t("o2", "2026-12-01", -9100, "cur"), t("i2", "2026-12-05", 9100, "spend")], {}),
        ("wider-window", [t("o2", "2026-12-01", -9100, "cur"), t("i2", "2026-12-05", 9100, "spend")], {"window_days": 5}),
        ("zero-window", [t("o1", "2026-12-01", -9000, "cur"), t("i1", "2026-12-01", 9000, "spend"), t("o2", "2026-12-01", -9100, "cur"), t("i2", "2026-12-02", 9100, "spend")],
         {"window_days": 0}),
        ("same-account-skipped-and-fee-delta-not-paired", [t("o1", "2026-12-01", -4000, "cur"), t("i1", "2026-12-01", 4000, "cur"), t("o2", "2026-12-01", -4000, "spend"),
                                        t("i2", "2026-12-02", 3990, "sav")], {}),
        ("exclusions", [t("o1", "2026-12-01", -1000, "cur", pending=True), t("i1", "2026-12-01", 1000, "spend"),
                        t("o2", "2026-12-01", -2000, "cur", tipo="trasferimento"), t("i2", "2026-12-01", 2000, "spend"),
                        t("o3", "2026-12-01", -3000, "cur", manual_spend=True), t("i3", "2026-12-01", 3000, "spend"),
                        t("o4", "2026-12-01", -4000, "cur", currency="USD"), t("i4", "2026-12-01", 4000, "spend"),
                        t("o5", "2026-12-01", -5000, "cur"), t("i5", "2026-12-01", 5000, "spend"),
                        t("o6", "2026-12-01", -6000, "cur"), t("i6", "2026-12-01", 6000, "spend"),
                        t("o7", "2026-12-20", -7000, "cur"), t("i7", "2026-12-20", 7000, "spend"),
                        t("o8", "2026-12-06", -8000, "cur"), t("i8", "2026-12-07", 8000, "spend")],
         {"linked": ["o5"], "rejected": [["o6", "i6"]]}),
        ("own-accounts-only", [t("o1", "2026-12-01", -1500, "cur"), t("i1", "2026-12-01", 1500, "spend"), t("o2", "2026-12-01", -1600, "cur"), t("i2", "2026-12-01", 1600, "other")],
         {"own_accounts": ["cur", "spend"]}),
        ("pool-flow-and-sweep", [t("o1", "2026-12-02", -45000, "cur"), t("i1", "2026-12-02", 45000, "joint"), t("o2", "2026-12-03", -80000, "side"),
                                 t("i2", "2026-12-03", 80000, "cur"), t("o3", "2026-12-04", -20000, "cur"), t("i3", "2026-12-04", 20000, "spend"),
                                 t("o4", "2026-12-05", -10000, "cur"), t("i4", "2026-12-05", 10000, "sav")],
         {"roles": {"cur": ["income", "spending"], "spend": ["spending"], "joint": ["shared_household"], "sav": ["savings"], "side": ["side_activity"]}}),
    ]
    out = []
    for name, rows, p in sc:
        today = date(2026, 12, 10)
        got = CP.own_pairs(_plan_txs(rows), _plan_accts(accts), today, window_days=p.get("window_days", 3), own=p.get("own_accounts", ()), linked=p.get("linked", ()),
                           rejected=[tuple(x) for x in p.get("rejected", ())], roles=p.get("roles"))
        out.append({"kind": "own_pairs", "name": name, "request": {"today": d(today), "txs": rows, "accounts": accts, "params": p}, "expect": got})
    return out


def expected_cases() -> list[dict]:
    """Expected occurrences against the booked payments (docs/dev/eri-finance-cashflow.md 8.2-8.3, CF3): paid, changed, early, review, duplicate, suggested
    (auto off), confirmed and rejected matches, late, missing (monthly and annual), skipped, manual paid (live and expired), a tie, a case where the exact
    assignment beats the greedy one, an income occurrence, an anonymous standing order, and the internal-transfer decoys. Appended AFTER every other kind."""
    def o(i, key, due, w=1, low=4000, exp=4200, high=4400, acc="cur", cad=30, **k):
        dd = date.fromisoformat(due)
        return {"id": i, "item": "it-" + i, "from": d(dd - timedelta(days=w)), "to": d(dd + timedelta(days=w)), "due": due, "low_cents": low, "expected_cents": exp,
                "high_cents": high, "key": key, "account": acc, "cadence_days": cad, **k}

    t = lambda i, day, c, desc="STREAMCO PARIS", acc="cur", **k: {"id": i, "date": day, "cents": c, "account": acc, "desc": desc, **k}   # noqa: E731
    tdy = "2026-12-20"
    sc: list[tuple[str, str, list[dict], list[dict], dict]] = [
        ("paid-changed-early", tdy, [o("a", "STREAMCO", "2026-12-12"), o("b", "CLOUDBOX", "2026-12-14"), o("c", "GYMDEMO", "2026-12-18")],
         [t("t1", "2026-12-12", -4200), t("t2", "2026-12-15", -4500, "CLOUDBOX 12"), t("t3", "2026-12-15", -4300, "GYMDEMO")], {"auto": True}),
        ("suggested-when-auto-is-off", tdy, [o("a", "STREAMCO", "2026-12-12")], [t("t1", "2026-12-12", -4150)], {}),
        ("review-band-and-out-of-reach", tdy, [o("a", "STREAMCO", "2026-12-12"), o("b", "CLOUDBOX", "2026-12-12"), o("c", "GYMDEMO", "2026-12-12")],
         [t("t1", "2026-12-12", -6000), t("t2", "2026-12-12", -4200, "CLOUDBOX", pending=True), t("t3", "2026-12-12", +4200, "GYMDEMO")], {"auto": True}),
        ("duplicate-charge", tdy, [o("a", "STREAMCO", "2026-12-12")], [t("t1", "2026-12-12", -4200), t("t2", "2026-12-13", -4200)], {"auto": True}),
        ("late-missing-expected", "2027-02-10", [o("a", "STREAMCO", "2026-12-12"), o("b", "STREAMCO", "2027-01-12"), o("c", "STREAMCO", "2027-02-12"),
                                                  o("d", "STREAMCO", "2027-03-12")], [], {}),
        ("annual-missing-after-45-days", "2027-03-10", [o("a", "INSURANCEDEMO", "2027-01-20", w=10, low=60000, exp=61000, high=66000, cad=365),
                                                         o("b", "INSURANCEDEMO", "2027-02-10", w=10, low=60000, exp=61000, high=66000, cad=365)], [], {}),
        ("skipped-and-manual-paid", tdy, [o("a", "STREAMCO", "2026-12-01", decided="skipped"),
                                          o("b", "CLOUDBOX", "2026-12-01", decided="manual_paid", decided_on="2026-12-10"),
                                          o("c", "GYMDEMO", "2026-12-01", decided="manual_paid", decided_on="2026-12-02")], [], {}),
        ("manual-paid-superseded-by-the-booked-payment", tdy, [o("a", "STREAMCO", "2026-12-12", decided="manual_paid", decided_on="2026-12-11")],
         [t("t1", "2026-12-12", -4200)], {"auto": True}),
        ("tie-goes-by-id", tdy, [o("a", "STREAMCO", "2026-12-12"), o("b", "STREAMCO", "2026-12-12")], [t("t1", "2026-12-12", -4200)], {"auto": True}),
        ("the-exact-assignment-beats-the-greedy-one", tdy, [o("a", "STREAMCO", "2026-12-12", w=2), o("b", "STREAMCO", "2026-12-15", w=0)],
         [t("t1", "2026-12-14", -4200), t("t2", "2026-12-10", -4150)], {"auto": True}),
        ("confirmed-and-rejected", tdy, [o("a", "STREAMCO", "2026-12-12", confirmed_tx="t2"), o("b", "CLOUDBOX", "2026-12-12", rejected=["t3"])],
         [t("t1", "2026-12-12", -4200), t("t2", "2026-12-14", -4900), t("t3", "2026-12-12", -4200, "CLOUDBOX"), t("t4", "2026-12-13", -4200, "CLOUDBOX")], {}),
        ("income-occurrence", tdy, [o("a", "EXAMPLE EMPLOYER", "2026-12-05", direction="in", low=240000, exp=250000, high=260000)],
         [t("t1", "2026-12-05", 250000, "VIR SEPA RECU /DE EXAMPLE EMPLOYER"), t("t2", "2026-12-05", -250000, "EXAMPLE EMPLOYER")], {"auto": True}),
        ("anonymous-standing-order-by-account", tdy, [o("a", "", "2026-12-12", acc="cur"), o("b", "", "2026-12-12", acc="sav")],
         [t("t1", "2026-12-12", -4200, "PRLV SEPA ABC", "cur"), t("t2", "2026-12-12", -4200, "PRLV SEPA ABC", "spend")], {"auto": True}),
        ("internal-transfer-decoys-never-match", tdy, [o("a", "", "2026-12-12", acc="cur"), o("b", "", "2026-12-12", acc="sav"), o("c", "", "2026-12-12", acc="spend")],
         [t("t1", "2026-12-12", -4200, "VIR TO OWN", "cur", tipo="trasferimento"), t("t2", "2026-12-12", -4200, "VIR TO OWN", "sav"),
          t("t3", "2026-12-12", -4200, "VIR TO OWN", "spend", manual_spend=True)], {"auto": True, "linked": ["t2"]}),
        ("grace-days-parameter", tdy, [o("a", "STREAMCO", "2026-12-12")], [t("t1", "2026-12-16", -4200)], {"auto": True, "grace_days": 5}),
        ("grace-days-default-is-short", tdy, [o("a", "STREAMCO", "2026-12-12")], [t("t1", "2026-12-16", -4200)], {"auto": True}),
    ]
    out = []
    for name, today, occs, rows, p in sc:
        req = {"today": today, "occurrences": occs, "txs": rows, "params": p}
        out.append({"kind": "expected_match", "name": name, "request": req, "expect": CE.expected_match({**req, "today": date.fromisoformat(today), "txs": _plan_txs(rows)})})
    return out


def reserve_cases() -> list[dict]:
    """The reserve plan (docs/dev/eri-finance-cashflow.md 6, 10.4, CF4): the schedule by largest remainder, funded and fully funded reserves, a due date
    nearer than the runway (catch up, behind), a past due date, no payday at all, the months left, irregular buckets under the cap, exactly at it and just
    over it (the largest is dropped first, a tie by id), no discretionary figure (no cap) and a zero cap. Appended AFTER every other kind."""
    pd = ["2027-01-25", "2027-02-25", "2027-03-25", "2027-04-25", "2027-05-25", "2027-06-25", "2027-07-25", "2027-08-25", "2027-09-25", "2027-10-25"]
    res = lambda i, a, due, f=0: {"id": i, "planned_cents": a, "funded_cents": f, "due": due}   # noqa: E731
    bk = lambda i, a: {"id": i, "annualised_cents": a}   # noqa: E731
    sc = [
        ("annual-by-largest-remainder", "2027-01-10", {"paydays": pd, "reserves": [res("insurance", 61418, "2027-10-14"), res("tax", 18900, "2027-06-01")]}),
        ("hundred-over-three", "2027-01-10", {"paydays": pd[:3], "reserves": [res("a", 100, "2027-04-30")]}),
        ("partly-funded-and-fully-funded", "2027-01-10", {"paydays": pd, "reserves": [res("a", 60000, "2027-10-14", 25000), res("b", 40000, "2027-06-01", 40000), res("c", 40000, "2027-06-01", 50000)]}),
        ("catch-up-behind-the-runway", "2027-01-10", {"paydays": pd, "reserves": [res("soon", 30000, "2027-02-27"), res("next", 30000, "2027-04-02")]}),
        ("a-payday-today-counts-and-the-due-day-does-not", "2027-01-25", {"paydays": pd, "reserves": [res("a", 5000, "2027-02-25")]}),
        ("past-due-and-no-paydays", "2027-03-10", {"paydays": [], "reserves": [res("late", 9000, "2027-03-01"), res("nopay", 9000, "2027-12-01")]}),
        ("months-left-edges", "2027-01-31", {"paydays": pd, "reserves": [res("a", 1000, "2027-02-28"), res("b", 1000, "2027-03-30"), res("c", 12345, "2028-01-31")]}),
        ("runway-parameter", "2027-01-10", {"paydays": pd, "min_runway_periods": 6, "reserves": [res("a", 7000, "2027-05-30")]}),
        ("buckets-under-the-cap", "2027-01-10", {"discretionary_monthly_cents": 200000, "buckets": [bk("tyres", 36000), bk("vet", 24000), bk("repairs", 12001)]}),
        ("buckets-exactly-at-the-cap", "2027-01-10", {"discretionary_monthly_cents": 100000, "irregular_cap_bp": 1000, "buckets": [bk("a", 72000), bk("b", 48000)]}),
        ("buckets-one-cent-over-the-cap", "2027-01-10", {"discretionary_monthly_cents": 99999, "irregular_cap_bp": 1000, "buckets": [bk("a", 72000), bk("b", 48000)]}),
        ("buckets-drop-largest-first-ties-by-id", "2027-01-10", {"discretionary_monthly_cents": 45000, "irregular_cap_bp": 1000,
                                                                "buckets": [bk("c", 24000), bk("a", 24000), bk("b", 24000), bk("d", 6000)]}),
        ("buckets-no-figure-no-cap", "2027-01-10", {"buckets": [bk("a", 24000), bk("b", 1)]}),
        ("buckets-zero-cap", "2027-01-10", {"discretionary_monthly_cents": 0, "buckets": [bk("a", 24000), bk("z", 0)]}),
    ]
    out = []
    for name, today, p in sc:
        out.append({"kind": "reserve_plan", "name": name, "request": {"today": today, "params": p}, "expect": CR.reserve_plan(date.fromisoformat(today), p)})
    return out


def forecast_cases() -> list[dict]:
    """The deterministic core of `cf_forecast` (docs/dev/eri-finance-cashflow.md 9, 10.3, 10.9, CF6): `paths: 0`, the one line with p10 = p50 = p90. A hand-checkable
    month (salary, a bill, a variable-spend history), a probability exactly at one half, a window that straddles today and a past one, month-end clamping and
    a two-month repeat, a weekday-class history with an empty class, pools with a standing transfer and a neutral one, the lowest day inside the period, the first day
    below the buffer, and requests both engines must refuse. Appended AFTER every other kind."""
    def it(i, kind, a, b, low, exp, high, **k):
        return {"id": i, "kind": kind, "window": [a, b], "low_cents": low, "expected_cents": exp, "high_cents": high, **k}
    hist = [1200, 0, 3400, 800, 0, 5000, 2500] * 4
    base = {"today": "2027-01-10", "horizon_days": 30, "paths": 0, "seed": 7}
    sc = [
        ("a-month-by-hand", {**base, "start_balance_cents": 184000, "buffer_cents": 60000, "period_days": 16,
                             "items": [it("salary", "income", "2027-01-26", "2027-01-28", 240000, 240000, 240000, p=0.98, repeat={"every_months": 1}),
                                       it("phone", "bill", "2027-01-12", "2027-01-14", 4200, 4200, 4200, repeat={"every_months": 1}),
                                       it("rent", "bill", "2027-02-01", "2027-02-01", 90000, 90000, 90000),
                                       it("insurance", "bill", "2027-10-01", "2027-10-20", 56000, 61000, 66000, p=0.97)],
                             "variable": {"daily_history_cents": hist, "dates_from": "2026-12-13", "weekday_aware": True}}),
        ("not-weekday-aware", {**base, "start_balance_cents": 50000, "items": [], "variable": {"daily_history_cents": hist, "dates_from": "2026-12-13", "weekday_aware": False}}),
        ("an-empty-weekday-class-takes-the-overall-mean", {**base, "horizon_days": 14, "start_balance_cents": 10000, "variable": {"daily_history_cents": [1000, 2001, 5], "dates_from": "2027-01-04"}}),
        ("probability-at-one-half-counts", {**base, "horizon_days": 10, "start_balance_cents": 0, "items": [it("a", "income", "2027-01-12", "2027-01-12", 100, 100, 100, p=0.5),
                                                                                                          it("b", "income", "2027-01-13", "2027-01-13", 200, 200, 200, p=0.49),
                                                                                                          it("c", "bill", "2027-01-14", "2027-01-14", 50, 50, 50, p=0.0)]}),
        ("straddling-today-and-past", {**base, "horizon_days": 10, "start_balance_cents": 1000, "items": [it("straddle", "bill", "2027-01-08", "2027-01-16", 300, 300, 300),
                                                                                                          it("straddle-late-mid", "bill", "2027-01-05", "2027-01-11", 70, 70, 70),
                                                                                                          it("past", "bill", "2027-01-01", "2027-01-09", 900, 900, 900),
                                                                                                          it("today", "income", "2027-01-10", "2027-01-10", 25, 25, 25)]}),
        ("month-end-clamp-and-two-month-repeat", {**base, "today": "2027-01-30", "horizon_days": 100, "start_balance_cents": 0,
                                                  "items": [it("end-of-month", "bill", "2027-01-31", "2027-01-31", 100, 100, 100, repeat={"every_months": 1}),
                                                            it("bimonthly", "income", "2027-02-27", "2027-03-01", 1000, 1000, 1000, repeat={"every_months": 2})]}),
        ("first-day-below-the-buffer", {**base, "start_balance_cents": 30000, "buffer_cents": 20000, "items": [it("a", "bill", "2027-01-15", "2027-01-15", 5000, 5000, 5000),
                                                                                                               it("b", "bill", "2027-01-20", "2027-01-20", 8000, 8000, 8000)]}),
        ("never-below-the-buffer", {**base, "start_balance_cents": 30000, "buffer_cents": 100, "items": [it("a", "bill", "2027-01-15", "2027-01-15", 5000, 5000, 5000)]}),
        ("negative-balance-and-the-lowest-day", {**base, "horizon_days": 20, "start_balance_cents": -500, "period_days": 5,
                                                 "items": [it("up", "income", "2027-01-12", "2027-01-12", 400, 400, 400), it("down", "bill", "2027-01-14", "2027-01-14", 900, 900, 900),
                                                           it("up2", "income", "2027-01-25", "2027-01-25", 5000, 5000, 5000)]}),
        ("pools-with-a-standing-transfer", {**base, "pools": [{"id": "income", "kind": "personal", "start_balance_cents": 200000, "buffer_cents": 50000},
                                                              {"id": "home", "kind": "household", "start_balance_cents": 10000, "buffer_cents": 20000},
                                                              {"id": "put-by", "kind": "savings", "start_balance_cents": 500000}],
                                           "items": [it("salary", "income", "2027-01-25", "2027-01-25", 300000, 300000, 300000, repeat={"every_months": 1}),
                                                     it("rent", "bill", "2027-01-18", "2027-01-18", 90000, 90000, 90000, pool="home"),
                                                     it("phone", "bill", "2027-01-15", "2027-01-15", 3000, 3000, 3000)],
                                           "transfers": [{"id": "to-home", "from": "income", "to": "home", "window": ["2027-01-14", "2027-01-16"], "expected_cents": 80000, "repeat": {"every_months": 1}},
                                                         {"id": "inside", "from": "income", "to": "income", "window": ["2027-01-12", "2027-01-12"], "expected_cents": 999},
                                                         {"id": "save", "from": "income", "to": "put-by", "window": ["2027-01-26", "2027-01-26"], "expected_cents": 20000}],
                                           "variable": {"daily_history_cents": hist, "dates_from": "2026-12-13", "pool": "income"}, "period_days": 20}),
        ("two-personal-pools-and-a-standing-top-up", {**base, "pools": [{"id": "personal", "kind": "personal", "start_balance_cents": 40000, "buffer_cents": 20000},
                                                                        {"id": "personal_income", "kind": "personal", "start_balance_cents": 150000, "buffer_cents": 0}],
                                                      "items": [it("salary", "income", "2027-01-25", "2027-01-25", 300000, 300000, 300000, repeat={"every_months": 1}, pool="personal_income"),
                                                                it("phone", "bill", "2027-01-15", "2027-01-15", 3000, 3000, 3000, pool="personal"),
                                                                it("rent", "bill", "2027-01-31", "2027-01-31", 90000, 90000, 90000, pool="personal")],
                                                      "transfers": [{"id": "top_up", "from": "personal_income", "to": "personal", "window": ["2027-01-12", "2027-01-12"], "expected_cents": 100000,
                                                                     "repeat": {"every_months": 1}}],
                                                      "variable": {"daily_history_cents": hist, "dates_from": "2026-12-13", "pool": "personal"}, "period_days": 20}),
        ("a-lonely-income-over-the-horizon-edge", {**base, "horizon_days": 5, "start_balance_cents": 0, "items": [it("edge", "income", "2027-01-15", "2027-01-15", 10, 10, 10), it("out", "income", "2027-01-16", "2027-01-16", 10, 10, 10)]}),
    ]
    bad = [
        ("refused-a-window-that-ends-before-it-starts", {**base, "items": [it("a", "bill", "2027-01-15", "2027-01-14", 1, 1, 1)]}),
        ("refused-low-above-expected", {**base, "items": [it("a", "bill", "2027-01-15", "2027-01-15", 5, 1, 9)]}),
        ("refused-a-probability-above-one", {**base, "items": [it("a", "bill", "2027-01-15", "2027-01-15", 1, 1, 1, p=1.5)]}),
        ("refused-an-unknown-pool", {**base, "items": [it("a", "bill", "2027-01-15", "2027-01-15", 1, 1, 1, pool="nope")]}),
        ("refused-two-items-with-one-id", {**base, "items": [it("a", "bill", "2027-01-15", "2027-01-15", 1, 1, 1), it("a", "income", "2027-01-15", "2027-01-15", 1, 1, 1)]}),
        ("refused-a-horizon-above-120", {**base, "horizon_days": 121}),
        ("refused-top-level-balance-with-pools", {**base, "start_balance_cents": 5, "pools": [{"id": "a", "kind": "personal", "start_balance_cents": 1}]}),
        ("refused-too-many-cells", {**base, "paths": 20000, "horizon_days": 120}),
        ("refused-a-repeat-of-zero-months", {**base, "items": [it("a", "bill", "2027-01-15", "2027-01-15", 1, 1, 1, repeat={"every_months": 0})]}),
    ]
    out = []
    for name, p in sc:
        out.append({"kind": "cf_forecast", "name": name, "request": {"params": p}, "expect": CF.forecast(p)})
    for name, p in bad:
        try:
            CF.forecast(p)
        except ValueError:
            out.append({"kind": "cf_forecast", "name": name, "request": {"params": p}, "expect": {"error": True}})
        else:
            raise SystemExit(f"{name} should be refused")
    return out


def appendix_cases() -> list[dict]:
    """The goal ETA and the debt payoff of the cash-flow appendix (docs/dev/eri-finance-cashflow.md A.1, A.2, CF13): integer cents, no floating point on either side.
    Goals: a hand-checkable zero-rate plan and its what-ifs, a rate (daily compounding on actual days), a target already reached, one not reached in the list, paydays in
    the past or repeated or today, a target date with and without a rate, an empty list; debts: the three reference debts under snowball, avalanche, custom and
    no rolling, a minimum below the interest (never amortises), a balance of zero, equal rates (ties by id), a short horizon, a minimum capped at the balance, an extra
    larger than everything (the cascade), a start in December, and the requests both sides must refuse. Appended AFTER every other kind."""
    monthly = [f"2027-{m:02d}-25" for m in range(1, 13)]
    g = {"today": "2027-01-10", "target_cents": 100000, "current_cents": 10000, "contribution_cents": 20000, "paydays": monthly}
    goals = [
        ("goal-by-hand-zero-rate", {**g, "what_if": [{"extra_cents": 0}, {"extra_cents": 10000}, {"extra_cents": 80000}]}),
        ("goal-with-a-rate", {**g, "annual_rate_bp": 300, "contribution_cents": 15000, "what_if": [{"extra_cents": 5000}]}),
        ("goal-a-high-rate-and-a-year", {**g, "annual_rate_bp": 1200, "contribution_cents": 5000, "target_cents": 400000, "what_if": [{"extra_cents": 20000}]}),
        ("goal-already-reached", {**g, "current_cents": 100000, "what_if": [{"extra_cents": 100}]}),
        ("goal-not-reached-in-the-list", {**g, "contribution_cents": 1000, "what_if": [{"extra_cents": 2000}, {"extra_cents": 50000}]}),
        ("goal-past-and-repeated-paydays", {**g, "paydays": ["2026-12-25", "2027-01-25", "2027-01-25", "2027-02-25", "2027-03-25", "2027-04-25", "2027-05-25", "2027-06-25"]}),
        ("goal-a-payday-today", {**g, "paydays": ["2027-01-10", "2027-02-10", "2027-03-10", "2027-04-10", "2027-05-10"], "contribution_cents": 25000}),
        ("goal-no-paydays", {**g, "paydays": [], "what_if": [{"extra_cents": 5}]}),
        ("goal-target-date-zero-rate", {**g, "target_date": "2027-04-30", "what_if": [{"extra_cents": 5000}]}),
        ("goal-target-date-with-a-rate", {**g, "annual_rate_bp": 500, "target_date": "2027-06-30", "contribution_cents": 0}),
        ("goal-target-date-before-any-payday", {**g, "target_date": "2027-01-20"}),
        ("goal-target-date-already-reached", {**g, "current_cents": 100001, "target_date": "2027-05-01"}),
        ("goal-an-irregular-pay-calendar", {**g, "paydays": ["2027-01-12", "2027-01-31", "2027-03-02", "2027-03-03", "2027-07-15"], "contribution_cents": 30000, "target_date": "2027-03-03"}),
    ]
    bad_goals = [
        ("goal-refused-a-bad-date", {**g, "today": "2027-13-01"}),
        ("goal-refused-an-alternative-iso-form", {**g, "today": "20270110"}),
        ("goal-refused-a-zero-target", {**g, "target_cents": 0}),
        ("goal-refused-a-negative-current", {**g, "current_cents": -1}),
        ("goal-refused-a-float-amount", {**g, "contribution_cents": 10.5}),
        ("goal-refused-a-rate-above-the-cap", {**g, "annual_rate_bp": 10001}),
        ("goal-refused-a-negative-extra", {**g, "what_if": [{"extra_cents": -1}]}),
        ("goal-refused-an-unknown-field", {**g, "currency": "EUR"}),
        ("goal-refused-too-far", {**g, "paydays": ["2050-01-01"]}),
    ]
    three = [{"id": "card", "balance_cents": 250000, "apr_bp": 2200, "min_payment_cents": 6000}, {"id": "loan", "balance_cents": 600000, "apr_bp": 400, "min_payment_cents": 12000},
             {"id": "shop", "balance_cents": 80000, "apr_bp": 600, "min_payment_cents": 2500}]
    d = {"start": "2027-01", "debts": three}
    debts = [
        ("debt-reference-minimums-only", {**d, "strategy": "avalanche"}),
        ("debt-reference-snowball-extra-100", {**d, "strategy": "snowball", "extra_cents": 10000}),
        ("debt-reference-avalanche-extra-100", {**d, "strategy": "avalanche", "extra_cents": 10000}),
        ("debt-reference-custom-order", {**d, "strategy": "custom", "order": ["loan", "shop"], "extra_cents": 10000}),
        ("debt-reference-no-rolling", {**d, "strategy": "avalanche", "extra_cents": 10000, "roll_freed_minimums": False}),
        ("debt-minimum-below-interest", {"start": "2027-03", "strategy": "snowball", "extra_cents": 0, "debts": [{"id": "a", "balance_cents": 1000000, "apr_bp": 2400, "min_payment_cents": 15000}, {"id": "b", "balance_cents": 50000, "apr_bp": 0, "min_payment_cents": 10000}]}),
        ("debt-never-amortises-without-rolling", {"start": "2027-03", "strategy": "snowball", "extra_cents": 0, "roll_freed_minimums": False, "max_months": 60, "debts": [{"id": "a", "balance_cents": 1000000, "apr_bp": 2400, "min_payment_cents": 15000}, {"id": "b", "balance_cents": 50000, "apr_bp": 0, "min_payment_cents": 10000}]}),
        ("debt-extra-rescues-a-low-minimum", {"start": "2027-03", "strategy": "avalanche", "extra_cents": 30000, "debts": [{"id": "a", "balance_cents": 1000000, "apr_bp": 2400, "min_payment_cents": 15000}, {"id": "b", "balance_cents": 50000, "apr_bp": 0, "min_payment_cents": 10000}]}),
        ("debt-a-zero-balance-and-zero-rate", {"start": "2027-06", "strategy": "snowball", "extra_cents": 2500, "debts": [{"id": "gone", "balance_cents": 0, "apr_bp": 900, "min_payment_cents": 5000}, {"id": "free", "balance_cents": 30000, "apr_bp": 0, "min_payment_cents": 5000}]}),
        ("debt-equal-rates-ties-by-id", {"start": "2027-01", "strategy": "avalanche", "extra_cents": 5000, "debts": [{"id": "b", "balance_cents": 90000, "apr_bp": 1000, "min_payment_cents": 4000}, {"id": "a", "balance_cents": 90000, "apr_bp": 1000, "min_payment_cents": 4000}]}),
        ("debt-a-short-horizon", {**d, "strategy": "snowball", "extra_cents": 10000, "max_months": 12}),
        ("debt-minimum-capped-at-the-balance", {"start": "2027-01", "strategy": "snowball", "debts": [{"id": "x", "balance_cents": 3000, "apr_bp": 1800, "min_payment_cents": 9000}]}),
        ("debt-an-extra-larger-than-everything", {**d, "strategy": "avalanche", "extra_cents": 5000000}),
        ("debt-start-in-december", {"start": "2027-12", "strategy": "avalanche", "extra_cents": 2000, "debts": [{"id": "z", "balance_cents": 25000, "apr_bp": 1500, "min_payment_cents": 5000, "due_day": 5}]}),
        ("debt-a-long-schedule-is-capped", {"start": "2027-01", "strategy": "avalanche", "max_months": 1200, "debts": [{"id": "z", "balance_cents": 100000000, "apr_bp": 100, "min_payment_cents": 90000}]}),
    ]
    bad_debts = [
        ("debt-refused-a-bad-start", {**d, "start": "2027-1"}),
        ("debt-refused-an-unknown-strategy", {**d, "strategy": "random"}),
        ("debt-refused-no-debts", {**d, "debts": []}),
        ("debt-refused-two-debts-with-one-id", {**d, "debts": [three[0], three[0]]}),
        ("debt-refused-a-custom-order-with-a-stranger", {**d, "strategy": "custom", "order": ["nobody"]}),
        ("debt-refused-an-order-without-custom", {**d, "strategy": "snowball", "order": ["card"]}),
        ("debt-refused-a-negative-balance", {**d, "debts": [{**three[0], "balance_cents": -1}]}),
        ("debt-refused-a-due-day-of-32", {**d, "debts": [{**three[0], "due_day": 32}]}),
        ("debt-refused-max-months-above-the-cap", {**d, "max_months": 1201}),
        ("debt-refused-an-unknown-field", {**d, "currency": "EUR"}),
    ]
    out = []
    for name, p in goals:
        out.append({"kind": "cf_goal_eta", "name": name, "request": {"params": p}, "expect": AP.goal_eta(p)})
    for name, p in debts:
        out.append({"kind": "cf_debt_payoff", "name": name, "request": {"params": p}, "expect": AP.debt_payoff(p)})
    for kind, fn, rows in (("cf_goal_eta", AP.goal_eta, bad_goals), ("cf_debt_payoff", AP.debt_payoff, bad_debts)):
        for name, p in rows:
            try:
                fn(p)
            except ValueError:
                out.append({"kind": kind, "name": name, "request": {"params": p}, "expect": {"error": True}})
            else:
                raise SystemExit(f"{name} should be refused")
    return out


def fx_transfer_cases() -> list[dict]:
    """The FX tolerance of an own-account transfer across two currencies: 1.5% on a weekday range, 3% when a Saturday or a Sunday is inside
    the range (2026-12-03 is a Thursday). The Python once tested Friday/Saturday instead; these cases hold both sides to Saturday/Sunday."""
    accts = [{"id": "eur", "name": "Everyday", "kind": "bank", "mask": "1111", "currency": "EUR", "is_card": False},
             {"id": "usd", "name": "Dollar", "kind": "bank", "mask": "2222", "currency": "USD", "is_card": False}]
    plan_accts = [PlanAccount("eur", "Everyday", "bank", "1111"), PlanAccount("usd", "Dollar", "bank", "2222")]
    rate = 0.92
    rate_fn = lambda day, ccy: 1.0 if ccy == "EUR" else rate   # noqa: E731
    sc = [("thu-to-fri-two-percent", "2026-12-03", "2026-12-04", 10652), ("fri-to-mon-two-percent", "2026-12-04", "2026-12-07", 10652),
          ("saturday-alone-two-percent", "2026-12-05", "2026-12-05", 10652), ("sunday-alone-two-percent", "2026-12-06", "2026-12-06", 10652),
          ("fri-alone-two-percent", "2026-12-04", "2026-12-04", 10652), ("mon-to-tue-two-percent", "2026-12-07", "2026-12-08", 10652),
          ("thu-to-fri-one-percent", "2026-12-03", "2026-12-04", 10761), ("fri-to-mon-four-percent", "2026-12-04", "2026-12-07", 10435),
          ("sunday-to-monday-two-percent", "2026-12-06", "2026-12-07", 10652)]
    out = []
    for name, od, idy, ai in sc:
        rows = [{"id": "o1", "date": od, "cents": -10000, "account": "eur", "desc": "VIR VERS 2222 TRANSFER", "currency": "EUR"},
                {"id": "i1", "date": idy, "cents": ai, "account": "usd", "desc": "VIR DE 1111 TRANSFER", "currency": "USD"}]
        today = date(2026, 12, 10)
        txs = [PlanTx(r["id"], date.fromisoformat(r["date"]), r["cents"], r["account"], r["desc"], tipo="", currency=r["currency"]) for r in rows]
        pairs = T.candidate_pairs(txs, {a.id: a for a in plan_accts}, today, T.Params(rate=rate_fn))
        out.append({"kind": "fx_transfers", "name": name, "request": {"today": d(today), "accounts": accts, "txs": rows, "rates": [{"currency": "USD", "rate": rate}]},
                    "expect": sorted([[p.out.id, p.inn.id, p.kind, p.fx_cost_cents] for p in pairs])})
    return out


def coverage_cases() -> list[dict]:
    """The deterministic core of `cf_coverage` (docs/dev/eri-finance-cashflow.md 9.4, 9.5, 10.7, CF7): `paths: 0`. A hand-checkable month (covered), a short one with
    its levers (a later income that would cover it), a rising variable-spend trend over a year (the damped slope beyond three months), a flat trend, earmarks (an
    expense's own funds and an earlier funded one), pools (the margin on the paying pool), an income below plan, paydays, an expense in the past or beyond the months,
    a month that ends tomorrow, and requests both engines must refuse. Appended AFTER the forecast cases."""
    def fl(i, a, b, exp, **k):
        return {"id": i, "window": [a, b], "expected_cents": exp, **k}

    def bg(i, a, b, low, exp, high, **k):
        return {"id": i, "window": [a, b], "low_cents": low, "expected_cents": exp, "high_cents": high, **k}
    base = {"today": "2027-01-10", "months": 12, "paths": 0, "seed": 3}
    rising = [58000, 59000, 61000, 60000, 62000, 63000, 62000, 64000, 66000, 67000, 70000, 74000]
    sc = [
        ("a-hand-line-covered", {**base, "months": 1, "start_balance_cents": 10000, "incomes": [fl("pay", "2027-01-20", "2027-01-20", 5000)],
                                 "fixed": [fl("phone", "2027-01-15", "2027-01-15", 2000)], "big": [bg("tax", "2027-01-25", "2027-01-25", 3000, 3000, 3000)]}),
        ("short-with-a-later-income-that-would-cover-it", {**base, "months": 2, "start_balance_cents": 10000, "buffer_cents": 1000,
                                                           "incomes": [fl("pay", "2027-01-20", "2027-01-20", 5000), fl("bonus", "2027-02-05", "2027-02-05", 30000)],
                                                           "fixed": [fl("phone", "2027-01-15", "2027-01-15", 2000)], "paydays": ["2027-01-20", "2027-02-05"],
                                                           "big": [bg("roof", "2027-01-25", "2027-01-28", 18000, 20000, 22000)]}),
        ("watch-between-zero-and-twenty-percent", {**base, "months": 1, "start_balance_cents": 10000, "big": [bg("a", "2027-01-25", "2027-01-25", 9000, 9500, 9500)]}),
        ("insurance-in-october-with-a-rising-trend", {**base, "start_balance_cents": 184000, "buffer_cents": 60000, "paydays": ["2027-01-26", "2027-02-26", "2027-03-26", "2027-04-26"],
                                                      "incomes": [fl("salary", "2027-01-26", "2027-01-28", 240000, p=0.98, repeat={"every_months": 1})],
                                                      "fixed": [fl("rent", "2027-02-01", "2027-02-01", 90000, repeat={"every_months": 1}), fl("phone", "2027-01-12", "2027-01-14", 4200, repeat={"every_months": 1})],
                                                      "big": [bg("insurance", "2027-10-01", "2027-10-20", 56000, 61000, 66000, p=0.97), bg("holiday", "2027-07-10", "2027-07-20", 90000, 120000, 150000)],
                                                      "variable": {"monthly_history_cents": rising}}),
        ("the-same-with-a-flat-trend", {**base, "start_balance_cents": 184000, "buffer_cents": 60000,
                                        "incomes": [fl("salary", "2027-01-26", "2027-01-28", 240000, p=0.98, repeat={"every_months": 1})],
                                        "fixed": [fl("rent", "2027-02-01", "2027-02-01", 90000, repeat={"every_months": 1})],
                                        "big": [bg("insurance", "2027-10-01", "2027-10-20", 56000, 61000, 66000, p=0.97)], "variable": {"monthly_history_cents": rising, "trend": "flat"}}),
        ("eighteen-months-the-slope-damped-beyond-three", {**base, "months": 18, "start_balance_cents": 500000, "incomes": [fl("salary", "2027-01-26", "2027-01-26", 250000, repeat={"every_months": 1})],
                                                          "big": [bg("car", "2028-06-10", "2028-06-30", 800000, 900000, 1000000)], "variable": {"monthly_history_cents": [100000, 110000, 120000]}}),
        ("a-falling-trend-never-below-zero", {**base, "months": 6, "start_balance_cents": 1000, "big": [bg("x", "2027-06-15", "2027-06-15", 1, 1, 1)], "variable": {"monthly_history_cents": [30000, 10000, 1000]}}),
        ("earmarks-pay-for-their-own-expense", {**base, "months": 6, "start_balance_cents": 50000, "earmarks": [{"reserve": "tax", "funded_cents": 40000}, {"reserve": "boiler", "funded_cents": 10000}],
                                                "big": [bg("boiler", "2027-02-10", "2027-02-10", 30000, 30000, 30000), bg("tax", "2027-05-10", "2027-05-10", 60000, 70000, 80000)]}),
        ("pools-the-margin-is-on-the-paying-pool", {**base, "months": 3, "pools": [{"id": "income", "kind": "personal", "start_balance_cents": 200000, "buffer_cents": 20000},
                                                                                     {"id": "home", "kind": "household", "start_balance_cents": 30000, "buffer_cents": 10000}],
                                                    "incomes": [fl("salary", "2027-01-25", "2027-01-25", 300000, repeat={"every_months": 1})],
                                                    "fixed": [fl("rent", "2027-02-01", "2027-02-01", 90000, repeat={"every_months": 1}, pool="home")],
                                                    "transfers": [{"id": "to-home", "from": "income", "to": "home", "window": ["2027-01-26", "2027-01-26"], "expected_cents": 80000, "repeat": {"every_months": 1}}],
                                                    "big": [bg("roof", "2027-03-15", "2027-03-15", 100000, 110000, 120000, pool="home"), bg("car", "2027-03-20", "2027-03-20", 40000, 50000, 60000)],
                                                    "variable": {"monthly_history_cents": [90000, 90000, 90000], "pool": "income"}}),
        ("an-income-below-plan-and-an-earlier-expense", {**base, "months": 4, "start_balance_cents": 20000, "incomes": [fl("pay", "2027-01-25", "2027-01-25", 100000, p=0.8, repeat={"every_months": 1})],
                                                         "big": [bg("a", "2027-02-10", "2027-02-10", 40000, 50000, 60000), bg("b", "2027-04-10", "2027-04-10", 40000, 45000, 50000)]}),
        ("past-and-beyond-the-months-are-skipped", {**base, "months": 2, "start_balance_cents": 1000, "big": [bg("past", "2026-12-01", "2026-12-20", 1, 1, 1), bg("far", "2027-06-01", "2027-06-01", 1, 1, 1),
                                                                                                             bg("straddle", "2027-01-05", "2027-01-15", 100, 100, 100)]}),
        ("the-month-ends-tomorrow", {**base, "today": "2027-01-30", "months": 1, "start_balance_cents": 5000, "big": [bg("x", "2027-01-31", "2027-01-31", 100, 100, 100)], "variable": {"monthly_history_cents": [31000, 31000, 31000]}}),
        ("a-window-that-starts-today-uses-the-opening-balance", {**base, "months": 1, "start_balance_cents": 7000, "buffer_cents": 500, "big": [bg("x", "2027-01-10", "2027-01-12", 6000, 6500, 7000)]}),
    ]
    bad = [
        ("refused-no-months", {**base, "months": 0}),
        ("refused-nineteen-months", {**base, "months": 19}),
        ("refused-two-months-of-history", {**base, "variable": {"monthly_history_cents": [1, 2]}}),
        ("refused-an-unknown-trend", {**base, "variable": {"monthly_history_cents": [1, 2, 3], "trend": "up"}}),
        ("refused-an-earmark-for-no-expense", {**base, "earmarks": [{"reserve": "nope", "funded_cents": 5}], "big": [bg("a", "2027-02-10", "2027-02-10", 1, 1, 1)]}),
        ("refused-an-unknown-field", {**base, "colour": "red"}),
        ("refused-an-unknown-variable-pool", {**base, "variable": {"monthly_history_cents": [1, 2, 3], "pool": "nope"}}),
        ("refused-low-above-expected", {**base, "big": [bg("a", "2027-02-10", "2027-02-10", 9, 1, 9)]}),
        ("refused-two-expenses-with-one-id", {**base, "big": [bg("a", "2027-02-10", "2027-02-10", 1, 1, 1), bg("a", "2027-03-10", "2027-03-10", 1, 1, 1)]}),
        ("refused-too-many-cells", {**base, "paths": 20000}),
    ]
    out = []
    for name, p in sc:
        out.append({"kind": "cf_coverage", "name": name, "request": {"params": p}, "expect": CV.coverage(p)})
    for name, p in bad:
        try:
            CV.coverage(p)
        except ValueError:
            out.append({"kind": "cf_coverage", "name": name, "request": {"params": p}, "expect": {"error": True}})
        else:
            raise SystemExit(f"{name} should be refused")
    return out


def distribute_cases() -> list[dict]:
    """The arithmetic of the Allocation (docs/dev/eri-finance-cashflow.md 12, CF8), Python only (10.1: the Rust crates do not read this kind): the proportional reduction of the
    flexible targets by largest remainder, never below what is already spent, and the starting split scaled down to the pool. A hand-checkable cut, ties to the smaller id, a floor
    that binds, floors that do not fit, a pool at zero and below, an exact fit, and the requests that must be refused. Appended AFTER the forecast cases."""
    def r(i, target, spent=0):
        return {"id": i, "target_cents": target, "spent_cents": spent}
    red = [
        ("fits-nothing-to-cut", 60000, [r("dining", 20000), r("gifts", 5000)]),
        ("exact-fit", 25000, [r("dining", 20000), r("gifts", 5000)]),
        ("a-hand-cut-in-proportion", 60000, [r("dining", 40000), r("gifts", 20000), r("fun", 10000)]),
        ("one-cent-leftover-goes-to-the-largest-fraction", 100, [r("a", 40), r("b", 40), r("c", 30)]),
        ("ties-go-to-the-smaller-id", 10, [r("b", 7), r("a", 7), r("c", 7)]),
        ("a-floor-that-binds-the-others-give-more", 30000, [r("dining", 30000, 25000), r("gifts", 20000, 0), r("fun", 10000, 0)]),
        ("spent-above-target-is-the-target", 5000, [r("dining", 3000, 9000), r("gifts", 4000, 0)]),
        ("floors-do-not-fit", 10000, [r("dining", 30000, 25000), r("gifts", 20000, 15000)]),
        ("a-pool-at-zero", 0, [r("dining", 3000, 1000), r("gifts", 2000, 0)]),
        ("a-negative-pool", -5000, [r("dining", 3000, 1000), r("gifts", 2000, 0)]),
        ("nothing-spent-everything-cut", 0, [r("dining", 3000), r("gifts", 2000)]),
        ("one-envelope", 7777, [r("only", 10000, 2000)]),
        ("no-envelopes", 1000, []),
        ("a-zero-target-never-gives", 100, [r("zero", 0), r("some", 500)]),
    ]
    sug = [
        ("suggestion-fits-as-it-is", 100000, [("dining", 30000), ("gifts", 5000)]),
        ("suggestion-scaled-down-to-the-pool", 30000, [("dining", 30000), ("gifts", 20000), ("fun", 10000)]),
        ("suggestion-ties-go-to-the-smaller-id", 10, [("b", 7), ("a", 7), ("c", 7)]),
        ("suggestion-with-no-pool", 0, [("dining", 3000)]),
        ("suggestion-with-a-negative-pool", -100, [("dining", 3000)]),
        ("suggestion-of-nothing", 5000, [("dining", 0), ("gifts", 0)]),
    ]
    bad = [
        ("refused-a-negative-target", "reduce", 100, [r("a", -1)]),
        ("refused-two-envelopes-with-one-id", "reduce", 100, [r("a", 1), r("a", 2)]),
        ("refused-a-float-pool", "reduce", 1.5, [r("a", 1)]),
        ("refused-an-empty-id", "reduce", 100, [r("", 1)]),
        ("refused-a-negative-median", "suggest", 100, [{"id": "a", "median_cents": -5}]),
    ]
    out = []
    for name, pool, rows in red:
        out.append({"kind": "cf_distribute", "name": name, "request": {"op": "reduce", "pool_cents": pool, "rows": rows}, "expect": CDI.reduce_proportionally(pool, rows)})
    for name, pool, pairs in sug:
        rows = [{"id": i, "median_cents": m} for i, m in pairs]
        out.append({"kind": "cf_distribute", "name": name, "request": {"op": "suggest", "pool_cents": pool, "rows": rows}, "expect": CDI.suggest_split(pool, rows)})
    for name, op, pool, rows in bad:
        try:
            (CDI.reduce_proportionally if op == "reduce" else CDI.suggest_split)(pool, rows)
        except ValueError:
            out.append({"kind": "cf_distribute", "name": name, "request": {"op": op, "pool_cents": pool, "rows": rows}, "expect": {"error": True}})
        else:
            raise SystemExit(f"{name} should be refused")
    return out


def report_cases() -> list[dict]:
    """The monthly report and the best month (docs/dev/eri-finance-cashflow.md 17, CF9), Python only (10.1: the Rust crates do not read this kind). Hand-checkable months (in, bills,
    spending, kept), a transfer, an investment, a pending row and another account's movement left out, a refund counted as income, the recurring payments as bills, the donut by envelope
    with the uncategorised part first, a tie going to the latest month, the current month and a month the history does not cover never winning, a month with no income (no share), the set-aside
    on the current month only, and requests that must be refused. Appended AFTER the forecast cases."""
    def row(day, cents, key="", cat="", acc="cur", tipo="uscita", **k):
        return {"day": day, "cents": cents, "account": acc, "key": key, "category": cat, "tipo": tipo, **k}
    env = [{"id": "e-dining", "name": "Dining", "categories": ["dining", "bars"]}, {"id": "e-gifts", "name": "Gifts", "categories": ["gifts"]}]
    fixed = [{"key": "PHONECO", "account": "cur"}, {"key": "RENTLAND", "account": "cur"}]
    base = {"today": "2027-01-15", "months": 4, "personal": ["cur"], "fixed": fixed, "envelopes": env, "set_aside_cents": 25000, "history_from": "2026-10-01"}
    oct_ = [row("2026-10-25", 200000, "SALARY", "", tipo="entrata"), row("2026-10-03", -3000, "PHONECO"), row("2026-10-01", -90000, "RENTLAND"), row("2026-10-08", -12000, "SHOP", "dining"),
            row("2026-10-20", -5000, "GIFTSHOP", "gifts"), row("2026-10-21", -2500, "MISC", "")]
    nov = [row("2026-11-25", 200000, "SALARY", tipo="entrata"), row("2026-11-03", -3000, "PHONECO"), row("2026-11-01", -90000, "RENTLAND"), row("2026-11-08", -12000, "SHOP", "dining"),
           row("2026-11-20", -5000, "GIFTSHOP", "gifts"), row("2026-11-21", -2500, "MISC", "")]                                   # the same as October: a tie, the latest wins
    dec = [row("2026-12-25", 200000, "SALARY", tipo="entrata"), row("2026-12-03", -3000, "PHONECO"), row("2026-12-01", -90000, "RENTLAND"), row("2026-12-08", -30000, "SHOP", "dining"),
           row("2026-12-12", 4000, "REFUND", "dining", tipo="entrata"), row("2026-12-14", -50000, "TRANSFER", "", tipo="trasferimento"), row("2026-12-15", -70000, "ETFBUY", "", tipo="investimento"),
           row("2026-12-16", -9999, "COFFEE", "dining", pending=True), row("2026-12-17", -1234, "OTHERACC", "dining", acc="hh")]
    jan = [row("2027-01-02", -3000, "PHONECO"), row("2027-01-01", -90000, "RENTLAND"), row("2027-01-09", -4000, "SHOP", "bars")]       # the current month: no pay yet, never the best
    sc = [
        ("a-tie-goes-to-the-latest-and-the-current-month-never-wins", {**base, "rows": oct_ + nov + dec + jan}),
        ("no-month-wins-without-history", {**base, "history_from": None, "rows": oct_ + nov}),
        ("a-month-the-history-does-not-cover-is-not-full", {**base, "history_from": "2026-11-10", "rows": oct_ + nov + dec + jan}),
        ("a-month-with-no-income-has-no-share", {**base, "months": 1, "rows": jan}),
        ("two-months-the-current-one-is-partial", {**base, "months": 2, "today": "2026-12-20", "rows": nov + dec}),
        ("the-donut-puts-the-uncategorised-first", {**base, "months": 3, "rows": [row("2026-11-02", -100, "A", "gifts"), row("2026-11-03", -300, "B", "dining"), row("2026-11-04", -50, "C", ""), row("2026-12-04", -500, "D", "dining")]}),
        ("no-envelopes-everything-uncategorised", {**base, "months": 2, "envelopes": [], "rows": nov + dec}),
        ("no-personal-account-nothing-counts", {**base, "personal": [], "rows": oct_}),
        ("nothing-at-all", {**base, "rows": []}),
        ("no-set-aside-known", {**base, "set_aside_cents": None, "months": 1, "rows": jan}),
        ("twenty-four-months-window", {**base, "months": 24, "history_from": "2025-02-01", "rows": oct_ + dec}),
    ]
    bad = [
        ("refused-no-months", {**base, "months": 0, "rows": []}),
        ("refused-twenty-five-months", {**base, "months": 25, "rows": []}),
        ("refused-a-bad-date", {**base, "rows": [row("soon", -1)]}),
        ("refused-a-float-amount", {**base, "rows": [row("2027-01-02", -1.5)]}),
        ("refused-an-unknown-field", {**base, "colour": "red", "rows": []}),
        ("refused-two-envelopes-with-one-id", {**base, "envelopes": env + [env[0]], "rows": []}),
        ("refused-the-reserved-envelope-id", {**base, "envelopes": [{"id": "_uncategorised", "name": "x", "categories": []}], "rows": []}),
        ("refused-a-negative-set-aside", {**base, "set_aside_cents": -1, "rows": []}),
    ]
    out = []
    for name, p in sc:
        out.append({"kind": "cf_report", "name": name, "request": {"params": p}, "expect": CRP.report(p)})
    for name, p in bad:
        try:
            CRP.report(p)
        except ValueError:
            out.append({"kind": "cf_report", "name": name, "request": {"params": p}, "expect": {"error": True}})
        else:
            raise SystemExit(f"{name} should be refused")
    return out


def build() -> str:
    rng = random.Random(SEED)
    rows = merchant_cases() + transfer_cases(rng) + sub_cases(rng) + rule_cases(rng) + cashflow_cases() + drift_cases() + pair_cases() + expected_cases() + reserve_cases() + forecast_cases() + appendix_cases() + fx_transfer_cases() + coverage_cases() + distribute_cases() + report_cases()
    return "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows)


if __name__ == "__main__":
    text = build()
    if "--check" in sys.argv:
        if not OUT.exists() or OUT.read_text() != text:
            print("cases.jsonl is stale: run gen.py", file=sys.stderr)
            sys.exit(1)
        print("cases.jsonl is up to date")
    else:
        OUT.write_text(text)
        print(f"wrote {OUT.name}: {text.count(chr(10))} cases")
