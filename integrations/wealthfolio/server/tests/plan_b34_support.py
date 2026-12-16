# SPDX-License-Identifier: MPL-2.0
"""Helpers of the B3/B4 plan tests: invented movements, no network."""
import asyncio
import json
from datetime import date, timedelta
from pathlib import Path

from finance_agent.plan.types import PlanTx

VECTORS = Path(__file__).resolve().parents[2] / "contract" / "finance-read-v1"


def vectors(name):
    return json.loads((VECTORS / name).read_text(encoding="utf-8"))


def run(coro):
    return asyncio.run(coro)


def ptx(i, day, amount, desc="", account="a1", merchant="", category="", tipo=None, currency="EUR"):
    d = date.fromisoformat(day) if isinstance(day, str) else day
    return PlanTx(id=str(i), day=d, cents=int(round(amount * 100)), account=account, desc=desc or merchant, merchant=merchant or desc,
                  category=category, tipo=tipo if tipo is not None else ("entrata" if amount > 0 else "uscita"), currency=currency)


def monthly(desc, amount, start="2026-01-05", n=6, account="a1", step_months=1, prefix="m"):
    """n charges on the same day of month."""
    y, m = int(start[:4]), int(start[5:7])
    out = []
    for k in range(n):
        yy, mm = y + (m - 1 + k * step_months) // 12, (m - 1 + k * step_months) % 12 + 1
        out.append(ptx(f"{prefix}{k}", date(yy, mm, int(start[8:])), -amount, desc, account))
    return out


def cf_tx(day, amount, desc, account="a1", cat="Other"):
    from finance_agent import cashflow
    return cashflow.Tx(date.fromisoformat(day) if isinstance(day, str) else day, amount, account, desc, "src", cashflow.merchant(desc), cat,
                       "entrata" if amount > 0 else "uscita")


def make_ctx(rows, actor="agent_card", today=None):
    from finance_agent.plan.opsbase import Ctx
    from finance_agent.plan.settings import MemorySettings
    from finance_agent.plan.store_rules import MemoryRuleStore
    from finance_agent.plan.store_subs import MemorySubsStore

    async def loader(person, days=400):
        return rows if person == "alice" else []
    ctx = Ctx({"rules": MemoryRuleStore(), "subs": MemorySubsStore(), "settings": MemorySettings()}, actor=actor, tx_loader=loader)
    if today:
        ctx.today = lambda: today
    return ctx


async def apply(op_name, ctx, person, args):
    """validate -> prepare -> execute with the frozen rev, as a card does. Returns (preview, done sentence)."""
    from finance_agent.plan import ops_rules  # noqa: F401
    from finance_agent.plan.registry import OPS
    op = OPS[op_name]
    a = op.validate(args)
    p = await op.prepare(ctx, person, a)
    return p.preview, await op.execute(ctx, person, {**a, "rev": p.rev})
