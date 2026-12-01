# SPDX-License-Identifier: AGPL-3.0-only
"""Cleaning of Whisper's transcript for short voice turns.

Whisper is also trained on subtitles: on a piece of pure noise (the phone's VAD
opens a turn for a noise, or the tail of a murmur remains) it does not
return "nothing" but one of the closing subtitle phrases. Measured on
2026-10-11 on large-v3-turbo (speaches) with street noise/murmur without
words: "Grazie.", "Grazie a tutti.", "Grazie a tutti, grazie a tutti...",
"No, no, no...". In ERI's conversation history there are identical voice turns
("Grazie per la visione!", "Grazie a tutti.") that ERI answered
"Di niente!": nobody had said those turns.

Three levels:
- [clean_text]: text only (the fallback path, LiteLLM → STT proxy, does not
  return the segments). Removes the phrases that are NEVER a command to ERI
  (subtitle credits, "grazie per la visione", "grazie a tutti", and the
  same in English/Spanish/Portuguese/French/German/Russian that come out
  when the language is automatic).
- [clean_segments]: with `verbose_json` (direct STT on speaches) the
  probabilities are available too: segments in a loop (high compression_ratio)
  and those "without speech" according to Whisper itself are removed.
- voice evidence (`speech_ms`, speaches' Silero): how many ms of real voice
  there are in the turn. Measured on 2026-10-13 (scripts/stt-eval): the inventions on
  noise that Silero mistakes for voice (a cut syllable, an "ah", a bang)
  have <= 320 ms of voice, while a "Grazie." really spoken has >= 450.
  avg_logprob alone is not enough: a real "Grazie." with noise reaches -0.67,
  an invented one -0.72; a real "No." -0.89.

Golden rule: "grazie" INSIDE a real sentence is never touched; plausible short
phrases go away only if they are the WHOLE turn and the evidence says "noise".
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, List, Mapping, Optional

# Phrases that are never said to ERI: always removed (even repeated, even
# as the tail of a real sentence).
_ALWAYS = [
    # italiano
    r"grazie (mille |a tutti )?per (la )?(vostra )?(visione|l ascolto|l attenzione|aver (guardato|seguito|ascoltato)).*",
    r"vi ringrazio per (la visione|l attenzione|aver (guardato|seguito|ascoltato)).*",
    r"grazie a tutti( e alla prossima)?",
    r"sottotitoli\b.*",
    r".*\bamara\s*org\b.*",
    r".*\bqtss\b.*",
    r".*\b(iscriviti|iscrivetevi)\b.*\bcanale\b.*",
    r".*\battivate (la campanella|le notifiche)\b.*",
    r"(se )?il video (vi|ti) e piaciuto.*",
    r"alla prossima( puntata| volta)?",
    r"ci vediamo (al|nel) prossimo video",
    r"(e )?buona visione",
    # altre lingue (lingua automatica, o Whisper che "scappa" dall'italiano)
    r"(thank you|thanks) (so much |very much )?(for watching|for listening).*",
    r"please subscribe.*", r".*\bsubscribe to (my|our|the) channel\b.*",
    r"subtitles by.*", r"transcribed by.*", r"translated by.*",
    r"you",
    r"gracias por (ver|mirar|su atencion).*", r"subtitulos (realizados )?por.*",
    r"obrigad[oa] (por assistir|pela atencao).*", r"legendas pela comunidade.*",
    r"sous titr.*", r"merci d avoir regarde.*", r"merci (de|pour) votre attention",
    r"untertitel (im auftrag|von|der).*", r"vielen dank (furs|fur das) zuschauen.*",
    r"продолжение следует", r"субтитры.*", r"редактор субтитров.*",
    r"ご視聴ありがとうございました",
]
# Short and plausible ("Grazie." is said to ERI): removed only if they are the WHOLE turn
# and the model is unsure / there is too little voice. They are Whisper's typical
# inventions on noise and on vocalizations.
_COURTESY = [
    r"grazie( mille| tante)?", r"ciao", r"buongiorno", r"buonasera", r"ok", r"okay", r"boh",
    r"thank you( very much)?", r"thanks", r"gracias", r"obrigad[oa]", r"tchau", r"merci", r"danke",
]
# Wordless vocalizations ("Mmh.", "Ehm...", "Ah."): as the WHOLE turn they are
# never a request (and Whisper writes them exactly on vocalizations and breaths).
_FILLER_RE = re.compile(r"^(?:(?:m+h*|h+m*|e+h*[mn]*|a+h*|o+h+|u+h*m*)(?: |$))+$")
# Answers to ERI: yes/no. They matter a lot (ERI asks questions), so with the
# voice evidence they are removed only if the voice is missing, not for insecurity alone.
_ANSWERS = [r"si", r"no", r"(no ?)+"]

# Normalized text: lowercase, no accents, only letters and digits (also non-
# Latin: the Cyrillic of the inventions must remain comparable).
_ALWAYS_RE = re.compile(r"^(?:%s)$" % "|".join(f"(?:{p})" for p in _ALWAYS))
_COURTESY_RE = re.compile(r"^(?:%s)$" % "|".join(f"(?:{p})" for p in _COURTESY))
_ANSWERS_RE = re.compile(r"^(?:%s)$" % "|".join(f"(?:{p})" for p in _ANSWERS))

# Thresholds (measured on the test set, see PR): real segments >= -0.17 with clean
# speech, >= -0.67 with murmur at 0 dB; invented ones <= -0.63.
# Used only when the voice evidence is missing (fallback STT).
WEAK_MAX_LOGPROB = -0.5
# With the voice evidence (scripts/stt-eval, 2026-10-13):
# - a short courtesy phrase with less than SHORT_SPEECH_MS of voice and
#   avg_logprob < SHORT_MAX_LOGPROB is invented (real: >= 448 ms; invented:
#   <= 320 ms, -0.72/-0.75);
# - any phrase with avg_logprob < VERY_UNSURE_LOGPROB and less than
#   SHORT_SPEECH_MS of voice is a syllable mistaken for a word ("Allai.").
SHORT_SPEECH_MS = 450
SHORT_MAX_LOGPROB = -0.6
VERY_UNSURE_LOGPROB = -0.8
# Whisper standard values (OpenAI transcribe.py) for "segment to discard".
LOOP_COMPRESSION_RATIO = 2.4
NO_SPEECH_PROB = 0.6
NO_SPEECH_LOGPROB = -1.0


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[\W_]+", " ", s)
    return s.strip()


def _clauses(text: str) -> List[str]:
    # sentences and asides: "Spegni la luce. Grazie per la visione!" → 2 pieces
    return [c for c in re.split(r"(?<=[.!?…,;])\s+", text.strip()) if c.strip()]


def _keep(clause: str) -> bool:
    n = _norm(clause)
    return bool(n) and not _ALWAYS_RE.match(n)


def _echoes(sentence: str, prompt: str) -> bool:
    """The prompt repeated by Whisper on loud murmur (measured with large-v3):
    the whole phrase ("Si parla di Nextcloud, Immich, ...") or a piece of at least 4
    consecutive words with at most one extra word ("IRI, l'assistente di casa.",
    measured on a distant TV on 2026-10-13)."""
    if not prompt:
        return False
    words = _norm(sentence).split()
    if len(words) >= 4 and " ".join(words) in prompt:
        return True
    padded = f" {prompt} "
    run = 0
    for k in range(len(words)):
        for j in range(len(words), k + max(run, 3), -1):
            if f" {' '.join(words[k:j])} " in padded:
                run = j - k
                break
    return run >= 4 and len(words) - run <= 1


def is_weak(text: str) -> bool:
    """Is the phrase one of the short ones that Whisper invents on noise?"""
    n = _norm(text)
    return bool(n) and bool(_COURTESY_RE.match(n) or _ANSWERS_RE.match(n))


def clean_text(text: str, unsure: bool = False, prompt: str = "") -> str:
    """Removes the known hallucinations. `unsure` = the model was not sure
    (low avg_logprob): then plausible short phrases go away too."""
    text = (text or "").strip()
    if not text:
        return ""
    pn = _norm(prompt or "")
    if pn:
        sents = [x for x in re.split(r"(?<=[.!?…])\s+", text) if x.strip()]
        text = " ".join(x for x in sents if not _echoes(x, pn)).strip()
        if not text:
            return ""
    parts = _clauses(text)
    kept = [c for c in parts if _keep(c)]
    out = text if len(kept) == len(parts) else " ".join(kept).strip()
    # a comma left at the end after removing the tail
    out = re.sub(r"[,;]\s*$", ".", out) if out != text else out
    # plausible short phrases are removed only if they are the WHOLE turn
    if out and _FILLER_RE.match(_norm(out)):
        return ""
    if out and unsure and is_weak(out):
        return ""
    # a single word repeated in a loop ("No, no, no, no, no...") is the model
    # spinning idle on murmur, not a request
    words = _norm(out).split()
    if len(words) >= 4 and len(set(words)) == 1:
        return ""
    return out


def is_short(text: str, max_words: int = 3) -> bool:
    """Short text: those that need the voice evidence."""
    return len(_norm(text).split()) <= max_words


def no_speech(speech_ms: Optional[int], min_speech_ms: int) -> bool:
    """Voice evidence: there is not enough voice in the turn for a word."""
    return speech_ms is not None and min_speech_ms > 0 and speech_ms < min_speech_ms


def _weak_without_evidence(text: str, lp: float, speech_ms: int) -> bool:
    n = _norm(text)
    if not n:
        return False
    short = speech_ms < SHORT_SPEECH_MS
    if short and lp < VERY_UNSURE_LOGPROB and len(n.split()) <= 3:
        return True                     # sillaba o verso scambiato per parola
    if _COURTESY_RE.match(n):
        return short and lp < SHORT_MAX_LOGPROB
    return False


def clean_segments(segments: Iterable[Mapping[str, Any]], prompt: str = "",
                   speech_ms: Optional[int] = None) -> str:
    """Text from the `verbose_json` segments, without the invented ones.

    `speech_ms` = ms of voice in the turn (Silero), if known: then the
    short phrases that are the whole turn are judged by the voice and not only by
    the model's confidence (which says little for a single word)."""
    segs = [s for s in (segments or []) if str(s.get("text") or "").strip()]
    out: List[str] = []
    lps: List[float] = []
    for s in segs:
        t = str(s.get("text") or "").strip()
        lp = float(s.get("avg_logprob") or 0.0)
        nsp = float(s.get("no_speech_prob") or 0.0)
        cr = float(s.get("compression_ratio") or 0.0)
        if cr > LOOP_COMPRESSION_RATIO:
            continue
        if nsp > NO_SPEECH_PROB and lp < NO_SPEECH_LOGPROB:
            continue
        # with a single segment the voice evidence decides the final check;
        # with several segments an unsure tail ("... Grazie.") goes away as before
        unsure = lp < WEAK_MAX_LOGPROB and (speech_ms is None or len(segs) > 1)
        t = clean_text(t, unsure=unsure, prompt=prompt)
        if t:
            out.append(t)
            lps.append(lp)
    text = " ".join(out).strip()
    if text and speech_ms is not None and len(out) == 1 and _weak_without_evidence(text, lps[0], speech_ms):
        return ""
    return text


