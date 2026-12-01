# SPDX-License-Identifier: AGPL-3.0-only
"""aggregate_intent / aggregate_notice (SPEC §121): the ten question shapes of
the routing plan, two per kind plus controls that must stay untouched."""
import pytest

from brain_core.retrieval import aggregate_intent, aggregate_notice

CASES = [
    # money: a total, never from search hits
    ("quanto ho speso in carburante a marzo?", "money"),
    ("Quanto abbiamo pagato di bollette nel 2025", "money"),
    ("how much did I spend on groceries last month", "money"),
    ("combien j'ai dépensé en restaurants en février", "money"),
    # counts
    ("quanti appuntamenti ho a novembre?", "count"),
    ("quante fatture di acme ho?", "count"),
    ("how many invoices from acme do I have", "count"),
    ("combien de factures de acme", "count"),
    # «all of them»
    ("elencami tutti i contratti", "all"),
    ("gli ultimi 10 documenti di paperless", "all"),
    ("list all my insurance documents", "all"),
    # controls: search questions stay search questions
    ("trova il contratto di affitto con acme", None),
    ("cosa dice la polizza sulla franchigia?", None),
    ("when is the dentist appointment", None),
    ("chi è Bob?", None),
    ("quanto costa il rinnovo del passaporto", None),
]


@pytest.mark.parametrize("q,kind", CASES)
def test_intent(q, kind):
    assert aggregate_intent(q) == kind


def test_notice_shape():
    n = aggregate_notice("quante fatture di acme ho?", 12)
    assert n["kind"] == "count" and n["partial"] is True
    assert "12" in n["text"] and "count_documents" in n["text"] and "conta_documenti" in n["text"]
    m = aggregate_notice("quanto ho speso a marzo", 8)
    assert "consult_agent" in m["text"] and "Finance" in m["text"]
    assert aggregate_notice("trova il contratto", 8) is None
    assert aggregate_notice("", 8) is None
