# SPDX-License-Identifier: MPL-2.0
"""Fixtures of the books tests (docs/dev/eri-finance-settings.md). Invented people (alice, bob), accounts, securities and amounts only."""
import asyncio
from datetime import date
from decimal import Decimal

from finance_agent.books import registry
from finance_agent.books.ctx import BooksCtx
from finance_agent.books.store_a import MemorySecurity
from finance_agent.cashflow import Tx
from finance_agent.native.model import StoredAccount
from finance_agent.native.portfolio import entry, instruments as ins
from finance_agent.native.portfolio.store import MemoryPortfolioStore, PortfolioAccount
from finance_agent.native.store import MemoryStore
from finance_agent.books.store_b import MemoryCategories
from finance_agent.books.store_c import MemoryAttribution
from finance_agent.plan.settings import MemorySettings
from finance_agent.plan.store_links import MemoryLinks
from finance_agent.plan.store_rules import MemoryRuleStore
from finance_agent.plan.types import PlanAccount, tx_ids

TODAY = date(2026, 12, 15)


def run(c):
    return asyncio.run(c)


class World:
    """Two people on one in-memory server: alice has a bank, a savings, a joint and a broker account; bob has one bank account."""

    def __init__(self):
        self.native = MemoryStore()
        self.ps = MemoryPortfolioStore(self.native)
        self.links = MemoryLinks()
        self.security = MemorySecurity()
        self.rules = MemoryRuleStore()
        self.cats = MemoryCategories()
        self.attribution = MemoryAttribution()
        self.settings = MemorySettings()
        self.rows = {"alice": [], "bob": []}
        for a in (StoredAccount("a-bank", "alice", "Current", "bank", "EUR", manual=True),
                  StoredAccount("a-save", "alice", "Rainy day", "savings", "EUR", manual=True),
                  StoredAccount("a-joint", "alice", "Household", "bank", "EUR", "cointestato", ("alice", "bob"), manual=True),
                  StoredAccount("a-brk", "alice", "Broker", "investment", "EUR", manual=True),
                  StoredAccount("b-bank", "bob", "Bob current", "bank", "EUR", manual=True)):
            run(self.native.save_account(a))
        run(self.ps.save_account(PortfolioAccount("a-brk", "alice")))

    def ctx(self, person="alice", actor="person"):
        async def txs(p, days):
            return list(self.rows.get(p, []))

        async def accts(p):
            return {a.id: PlanAccount(a.id, a.name, a.kind, "", a.currency) for a in await self.native.accounts(p)}
        c = BooksCtx(stores={"native": self.native, "portfolio": self.ps, "links": self.links, "security": self.security,
                             "rules": self.rules, "categories": self.cats, "settings": self.settings, "attribution": self.attribution},
                     actor=actor, tx_loader=txs, accounts_loader=accts)
        c.today = TODAY

        async def joint(p):                      # alice and bob hold a-joint (two Brain holders); alice also holds a-trio (three) and a-ext (one holder is NOT on the server)
            from finance_agent.books.ctx import Joint
            trio = Joint(("alice", "bob", "dave"))
            return {"alice": {"a-joint": Joint(("alice", "bob")), "a-trio": trio, "a-ext": Joint(("alice",), True)},
                    "bob": {"a-joint": Joint(("alice", "bob")), "a-trio": trio}}.get(p, {})
        c.joint_loader = joint
        c.rules_flag = c.llm_flag = True                              # the plan's categorisation and the operator's model switch are on; a test turns them off on purpose
        c.transfers_flag = True                                      # the plan's single filter runs; a test turns it off on purpose
        return c

    def add_tx(self, person, account, day, amount, desc, merchant=""):
        self.rows[person].append(Tx(day, amount, account, desc, "test", merchant))
        return tx_ids(self.rows[person])[-1]

    def buy(self, person="alice", qty="10", price="50.00", fee="1.00", day=date(2026, 12, 10)):
        inst = run(ins.create_instrument(self.ps, person, currency="EUR", name="World fund", ticker="WRLD", exchange_mic="XETR"))
        r = run(entry.create_activity(self.ps, person, entry.ActivityArgs(account_id="a-brk", day=day, type="BUY", instrument=inst.id,
                                                                           quantity=Decimal(qty), unit_price=Decimal(price), fee=Decimal(fee), currency="EUR")))
        return r["activity_id"]

    def lot_cost(self, person="alice"):
        from finance_agent.native.portfolio.lots import EngineConfig, replay
        acts = run(self.ps.activities(person, ["a-brk"]))
        res = replay(acts, EngineConfig(base_currency="EUR"))
        return sum((l.cost_total for l in res.all_lots), Decimal(0))


def do(op, ctx, person, args, rev=True):
    """prepare then write with the frozen revision, as the screens do. Returns (preview, message)."""
    o = registry.OPS[op]
    clean = o.validate(dict(args))
    prep = run(o.prepare(ctx, person, clean))
    if rev:
        clean["rev"] = prep.rev
    return prep.preview, run(o.execute(ctx, person, clean))
