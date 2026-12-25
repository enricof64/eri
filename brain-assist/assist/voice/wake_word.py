# SPDX-License-Identifier: MPL-2.0
"""Keyword lines for the open-vocabulary wake-word spotter, generated from an assistant name (docs/dev/voice-profile.md).

The phone listens with sherpa-onnx KWS (zipformer gigaspeech 3.3M, pack `kws-wake-word`, SPEC §178): any phrase works
as long as it is written as BPE pieces of the pack's `bpe.model`, one phrase per line, `tokens :boost #threshold @TAG`.
This module turns "Nova" into those lines. It reproduces sentencepiece's segmentation (the pack's model is a unigram one, Viterbi on the piece scores) from the vocabulary shipped next to it
(`kws_bpe_gigaspeech.json`: pieces and scores of the pack, Apache-2.0), with the standard library only, so nothing is
downloaded and no native library is needed. `tests/test_wake_word.py` compares it with sentencepiece when installed.

Pure functions, no I/O besides reading that file once. The name is untrusted: it is reduced to uppercase ASCII letters,
digits, spaces and apostrophes before anything is built, and the output only ever contains vocabulary pieces, numbers
and an `@TAG` of `[A-Z0-9_]`, so it cannot carry a line break or any other control text into the spotter's file.
"""
from __future__ import annotations

import json
import os
import re
import struct
import unicodedata
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

GENERATOR_VERSION = 1
PACK_ID = "kws-wake-word"
_VOCAB_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kws_bpe_gigaspeech.json")
SPACE = "▁"  # sentencepiece's word-start marker
NORMAL, UNKNOWN = 1, 2

#: (max name pieces, boost, threshold). "short" is the pair measured for the ERI phrases (SPEC §178.3); the others
#: are starting values (a longer phrase is more distinctive: less push, stricter threshold), not measured.
CLASSES: Tuple[Tuple[str, int, float, float], ...] = (
    ("short", 2, 3.0, 0.05),
    ("medium", 4, 2.5, 0.10),
    ("long", 10 ** 6, 2.0, 0.15),
)
MAX_PHRASE_PIECES = 24
_TOKEN_LINE = re.compile(r"^[▁A-Z0-9']+( [▁A-Z0-9']+){1,23}$")


class WakeWordError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


# ── vocabulary ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _varint(b: bytes, i: int) -> Tuple[int, int]:
    r = s = 0
    while True:
        c = b[i]
        i += 1
        r |= (c & 0x7F) << s
        s += 7
        if not c & 0x80:
            return r, i


def _fields(b: bytes):
    i = 0
    while i < len(b):
        k, i = _varint(b, i)
        f, w = k >> 3, k & 7
        if w == 0:
            v, i = _varint(b, i)
        elif w == 1:
            v, i = b[i:i + 8], i + 8
        elif w == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        elif w == 5:
            v, i = b[i:i + 4], i + 4
        else:
            raise ValueError("unsupported protobuf wire type")
        yield f, w, v


def parse_model(data: bytes) -> List[Tuple[str, float, int]]:
    """`(piece, score, type)` of every piece of a sentencepiece `.model` file (only the piece table is read)."""
    out: List[Tuple[str, float, int]] = []
    for f, _w, v in _fields(data):
        if f != 1:
            continue
        piece, score, typ = "", 0.0, NORMAL
        for f2, _w2, v2 in _fields(v):
            if f2 == 1:
                piece = v2.decode("utf-8")
            elif f2 == 2:
                score = struct.unpack("<f", v2)[0]
            elif f2 == 3:
                typ = v2
        out.append((piece, round(score, 6), typ))
    return out


