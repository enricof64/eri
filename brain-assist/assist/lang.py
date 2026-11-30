"""The server's default language: one place, one variable (SPEC §421, i18n).

`ASSIST_LANG` (it|en|fr) decides the language of everything the server says
to a person when it does not know theirs: notifications, briefings, errors,
the STT hint, the default of the system prompt. Empty falls back to the older
`CHAT_HISTORY_LANG`, then to English. A deployment that was Italian before
this default changed must set `ASSIST_LANG=it` in its environment."""
from __future__ import annotations

import os

SUPPORTED = ("it", "en", "fr")
DEFAULT = "en"
# Sentinel for function defaults that must follow `default_lang()` but where
# `None` already means something else (e.g. "let Whisper detect the language").
SERVER_DEFAULT = "server-default"


def default_lang() -> str:
    v = (os.getenv("ASSIST_LANG") or os.getenv("CHAT_HISTORY_LANG") or DEFAULT).strip().lower()[:2]
    return v if v in SUPPORTED else DEFAULT


def resolve(lang):
    """`SERVER_DEFAULT`/empty string -> the server's language; `None` stays `None`
    (= automatic detection); anything else as is."""
    return default_lang() if lang in ("", SERVER_DEFAULT) else lang
