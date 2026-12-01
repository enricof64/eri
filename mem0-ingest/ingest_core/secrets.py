# SPDX-License-Identifier: AGPL-3.0-only
"""Secret detection for text that must never become a memory (SPEC: memories from documents).

Used on a whole document (the classifier flags a credentials document) and, in the extraction gate, on each fact
AND its `evidence`. Classes: private-key blocks, a password keyword followed by a value, recovery/backup codes,
PIN/CVV keywords followed by digits, 5x5 product keys, well-known token prefixes, card numbers that pass Luhn.
IBANs and other identifiers keep their own policy (salted hash in the fact_key, SPEC 287): not handled here.
Returns CLASS NAMES only, never the matched value, so a caller can log it.
"""
from __future__ import annotations

import re

_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_PASSWORD = re.compile(
    r"(?i)\b(?:password|passwd|pwd|passphrase|parola d['’]ordine|parola chiave|mot de passe|mdp|contrase[nñ]a)\b"
    r"[^\n:=]{0,40}?\s*(?:[:=]|\bis\b|\be'|\bè\b|\best\b)\s*[\"'`]?(?P<v>[^\s\"'`,;]{6,})")
_RECOVERY = re.compile(r"\b[A-Z0-9]{4,6}(?:-[A-Z0-9]{4,6}){3,}\b")
_PIN = re.compile(r"(?i)\b(?:pin|cvv|cvc|codice di sicurezza|security code|code pin|codice pin|codice segreto|code d['’]acc[eè]s|"
                  r"codice (?:di )?(?:accesso|sblocco)|access code)\b[^\d\n]{0,25}\b(\d{3,8})\b")
_PRODUCT_KEY = re.compile(r"\b[A-Z0-9]{5}(?:-[A-Z0-9]{5}){4}\b")
_TOKEN = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9-]{10,}"
                    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,})\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def find_secrets(text: str) -> list[str]:
    """Names of the secret classes found in `text` (sorted, no values)."""
    t = str(text or "")
    found: set[str] = set()
    if _PRIVATE_KEY.search(t):
        found.add("private_key")
    if _PASSWORD.search(t):
        found.add("password")
    if _RECOVERY.search(t):
        found.add("recovery_code")
    if _PIN.search(t):
        found.add("pin")
    if _PRODUCT_KEY.search(t):
        found.add("product_key")
    if _TOKEN.search(t):
        found.add("token")
    for m in _CARD.finditer(t):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and len(set(digits)) > 1 and _luhn(digits):
            found.add("card_number")
            break
    return sorted(found)


def has_secret(text: str) -> bool:
    return bool(find_secrets(text))


def count_secret_lines(text: str) -> int:
    """How many lines of a document carry a secret (a credentials file is mostly such lines)."""
    return sum(1 for ln in str(text or "").splitlines() if find_secrets(ln))
