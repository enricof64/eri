# SPDX-License-Identifier: MPL-2.0
"""The assistant's name: ONE validator for every place that accepts or reads one.

ERI is the platform; the assistant (the conversational agent) has a name each person may choose. The name is shown in
every client, spoken, put in notifications and mail signatures and written into the system prompt, so it is treated as
UNTRUSTED input even after cleaning:

* it is cleaned on write (the per-person setting and the instance setting) AND on read (a value stored before this
  validator existed, or written straight into the database, never reaches a prompt or a screen unchecked);
* callers inject it with fixed wording and never concatenate it into a template that is formatted a second time;
* clients isolate it for bidirectional text when they render it.

Rules (the whole contract):

* Unicode NFC; surrounding spaces dropped, inner runs of spaces collapsed to one;
* 1 to MAX_LEN characters, at least one letter;
* only letters (categories L*), combining marks (M*), decimal digits (Nd), the plain space, the hyphen-minus and the
  apostrophes ' and the typographic one (U+2019);
* nothing else: no control, format or bidirectional character, no line break, no markup or template punctuation
  (angle brackets, braces, brackets, quotes, back-ticks, backslash, percent, dollar...), no invisible filler letters;
* a small list of reserved words (RESERVED) is refused, compared without case, accents, spaces, hyphens or apostrophes.

Stdlib only, on purpose: brain-assist copies this single file into its image (it does not ship the rest of brain_core).
"""
from __future__ import annotations

import unicodedata
from typing import Any, Optional, Tuple

#: Longest accepted name, in characters (after NFC).
MAX_LEN = 24

#: Words nobody may give to the assistant: they read as a system message, a role or a missing value. Lower case, no
#: separators (see `_key`). One list, here.
RESERVED = frozenset({
    "system", "admin", "administrator", "root", "null", "none", "undefined", "assistant", "user", "moderator",
    "nan", "true", "false",
})

#: Stable reason codes of `check_assistant_name` (the API prefixes them with `assistant_name.`).
EMPTY = "empty"
TOO_LONG = "too_long"
INVALID_CHARS = "invalid_chars"
NO_LETTER = "no_letter"
RESERVED_NAME = "reserved"
INVALID_TYPE = "invalid_type"
CODES = (EMPTY, TOO_LONG, INVALID_CHARS, NO_LETTER, RESERVED_NAME, INVALID_TYPE)

_SPACE = " "
_PUNCT = frozenset("-'’")
#: Letters and marks that draw nothing: they would let two names look identical, or a name look empty.
_INVISIBLE = frozenset(
    [0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x180B, 0x180C, 0x180D, 0x180E, 0x180F, 0x3164, 0xFFA0]
    + list(range(0xFE00, 0xFE10)) + list(range(0xE0100, 0xE01F0)))


def _allowed(ch: str) -> bool:
    if ch == _SPACE or ch in _PUNCT:
        return True
    if ord(ch) in _INVISIBLE:
        return False
    cat = unicodedata.category(ch)
    return cat[0] in ("L", "M") or cat == "Nd"


def _key(name: str) -> str:
    """The form a name is compared to RESERVED in: case, accents and separators do not make a different word."""
    d = unicodedata.normalize("NFKD", name).casefold()
    return "".join(c for c in d if c.isalnum())


def check_assistant_name(raw: Any) -> Tuple[Optional[str], str]:
    """(clean name, "") when `raw` is acceptable, else (None, reason code). Never raises."""
    if not isinstance(raw, str):
        return None, INVALID_TYPE
    s = unicodedata.normalize("NFC", raw)
    # Check the characters BEFORE collapsing spaces: a tab or a line break is a control character, not a space.
    if any(not _allowed(c) for c in s):
        return None, INVALID_CHARS
    s = _SPACE.join(w for w in s.split(_SPACE) if w)
    if not s:
        return None, EMPTY
    if len(s) > MAX_LEN:
        return None, TOO_LONG
    if not any(unicodedata.category(c)[0] == "L" for c in s):
        return None, NO_LETTER
    if _key(s) in RESERVED:
        return None, RESERVED_NAME
    return s, ""


def clean_assistant_name(raw: Optional[str]) -> Optional[str]:
    """The cleaned name, or None when `raw` is empty or not an acceptable name. Never raises."""
    return check_assistant_name(raw)[0]
