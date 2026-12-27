# SPDX-License-Identifier: MPL-2.0
"""A file/wrapper account whose native twin the same person also sees is dropped from that person's scope, so the movements are not
read twice under two account ids. Invented ids and people."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from finance_agent import scopes
from finance_agent.native import wiring
from finance_agent.native.store import MemoryStore
from finance_agent.native.model import StoredAccount

FILE = {"conti": {"W-main": {"nome": "Main", "tipo": "personale", "titolari": ["nova"]},
                  "W-joint": {"nome": "Joint", "tipo": "cointestato", "titolari": ["nova", "luna"]},
                  "W-keep": {"nome": "Old", "tipo": "personale", "titolari": ["nova"]}}}


class Aliases:
    def __init__(self, m):
        self.m = m

    async def aliases(self):
        return self.m


class Broken:
    async def aliases(self):
        from finance_agent.native.store import StoreError
        raise StoreError("down")


def bound(monkeypatch, aliases, native_titolari, check=None):
    monkeypatch.setenv("FINANCE_SCOPES", json.dumps(FILE))
    monkeypatch.setenv("FINANCE_NATIVE_ENABLED", "1")

    async def go():
        st = MemoryStore()
        for aid, tit in native_titolari.items():
            await st.save_account(StoredAccount(id=aid, person=tit[0], name=aid, kind="bank", titolari=tuple(tit)))
        req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(native_store=st, alias_source=aliases)))
        await wiring.bind_scopes(req)                 # the binding lives in this task's context, so everything is read here
        return check(scopes.load())
    return asyncio.run(go())


def ids(sc, user):
    return sorted(c.id for c in sc.per(user))


def test_an_aliased_file_account_is_dropped_for_the_person_who_sees_its_twin(monkeypatch):
    def check(sc):
        assert ids(sc, "nova") == ["N-joint", "N-main", "W-keep"]
        # the twin of the joint account is held by nova only: luna keeps the file entry rather than losing her access silently
        assert ids(sc, "luna") == ["W-joint"]
    bound(monkeypatch, Aliases({"W-main": "N-main", "W-joint": "N-joint"}), {"N-main": ["nova"], "N-joint": ["nova"]}, check)


def test_without_a_twin_in_scope_or_without_an_alias_map_nothing_is_dropped(monkeypatch):
    def check(sc):
        assert ids(sc, "nova") == ["N-main", "W-joint", "W-keep", "W-main"]
    bound(monkeypatch, Aliases({"W-main": "N-gone"}), {"N-main": ["nova"]}, check)
    bound(monkeypatch, Broken(), {"N-main": ["nova"]}, check)


def test_the_account_list_the_screens_use_has_no_pair(monkeypatch):
    from finance_agent import app as appmod
    def check(_sc):
        _s, mine = appmod._conti(appmod.Caller(user="nova"))
        assert "W-main" not in {c.id for c in mine} and "N-main" in {c.id for c in mine}
    bound(monkeypatch, Aliases({"W-main": "N-main"}), {"N-main": ["nova"]}, check)
