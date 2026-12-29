# SPDX-License-Identifier: MPL-2.0
"""The accounts operator CLI: a generic name is replaced, a chosen one never; dry run by default. Invented accounts."""
import asyncio

from finance_agent.native import accounts_cli as C
from finance_agent.native.model import StoredAccount
from finance_agent.native.store import MemoryStore


def run(c):
    return asyncio.run(c)


def test_set_replaces_only_generic_names_and_fills_an_empty_institution():
    st = MemoryStore()
    run(st.save_account(StoredAccount(id="a1", person="nova", name="Account", kind="bank")))
    run(st.save_account(StoredAccount(id="a2", person="nova", name="My daily", kind="bank", institution="Old Bank")))
    out = []
    assert run(C.run(["set", "--person", "nova", "--account", "a1", "--name", "Example Bank 1", "--institution", "Example Bank"], store=st, out=out.append)) == 0
    assert "dry run" in out[0] and run(st.accounts("nova"))[0].name == "Account"
    run(C.run(["set", "--person", "nova", "--account", "a1", "--name", "Example Bank 1", "--institution", "Example Bank", "--apply"], store=st, out=out.append))
    run(C.run(["set", "--person", "nova", "--account", "a2", "--name", "Other", "--institution", "Other Bank", "--apply"], store=st, out=out.append))
    got = {a.id: a for a in run(st.accounts("nova"))}
    assert (got["a1"].name, got["a1"].institution) == ("Example Bank 1", "Example Bank")
    assert (got["a2"].name, got["a2"].institution) == ("My daily", "Old Bank")          # the person's choices stay
    assert any("nothing to change" in l for l in out)


def test_unknown_account_and_other_person_are_refused():
    st = MemoryStore()
    run(st.save_account(StoredAccount(id="a1", person="luna", name="Account")))
    out = []
    assert run(C.run(["set", "--person", "nova", "--account", "a1", "--name", "X"], store=st, out=out.append)) == 2
