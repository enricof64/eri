# SPDX-License-Identifier: MPL-2.0
"""The mechanical check of our own extraction (`MEMORY_EXTRACT=ours`): a fact must be supported by the words the PERSON wrote.

The model has to give, with every fact, a short `evidence` passage copied from the conversation. Here, without another
model call, the fact is dropped when:
- the passage is not a quote of what the person said (case, accents and punctuation ignored): an assistant suggestion or
  an invented sentence has no such quote;
- the fact states a number the person's words do not contain (a changed amount, transposed digits);
- the fact states an ISO date the words do not support (neither written out, nor computed from a relative expression
  within 400 days of the observation date, nor today's date).

A fabricated fact is the worst failure of a personal memory: it is read back later as truth. The check cannot read
meaning (a hypothetical with a real quote gets through); the prompt rules and the evaluation set measure that part.

Ported from the own-memory work (`eri-archivio`, `brain_core.memory.extract.verify`), without the model call."""
from __future__ import annotations

import difflib
import re
import unicodedata
from datetime import datetime
from typing import Any, Optional, Sequence

_REL_WORDS = ("yesterday", "today", "tomorrow", "tonight", "last", "next", "ago", "this week", "this month",
              "ieri", "oggi", "domani", "scorso", "scorsa", "prossimo", "prossima", "fa", "settimana", "mese",
              "hier", "aujourd", "demain", "dernier", "derniere", "prochain", "prochaine", "gestern", "heute", "morgen")
_REL_RE = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(w) for w in _REL_WORDS) + r")(?!\w)", re.IGNORECASE)
# the month names a source may use for a date the model wrote as ISO (IT, EN, FR, DE; accents folded)
_MONTHS = {1: ("gennaio", "january", "janvier", "januar"), 2: ("febbraio", "february", "fevrier", "februar"),
           3: ("marzo", "march", "mars", "marz", "maerz"), 4: ("aprile", "april", "avril"),
           5: ("maggio", "may", "mai"), 6: ("giugno", "june", "juin", "juni"), 7: ("luglio", "july", "juillet", "juli"),
           8: ("agosto", "august", "aout"), 9: ("settembre", "september", "septembre"),
           10: ("ottobre", "october", "octobre", "oktober"), 11: ("novembre", "november", "novembre"),
           12: ("dicembre", "december", "decembre", "dezember")}
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_NUM = re.compile(r"\d+(?:[.,]\d+)*")
_SPELLED = {}
for _i, _ws in enumerate((
        ("zero",), ("one", "uno", "una", "un", "une"), ("two", "due", "deux"), ("three", "tre", "trois"), ("four", "quattro", "quatre"),
        ("five", "cinque", "cinq"), ("six", "sei"), ("seven", "sette", "sept"), ("eight", "otto", "huit"), ("nine", "nove", "neuf"),
        ("ten", "dieci", "dix"), ("eleven", "undici", "onze"), ("twelve", "dodici", "douze"), ("thirteen", "tredici", "treize"),
        ("fourteen", "quattordici", "quatorze"), ("fifteen", "quindici", "quinze"), ("sixteen", "sedici", "seize"),
        ("seventeen", "diciassette"), ("eighteen", "diciotto"), ("nineteen", "diciannove"), ("twenty", "venti", "vingt"))):
    for _w in _ws:
        _SPELLED[_w] = str(_i)          # a number written out in the person's words ("nove", "nine"), IT/EN/FR, 0 to 20


def norm(s: str) -> str:
    """Casefolded, accent-folded, punctuation-free, single-spaced: the form quotes and duplicates are compared in."""
    s = unicodedata.normalize("NFKD", s or "").casefold()
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^\w\s]|_", " ", s)
    return re.sub(r"\s+", " ", s).strip()


# Strict fuzzy fallback for a quote the model copied a little untidily (a word skipped or mistyped). Exact match is tried first.
FUZZY_MIN_TOKENS = 6
_FUZZY_SIMILAR = 0.8                 # a changed word must still look like the original (a typo), not be another word
_NEGATIONS = {"not", "no", "non", "never", "nor", "neither", "none", "nothing", "nobody", "cannot", "dont", "doesnt", "didnt",
              "isnt", "arent", "wont", "cant", "ne", "pas", "jamais", "plus", "rien", "personne", "aucun", "aucune", "ni",
              "mai", "nessuno", "nessuna", "niente", "nulla", "senza", "kein", "keine", "nicht", "nie"}


def _benign(a: Optional[str], b: Optional[str]) -> bool:
    """May the word `a` of the quote stand for `b` of the source (None = absent on that side)? Never a number or a negation."""
    for w in (a, b):
        if w is not None and (w in _NEGATIONS or any(c.isdigit() for c in w)):
            return False
    if a is None or b is None:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= _FUZZY_SIMILAR


