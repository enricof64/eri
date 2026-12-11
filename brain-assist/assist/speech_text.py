# SPDX-License-Identifier: AGPL-3.0-only
"""Written text -> text that is easy to SAY (SPEC §853).

The TTS engines read what they are given. They are good with plain words and
plain integers and poor with the rest: «0,3 mm» comes out as «zero virgola tre
mito», «km/h» as «km h», «1.250,50 €» depends on the day. This module rewrites
the written form into the spoken one *before* synthesis, in one place, so both
engines (XTTS and the pocket-tts fallback) and every voice surface get it.

Pure functions, no I/O, no state. Italian only for now (any other language gets
only the markup cleaned: a wrong rewrite is worse than none).

What is rewritten: decimals, thousands separators, negative numbers, currency
(€ $ £), percent, units (mm, km/h, °C, m², kWh, ...), ranges with a unit
(«5-7 mm»), times («14:30»), dates («08/12/2026»), ordinals («1º»), and plain
integers. What is deliberately left alone: anything that looks like an
identifier (phone numbers, «+39 ...», 10+ digit runs, a leading zero, version
numbers like «1.2.3», fractions «5/7», «3D», «5G», «4x4»)."""
from __future__ import annotations

import re
from typing import Optional

# ── Italian number words ────────────────────────────────────────────────────

_UNITS = ["zero", "uno", "due", "tre", "quattro", "cinque", "sei", "sette", "otto", "nove", "dieci",
          "undici", "dodici", "tredici", "quattordici", "quindici", "sedici", "diciassette",
          "diciotto", "diciannove"]
_TENS = ["", "", "venti", "trenta", "quaranta", "cinquanta", "sessanta", "settanta", "ottanta", "novanta"]
_MAX = 10 ** 12          # beyond «999 miliardi» the number is left as digits


def _below_1000(n: int) -> str:
    """1..999 as one word («centottanta», «ventitré»). 0 -> ''."""
    h, r = divmod(n, 100)
    out = ""
    if h:
        out = "cento" if h == 1 else _UNITS[h] + "cento"
    if r:
        if r < 20:
            rw = _UNITS[r]
        else:
            t, u = divmod(r, 10)
            base = _TENS[t]
            if u in (1, 8):                      # ventuno, ventotto: the tens lose their vowel
                base = base[:-1]
            rw = base + ("tré" if u == 3 else (_UNITS[u] if u else ""))
        if out.endswith("o") and rw.startswith("ott"):   # centotto, centottanta
            out = out[:-1]
        out += rw
    return out


def cardinal(n: int, elide: bool = False) -> str:
    """Italian cardinal. `elide`: a final «uno» becomes «un» before a masculine
    noun («un euro», «ventun chilometri»). Out of range -> the digits."""
    if n < 0:
        return "meno " + cardinal(-n, elide)
    if n == 0:
        return "zero"
    if n >= _MAX:
        return str(n)
    parts = []
    bil, rest = divmod(n, 10 ** 9)
    mil, rest = divmod(rest, 10 ** 6)
    mig, low = divmod(rest, 1000)
    if bil:
        parts.append("un miliardo" if bil == 1 else _below_1000(bil) + " miliardi")
    if mil:
        parts.append("un milione" if mil == 1 else _below_1000(mil) + " milioni")
    if mig:
        parts.append("mille" if mig == 1 else _below_1000(mig) + "mila")
    if low:
        w = _below_1000(low)
        if mig and low < 100:                    # «milleuno», «duemilaventisei»: one word, as written
            parts[-1] += w
        else:
            parts.append(w)
    out = " ".join(parts)
    if elide and out.endswith("uno"):
        out = out[:-1]
    return out


def _of(n: int) -> str:
    """«di» after an exact million or billion when a noun follows («due milioni di euro»)."""
    return " di" if n >= 10 ** 6 and n % 10 ** 6 == 0 else ""


def _fraction(digits: str) -> str:
    """The digits after the decimal comma: leading zeros one by one, the rest as a
    number up to 3 digits, longer tails digit by digit («3,05» -> «zero cinque»)."""
    z = len(digits) - len(digits.lstrip("0"))
    rest = digits[z:]
    words = ["zero"] * z
    if rest:
        words.extend([cardinal(int(rest))] if len(rest) <= 3 else [_UNITS[int(c)] for c in rest])
    return " ".join(words)


_ORD_M = ["", "primo", "secondo", "terzo", "quarto", "quinto", "sesto", "settimo", "ottavo", "nono", "decimo"]
_ORD_F = ["", "prima", "seconda", "terza", "quarta", "quinta", "sesta", "settima", "ottava", "nona", "decima"]
_MONTHS = ["", "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
           "settembre", "ottobre", "novembre", "dicembre"]

