# SPDX-License-Identifier: MPL-2.0
"""The assistant's own name for a person, as the PROMPTS use it.

ERI is the platform; the conversational assistant has a name per person (user value, else the instance's
`assistant_name`, else «ERI»). Contract: `assist.config.assistant_name(person)`. Until that takes a person,
this falls back to the instance name, and in every case the value is cleaned here again: a name reaches a
prompt only through `name_for`, so a forbidden character (brackets, quotes, control, bidi, newline) can
never be injected, whatever the storage returned.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

DEFAULT = "ERI"
MAX_LEN = 24
_ALLOWED_PUNCT = {" ", "-", "'", "’"}


def clean(raw: Optional[str]) -> Optional[str]:
    """NFC; letters, marks, digits, space, hyphen, apostrophes; 1-24 chars; at least one letter. None if invalid."""
    # Same rules as `brain_core.assistant_name.clean_assistant_name` (the storage side). The image only ships a few
    # brain_core files, so this is a stdlib copy; it makes the prompt safe whatever the storage returned.
    if not isinstance(raw, str):
        return None
    s = re.sub(r" {2,}", " ", unicodedata.normalize("NFC", raw).strip(" "))
    if not s or len(s) > MAX_LEN:
        return None
    if not any(unicodedata.category(c).startswith("L") for c in s):
        return None
    for c in s:
        cat = unicodedata.category(c)
        if c in _ALLOWED_PUNCT or cat[0] in ("L", "M") or cat == "Nd":
            continue
        return None
    return s


def name_for(person: Optional[str] = None) -> str:
    """The name to put in a prompt for `person` (a user id; None = the instance). Never raises, never unsafe."""
    from . import config
    raw: Optional[str]
    try:
        raw = config.assistant_name(person)  # type: ignore[call-arg]
    except TypeError:  # the backend contract is not merged yet: the instance value
        raw = config.assistant_name()
    except Exception:  # noqa: BLE001
        raw = None
    return clean(raw) or DEFAULT


def is_default(name: str) -> bool:
    return name.casefold() == DEFAULT.casefold()


def volatile_line(name: str) -> str:
    """The ONE per-person line of the system prompt (after «You are talking with …»). Fixed wording; the name
    is the only variable and has been cleaned by `name_for`."""
    intro = ("When a conversation starts (no earlier messages), say your name once in your first reply, in a few "
             "words, then answer; never repeat it later.")
    if is_default(name):
        return f"Your name is {name}. Introduce yourself as {name}. {intro}"
    return (f"Your name is {name}. You run inside the ERI Brain interface (the ERI platform). Introduce yourself "
            f"as {name}; do not claim to be ERI. {intro}")


def fill(template: str, name: str) -> str:
    """Put `name` into the `{assistant}` slot of a template that is NOT a `str.format` template (one pass, so the
    name is never parsed as a template itself)."""
    return template.replace("{assistant}", name)
