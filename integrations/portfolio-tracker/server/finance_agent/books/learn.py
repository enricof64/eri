# SPDX-License-Identifier: MPL-2.0
"""Learning from the person's own categories: a deterministic suggester (no model, no I/O, no clock).

The labelled examples are what the person already did by hand, per person:
  * tier 1, the corrections history (`finance.category_correction`: merchant key + category + time, no amount, no description). It outlives
    the movement window, so «Nova Market is Groceries» keeps working after the old rows have left the screen;
  * tier 2, the person's own category on a movement (`finance.category_override`) joined with the movement itself, for the description tokens.
A category the machine applied itself is NEVER an example until the person confirms it (the caller leaves those out), so the suggester
cannot train on its own output.

Tier 1 (exact merchant key): confidence = purity * (1 - 0.5 ** n), n = examples of that key. One example gives 0.50, three agreeing 0.875,
five agreeing 0.97; a key labelled two ways has purity below 1 and a latest correction that disagrees with the winner caps it at 0.60.
Tier 2 (shared description tokens, used only when the merchant key was never labelled): tokens of 3+ letters without digits or bank words;
a labelled movement supports the winner when it shares at least half of the smaller token set; the confidence is capped at 0.80, so a
guess from tokens is shown to the person and never applied by itself under the default threshold.
Direction (money in / money out) must agree. A tie suggests nothing."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Set

from .. import cashflow
from ..plan.types import PlanTx

MIN_CONFIDENCE = 0.5
TOKEN_CAP = 0.8
DISAGREE_CAP = 0.6
MIN_AUTO_SUPPORT = 3
_STOP = frozenset("""CARTE CARD CB PAIEMENT PAYMENT ACHAT PURCHASE VIREMENT VIR SEPA PRLV PRELEVEMENT FACTURE POS DEBIT CREDIT TRANSFER
BONIFICO PAGAMENTO ADDEBITO CARTA REF DATE DU LE LA LES DE DES THE AND FOR WWW COM HTTP HTTPS EUR INST EMIS RECU MOTIF""".split())


@dataclass(frozen=True)
class Example:
    key: str                    # `cashflow.mkey` of the merchant ('' when the movement had none)
    category: str
    direction: str              # in | out | '' (unknown: matches either)
    tokens: frozenset = frozenset()
    at: str = ""                # sortable time of the correction ('' when unknown)


@dataclass(frozen=True)
class Proposal:
    category: str
    confidence: float
    tier: int                   # 1 = merchant key, 2 = tokens
    support: int                # agreeing examples
    total: int                  # examples considered
    why: str                    # a short sentence, no amounts, no descriptions


def key_of(t: PlanTx) -> str:
    return cashflow.mkey(t.merchant) if t.merchant else ""


def direction_of(t: PlanTx) -> str:
    return "in" if t.cents > 0 else "out"


def tokens_of(desc: str, merchant: str = "") -> frozenset:
    out: Set[str] = set()
    for word in cashflow.fold(f"{merchant} {desc}").replace("/", " ").replace("-", " ").replace("*", " ").split():
        w = "".join(c for c in word if c.isalpha())
        if len(w) >= 3 and w == word.strip(".,;:()'\"") and w not in _STOP:
            out.add(w)
    return frozenset(out)


def examples_from(corrections: Iterable, own: Mapping[str, str], txs: Sequence[PlanTx], exclude: Iterable[str] = ()) -> List[Example]:
    """`corrections`: objects with `.key .category .at` (tier 1). `own` and `txs`: the person's category overlay and their movements (tier 2).
    `exclude`: movement ids whose category was applied by the machine and not confirmed."""
    skip = set(exclude)
    out: List[Example] = []
    for c in corrections:
        if c.key:
            out.append(Example(c.key, c.category, "", frozenset(), str(c.at)))
    for t in txs:
        if t.id in own and t.id not in skip:
            tok = tokens_of(t.desc, t.merchant)
            if tok:
                out.append(Example("", own[t.id], direction_of(t), tok, ""))
    return out


def _tier1(key: str, direction: str, ex: Sequence[Example]) -> Optional[Proposal]:
    rows = [e for e in ex if e.key == key and e.direction in ("", direction)]
    if not rows:
        return None
    count = Counter(e.category for e in rows)
    ranked = count.most_common()
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return None
    cat, n = ranked[0]
    total = len(rows)
    conf = (n / total) * (1 - 0.5 ** total)
    last = max(rows, key=lambda e: e.at)
    if last.at and last.category != cat:
        conf = min(conf, DISAGREE_CAP)
    why = f"{n} of {total} earlier corrections of this merchant put it in {cat}"
    return Proposal(cat, round(conf, 3), 1, n, total, why)


def _tier2(tok: frozenset, direction: str, ex: Sequence[Example]) -> Optional[Proposal]:
    if not tok:
        return None
    votes: Dict[str, int] = defaultdict(int)
    seen = 0
    for e in ex:
        if not e.tokens or e.direction not in ("", direction):
            continue
        shared = len(tok & e.tokens)
        if shared and shared / min(len(tok), len(e.tokens)) >= 0.5:
            votes[e.category] += 1
            seen += 1
    if not votes:
        return None
    ranked = sorted(votes.items(), key=lambda kv: (-kv[1], kv[0]))
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return None
    cat, n = ranked[0]
    conf = min(TOKEN_CAP, (n / seen) * (1 - 0.5 ** seen))
    return Proposal(cat, round(conf, 3), 2, n, seen, f"{n} of {seen} movements with similar wording are in {cat}")


def propose(t: PlanTx, ex: Sequence[Example], min_conf: float = MIN_CONFIDENCE) -> Optional[Proposal]:
    """The best proposal for one movement, or None. Exact merchant first; tokens only when that merchant was never labelled."""
    d = direction_of(t)
    k = key_of(t)
    p = _tier1(k, d, ex) if k else None
    if p is None:
        p = _tier2(tokens_of(t.desc, t.merchant), d, ex)
    return p if p is not None and p.confidence >= min_conf else None


def auto_ok(p: Proposal, threshold: float) -> bool:
    """Only an exact-merchant proposal with enough agreeing examples may be applied without asking."""
    return p.tier == 1 and p.support >= MIN_AUTO_SUPPORT and p.support == p.total and p.confidence >= threshold
