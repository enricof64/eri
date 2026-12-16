# SPDX-License-Identifier: MPL-2.0
"""SPEC 943.8.1 and 943.8.5: normalisation, persons have no merchant, definitions recognise past and future payments."""
import pytest
from plan_b34_support import ptx, vectors

from finance_agent.plan import merchants as M
from finance_agent.plan.store_subs import Alias

V = vectors("golden_vectors_plan_b4.json")


@pytest.mark.parametrize("c", V["normalise"], ids=lambda c: c["desc"][:30])
def test_golden_normalisation(c):
    m = M.normalise(c["desc"])
    assert m.key == c["key"] and m.person_like is c.get("person_like", False)
    if "display" in c:
        assert m.display == c["display"]


def test_processor_shapes_are_extendable_and_digits_dropped():
    M.extend_shapes([r"^ACMEPAY\s*\*\s*"])
    assert M.normalise("ACMEPAY *EXAMPLEMART 99887").display == "EXAMPLEMART"


def test_person_transfers_are_never_looked_up_or_merchants():
    for d in ("VIR SEPA INST EMIS /MOTIF dinner", "BONIFICO A Mario Rossi", "VIREMENT INSTANTANE EMIS"):
        assert M.is_person_transfer(d), d
        assert not M.lookup_name_ok(d)
    assert not M.is_person_transfer("PRLV SEPA EXAMPLEFLIX")
    assert not M.lookup_name_ok("12") and not M.lookup_name_ok("ab") and not M.lookup_name_ok("12345") and M.lookup_name_ok("ACME GYM")


def test_a_definition_recognises_past_and_future_and_can_be_narrowed():
    past = [ptx(1, "2026-01-05", -30, "PRLV SEPA ACME GYM", "a1"), ptx(2, "2026-02-05", -30, "PRLV SEPA ACME GYM", "a1"),
            ptx(3, "2026-02-06", -4, "PRLV SEPA ACME GYM", "a2"), ptx(4, "2026-02-07", -9, "PRLV SEPA OTHERSHOP", "a1")]
    wide = Alias(1, "a", "ACME GYM", 7)
    assert M.recognise(past, [wide]) == {"1": 7, "2": 7, "3": 7}
    future = past + [ptx(5, "2026-03-05", -30, "PRLV SEPA ACME GYM", "a1")]
    assert "5" in M.recognise(future, [wide])                                           # the same function: future payments too
    narrow = Alias(2, "a", "ACME GYM", 8, {"account": "a1", "min_cents": 2000, "max_cents": 4000})
    assert set(M.recognise(future, [narrow])) == {"1", "2", "5"}
    pv = M.preview_definition(future, "ACME GYM", "a1", 2000, 4000)
    assert pv["count"] == 3 and pv["ids"] == ["1", "2", "5"]                              # preview equals what applies
    assert M.recognise(future, []) == {}                                                  # deleting the alias restores the generic key