# ── units: written form -> (singular, plural) ───────────────────────────────

_UNIT_WORDS = {
    "km/h": ("chilometro orario", "chilometri orari"),
    "m/s": ("metro al secondo", "metri al secondo"),
    "km²": ("chilometro quadrato", "chilometri quadrati"),
    "km2": ("chilometro quadrato", "chilometri quadrati"),
    "m²": ("metro quadrato", "metri quadrati"),
    "m2": ("metro quadrato", "metri quadrati"),
    "m³": ("metro cubo", "metri cubi"),
    "m3": ("metro cubo", "metri cubi"),
    "kWh": ("chilowattora", "chilowattora"),
    "kW": ("chilowatt", "chilowatt"),
    "W": ("watt", "watt"),
    "GHz": ("gigahertz", "gigahertz"),
    "MHz": ("megahertz", "megahertz"),
    "kHz": ("chilohertz", "chilohertz"),
    "Hz": ("hertz", "hertz"),
    "GB": ("gigabyte", "gigabyte"),
    "MB": ("megabyte", "megabyte"),
    "KB": ("kilobyte", "kilobyte"),
    "°C": ("grado", "gradi"),
    "°F": ("grado Fahrenheit", "gradi Fahrenheit"),
    "°": ("grado", "gradi"),
    "mm": ("millimetro", "millimetri"),
    "cm": ("centimetro", "centimetri"),
    "km": ("chilometro", "chilometri"),
    "m": ("metro", "metri"),
    "kg": ("chilogrammo", "chilogrammi"),
    "mg": ("milligrammo", "milligrammi"),
    "g": ("grammo", "grammi"),
    "ml": ("millilitro", "millilitri"),
    "cl": ("centilitro", "centilitri"),
    "l": ("litro", "litri"),
    "L": ("litro", "litri"),
    "min": ("minuto", "minuti"),
    "sec": ("secondo", "secondi"),
    "h": ("ora", "ore"),
}
_FEMININE = {"h"}
_CURRENCY = {"€": ("euro", "euro", "centesimo", "centesimi"),
             "$": ("dollaro", "dollari", "centesimo", "centesimi"),
             "£": ("sterlina", "sterline", "penny", "penny")}

_CUR_WORDS = {"euro": "€", "EUR": "€"}
_UNIT_ALT = "|".join(re.escape(u) for u in sorted(_UNIT_WORDS, key=len, reverse=True))
_NUM = r"\d{1,3}(?:[.  ]\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?"

# 1: currency prefix  2: minus  3: the number  4: suffix (unit, %, currency)
_TOKEN = re.compile(
    r"(?<![\w/+.,])"
    r"(?P<pre>[€$£]\s?)?"
    r"(?P<neg>(?<![^\s(])[−-](?=\d))?"
    rf"(?P<num>{_NUM})"
    rf"(?:\s?(?P<suf>%|[€$£]|euro\b|EUR\b|{_UNIT_ALT}))?"
    r"(?![\w/]|[.,]\d)")

_RANGE_WORDS = "€|euro|mesi|anni|giorni|settimane|ore|volte|persone"  # i18n:allow Italian spoken-form rule (this module is Italian-only)
_RANGE = re.compile(
    rf"(?<![\w/+.,])(?P<p>(?:[Tt]ra|[Ff]ra) )?(?P<a>\d+(?:,\d+)?)\s?[-–]\s?(?P<b>\d+(?:,\d+)?)(?P<u>\s?(?:%|{_RANGE_WORDS}|{_UNIT_ALT})(?![\w/]))")
_DATE = re.compile(r"(?:(?<![\w])(?P<art>[Ii]l|[Dd]el|[Dd]al|[Aa]l|[Nn]el|[Ss]ul) )?"
                   r"(?<![\w/.\-])(?P<d>\d{1,2})(?P<sep>[/.\-])(?P<m>\d{1,2})(?P=sep)(?P<y>\d{4})(?![\w/])")
_ELIDED = {"il": "l'", "del": "dell'", "dal": "dall'", "al": "all'", "nel": "nell'", "sul": "sull'"}
_TIME = re.compile(r"(?<![\w:.,])(\d{1,2}):(\d{2})(?![\w:])")
_ORDINAL = re.compile(r"(?<![\w/+.,])(\d{1,2})([ºª])(?!\w)")


