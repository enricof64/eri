# SPDX-License-Identifier: AGPL-3.0-only
"""The admission gate: what happens to each fact the extractor returns (code only, no model).

Per fact, in this order: secret -> drop; evidence not in the text -> drop; a number not in the text -> drop; not an assertion
-> drop; subject: the owner or household passes, another person becomes a PROPOSAL about that person (only for a third-party
or household-member document), anything else is dropped; a `propose` document turns every remaining fact into a proposal;
a fact with a payment coordinate, phone, e-mail, URL or delivery address is ALWAYS a proposal (code, not the model);
a sensitive category (preference, health, identity, relationship) is a proposal, a preference also needs a first-person
quote; the rest is ADMITTED. Confidence is recorded, never a gate. Design: docs/design/2026-11-29-memories-from-documents.md, section 6.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from ingest_core import secrets

SENSITIVE = ("preference", "health", "identity", "relationship")
SPEECH_ACTS = ("asserted", "option", "quoted", "hypothetical", "negated")
_FIRST_PERSON = re.compile(r"(?i)\b(?:i|i'm|i've|my|me|mine|io|mio|mia|miei|mie|mi|ho|sono|preferisco|je|j'|mon|ma|mes|moi)\b|\bj['’]")
# Payment coordinates, phone numbers, e-mail addresses, URLs and delivery addresses are what a hostile document wants to plant («the IBAN
# changed», «call this number»). The model reading it picks category and subject, so these are decided HERE, in code: always a proposal.
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{3,5}){3,8}\b")
_PAY_WORDS = re.compile(r"(?i)\b(?:iban|bic|swift|rib|routing number|sort code|coordinate bancarie|conto corrente|c/c|bank account|account number|"
                        r"numero di conto|paypal|satispay|bonifico|virement|wire transfer|payment details|dati di pagamento)\b")
_DATE = re.compile(r"\b\d{1,4}[/.\-]\d{1,2}[/.\-]\d{1,4}\b")
_PHONE = re.compile(r"(?<![\w/])(?:(?:\+|00)\d|0\d)[\d .()\-]{6,}\d")
_PHONE_WORDS = re.compile(r"(?i)\b(?:tel|telefono|phone|cell|cellulare|mobile|whatsapp|numero verde|hotline|call centre|call center|numero di telefono)\b"
                          r"[^\d\n]{0,30}\d[\d .()\-]{5,}")
_EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+")
_URL = re.compile(r"(?i)(?:https?://|www\.|\b[a-z0-9\-]+\.(?:com|it|fr|org|net|io|eu|info|biz|xyz|ru|cn)\b)")
_DELIVERY = re.compile(r"(?i)\b(?:consegna|spedizione|spedire|spedito a|deliver(?:y|ed)?|ship(?:ping|ped)? to|livraison|billing address|"
                       r"shipping address|indirizzo di (?:consegna|spedizione|fatturazione)|nuovo indirizzo|new address|nouvelle adresse)\b")
_SENSITIVE_KEYS = ("bank", "iban", "bic", "swift", "account", "payment", "phone", "tel_", "mobile", "email", "mail", "url", "website",
                   "address", "shipping", "billing", "delivery")
_NUM = re.compile(r"\d[\d.,/:\-]*\d|\d")


def normalize(s: str) -> str:
    """Text as the evidence check compares it: NFKC, case-folded, hyphenated line breaks joined, quotes and dashes flattened,
    whitespace collapsed, common OCR confusions of spacing removed."""
    t = unicodedata.normalize("NFKC", str(s or "")).casefold()
    t = re.sub(r"-\s*\n\s*", "", t)
    t = t.translate(str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "«": '"', "»": '"', "–": "-", "—": "-", " ": " "}))
    return re.sub(r"\s+", " ", t).strip()


def _tokens(t: str) -> list[str]:
    return re.findall(r"[^\W_]+", t)


def evidence_found(evidence: str, text: str) -> bool:
    """The quote is in the document: verbatim after normalisation, or, for each `...`-separated segment, at least 90% of its
    tokens appear in the text IN ORDER within a window as wide as the segment plus a small slack (OCR noise, spacing)."""
    ne, nt = normalize(evidence), normalize(text)
    if len(ne) < 8:
        return False
    parts = [p.strip(" .") for p in re.split(r"\.\.\.|…", ne) if len(p.strip(" .")) >= 6]
    if not parts:
        return False
    toks_t = _tokens(nt)
    for p in parts:
        if p in nt:
            continue
        pt = _tokens(p)
        if len(pt) < 3:
            return False
        # ordered, near-contiguous match of >= 90% of the tokens
        need = max(3, int(len(pt) * 0.9 + 0.999))
        window = len(pt) + max(3, len(pt) // 4)
        ok = False
        first = set(pt[:3])
        for i, w in enumerate(toks_t):
            if w not in first:
                continue
            seg = toks_t[i:i + window]
            j = hit = 0
            for w2 in seg:
                if j < len(pt) and w2 == pt[j]:
                    j += 1
                    hit += 1
            if hit >= need:
                ok = True
                break
        if not ok:
            return False
    return True


def _num_pieces(s: str) -> set[str]:
    out = set()
    for m in _NUM.finditer(s):
        for piece in re.split(r"[.,/:\-]", m.group()):
            if len(piece) >= 2:
                out.add(piece.lstrip("0") or "0")
    return out


def numbers_found(fact: str, text: str) -> bool:
    """Every number of two or more digits in the fact occurs in the document (as a piece of a figure, a date, an amount)."""
    return _num_pieces(fact) <= _num_pieces(text)


def _subject(raw) -> tuple[str, str]:
    s = str(raw or "").strip()
    low = s.lower()
    if low in ("owner", "household"):
        return low, ""
    if low.startswith("third"):
        return "third", s.split(":", 1)[1].strip()[:80] if ":" in s else ""
    return "unclear", ""


def contact_or_payment(*texts, fact_key=None) -> bool:
    """The fact (or its quote) carries a payment coordinate, phone number, e-mail, URL or delivery address, or its key names one."""
    k = str(fact_key or "").lower()
    if k and any(w in k for w in _SENSITIVE_KEYS):
        return True
    for raw in texts:
        t = str(raw or "")
        if _IBAN.search(t.upper()) or _PAY_WORDS.search(t) or _EMAIL.search(t) or _URL.search(t) or _DELIVERY.search(t):
            return True
        nodate = _DATE.sub(" ", t)
        if _PHONE.search(nodate) or _PHONE_WORDS.search(nodate):
            return True
    return False


@dataclass
class GateResult:
    admitted: list = field(default_factory=list)
    proposals: list = field(default_factory=list)
    dropped: Counter = field(default_factory=Counter)


def gate(items: list, text: str, decision: str, doc_type: str) -> GateResult:
    """Apply the admission rules to the extractor's items. `decision` is the classifier's (extract | propose)."""
    res, seen = GateResult(), set()
    for it in (items or [])[:12]:
        if not isinstance(it, dict):
            continue
        fact = str(it.get("fact") or "").strip()
        evidence = str(it.get("evidence") or "").strip()
        if len(fact) < 10 or fact.casefold() in seen:
            res.dropped["short_or_duplicate"] += 1
            continue
        seen.add(fact.casefold())
        if secrets.has_secret(fact) or secrets.has_secret(evidence):
            res.dropped["secret"] += 1
            continue
        if not evidence_found(evidence, text):
            res.dropped["evidence"] += 1
            continue
        if not numbers_found(fact, text):
            res.dropped["number"] += 1
            continue
        if str(it.get("speech_act") or "").strip().lower() != "asserted":
            res.dropped["speech_act"] += 1
            continue
        subj, ref = _subject(it.get("subject"))
        category = str(it.get("category") or "personal").strip().lower()
        base = {"fact": fact, "category": category, "subject": subj, "subject_ref": ref, "speech_act": "asserted",
                "evidence": evidence[:500], "fact_key": it.get("fact_key"), "valid_from": it.get("valid_from"),
                "confidence": it.get("confidence")}
        if subj == "unclear":
            res.dropped["subject"] += 1
            continue
        if subj == "third":
            if doc_type == "third_party":
                res.proposals.append({**base, "reason": "third_party_fact"})
            elif decision == "propose":
                res.proposals.append({**base, "reason": "household_member"})
            else:
                res.dropped["subject"] += 1
            continue
        if doc_type == "third_party":
            res.dropped["subject"] += 1          # a sheet about somebody else cannot state a fact about the owner
            continue
        if category == "preference" and not _FIRST_PERSON.search(evidence):
            res.dropped["preference_not_first_person"] += 1
            continue
        if contact_or_payment(fact, evidence, fact_key=it.get("fact_key")):
            # never admitted on the model's say-so, whatever category or subject it chose (audit 2026-11-29)
            res.proposals.append({**base, "reason": "contact_or_payment"})
        elif decision != "extract":
            res.proposals.append({**base, "reason": "propose_document"})
        elif category in SENSITIVE:
            res.proposals.append({**base, "reason": "sensitive_category"})
        else:
            res.admitted.append(base)
    return res
