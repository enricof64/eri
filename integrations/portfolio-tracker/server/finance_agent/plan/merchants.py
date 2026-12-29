# SPDX-License-Identifier: MPL-2.0
"""Merchant normalisation (SPEC 943.8.1). Pure. Starts from `cashflow.merchant` / `mkey`.

Adds: payment-processor wrappers stripped to the real merchant (generic SHAPES, extendable by the installer with `extend_shapes`; no
merchant database lives here), card and reference digits removed, a trailing country token dropped, accents and case folded.
Transfers between PEOPLE (credit transfers, instant payments to a named individual) have no merchant: `is_person_transfer` is true,
the key is empty, they are never looked up and never become subscriptions."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, List, Pattern

from .. import cashflow

# generic shapes only; the first group of each is nothing: the prefix is simply removed (example: «PAYPAL *EXAMPLEMART» -> «EXAMPLEMART»)
_SHAPES: List[Pattern] = [re.compile(p) for p in (
    r"^PAYPAL\s*\*\s*", r"^SQ\s*\*\s*", r"^STRIPE\s*\*?\s*", r"^SUMUP\s*\*\s*", r"^PP\s*\*\s*", r"^CKO\s*\*\s*", r"^GOOGLE\s*\*\s*(?=\S)")]
# word list of 943.5.3 inverted: a payment ordered to a named individual. Extendable; no bank wording hard-coded beyond generic words.
_PERSON_WORDS: List[Pattern] = [re.compile(p) for p in (
    r"\b(?:VIR(?:EMENT)?|BONIFICO|TRANSFER|GIROCONTO|PAYMENT\s+TO|SEPA\s+CREDIT\s+TRANSFER)\b.*\b(?:INST(?:ANT)?|EMIS|EMESSO|ORDINARIO|TO)\b",
    r"^(?:VIR|VIREMENT|BONIFICO|TRANSFER)\s+(?:SEPA\s+)?(?:INST(?:ANT)?\s+)?(?:EMIS|A|TO)\b",
    r"\bINSTANT\s+PAYMENT\s+TO\b")]
_CARD_OR_DEBIT = re.compile(r"\b(?:PRLV|SDD|ADDEBITO|DIRECT\s*DEBIT|FACTURE\s+CARTE|CARTE|CARD|POS)\b")
_COUNTRY = re.compile(r"\s+(?:[A-Z]{2}|FRA|ITA|DEU|GBR|USA|IRL|LUX|NLD|ESP)$")


def extend_shapes(patterns: Iterable[str]) -> None:
    """Installer hook: more processor-prefix shapes (regexes anchored with ^)."""
    for p in patterns:
        _SHAPES.append(re.compile(p))


@dataclass(frozen=True)
class Merchant:
    key: str
    display: str
    person_like: bool = False


def is_person_transfer(desc: str) -> bool:
    d = cashflow.fold(desc)
    if _CARD_OR_DEBIT.search(d):
        return False
    return any(rx.search(d) for rx in _PERSON_WORDS)


def normalise(desc: str) -> Merchant:
    d = cashflow.fold(desc)
    if not d:
        return Merchant("", "")
    if is_person_transfer(desc):
        return Merchant("", "", True)
    # strip a processor wrapper, also behind the card-purchase prefix cashflow knows
    for _ in range(2):
        for rx in _SHAPES:
            d2 = rx.sub("", d, count=1)
            if d2 != d:
                d = d2
                break
        m = re.match(r"^(FACTURE CARTE DU \d{6} |PAGAMENTO POS |PAGAMENTO )(.+)$", d)
        if m:
            inner = m.group(2)
            for rx in _SHAPES:
                inner2 = rx.sub("", inner, count=1)
                if inner2 != inner:
                    d = m.group(1) + inner2
                    break
    disp = cashflow.merchant(d)
    if disp == "(senza descrizione)":
        return Merchant("", "")
    disp = _COUNTRY.sub("", disp) if len(disp.split()) > 1 else disp
    return Merchant(cashflow.mkey(disp), disp)


# ── the label shown to the person (SPEC 1010.3): DISPLAY ONLY, never the key ──────────────────────────────────────
# Generic bank wording that opens a descriptor and says nothing about the merchant. The merchant KEY (`normalise().key`, `cashflow.mkey`) is NOT
# touched by these rules: it identifies stored definitions, decisions and the match crate's golden vectors. Only invented sample words are listed
# here; an installer adds its bank's own with `extend_label_rules`, and the person can always rename an item (`user_label`), which wins.
_LABEL_RULES: List[Pattern] = [re.compile(p) for p in (
    r"^COMMISSIONS?\s+SERVICES?\s+", r"^COMMISSIONS?\s+", r"^SERVICES?\s+", r"^COTISATION\s+", r"^FRAIS\s+(?:DE\s+)?", r"^ABONNEMENT\s+")]


def extend_label_rules(patterns: Iterable[str]) -> None:
    """Installer hook: more generic leading words to drop from a label (regexes anchored with ^, matched on the folded upper-case text)."""
    for p in patterns:
        _LABEL_RULES.append(re.compile(p))


def clean_label(display: str) -> str:
    """A readable name for a merchant display such as `SERVICE EXAMPLEPAY` or `COMMISSIONS SERVICE NOVAFIT`: generic leading bank words dropped (one pass
    per rule, in order), then Title Case. When nothing meaningful would be left the original words are kept, so a row is never blank."""
    d = " ".join((display or "").split())
    if not d:
        return ""
    folded = cashflow.fold(d)
    rest = folded
    for rx in _LABEL_RULES:
        r2 = rx.sub("", rest, count=1)
        if r2 != rest and len(r2.strip()) >= 3:
            rest = r2
    rest = rest.strip() or folded
    if any(rx.match(rest + " ") for rx in _LABEL_RULES):         # all that is left is itself a generic word: the original says more
        rest = folded
    return " ".join(w[:1].upper() + w[1:].lower() for w in rest.split())


def lookup_name_ok(display: str) -> bool:
    """A name may be looked up on the web only when it is a merchant: >= 3 characters, not all digits, not a person's transfer."""
    n = (display or "").strip()
    return len(n) >= 3 and not n.replace(" ", "").isdigit() and not is_person_transfer(n)