def _parse(token: str) -> Optional[tuple]:
    """«1.250,50» -> (1250, '50'); «3,5» -> (3, '5'); «3.5» -> (3, '5'); «1.250» -> (1250, '').
    None when the token is not a plain number (version, id, ...)."""
    t = token.replace(" ", ".").replace(" ", ".")
    if "," in t:
        ip, fp = t.split(",", 1)
        ip = ip.replace(".", "")
        return (int(ip), fp) if ip.isdigit() and fp.isdigit() else None
    if "." in t:
        parts = t.split(".")
        if all(len(p) == 3 for p in parts[1:]) and parts[0] != "0" and len(parts[0]) <= 3:
            return int("".join(parts)), ""                 # thousands
        if len(parts) == 2:
            return int(parts[0]), parts[1]                 # English-style decimal point
        return None
    return int(t), ""


def _unit_phrase(n_int: int, frac: str, suf: str) -> str:
    sing, plur = _UNIT_WORDS[suf]
    one = n_int == 1 and not frac
    return sing if one else plur


def _spoken_number(ip: int, frac: str, elide: bool = False) -> str:
    out = cardinal(ip, elide=elide and not frac)
    if frac:
        out += " virgola " + _fraction(frac)
    return out


def _sub_token(m: "re.Match") -> str:
    parsed = _parse(m.group("num"))
    raw = m.group(0)
    if parsed is None:
        return raw
    ip, frac = parsed
    num = m.group("num")
    digits = num.replace(".", "").replace(",", "").replace(" ", "").replace(" ", "")
    if len(digits) >= 10 or (len(digits) > 1 and digits[0] == "0" and not frac and "," not in num and "." not in num):
        return raw                                             # identifier-like
    if ip >= _MAX:
        return raw
    pre, suf = m.group("pre"), m.group("suf")
    neg = "meno " if m.group("neg") else ""
    cur = _CUR_WORDS.get(suf or "", (pre or suf or "")).strip()
    if cur in _CURRENCY:
        s1, sp, c1, cp = _CURRENCY[cur]
        if frac and len(frac) == 2:
            cents = int(frac)
            body = cardinal(ip, elide=True) + (_of(ip) if ip else "") + " " + (s1 if ip == 1 else sp)
            if cents:
                body += " e " + cardinal(cents, elide=True) + " " + (c1 if cents == 1 else cp)
            return neg + body
        if frac:                                               # «3,5 €»: a decimal amount
            return neg + _spoken_number(ip, frac) + " " + sp
        return neg + cardinal(ip, elide=True) + _of(ip) + " " + (s1 if ip == 1 else sp)
    if suf == "%":
        return neg + _spoken_number(ip, frac) + " per cento"
    if suf in _UNIT_WORDS:
        noun = _unit_phrase(ip, frac, suf)
        if suf in _FEMININE and ip == 1 and not frac:
            return neg + "un'" + noun
        return neg + _spoken_number(ip, frac, elide=suf not in _FEMININE) + (_of(ip) if not frac else "") + " " + noun
    return neg + _spoken_number(ip, frac)


def _sub_range(m: "re.Match") -> str:
    if m.group("p"):                                          # «tra 5-7 giorni»: «tra cinque e sette giorni»
        return f"{m.group('p')}{m.group('a')} e {m.group('b')}{m.group('u')}"
    return f"da {m.group('a')} a {m.group('b')}{m.group('u')}"


def _sub_date(m: "re.Match") -> str:
    d, mo, y = int(m.group("d")), int(m.group("m")), int(m.group("y"))
    if not (1 <= d <= 31 and 1 <= mo <= 12 and 1900 <= y <= 2199):
        return m.group(0)
    day = "primo" if d == 1 else cardinal(d)
    art = m.group("art")
    lead = ""
    if art:
        if d in (8, 11):                          # «l'otto», «dall'undici»
            e = _ELIDED[art.lower()]
            lead = (e[:1].upper() + e[1:] if art[0].isupper() else e)
        else:
            lead = art + " "
    return f"{lead}{day} {_MONTHS[mo]} {cardinal(y)}"


def _sub_time(m: "re.Match") -> str:
    h, mi = int(m.group(1)), int(m.group(2))
    if h > 23 or mi > 59:
        return m.group(0)
    hw = "una" if h == 1 else cardinal(h)
    return hw if mi == 0 else f"{hw} e {cardinal(mi)}"


def _sub_ordinal(m: "re.Match") -> str:
    n = int(m.group(1))
    table = _ORD_F if m.group(2) == "ª" else _ORD_M
    return table[n] if 1 <= n <= 10 else cardinal(n)


