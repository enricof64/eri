"""Pulizia della trascrizione di Whisper per i turni a voce brevi.

Whisper e' addestrato anche su sottotitoli: su un pezzo di solo rumore (la VAD
del telefono apre un turno per un rumore, o resta la coda di un brusio) non
restituisce "niente" ma una delle frasi finali dei sottotitoli. Misurato il
2026-10-11 su large-v3-turbo (speaches) con rumore di strada/brusio senza
parole: "Grazie.", "Grazie a tutti.", "Grazie a tutti, grazie a tutti...",
"No, no, no...". Nella storia delle conversazioni di ERI ci sono turni a voce
identici ("Grazie per la visione!", "Grazie a tutti.") a cui ERI ha risposto
"Di niente!": quei turni non li aveva detti nessuno.

Tre livelli:
- [clean_text]: solo testo (la strada di ripiego, LiteLLM → proxy STT, non
  restituisce i segmenti). Toglie le frasi che non sono MAI un comando a ERI
  (credits dei sottotitoli, "grazie per la visione", "grazie a tutti", e le
  stesse in inglese/spagnolo/portoghese/francese/tedesco/russo che escono
  quando la lingua e' automatica).
- [clean_segments]: con `verbose_json` (STT diretto su speaches) si hanno
  anche le probabilita': si tolgono i segmenti in loop (compression_ratio
  alto) e quelli "senza voce" secondo Whisper stesso.
- prova di voce (`speech_ms`, Silero di speaches): quanti ms di voce vera ci
  sono nel turno. Misurato il 2026-10-13 (scripts/stt-eval): le invenzioni sul
  rumore che Silero scambia per voce (una sillaba tagliata, un "ah", un colpo)
  hanno <= 320 ms di voce, mentre un "Grazie." detto davvero ne ha >= 450.
  avg_logprob da solo non basta: un "Grazie." vero col rumore arriva a -0,67,
  uno inventato a -0,72; un "No." vero a -0,89.

Regola d'oro: "grazie" DENTRO una frase vera non si tocca mai; le frasi brevi
plausibili vanno via solo se sono TUTTO il turno e le prove dicono "rumore".
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, List, Mapping, Optional

# Frasi che a ERI non si dicono mai: si tolgono sempre (anche ripetute, anche
# come coda di una frase vera).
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
# Brevi e plausibili ("Grazie." a ERI si dice): via solo se sono TUTTO il turno
# e il modello e' insicuro / c'e' troppo poca voce. Sono le invenzioni tipiche
# di Whisper sul rumore e sui versi.
_COURTESY = [
    r"grazie( mille| tante)?", r"ciao", r"buongiorno", r"buonasera", r"ok", r"okay", r"boh",
    r"thank you( very much)?", r"thanks", r"gracias", r"obrigad[oa]", r"tchau", r"merci", r"danke",
]
# Versi senza parole ("Mmh.", "Ehm...", "Ah."): come TUTTO il turno non sono
# mai una richiesta (e Whisper li scrive proprio sui versi e sui respiri).
_FILLER_RE = re.compile(r"^(?:(?:m+h*|h+m*|e+h*[mn]*|a+h*|o+h+|u+h*m*)(?: |$))+$")
# Risposte a ERI: si/no. Contano molto (ERI fa domande), quindi con la prova
# di voce si tolgono solo se manca la voce, non per la sola insicurezza.
_ANSWERS = [r"si", r"no", r"(no ?)+"]

# Testo normalizzato: minuscole, senza accenti, solo lettere e cifre (anche non
# latine: il cirillico delle invenzioni deve restare confrontabile).
_ALWAYS_RE = re.compile(r"^(?:%s)$" % "|".join(f"(?:{p})" for p in _ALWAYS))
_COURTESY_RE = re.compile(r"^(?:%s)$" % "|".join(f"(?:{p})" for p in _COURTESY))
_ANSWERS_RE = re.compile(r"^(?:%s)$" % "|".join(f"(?:{p})" for p in _ANSWERS))

# Soglie (misurate sul set di prova, vedi PR): segmenti veri >= -0,17 col
# parlato pulito, >= -0,67 col brusio a 0 dB; quelli inventati <= -0,63.
# Usata solo quando la prova di voce manca (STT di ripiego).
WEAK_MAX_LOGPROB = -0.5
# Con la prova di voce (scripts/stt-eval, 2026-10-13):
# - una frase breve di cortesia con meno di SHORT_SPEECH_MS di voce e
#   avg_logprob < SHORT_MAX_LOGPROB e' inventata (veri: >= 448 ms; inventati:
#   <= 320 ms, -0,72/-0,75);
# - qualunque frase con avg_logprob < VERY_UNSURE_LOGPROB e meno di
#   SHORT_SPEECH_MS di voce e' una sillaba scambiata per parola ("Allai.").
SHORT_SPEECH_MS = 450
SHORT_MAX_LOGPROB = -0.6
VERY_UNSURE_LOGPROB = -0.8
# Valori standard di Whisper (transcribe.py di OpenAI) per "segmento da buttare".
LOOP_COMPRESSION_RATIO = 2.4
NO_SPEECH_PROB = 0.6
NO_SPEECH_LOGPROB = -1.0


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[\W_]+", " ", s)
    return s.strip()


def _clauses(text: str) -> List[str]:
    # frasi e incisi: "Spegni la luce. Grazie per la visione!" → 2 pezzi
    return [c for c in re.split(r"(?<=[.!?…,;])\s+", text.strip()) if c.strip()]


def _keep(clause: str) -> bool:
    n = _norm(clause)
    return bool(n) and not _ALWAYS_RE.match(n)


def _echoes(sentence: str, prompt: str) -> bool:
    """Il prompt ripetuto da Whisper sul brusio forte (misurato con large-v3):
    tutta la frase ("Si parla di Nextcloud, Immich, ...") o un pezzo di almeno 4
    parole di fila con al piu' una parola in piu' ("IRI, l'assistente di casa.",
    misurato su una TV lontana il 2026-10-13)."""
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
    """La frase e' una di quelle brevi che Whisper inventa sul rumore?"""
    n = _norm(text)
    return bool(n) and bool(_COURTESY_RE.match(n) or _ANSWERS_RE.match(n))