# ── the person's definitions: recognise past AND future payments (SPEC 943.8.5) ─────────────────────────────

def alias_matches(alias: Any, t: Any) -> bool:
    """One alias against one movement: same merchant key, plus the optional account, amount band (cents, absolute) and direction.
    The same function recognises every PAST payment and every FUTURE one at the next read: nothing is stored per movement."""
    m = normalise(t.desc or t.merchant)
    if not m.key or m.key != alias.key:
        return False
    mt = alias.match or {}
    if mt.get("account") and t.account != mt["account"]:
        return False
    a = abs(t.cents)
    if "min_cents" in mt and a < mt["min_cents"]:
        return False
    if "max_cents" in mt and a > mt["max_cents"]:
        return False
    if mt.get("direction") and (t.cents > 0) != (mt["direction"] == "in"):
        return False
    return True


def recognise(txs: Iterable[Any], aliases: Iterable[Any]) -> dict:
    """{tx id: merchant profile id} for every movement a definition matches (first alias in id order wins)."""
    al = sorted(aliases, key=lambda a: a.id)
    out = {}
    for t in txs:
        for a in al:
            if alias_matches(a, t):
                out[t.id] = a.merchant_id
                break
    return out


def preview_definition(txs: Iterable[Any], key: str, account: str = "", min_cents=None, max_cents=None, direction: str = "") -> dict:
    """What a definition would match among the past movements: the ids (for the card's list) and the count."""
    match = {k: v for k, v in (("account", account), ("min_cents", min_cents), ("max_cents", max_cents), ("direction", direction)) if v not in (None, "")}
    probe = type("A", (), {"id": 0, "key": key, "match": match, "merchant_id": 0})()
    ids = [t.id for t in txs if alias_matches(probe, t)]
    return {"count": len(ids), "ids": ids}
