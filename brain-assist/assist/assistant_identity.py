# SPDX-License-Identifier: MPL-2.0
"""The assistant's own name for a person, as the PROMPTS use it.

ERI is the platform; the conversational assistant has a name per person (user value, else the instance's
`assistant_name`, else «ERI»). Resolution is `speaker.speaker_name` (the instance value until the per-person
resolver lands); the value is cleaned here again: a name reaches a prompt only through `name_for`, so a forbidden
character (brackets, quotes, control, bidi, newline) can never be injected, whatever the storage returned.
"""
from __future__ import annotations

from typing import Optional

DEFAULT = "ERI"


def clean(raw: Optional[str]) -> Optional[str]:
    """The shared validator (`brain_core.assistant_name`: letters, marks, digits, space, hyphen, apostrophes; 1-24
    chars; no markup, template, control or bidi characters; reserved words refused). None if invalid."""
    from brain_core.assistant_name import clean_assistant_name
    return clean_assistant_name(raw)


def name_for(person: Optional[str] = None) -> str:
    """The name to put in a prompt for `person` (a user id; None = the instance). Never raises, never unsafe:
    `speaker.speaker_name` resolves it (user > instance > «ERI») and it is cleaned AGAIN here, because a prompt is
    the one place where a stored value must not be trusted."""
    from .speaker import speaker_name
    try:
        raw = speaker_name(person)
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