def clean_text(text: str, unsure: bool = False, prompt: str = "") -> str:
    """Toglie le allucinazioni note. `unsure` = il modello non era sicuro
    (avg_logprob basso): allora vanno via anche le frasi brevi plausibili."""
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
    # una virgola rimasta in fondo dopo aver tolto la coda
    out = re.sub(r"[,;]\s*$", ".", out) if out != text else out
    # le frasi brevi plausibili si tolgono solo se sono TUTTO il turno
    if out and _FILLER_RE.match(_norm(out)):
        return ""
    if out and unsure and is_weak(out):
        return ""
    # una sola parola ripetuta in loop ("No, no, no, no, no...") e' il modello
    # che gira a vuoto sul brusio, non una richiesta
    words = _norm(out).split()
    if len(words) >= 4 and len(set(words)) == 1:
        return ""
    return out


def is_short(text: str, max_words: int = 3) -> bool:
    """Testo breve: quelli su cui serve la prova di voce."""
    return len(_norm(text).split()) <= max_words


def no_speech(speech_ms: Optional[int], min_speech_ms: int) -> bool:
    """Prova di voce: nel turno non c'e' abbastanza voce per una parola."""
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
    """Testo dai segmenti di `verbose_json`, senza quelli inventati.

    `speech_ms` = ms di voce nel turno (Silero), se si conoscono: allora le
    frasi brevi che sono tutto il turno si giudicano con la voce e non solo con
    la sicurezza del modello (che per una parola sola dice poco)."""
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
        # con un segmento solo e la prova di voce decide il controllo finale;
        # con piu' segmenti una coda insicura ("... Grazie.") va via come prima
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
