# SPDX-License-Identifier: AGPL-3.0-only
"""Questions that search cannot answer: counts, totals, «all of them» (SPEC §121).

`/v1/ask` ranks by RELEVANCE and returns at most `limit` items. That is the
right answer to «find the contract with acme» and a wrong one to «how many
invoices from acme» or «how much did I spend on fuel in March»: a model that
counts or sums the hits presents a sample as a total. This module recognises
those questions with plain keywords (IT/EN/FR, accents folded like the
calendar layer) so /v1/ask can attach a `notice` that every client — ERI, the
MCP connector of an external assistant — receives with the results.

Pure and cheap: no model, no I/O. A false positive only adds a sentence of
advice; a false negative leaves things as they were before.
"""
from __future__ import annotations

import re
from typing import Optional

from .timeframe import fold_text

# money first: «quanto ho speso» is a total, not a count of documents
_MONEY = [
    r"quanto (ho|abbiamo|hai) (speso|pagato|guadagnato|incassato)",
    r"quanto (spendo|spendiamo|pago|paghiamo|guadagno)",
    r"(totale|somma) (delle |dei |degli |di )?(spese|spesa|pagamenti|uscite|entrate|fatture|bollette)",
    r"spese (totali|complessive|del mese|dell anno|di [a-z]+)",
    r"how much (did|do|have) (i|we) (spend|spent|pay|paid|earn|earned)",
    r"how much (money )?(did|do) (i|we)",
    r"total (spend|spending|spent|expenses|cost|costs|amount)",
    r"combien (ai je|avons nous|j ai|on a) (depense|paye|gagne)",
    r"total (des|de mes) (depenses|factures)",
]
_COUNT = [
    r"\bquant[ie]\b",
    r"\bhow many\b",
    r"\bcombien (de|d)\b",
    r"\bnumero (di|de)\b",
    r"\bnumber of\b",
    r"\b(conta|contami|conteggia|count)\b",
]
_ALL = [
    r"\b(elenca|elencami|lista|listami) (tutt[ieao]|i |le |gli |l )",
    r"\btutt[ieao] (i|le|gli|l) [a-z]+",
    r"\b(list|show) (me )?(all|every)\b",
    r"\ball (my|the|of my) [a-z]+",
    r"\b(liste|affiche) (tous|toutes)\b",
    r"\bgli ultimi \d+\b|\ble ultime \d+\b|\bthe (last|latest) \d+\b",
]
_RX = {k: re.compile("|".join(v)) for k, v in (("money", _MONEY), ("count", _COUNT), ("all", _ALL))}

NOTICE = {
    "money": ("partial: these are search hits ranked by relevance, not every transaction; never add "
              "them up into a total. For spending and totals use the finance tools (in ERI: "
              "consult_agent with the Finance agent)."),
    "count": ("partial: these are at most {limit} search hits ranked by relevance, not every match; "
              "never count them as a total. For exact counts use count_documents (in ERI: "
              "conta_documenti); for calendar events in a period, the calendar tool."),
    "all": ("partial: these are at most {limit} search hits ranked by relevance, not the complete "
            "list. To list documents exactly use list_documents with filters (in ERI: "
            "elenca_documenti)."),
}


def aggregate_intent(query: str) -> Optional[str]:
    """'money', 'count', 'all' or None."""
    q = fold_text(query or "")
    q = re.sub(r"\s+", " ", q)
    for kind in ("money", "count", "all"):
        if _RX[kind].search(q):
            return kind
    return None


def aggregate_notice(query: str, limit: int) -> Optional[dict]:
    """The `notice` of /v1/ask for this question, or None."""
    kind = aggregate_intent(query)
    if kind is None:
        return None
    return {"kind": kind, "partial": True, "text": NOTICE[kind].format(limit=limit)}