# «+39 333 123 4567», «01 23 45 67 89»: 8+ digits in short groups joined by spaces or dashes
_IDENT = re.compile(r"(?<![\w/])\+?\d{1,4}(?:[ \-.]\d{2,4}){2,}(?![\w/])")
_MISC = (("&", " e "), ("≈", " circa "), ("≥", " almeno "), ("≤", " al massimo "), ("→", ", quindi "),
         ("⇒", ", quindi "), ("->", ", quindi "), ("×", " per "), ("…", "..."))

# ── markup that must never reach the voice (SPEC §853.5) ────────────────────
_CITE = re.compile(r"\s*\[\d{1,3}(?:\s*[,;\-–]\s*\d{1,3})*\]")          # [1] [1][2] [1,2]
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_FENCE = re.compile(r"```.*?```", re.S)
_HEADING = re.compile(r"^[ \t]*#{1,6}[ \t]+", re.M)
_QUOTE = re.compile(r"^[ \t]*>[ \t]?", re.M)
_BULLET = re.compile(r"^[ \t]*[-*•][ \t]+", re.M)
_NUMBERED = re.compile(r"^[ \t]*\d{1,2}[.)][ \t]+", re.M)
_EMPH = re.compile(r"\*{1,3}|_{2,3}|`")
_RULE = re.compile(r"^[ \t]*(?:-{3,}|_{3,}|\*{3,})[ \t]*$", re.M)
_FLAT_SEP = re.compile(r"(?<!\w)[-–]{3,}(?!\w)")            # table separator left behind by a flattened table
_TILDE_NUM = re.compile(r"~\s*(?=[\d€$£])")
_PER_PERIOD = re.compile(r"(€|euro\b|\$|£|%)\s?/\s?(mese|anno|giorno|settimana|ora|trimestre)\b", re.I)  # i18n:allow Italian spoken-form rule (this module is Italian-only)
_PERIOD_WORD = {"mese": "al mese", "anno": "all'anno", "giorno": "al giorno", "settimana": "alla settimana",
                "ora": "all'ora", "trimestre": "al trimestre"}
_MULT = re.compile(r"(?<![\w/+.,])(?P<n>\d{1,3}(?:[.,]\d{1,2})?)\s?(?P<m>k|mln|mld)\b(?![\w/])", re.I)
_MULT_VAL = {"k": 1000, "mln": 1_000_000, "mld": 1_000_000_000}
_GLUED = re.compile(r"\b(dell[aeo]|degli|nell[aeo]|sull[aeo]|dall[aeo]|all[aeo]|la|lo|le|gli|il|una|del|dei|di|che|con|per)([A-Z][a-zà-ÿ]{3,})")  # i18n:allow Italian spoken-form rule (this module is Italian-only)
_WORD_SLASH = re.compile(r"(?<=[A-Za-zà-ÿ]{3})/(?=[A-Za-zà-ÿ]{3})")
_PLUS = re.compile(r"(?<=\s)\+(?=\s)")
_EQ = re.compile(r"(?<=\s)=(?=\s)")
_DASH = re.compile(r"\s[—–]\s|\s-\s")
_ACRONYMS = {"BNP": "bi enne pi", "BCE": "bi ci e", "PFU": "pi effe u", "PEA": "pi e a", "ETF": "e ti effe",
             "IRA": "i erre a", "TFR": "ti effe erre", "SPA": "esse pi a", "SRL": "esse erre elle"}
_ACRO = re.compile(r"\b(" + "|".join(_ACRONYMS) + r")\b")
_ROW = re.compile(r"^\s*\|.*\|\s*$")
_SEPARATOR_CELL = re.compile(r"^:?-{2,}:?$")


def _cells(line: str) -> list:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _is_separator(cells: list) -> bool:
    return bool(cells) and all(_SEPARATOR_CELL.match(c) for c in cells if c) and any(cells)


def _sentence(s: str) -> str:
    s = s.strip()
    return s if not s or s[-1] in ".!?:;" else s + "."


def _speak_table(block: list) -> list:
    """A markdown table as sentences, row by row (SPEC §853.5): «Label: value.».
    With a header and 3+ columns every value is announced by its column name
    («Anno: rendimento cinque, costo due»); with two columns the header is generic
    («Voce | Valore») and is dropped. Rows alone (a piece of a streamed table) work too."""
    rows = [_cells(b) for b in block]
    header = None
    if len(rows) >= 2 and _is_separator(rows[1]):
        header, rows = rows[0], rows[2:]
    out = []
    for cells in rows:
        if _is_separator(cells):
            continue
        cells = [c for c in cells if c]
        if not cells:
            continue
        if header and len(cells) >= 3 and len(header) == len(cells):
            vals = "; ".join(f"{h} {c}" if h else c for h, c in zip(header[1:], cells[1:]))
            out.append(_sentence(f"{cells[0]}: {vals}"))
        elif len(cells) == 1:
            out.append(_sentence(cells[0]))
        else:
            out.append(_sentence(f"{cells[0]}: {', '.join(cells[1:])}"))
    return out


