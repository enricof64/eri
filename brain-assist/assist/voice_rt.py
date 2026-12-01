# SPDX-License-Identifier: AGPL-3.0-only
"""Real-time voice helpers (SPEC §161): the pieces of the voice turn that
decide WHEN things happen, kept pure so they are tested without audio.

- `first_piece`: the first piece of an answer goes to the TTS as soon as it
  reads naturally on its own (a comma, or before a conjunction), not at the
  end of the first sentence. The voice engine renders a piece whole before
  its first byte (measured: 92 characters 730 ms, 22 characters 230 ms), so
  the length of the first piece IS the wait for the first audio.
- `utterance_complete`: from the early transcript taken at the first pause,
  does what the user said read as finished? The phone then closes the turn
  after a shorter silence (or waits longer if it clearly is not finished).
- `quiet_after`: the audio that arrived after that early transcript is only
  silence, so the early transcript is the final one.
- `heard_until`: which part of a spoken answer the user actually heard
  before talking over it (barge-in after the server had finished).
"""
from __future__ import annotations

import array
import math
import re
from typing import List, Optional, Sequence, Tuple
from .lang import default_lang

IN_RATE = 16000
OUT_RATE = 24000

# ── first piece of a spoken answer ─────────────────────────────────────────
FIRST_MIN = 12          # a shorter first piece sounds clipped
FIRST_CONJ_AT = 32      # buffer length from which a cut before a conjunction is taken
FIRST_MAX = 44          # no pause in sight by here: cut between two words anyway
_COMMA = re.compile(r"[,;:](?=\s)")
# a clause starts here: «Il cielo è blu | perché l'aria…». No «e»/«o»: they
# join list items («pane e burro») more often than clauses.
_CONJ = re.compile(r"\s(?=(?:perché|perche|poiché|quindi|mentre|quando|ma|però|pero|così|cosi|"
                   r"che|se|dove|finché|oppure|anche se|altrimenti|invece)\s)", re.IGNORECASE)


def first_piece(buf: str) -> Optional[Tuple[str, str]]:
    """(piece, rest) when the start of the answer in `buf` can already be
    spoken on its own, else None (wait for more text)."""
    for m in _COMMA.finditer(buf):
        if m.start() > FIRST_MAX:
            break
        if m.start() >= FIRST_MIN and not _ends_open(buf[:m.start()]):
            return buf[:m.end()].strip(), buf[m.end():]
    if len(buf) >= FIRST_CONJ_AT:
        cuts = [m.start() for m in _CONJ.finditer(buf) if m.start() >= FIRST_MIN]
        if cuts:
            return buf[:cuts[0]].strip(), buf[cuts[0]:]
    if len(buf) > FIRST_MAX and " " in buf[FIRST_MAX:]:
        # a long first clause: between two words, never right after an
        # article or a preposition («…la luce | blu», not «…la | luce blu»)
        words = buf[:FIRST_MAX].rstrip().split(" ")
        if not buf[FIRST_MAX:FIRST_MAX + 1].isspace() and len(words) > 1:
            words = words[:-1]                  # the word across the limit stays whole
        while len(words) > 2 and _ends_open(words[-1]):
            words = words[:-1]
        piece = " ".join(words).strip()
        if len(piece) >= FIRST_MIN and not piece.endswith(("(", "«", "\"")):
            return piece, buf[len(" ".join(words)):]
    return None


def _ends_open(text: str) -> bool:
    """The text's last word is one a phrase cannot end with («e», «della»)."""
    words = _WORD.findall(text.lower())
    return bool(words) and words[-1] in _OPEN_WORDS


# ── end of the user's utterance ────────────────────────────────────────────
# A last word after which an Italian sentence cannot end: the user is
# pausing in the middle (articles, prepositions, conjunctions, fillers).
_OPEN_WORDS = frozenset("""
e ed o od ma però pero che di a da in con su per tra fra il lo la i gli le un uno una
del dello della dei degli delle al allo alla ai agli alle dal dalla dai dalle nel nello
nella nei negli nelle sul sulla sui sulle col coi se quando perché perche poi quindi
come dove cioè cioe oppure anche allora mio mia tuo tua suo sua nostro nostra ehm
uhm mmm tipo praticamente diciamo insomma
""".split())
_WORD = re.compile(r"[\wàèéìòóù']+", re.IGNORECASE)


