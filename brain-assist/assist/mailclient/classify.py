# SPDX-License-Identifier: MPL-2.0
"""Classification labels for the smart views (ERI Mail M2a): a pluggable interface.

A message gets one label of `store.VIEWS`' label set (`people`, `transactional`, `notification`, `newsletter`, `promo`,
`spam`, `unknown`). Today the labels come from the triage layers at sync time (`service.verdict_of`). This module is the
seam for the next ones: a `Classifier` looks at neutral `Features` and answers a `Verdict` or `None` («not mine»); a chain
asks them in order and the first answer wins. `RulesClassifier` is the deterministic first layer; the model-backed one
(M6) is just another entry in the chain. Nothing here calls a network or logs text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Protocol, Sequence

LABELS = ("people", "transactional", "notification", "newsletter", "promo", "spam", "unknown")


@dataclass(frozen=True)
class Features:
    from_addr: str = ""
    from_name: str = ""
    subject: str = ""
    snippet: str = ""
    list_id: str = ""
    own: bool = False                 # sent by the mailbox's owner


@dataclass(frozen=True)
class Verdict:
    label: str
    confidence: float
    reason: str
    layer: int = 2


class Classifier(Protocol):
    name: str

    def classify(self, f: Features) -> Optional[Verdict]: ...


_NOREPLY = re.compile(r"^(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|notifications?|alerts?|mailer-daemon|bounce[s]?)\b", re.I)
_TRANSACTIONAL = re.compile(r"\b(?:invoice|receipt|order|shipment|shipped|delivery|tracking|booking|reservation|ticket|"
                            r"payment|statement|password reset|verification code|your code)\b", re.I)
_SERVICE = re.compile(r"\b(?:workflow run|pipeline|build (?:failed|passed|succeeded)|run (?:failed|cancell?ed|succeeded)|"
                      r"check suite|deploy(?:ment)? (?:failed|succeeded)|job (?:failed|succeeded))\b", re.I)
_PROMO = re.compile(r"(?:\b\d{1,2}\s?%\s?off\b|\bsale\b|\bdiscount\b|\bpromo(?:tion)?\b|\blimited time\b|\bfree shipping\b|\boffer\b)", re.I)


class RulesClassifier:
    """Deterministic headers-and-words rules. Conservative: it answers only when a signal is clear."""
    name = "rules"

    def classify(self, f: Features) -> Optional[Verdict]:
        if f.own:
            return Verdict("people", 0.6, "own_message", 2)
        text = f"{f.subject} {f.snippet}"
        local = (f.from_addr or "").split("@", 1)[0]
        if f.list_id:
            if _PROMO.search(text):
                return Verdict("promo", 0.8, "list_id+promo_words", 2)
            if _NOREPLY.match(local) or _SERVICE.search(f.subject):     # a service's own events (CI, alerts) carry List-Id: not a newsletter
                return Verdict("transactional" if _TRANSACTIONAL.search(text) else "notification", 0.75, "list_id+service_sender", 2)
            return Verdict("newsletter", 0.85, "list_id", 2)
        if _NOREPLY.match(local):
            if _TRANSACTIONAL.search(text):
                return Verdict("transactional", 0.8, "noreply+transactional_words", 2)
            return Verdict("notification", 0.7, "noreply_sender", 2)
        if _TRANSACTIONAL.search(f.subject):
            return Verdict("transactional", 0.55, "transactional_words", 2)
        return None


_CHAIN: List[Classifier] = [RulesClassifier()]


def register(c: Classifier, *, first: bool = False) -> None:
    """Add a classifier to the chain (the model-backed one registers itself first once it is trusted)."""
    _CHAIN[:] = [x for x in _CHAIN if x.name != c.name]
    _CHAIN.insert(0 if first else len(_CHAIN), c)


def chain() -> Sequence[Classifier]:
    return tuple(_CHAIN)


def classify(f: Features, classifiers: Optional[Sequence[Classifier]] = None) -> Verdict:
    for c in (classifiers if classifiers is not None else _CHAIN):
        v = c.classify(f)
        if v is not None and v.label in LABELS:
            return v
    return Verdict("unknown", 0.0, "no_signal", 1)


def reclassify(store: Any, classifiers: Optional[Sequence[Classifier]] = None, *, only_unknown: bool = True) -> int:
    """Run the chain over the stored messages (the `unknown` ones by default) and write the labels. Returns how many changed."""
    return store.relabel(lambda f: classify(f, classifiers), only_unknown=only_unknown)
