# SPDX-License-Identifier: MPL-2.0
"""The per-DSN connection gate: the finance roles allow 5 connections, a screen fires a dozen reads at once."""
import asyncio
import sys
import types

import pytest

from finance_agent import pgslots


class _Conn:
    def __init__(self, fake):
        self.fake = fake
        self.closed = False

    async def close(self):
        self.closed = True
        self.fake.open -= 1


class _TooMany(Exception):
    sqlstate = "53300"


def _fake(monkeypatch, refuse_first=0):
    fake = types.SimpleNamespace(open=0, peak=0, calls=0, refuse=refuse_first)

    async def connect(dsn, **kw):
        fake.calls += 1
        if fake.refuse > 0:
            fake.refuse -= 1
            raise _TooMany("FATAL: too many connections for role")
        await asyncio.sleep(0)
        fake.open += 1
        fake.peak = max(fake.peak, fake.open)
        return _Conn(fake)

    mod = types.ModuleType("psycopg")
    mod.AsyncConnection = types.SimpleNamespace(connect=connect)
    monkeypatch.setitem(sys.modules, "psycopg", mod)
    monkeypatch.setattr(pgslots, "RETRY_PAUSE_S", 0)
    return fake


def test_a_burst_of_readers_never_holds_more_than_the_cap(monkeypatch):
    monkeypatch.setenv("FINANCE_PG_MAX_CONNS", "3")
    fake = _fake(monkeypatch)

    async def reader():
        c = await pgslots.connect("dsn-a")
        await asyncio.sleep(0.01)
        await c.close()

    async def go():
        await asyncio.gather(*[reader() for _ in range(20)])

    asyncio.run(go())
    assert fake.peak <= 3 and fake.open == 0 and fake.calls == 20


def test_closing_twice_frees_one_slot_only_and_a_failed_connect_frees_its_slot(monkeypatch):
    monkeypatch.setenv("FINANCE_PG_MAX_CONNS", "1")
    fake = _fake(monkeypatch)

    async def go():
        c = await pgslots.connect("dsn-b")
        await c.close()
        await c.close()
        again = await asyncio.wait_for(pgslots.connect("dsn-b"), 1)
        await again.close()
        fake.refuse = 99
        with pytest.raises(_TooMany):
            await pgslots.connect("dsn-b")
        fake.refuse = 0
        last = await asyncio.wait_for(pgslots.connect("dsn-b"), 1)
        await last.close()

    asyncio.run(go())


def test_a_refusal_for_the_role_limit_is_retried_a_few_times(monkeypatch):
    fake = _fake(monkeypatch, refuse_first=2)

    async def go():
        c = await pgslots.connect("dsn-c")
        await c.close()

    asyncio.run(go())
    assert fake.calls == 3


def test_the_cap_setting_is_bounded_and_ignores_garbage(monkeypatch):
    monkeypatch.setenv("FINANCE_PG_MAX_CONNS", "x")
    assert pgslots.slots() == pgslots.DEFAULT_SLOTS
    monkeypatch.setenv("FINANCE_PG_MAX_CONNS", "999")
    assert pgslots.slots() == 20
    monkeypatch.setenv("FINANCE_PG_MAX_CONNS", "0")
    assert pgslots.slots() == 1
