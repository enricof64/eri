# SPDX-License-Identifier: MPL-2.0
"""The spoken opening of a voice call with the assistant.

When a person starts a call, the client sends `greet` right after `ready`; the server answers with a short
spoken line (the same TTS voice as every answer) so the person knows the line is open and the assistant is
listening. Nothing here calls a model: the line is picked from a small localised table, or is the person's own
phrase.

Settings (per person, `chat_prefs`, edited on the web, read by the server):

- `call_greeting`: `formal` | `informal` | `playful` | `off` (default `informal`). `off` plays nothing, whatever
  the phrase says.
- `call_greeting_phrase`: an optional phrase of the person's own; when set it replaces the table. `{name}` in it
  is replaced by the person's first name (dropped when unknown).

The line is NOT stored in the conversation and is sent once per connection: a reconnect inside the same call
does not greet again (the client also sends `greet` once per call).
"""
from __future__ import annotations

import random
import re
import unicodedata
from typing import Dict, List, Optional, Tuple

STYLES: Tuple[str, ...] = ("formal", "informal", "playful", "off")
DEFAULT_STYLE = "informal"
MAX_PHRASE = 80
SUPPORTED = ("it", "en", "fr")

# morning 05-11, afternoon 12-17, evening otherwise
HELLO: Dict[str, Dict[str, str]] = {
    "it": {"morning": "Buongiorno", "afternoon": "Buon pomeriggio", "evening": "Buonasera"},
    "en": {"morning": "Good morning", "afternoon": "Good afternoon", "evening": "Good evening"},
    "fr": {"morning": "Bonjour", "afternoon": "Bonjour", "evening": "Bonsoir"},
}

# style -> lang -> (variants with {name}, variants without a name). `{hello}` is the time-of-day greeting.
TABLE: Dict[str, Dict[str, Tuple[List[str], List[str]]]] = {
    "formal": {
        "it": (["{hello}, {name}. La linea è attiva, la ascolto.", "{hello}, {name}. Sono in linea, mi dica pure."],
               ["{hello}. La linea è attiva, la ascolto.", "{hello}. Sono in linea, mi dica pure."]),
        "en": (["{hello}, {name}. The line is open and I am listening.", "{hello}, {name}. I am here, how may I help?"],
               ["{hello}. The line is open and I am listening.", "{hello}. I am here, how may I help?"]),
        "fr": (["{hello}, {name}. La ligne est ouverte, je vous écoute.", "{hello}, {name}. Je suis en ligne, je vous écoute."],
               ["{hello}. La ligne est ouverte, je vous écoute.", "{hello}. Je suis en ligne, je vous écoute."]),
    },
    "informal": {
        "it": (["Ciao {name}, ci sono.", "Ciao {name}, dimmi pure."], ["Ciao, ci sono.", "Ciao, dimmi pure."]),
        "en": (["Hi {name}, I'm here.", "Hey {name}, go ahead."], ["Hi, I'm here.", "Hey, go ahead."]),
        "fr": (["Salut {name}, je suis là.", "Salut {name}, je t'écoute."], ["Salut, je suis là.", "Salut, je t'écoute."]),
    },
    "playful": {
        "it": (["Eccomi {name}, orecchie tese!", "Pronto {name}? Qui è tutto acceso e pronto a partire!"],
               ["Eccomi, orecchie tese!", "Pronto? Qui è tutto acceso e pronto a partire!"]),
        "en": (["Well hello {name}, ears wide open!", "{name}! The line is hot and I'm all ears."],
               ["Well hello there, ears wide open!", "The line is hot and I'm all ears."]),
        "fr": (["Me voilà {name}, oreilles grandes ouvertes !", "Allô {name} ? Tout est prêt, je t'écoute !"],
               ["Me voilà, oreilles grandes ouvertes !", "Allô ? Tout est prêt, je t'écoute !"]),
    },
}

_CTRL = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")
_NAME_OK = re.compile(r"^[^\W\d_][\w'’-]{0,23}$", re.UNICODE)


def normalize_style(raw: object) -> Optional[str]:
    s = raw.strip().lower() if isinstance(raw, str) else ""
    return s if s in STYLES else None


def clean_phrase(raw: object) -> str:
    """The stored phrase: NFC, control and bidi characters dropped, spaces collapsed, markup brackets removed,
    at most MAX_PHRASE characters. '' = none."""
    if not isinstance(raw, str):
        return ""
    s = unicodedata.normalize("NFC", _CTRL.sub(" ", raw))
    s = s.replace("<", " ").replace(">", " ")
    return re.sub(r"\s+", " ", s).strip()[:MAX_PHRASE].strip()


def first_name(display_name: object) -> str:
    """The first word of a profile's display name when it looks like a name, else ''."""
    parts = str(display_name or "").split()
    w = parts[0].strip() if parts else ""
    return w if _NAME_OK.match(w) else ""


def day_part(hour: Optional[int]) -> str:
    if hour is None or not 0 <= hour <= 23:
        return "afternoon"
    return "morning" if 5 <= hour < 12 else "afternoon" if 12 <= hour < 18 else "evening"


def _fill_phrase(phrase: str, name: str) -> str:
    out = phrase.replace("{name}", name)
    out = re.sub(r"\s+", " ", out)
    out = re.sub(r"[,;:]\s*(?=[.!?])", "", out)          # «Salve, !» -> «Salve!» when the name is unknown
    return re.sub(r"\s+([,.!?;:])", r"\1", out).strip(" ,;:")


def pick(style: Optional[str], phrase: Optional[str], lang: str, name: str = "", hour: Optional[int] = None,
         rng: Optional[random.Random] = None) -> Optional[str]:
    """The line to speak, or None (style `off`, or nothing to say). A custom phrase wins over the table."""
    st = normalize_style(style) or DEFAULT_STYLE
    if st == "off":
        return None
    custom = clean_phrase(phrase)
    if custom:
        return _fill_phrase(custom, name) or None
    code = lang if lang in SUPPORTED else "en"
    named, anon = TABLE[st][code]
    pool = named if name else anon
    line = (rng or random).choice(pool)
    return line.replace("{hello}", HELLO[code][day_part(hour)]).replace("{name}", name)


def line_for(p, hour: Optional[int] = None) -> Optional[str]:
    """The opening line for the person behind principal `p` (their style, own phrase, language and first name), or
    None. The one entry the assist socket calls."""
    from . import chat_prefs, lang  # function-local: chat_prefs imports this module
    prefs = chat_prefs.get(p.user_id)
    return pick(prefs.get("call_greeting"), prefs.get("call_greeting_phrase"), lang.person_language(p),
                name=first_name(getattr(p, "display_name", "")), hour=hour)