# ── Earcons (SPEC §41): the phone's own cue heard as the user ───────────────
# On a real phone the echo canceller can fail to remove a greeting cue, which
# then reaches Whisper glued to the user's first words. The phone no longer
# sends the cue's audio; this is the belt and braces on the server, for anyone
# whose cue pack is on.

CUE_MIN_RATIO = 0.8
_CUE_MIN_CHARS = 8          # a one-word cue would match too much of what people say
_WORD = re.compile(r"[^\W_]+")


def _words(text: str):
    return [(m.start(), m.end(), _norm(m.group())) for m in _WORD.finditer(text)]


def _cue_ratio(said: List[str], cue: str) -> float:
    from difflib import SequenceMatcher
    return SequenceMatcher(None, " ".join(said), cue).ratio()


def strip_cue_echo(text: str, cues: Iterable[str],
                   min_ratio: float = CUE_MIN_RATIO) -> "tuple[str, Optional[str]]":
    """Removes a cue heard at the START or at the END of a transcript.
    Returns the cleaned text and the cue removed (None = nothing removed); the
    whole transcript can go (then it was only the cue). Words in the middle
    of the sentence are never touched.

    - the whole cue, exactly or almost (Whisper spells a cue its own way,
      «Sì signore» or «Fatto signore.»), or a longer cue without its first word;
    - only the END of a cue at the start of the turn, or only its BEGINNING at
      the end, word for word: the cue overlapped the turn's edge. Measured
      with the pack's «Fatto, signore.»: its last 350 ms before
      «Che ore sono?» give «Signore, che ore sono?», and before a short word
      often «Signore.» alone."""
    cue_words = []
    for c in cues:
        n = _norm(c or "")
        if len(n.replace(" ", "")) >= _CUE_MIN_CHARS:
            cue_words.append((c, n.split()))
    if not text or not cue_words:
        return text, None
    removed: Optional[str] = None
    for side in ("start", "end"):
        words = _words(text)
        if not words:
            break
        m, cue = _cue_at(side, [w for _, _, w in words], cue_words, min_ratio)
        if not m:
            continue
        if side == "start":
            text = text[words[m - 1][1]:]
            text = re.sub(r"^[\s.,;:!?…«»\"'\-–—]+", "", text)
        else:
            text = text[:words[-m][0]]
            text = re.sub(r"[\s,;:\-–—«\"']+$", "", text)
        removed = cue if removed is None else removed
    return text.strip(), removed