def is_table_line(line: str) -> bool:
    """A markdown table row or separator line (it starts and ends with a pipe)."""
    return bool(_ROW.match(line or ""))


def table_max_rows() -> int:
    """`VOICE_TABLE_MAX_ROWS` (default 8, 0 = no limit): rows of a table that the live voice reads."""
    import os
    try:
        return max(0, int(os.getenv("VOICE_TABLE_MAX_ROWS", "8")))
    except ValueError:
        return 8


def table_sentences(block: list, max_rows: int = 0) -> list:
    """A WHOLE streamed table (its lines, in order) as the sentences to speak (SPEC §892): the header and the
    separator are consumed (never read as a row), each data row is one sentence led by its first cell, and
    past `max_rows` the rest is replaced by one sentence saying it is on the screen."""
    out = _speak_table(block)
    if max_rows and len(out) > max_rows:
        from . import server_texts
        n = len(out) - max_rows
        out = out[:max_rows] + [server_texts.t("voice_table_more", n=n)]
    return out


def _tables(text: str) -> str:
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        if _ROW.match(lines[i]):
            j = i
            while j < len(lines) and _ROW.match(lines[j]):
                j += 1
            out.extend(_speak_table(lines[i:j]))
            i = j
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out)


def _sub_mult(m: "re.Match") -> str:
    n = m.group("n").replace(",", ".")
    val = round(float(n) * _MULT_VAL[m.group("m").lower()])
    return f"{val:,}".replace(",", ".")


def spoken_markup(text: str) -> str:
    """Written markup -> plain words, any language: tables, citation markers, bold/italic,
    headings, list markers, links (URLs are the caller's job). Newlines are kept (they are sentence boundaries)."""
    t = _FENCE.sub(" ", text)
    t = _tables(t)
    t = _LINK.sub(r"\1", t)
    t = _CITE.sub("", t)
    t = _RULE.sub("", t)
    t = _HEADING.sub("", t)
    t = _QUOTE.sub("", t)
    t = _BULLET.sub("", t)
    t = _NUMBERED.sub("", t)
    t = _EMPH.sub("", t)
    t = _FLAT_SEP.sub(" ", t)
    t = t.replace("|", " ")
    return t


def speakable(text: str, lang: str) -> str:
    """The text as it should be said. Italian only; any other language gets the markup
    cleaned but is otherwise returned as is."""
    if not text:
        return text
    if (lang or "").lower()[:2] != "it":
        return re.sub(r"[ \t]{2,}", " ", spoken_markup(text)).strip()
    t = spoken_markup(text)
    t = _GLUED.sub(r"\1 \2", t)
    t = _PER_PERIOD.sub(lambda m: f"{m.group(1)} {_PERIOD_WORD[m.group(2).lower()]}", t)
    t = _MULT.sub(_sub_mult, t)
    for a, b in _MISC:
        t = t.replace(a, b)
    t = _TILDE_NUM.sub("circa ", t)
    t = t.replace("~", " ")
    t = _PLUS.sub("più", t)
    t = _EQ.sub("uguale a", t)
    t = _DASH.sub(", ", t)
    t = _DATE.sub(_sub_date, t)
    t = _TIME.sub(_sub_time, t)
    held: list = []

    def _hold(m: "re.Match") -> str:
        raw = m.group(0)
        if sum(c.isdigit() for c in raw) < 8 or not re.search(r"[ \-]", raw):
            return raw
        held.append(raw)
        return chr(0xE000 + len(held) - 1)

    t = _IDENT.sub(_hold, t)
    t = _ORDINAL.sub(_sub_ordinal, t)
    t = _RANGE.sub(_sub_range, t)
    t = _TOKEN.sub(_sub_token, t)
    t = _WORD_SLASH.sub(" o ", t)
    t = _ACRO.sub(lambda m: _ACRONYMS[m.group(1)], t)
    for i, raw in enumerate(held):
        t = t.replace(chr(0xE000 + i), raw)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = t.replace("circa da ", "da circa ").replace("circa tra ", "tra circa ")
    t = re.sub(r" +\n", "\n", t)
    t = re.sub(r"\s+([,.;:!?])", r"\1", t)
    t = re.sub(r",\s*,", ",", t)
    return t.strip()
