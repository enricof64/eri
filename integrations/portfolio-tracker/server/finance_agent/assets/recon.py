# SPDX-License-Identifier: MPL-2.0
"""Document references and the reconciliation of invoices with payments (SPEC 922.7). Documents are NEVER opened or edited: the only
access is `DocumentReader.refs(ids)`, a read-only lookup of title, dates, tags and the optional custom fields `amount` and `due_date`.
The reader is injected (`app.state.assets_documents`); with none the documents read «unavailable» and nothing is proposed."""
from __future__ import annotations

import abc
import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

DEFAULT_TOLERANCE = 0.5          # percent
DEFAULT_WINDOW = 30              # days


@dataclass(frozen=True)
class DocRef:
    id: str
    title: str = ""
    day: Optional[date] = None
    amount: Optional[float] = None
    due_date: Optional[date] = None
    tags: Tuple[str, ...] = ()


class DocumentReader(abc.ABC):
    @abc.abstractmethod
    async def refs(self, ids: Sequence[str]) -> Dict[str, DocRef]:
        """Read-only. A missing id is simply absent."""


@dataclass(frozen=True)
class PayTx:
    id: str
    day: date
    amount: float                 # a positive magnitude (an outgoing payment)
    text: str = ""


def _tokens(s: str) -> Set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", s.lower()) if len(t) >= 4}


def overlap(a: str, b: str) -> bool:
    return bool(_tokens(a) & _tokens(b))


def pair(docs: Sequence[DocRef], txs: Sequence[PayTx], paid: Set[Tuple[str, str]] = frozenset(), tolerance: float = DEFAULT_TOLERANCE,
         window_days: int = DEFAULT_WINDOW) -> Tuple[List[Dict[str, Any]], List[str], List[str]]:
    """`(proposed pairs, unpaid documents, unmatched transactions)`. A pair needs an amount within `tolerance` percent, dates within
    `window_days` and an overlap of the counterparty text. One transaction pays at most one document. Already confirmed pairs are skipped."""
    done_docs = {d for d, _ in paid}
    done_tx = {t for _, t in paid}
    used: Set[str] = set()
    pairs: List[Dict[str, Any]] = []
    for d in sorted(docs, key=lambda x: (x.day or date.min, x.id)):
        if d.id in done_docs or d.amount is None or d.amount <= 0:
            continue
        best = None
        for t in txs:
            if t.id in used or t.id in done_tx:
                continue
            ref = d.due_date or d.day
            if abs(t.amount - d.amount) / d.amount * 100 > tolerance or (ref and abs((t.day - ref).days) > window_days) or not overlap(d.title, t.text):
                continue
            score = round(1 - abs(t.amount - d.amount) / d.amount - (abs((t.day - ref).days) / (window_days * 10) if ref else 0), 3)
            if best is None or score > best[0]:
                best = (score, t)
        if best:
            used.add(best[1].id)
            pairs.append({"document_id": d.id, "transaction_id": best[1].id, "amount": d.amount, "document_date": d.day,
                          "transaction_day": best[1].day, "score": best[0]})
    paired_docs = {p["document_id"] for p in pairs} | done_docs
    unpaid = [d.id for d in docs if d.amount and d.id not in paired_docs]
    unmatched = [t.id for t in txs if t.id not in used and t.id not in done_tx]
    return pairs, unpaid, unmatched


def name_matches(subject: str, names: Dict[str, str]) -> List[str]:
    """SPEC 922.7 (§858 mail-intake hint): ids of the assets whose NAME the mail subject names: the whole name is in the subject, or at least
    two of its words (4+ letters) are, or a one-word name of 5+ letters is. Only the caller's own assets are passed in. Never links anything."""
    subj = " ".join(sorted(_tokens(subject))) and subject.lower()
    st = _tokens(subject)
    out = []
    for i, n in names.items():
        words = _tokens(n)
        if not words:
            continue
        if n.strip().lower() in subj or len(words & st) >= 2 or (len(words) == 1 and len(next(iter(words))) >= 5 and words <= st):
            out.append(i)
    return out