def _cue_at(side: str, said: List[str], cues, min_ratio: float):
    """(words of [said] to remove, cue) at one edge, (0, None) if none."""
    best = None                         # (ratio, words, cue)
    for cue, cw in cues:
        k = len(cw)
        # the cue's words, or one less for a longer cue (its first word lost
        # under the user's voice); never one more: that is the user's word
        for m in ((k, k - 1) if k >= 3 else (k,)):
            if m > len(said):
                continue
            part = said[:m] if side == "start" else said[-m:]
            r = _cue_ratio(part, " ".join(cw))
            if r >= min_ratio and (best is None or r > best[0]):
                best = (r, m, cue)
    if best is not None:
        return best[1], best[2]
    # the cue cut by the turn's edge: its last words at the start, its first
    # words at the end, exactly, at least _CUE_MIN_CHARS - 2 letters
    edge = None                         # (words, cue)
    for cue, cw in cues:
        for j in range(1, len(cw)):
            piece = cw[j:] if side == "start" else cw[:len(cw) - j]
            if len("".join(piece)) < _CUE_MIN_CHARS - 2 or len(piece) > len(said):
                continue
            part = said[:len(piece)] if side == "start" else said[-len(piece):]
            if part == piece and (edge is None or len(piece) > edge[0]):
                edge = (len(piece), cue)
    return edge if edge is not None else (0, None)