COMPLETE_MIN_WORDS = 5     # a sentence ending in «.» reads finished from here


def utterance_complete(text: str, lang: Optional[str] = None) -> Optional[bool]:
    """True = reads as a finished request, False = clearly unfinished, None =
    cannot tell (the phone keeps its normal silence). Conservative: cutting
    the user mid-sentence is worse than a little more wait."""
    t = (text or "").strip()
    if not t:
        return None
    if t.endswith(("...", "…")) or t[-1] in ",;:-–":
        return False
    words = _WORD.findall(t.lower())
    if len(words) < 2:
        return None             # «Ehm.», «Allora.»: too little to judge
    if t[-1] in "?!":
        return True
    if (lang or default_lang()).lower().startswith("it") and words[-1] in _OPEN_WORDS:
        return False
    if t[-1] == ".":
        # Whisper ends almost every transcript with a full stop, also a
        # sentence cut at a breath («C'è qualcosa che vola.»): alone it
        # proves little, so only a longer sentence reads finished (SPEC §174)
        return True if len(words) >= COMPLETE_MIN_WORDS else None
    return None


# ── the audio after the early transcript ───────────────────────────────────
QUIET_DBFS = -42.0      # above this, a 32 ms window may hold a word


def _loud_windows(pcm: bytes, window: int = 512):
    """True/False per 32 ms window of PCM16 audio: louder than QUIET_DBFS?"""
    s = array.array("h")
    s.frombytes(pcm[: len(pcm) - len(pcm) % 2])
    for i in range(0, len(s), window):
        w = s[i:i + window]
        if not w:
            break
        rms = math.sqrt(sum(x * x for x in w) / len(w)) / 32768.0
        yield rms > 0 and 20 * math.log10(rms) > QUIET_DBFS


def quiet_after(pcm: bytes, offset: int, window: int = 512) -> bool:
    """True when the PCM16 audio after byte `offset` has no window louder
    than QUIET_DBFS (only the silence that closed the turn)."""
    tail = pcm[offset - offset % 2:]
    if len(tail) < 2:
        return True
    return not any(_loud_windows(tail, window))


# SPEC §174: an early transcript needs at least this much sound in the audio
# so far. A pause hint over the leading silence (the pre-roll before the user
# speaks) would only give Whisper's subtitle line («Grazie per la visione!»).
EARLY_MIN_SOUND_MS = 192


def sound_ms(pcm: bytes, window: int = 512, rate: int = IN_RATE) -> int:
    """Milliseconds of PCM16 audio louder than QUIET_DBFS (32 ms windows)."""
    return round(sum(_loud_windows(pcm, window)) * window * 1000 / rate)


# ── what the user heard of a spoken answer ─────────────────────────────────
HEARD_SLACK_MS = 250    # the last ~quarter second still counts as heard (device latency)


def pcm_ms(n_bytes: int, rate: int = OUT_RATE) -> int:
    return round(n_bytes / 2 / rate * 1000)


def heard_until(pieces: Sequence[Tuple[str, int]], played_ms: int) -> Optional[Tuple[str, str]]:
    """`pieces` = (text, audio ms) in the order spoken. Returns (heard, not
    heard) when the user stopped the voice before its end, None when all of
    it was heard. A piece cut halfway counts as heard up to the words its
    played share covers (text and audio roughly proportional)."""
    total = sum(ms for _, ms in pieces)
    if not pieces or played_ms + HEARD_SLACK_MS >= total:
        return None
    heard: List[str] = []
    rest: List[str] = []
    t = 0
    for text, ms in pieces:
        if rest:
            rest.append(text)
        elif t + ms <= played_ms + HEARD_SLACK_MS:
            heard.append(text)
        else:
            words = text.split()
            k = int(len(words) * max(0, played_ms - t) / ms) if ms > 0 else 0
            if k > 0:
                heard.append(" ".join(words[:k]))
            if words[k:]:
                rest.append(" ".join(words[k:]))
        t += ms
    return " ".join(heard).strip(), " ".join(rest).strip()


INTERRUPTED_NOTE = ("[Spoken aloud and interrupted by the user here: the rest of this answer "
                    "was NOT heard: «{rest}»]")


def interrupted_text(heard: str, rest: str) -> str:
    """The answer as the next turns see it after a barge-in (model-facing)."""
    return (heard + " " if heard else "") + INTERRUPTED_NOTE.format(rest=rest[:600])
