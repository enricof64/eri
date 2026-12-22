#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Regenerates cases.jsonl: the shared cases of the ERI Finance matching cores.

    python3 shared/finance-match-golden/gen.py          # rewrite
    python3 shared/finance-match-golden/gen.py --check  # exit 1 when the file is stale

The Python reference is `integrations/wealthfolio/server/finance_agent` (`cashflow`, `plan.merchants`,
`plan.transfers`, `plan.subscriptions`, `plan.rules`); the Rust port is `rust/crates/eri-finance-match`
(`cargo test -p eri-finance-match --test golden`). Expectations are OBSERVED from the Python, never typed.
Every transaction here is invented (noisy card descriptions, weekends, fees, price steps, trials).
Floats are compared with a tolerance by the readers; money in the cases is integer cents.

Known, documented difference (not in these cases): the FX weekend test. Python looks at
`toordinal() % 7 in (5, 6)` (a Friday or a Saturday); Rust looks at a Saturday or a Sunday.
"""
from __future__ import annotations

import json
import random
import sys
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "integrations" / "wealthfolio" / "server"))
from finance_agent import cashflow  # noqa: E402
from finance_agent.plan import merchants, rules as R, subscriptions as S, transfers as T  # noqa: E402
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


def build() -> str:
    rng = random.Random(SEED)
    rows = merchant_cases() + transfer_cases(rng) + sub_cases(rng) + rule_cases(rng)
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
