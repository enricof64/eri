# SPDX-License-Identifier: MPL-2.0
"""Builders for the shared-ownership tests: a mortgage held by invented people. No real name, institution or figure."""
from datetime import date, timedelta
from fractions import Fraction as F

from finance_agent.shares import calc, machine
from finance_agent.shares.model import Bundle

T0 = date(2026, 12, 1)
T1 = date(2026, 12, 22)
LABEL = "ZORBLAX EXTERNAL PARTNER"          # a planted external label: it must reach the owner (and a holder granted `all`) and nobody else


def mortgage(owner="alice", pct="50", today=T0, item_id="si_mortgage", kind="liability") -> Bundle:
    return machine.create_item(owner, item_id, kind, "Family mortgage", "EUR", today, percent=calc.percent_of(pct))


def pair(b, person="bob", pct="50", on=T0, accept=True, today=T0):
    s = machine.propose(b, b.item.owner, today, on, person=person, percent=calc.percent_of(pct), share_id="sh_" + person)
    if accept:
        machine.respond(b, person, s.id, True, today)
    return s


def world() -> Bundle:
    """alice owns (50%); bob accepted 30 and sees only his own; carol has a proposal pending (10); an external holder is asserted (10);
    erin held 10 and was revoked; frank declined; gina is nobody. Total 200000.00 on T0, one repayment of 1000.00 on T0+3."""
    b = mortgage("alice", "50", T0)
    pair(b, "erin", "10", T0, True, T0)
    machine.revoke(b, "erin", "sh_erin", T0)
    machine.propose(b, "alice", T0, T0, person="frank", percent=F(10), share_id="sh_frank")
    machine.respond(b, "frank", "sh_frank", False, T0)
    pair(b, "bob", "30", T0, True, T0)
    machine.propose(b, "alice", T0, T0, person="carol", percent=F(10), share_id="sh_carol")
    machine.propose(b, "alice", T0, T0, label=LABEL, percent=F(10), share_id="sh_ext")
    machine.add_value(b, "alice", T0, 20000000, T0)
    machine.add_flow(b, "alice", "fl_1", T0 + timedelta(days=3), "repayment", 100000, T0 + timedelta(days=3))
    return b