class Vocab:
    def __init__(self, pieces: List[Tuple[str, float, int]], source_sha256: str = ""):
        self.score: Dict[str, float] = {p: s for p, s, t in pieces if t == NORMAL}
        self.longest = max((len(p) for p in self.score), default=1)
        self.source_sha256 = source_sha256

    def encode(self, text: str) -> Optional[List[str]]:
        """sentencepiece unigram segmentation of `text` (already uppercase, single spaces): the split into vocabulary
        pieces with the best total score (Viterbi). None = a character the vocabulary lacks."""
        s = SPACE + text.replace(" ", SPACE)
        n = len(s)
        best: List[float] = [float("-inf")] * (n + 1)
        back = [0] * (n + 1)
        best[0] = 0.0
        for i in range(1, n + 1):
            for j in range(max(0, i - self.longest), i):
                if best[j] == float("-inf"):
                    continue
                sc = self.score.get(s[j:i])
                if sc is not None and best[j] + sc > best[i]:
                    best[i], back[i] = best[j] + sc, j
        if best[n] == float("-inf"):
            return None
        out: List[str] = []
        i = n
        while i > 0:
            out.append(s[back[i]:i])
            i = back[i]
        return out[::-1]


@lru_cache(maxsize=1)
def vocab() -> Vocab:
    with open(_VOCAB_FILE, encoding="utf-8") as f:
        d = json.load(f)
    return Vocab([(p, s, t) for p, s, t in d["pieces"]], d.get("sourceSha256", ""))


def bpe_sha256() -> str:
    return vocab().source_sha256


# ── name to lines ───────────────────────────────────────────────────────────────────────────────────────────────────

def spoken(name: str) -> str:
    """The name as the English model hears letters: uppercase ASCII, digits, single spaces ('' = nothing to say)."""
    s = unicodedata.normalize("NFKD", str(name or ""))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("'", "").replace("’", "").replace("-", " ")
    s = "".join(c if (c.isascii() and c.isalnum()) else " " for c in s)
    return " ".join(s.upper().split())


def tag(name: str) -> str:
    t = re.sub(r"[^A-Z0-9]+", "_", spoken(name)).strip("_")
    return t or "WAKE"


def length_class(name_pieces: int) -> Tuple[str, float, float]:
    for label, top, boost, thr in CLASSES:
        if name_pieces <= top:
            return label, boost, thr
    return CLASSES[-1][0], CLASSES[-1][2], CLASSES[-1][3]


def _fmt(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".") if x != int(x) else f"{x:.1f}"


def generate(name: str, extra_lines: Optional[List[str]] = None,
             tuning: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """The keyword spec for `name`: `{label, keywords, lines, skipped}`. Raises WakeWordError."""
    words = spoken(name)
    if not words:
        raise WakeWordError("wake_word.unspellable", "the name has no letters the keyword model can spell")
    v = vocab()
    body = v.encode(words)
    if body is None:
        raise WakeWordError("wake_word.unspellable", "the name has a character the keyword model cannot spell")
    cls, boost, thr = length_class(len([p for p in body if p != SPACE]))
    if tuning:
        boost = float(tuning.get("boost", boost))
        thr = float(tuning.get("threshold", thr))
    tg = tag(name)
    lines: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for greet in ("hey", "ehi", ""):
        phrase = f"{greet} {words}".strip()
        if not greet and cls != "long":
            skipped.append({"phrase": phrase.lower(), "reason": "too_short"})
            continue
        toks = v.encode(phrase.upper())
        if toks is None or len(toks) > MAX_PHRASE_PIECES:
            skipped.append({"phrase": phrase.lower(), "reason": "unspellable"})
            continue
        lines.append({"phrase": phrase.lower(), "tokens": " ".join(toks), "boost": boost, "threshold": thr})
    for raw in extra_lines or []:
        raw = str(raw).strip()
        if _TOKEN_LINE.match(raw) and all(t in v.score for t in raw.split(" ")):
            lines.append({"phrase": "", "tokens": raw, "boost": boost, "threshold": thr})
    seen = set()
    uniq = []
    for ln in lines:
        if ln["tokens"] not in seen:
            seen.add(ln["tokens"])
            uniq.append(ln)
    kw = "\n".join(f"{ln['tokens']} :{_fmt(ln['boost'])} #{ln['threshold']:.2f} @{tg}" for ln in uniq)
    first = words.title()
    return {"label": f"Hey {first}", "class": cls, "keywords": kw, "lines": uniq, "skipped": skipped}
