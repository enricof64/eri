# SPDX-License-Identifier: AGPL-3.0-only
"""Make text from an untrusted source safe to show a model or a person: stdlib only.

Removes ANSI/terminal escape sequences, control characters, bidi overrides (Trojan Source), zero-width and
format characters, and the Unicode "tag" block U+E0000-E007F, which is invisible and is used to smuggle
instructions to LLMs. Keeps newline and tab. A file that is not valid UTF-8 is refused, never guessed.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Tuple

_ANSI = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"      # OSC ... BEL / ST
    r"|\x1b\[[0-?]*[ -/]*[@-~]"                # CSI
    r"|\x9b[0-?]*[ -/]*[@-~]"                  # 8-bit CSI
    r"|\x1b[PX^_][^\x1b]*(?:\x1b\\)?"          # DCS / SOS / PM / APC
    r"|\x1b[@-Z\\-_]|\x1b."                    # other two-byte escapes
)
_KEEP = {"\n", "\t"}


class TextError(ValueError):
    """The bytes are not acceptable text (reason is a stable machine code)."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def decode_utf8(data: bytes) -> str:
    if b"\x00" in data:
        raise TextError("binary_content")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise TextError("not_utf8")
    try:
        return data.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        raise TextError("not_utf8") from None


def clean_text(text: str) -> Tuple[str, int]:
    """Return (clean text, number of characters removed)."""
    before = len(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _ANSI.sub("", text)
    out = []
    for ch in text:
        if ch in _KEEP:
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        # Cc control, Cf format (bidi, zero width, tags), Cs surrogate, Co private use, Cn unassigned
        if cat in ("Cc", "Cf", "Cs", "Co", "Cn"):
            continue
        if cat in ("Zl", "Zp"):
            out.append("\n")
            continue
        out.append(ch)
    res = "".join(out)
    return res, before - len(res)


def one_line(text: str, limit: int = 80) -> str:
    """For a value that goes inside a prompt header (file name, sender): single line, no markup, clipped."""
    t, _ = clean_text(str(text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    t = t.replace("<", "(").replace(">", ")").replace('"', "'").replace("`", "'")
    return t[:limit]