def _within_one_edit(q: list, w: list) -> bool:
    """The quote tokens `q` equal the source window `w` but for one skipped, added or mistyped word."""
    if len(q) == len(w):
        diff = [(a, b) for a, b in zip(q, w) if a != b]
        return len(diff) <= 1 and all(_benign(a, b) for a, b in diff)
    if abs(len(q) - len(w)) != 1:
        return False
    long_, short = (q, w) if len(q) > len(w) else (w, q)
    for i in range(1, len(long_) - 1):        # an inner word only: an edge word is truncation, which the exact match already allows
        if long_[:i] + long_[i + 1:] == short:
            return _benign(long_[i], None)
    return False


def _quoted(ne: str, ns: str) -> bool:
    """`ne` (normalised quote) is in `ns` (normalised person's words): exactly, else with at most one word skipped or
    mistyped when the quote is at least FUZZY_MIN_TOKENS words long (a short quote must be exact)."""
    if ne in ns:
        return True
    if len(ne) >= 20 and ne.replace(" ", "") in ns.replace(" ", ""):
        return True                    # the same letters with different word breaks ("flat's" folded to "flat s" against "flats")
    q, t = ne.split(), ns.split()
    if len(q) < FUZZY_MIN_TOKENS:
        return False
    n = len(q)
    for size in (n, n - 1, n + 1):
        for i in range(0, len(t) - size + 1):
            if _within_one_edit(q, t[i:i + size]):
                return True
    return False


def user_text(messages: Any) -> str:
    """What the person wrote: the `user` messages only (a bare string is the person's)."""
    if isinstance(messages, str):
        return messages
    if isinstance(messages, dict):
        messages = [messages]
    return "\n".join(str(m.get("content") or "") for m in messages or []
                     if isinstance(m, dict) and m.get("role", "user") == "user" and isinstance(m.get("content"), str))


def _canon(n: str) -> str:
    """`840,00` and `840` are the same number; `480` and `840,00` are not."""
    n = n.replace(",", ".").rstrip(".")
    return re.sub(r"\.0+$", "", n)


def _numbers(s: str) -> set:
    return {_canon(n) for n in _NUM.findall(s or "")}


def _date_in_source(month: int, day: int, words: set, source: str) -> bool:
    """The source gives this day and month: as `14/12`, `14-12`, `14.12`, or a day number next to a month name."""
    if re.search(rf"(?<!\d)0?{day}\s*[/.\-]\s*0?{month}(?!\d)", source) or \
            re.search(rf"(?<!\d)0?{month}\s*[/.\-]\s*0?{day}(?!\d)", source):
        return True
    return str(day) in words and any(n in words for n in _MONTHS.get(month, ()))


def verify(text: str, evidence: str, source: str, observation_date: str) -> Optional[str]:
    """None when the fact is supported by `source` (the person's words); else a short reason, never any text."""
    if not (evidence or "").strip():
        return "no evidence quote"
    ns, ne = norm(source), norm(evidence)
    if len(ne) < 4 or not _quoted(ne, ns):
        return "evidence is not a quote of the person's words"
    src_nums = _numbers(source)
    words = set(ns.split())
    rel = bool(_REL_RE.search(source))
    for m in _ISO.finditer(text):
        iso = m.group(0)
        if iso in source or iso == observation_date[:10]:
            continue
        if _date_in_source(int(m.group(2)), int(m.group(3)), words, source):
            # "14 dicembre", "14/12": day and month are stated; the year is the source's, or within one of the observation
            # year (the person left it out)
            if m.group(1) in source or abs(int(m.group(1)) - int(observation_date[:4] or 0)) <= 1:
                continue
            return "date has a year the person did not state"
        try:
            d = datetime.strptime(iso, "%Y-%m-%d").date()
            obs = datetime.strptime(observation_date[:10], "%Y-%m-%d").date()
        except ValueError:
            return "invalid date"
        if not (rel and abs((d - obs).days) <= 400):
            return "date is not supported by the person's words"
    try:
        obs_year = int(observation_date[:4])
    except ValueError:
        obs_year = None
    for n in _numbers(_ISO.sub(" ", text)):
        if obs_year is not None and re.fullmatch(r"\d{4}", str(n)) and abs(int(n) - obs_year) <= 1:
            continue                               # a bare year within one of today's: what "last month" resolves to
        if not n.strip("0."):
            continue                               # the minutes of "9:00", a zero padding
        if n not in src_nums and not any(_SPELLED.get(w) == n for w in words):
            return "number is not in the person's words"
    return None


def supported(ops: Sequence[dict], source: str, observation_date: str):
    """Split a model's operations into (kept, dropped reasons). Only operations that carry a fact are checked."""
    kept, dropped = [], []
    for op in ops:
        if str(op.get("op") or "").upper() in ("ADD", "UPDATE", "SUPERSEDE"):
            why = verify(str(op.get("text") or ""), str(op.get("evidence") or ""), source, observation_date)
            if why:
                dropped.append(why)
                continue
        kept.append(op)
    return kept, dropped
