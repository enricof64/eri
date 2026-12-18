# SPDX-License-Identifier: MPL-2.0
"""The server's default language: one place, one variable (SPEC §421, i18n).

`ASSIST_LANG` (it|en|fr) decides the language of everything the server says
to a person when it does not know theirs: notifications, briefings, errors,
the STT hint, the default of the system prompt. Empty falls back to the older
`CHAT_HISTORY_LANG`, then to English. A deployment that was Italian before
this default changed must set `ASSIST_LANG=it` in its environment."""
from __future__ import annotations

import os
from . import instance as _inst

SUPPORTED = ("it", "en", "fr")
DEFAULT = "en"
# Sentinel for function defaults that must follow `default_lang()` but where
# `None` already means something else (e.g. "let Whisper detect the language").
SERVER_DEFAULT = "server-default"


def default_lang() -> str:
    v = (_inst.getenv("ASSIST_LANG") or os.getenv("CHAT_HISTORY_LANG") or DEFAULT).strip().lower()[:2]
    return v if v in SUPPORTED else DEFAULT


def resolve(lang):
    """`SERVER_DEFAULT`/empty string -> the server's language; `None` stays `None`
    (= automatic detection); anything else as is."""
    return default_lang() if lang in ("", SERVER_DEFAULT) else lang


NAMES = {"it": "Italian", "en": "English", "fr": "French"}


def language_name(lang: str | None = None) -> str:
    """English name of a language code (model-facing: «reply in <name>»); the server's language by default."""
    code = (lang or default_lang()).strip().lower()[:2]
    return NAMES.get(code, NAMES[DEFAULT])


def localize(text: str, lang: str | None = None) -> str:
    """Fill the language tokens of a model prompt: `<<language>>` -> `Italian`, `<<LANGUAGE>>` -> `ITALIAN`.
    With `ASSIST_LANG=it` the result is byte-identical to the prompts that said «Italian» in the source
    (tests/test_server_prompts_lang.py). Pass the person's language when it is known."""
    name = language_name(lang)
    return text.replace("<<language>>", name).replace("<<LANGUAGE>>", name.upper())


def normalize(tag) -> str | None:
    """`fr`, `fr-FR`, `FR_ca` -> `fr`; a language we do not write in (or junk) -> None."""
    code = str(tag or "").strip().lower().replace("_", "-").split("-")[0]
    return code if code in SUPPORTED else None


def person_language(person=None) -> str:
    """THE one place that decides what language ERI WRITES for a person (SPEC «Language policy»).

    `person` is a user id, a Principal (anything with `.user_id`) or None (= the owner). The person's own
    `content_language` setting wins; if they have not chosen yet, the server's language (`default_lang`,
    which falls back to English). Only for owner-facing text: stored distilled data from a third party's
    text keeps the language of its source, and prompts / JSON keys / enums stay English."""
    uid = getattr(person, "user_id", person)
    if callable(uid):
        uid = uid()
    if uid is None:
        try:
            from . import owner
            uid = owner.user_id()
        except Exception:  # noqa: BLE001 - no owner configured: server language
            uid = None
    if isinstance(uid, str) and uid.strip():
        try:
            from . import chat_prefs
            v = chat_prefs.content_language(uid.strip())
            if v:
                return v
        except Exception:  # noqa: BLE001 - an unreadable prefs file must never stop a brief
            pass
    return default_lang()


def localize_for(text: str, person=None) -> str:
    """`localize` in the person's language."""
    return localize(text, person_language(person))
