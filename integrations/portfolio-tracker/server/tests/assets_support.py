# SPDX-License-Identifier: MPL-2.0
"""Helpers of the assets tests: invented people, accounts and movements; no network, no database."""
import asyncio
from datetime import date

from finance_agent import cashflow
from finance_agent.assets.service import LoanInfo
from finance_agent.assets.store import MemoryAssets
from finance_agent.plan.opsbase import Ctx

TODAY = date(2026, 10, 12)


def run(coro):
    return asyncio.run(coro)


def mtx(day, amount, desc, account="a1"):
    return cashflow.Tx(date.fromisoformat(day) if isinstance(day, str) else day, amount, account, desc, "src", cashflow.merchant(desc), "Other",
                       "entrata" if amount > 0 else "uscita")


def _pg_store():
    """`ASSETS_TEST_PG_DSN` (a throw-away Postgres): the ops tests then run against the REAL store, tables emptied first."""
    import os
    dsn = os.environ.get("ASSETS_TEST_PG_DSN", "")
    if not dsn:
        return None
    import psycopg
    from finance_agent.assets.store import PgAssets
    s = PgAssets(dsn)
    run(s.ensure_schema())
    with psycopg.connect(dsn) as c:
        c.execute("TRUNCATE finance.asset, finance.asset_link, finance.liability_terms, finance.liability_insurance, finance.valuation_audit, finance.provider_health CASCADE")
    return s


def make_ctx(store=None, rows=None, joint=(), loans=None, accounts=("a1", "a2"), actor="agent_card"):
    store = store or _pg_store() or MemoryAssets()
    rows = rows or []
    ctx = Ctx({"assets": store}, actor=actor)

    async def txs(person, days=400):
        return rows if person == "alice" else []

    async def acc(person):
        return {a: object() for a in accounts} if person == "alice" else {}

    async def jo(person):
        return list(joint)

    async def lo(person):
        return dict(loans or {}) if person == "alice" else {}
    ctx.tx_loader, ctx.accounts_loader, ctx.joint_loader, ctx.loans_loader = txs, acc, jo, lo
    ctx.today = lambda: TODAY
    return ctx


LOAN = LoanInfo("loan-1", "Home loan", "EUR", 100000.0, date(2026, 10, 1), "manual")
LOAN2 = LoanInfo("loan-2", "Car loan", "EUR", 8000.0, date(2026, 10, 1), "bank")


async def apply(name, ctx, person, args):
    """validate -> prepare -> execute with the frozen rev, as a card does. Returns (preview, done sentence)."""
    from finance_agent.assets.ops_assets import ASSET_OPS
    op = ASSET_OPS[name]
    a = op.validate(args)
    p = await op.prepare(ctx, person, a)
    return p.preview, await op.execute(ctx, person, {**a, "rev": p.rev})


async def make_asset(ctx, person="alice", **kw):
    args = {"name": "Seaside flat", "category": "real_estate", "currency": "EUR", **kw}
    s = await ctx.get("assets")
    before = {a.id for a in await s.assets(person)}
    await apply("asset_create", ctx, person, args)
    return next(a for a in await s.assets(person) if a.id not in before)
