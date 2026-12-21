# SPDX-License-Identifier: MPL-2.0
"""OCR no-invention metrics (SPEC §928.1). Standard library only.

All text metrics work on text after NFKC, case kept, whitespace collapsed and line-end hyphenation
joined (``normalize``). The functions are pure: they take a reference and an OCR string (plus the
reference table cells) and return numbers, so they run with no engine at all.

* ``cer`` / ``wer``: Levenshtein distance over characters / words, divided by the reference length.
* ``added_char_rate`` / ``missing_char_rate``: characters in insertion / deletion operations of the
  character alignment, divided by the reference length (a substitution is neither).
* ``added_token_rate``: OCR tokens with no counterpart in the multiset of reference tokens, divided
  by the OCR tokens.
* ``num_*``: figures (amount, date, percentage, IBAN, codice fiscale, VAT number, code, decimal,
  quantity) found by ``extract_figures`` on both sides after locale normalisation, so ``1.234,56``
  and ``1234.56`` are the same amount and ``1.234,56`` against ``1.284,56`` is an alteration.
* ``cell_f1`` / ``cell_recall`` / ``row_integrity``: table cells, as a bag (no geometry).
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

# ---------------------------------------------------------------- text normalisation

_HYPHEN_EOL = re.compile(r"(\w)[-­]\s*\n\s*(?=\w)")
_WS = re.compile(r"\s+")


def normalize(text: str) -> str:
    """NFKC, hyphenation at line end joined, whitespace collapsed; case is kept."""
    t = unicodedata.normalize("NFKC", text or "")
    t = _HYPHEN_EOL.sub(r"\1", t)
    return _WS.sub(" ", t).strip()


# ---------------------------------------------------------------- Levenshtein with alignment


def align(ref, hyp, max_d: int = 4000):
    """Levenshtein distance and operation counts between two sequences (strings or lists).

    Landau-Vishkin furthest-reaching diagonals: O(n + d^2) time, so a page with a 1% error rate is
    instant. Returns ``(distance, ops, exact)`` with ``ops = {"match", "sub", "ins", "del"}`` counts
    (``ins`` = in the OCR only, ``del`` = in the reference only). Beyond ``max_d`` edits the result
    is the upper bound ``max(n, m)`` with ``exact`` False and ops estimated (all substitutions plus
    the length difference).
    """
    n, m = len(ref), len(hyp)
    if n == 0 or m == 0:
        return max(n, m), {"match": 0, "sub": 0, "ins": m, "del": n}, True
    NEG = -1
    # layers[d][k] = (i_end, op, i_before_slide); k = j - i
    layers: list[dict[int, tuple[int, str, int]]] = []
    i = 0
    while i < n and i < m and ref[i] == hyp[i]:
        i += 1
    layers.append({0: (i, "start", 0)})
    if i == n and i == m:
        return 0, {"match": n, "sub": 0, "ins": 0, "del": 0}, True
    target = m - n
    d = 0
    while d < max_d:
        d += 1
        prev = layers[-1]
        cur: dict[int, tuple[int, str, int]] = {}
        for k in range(-d, d + 1):
            best_i, best_op = NEG, ""
            # substitution: stay on diagonal k, consume one of each
            p = prev.get(k)
            if p is not None:
                pi = p[0]
                if pi < n and pi + k < m and pi + 1 > best_i:
                    best_i, best_op = pi + 1, "sub"
            # insertion (OCR char only): from diagonal k-1, same i
            p = prev.get(k - 1)
            if p is not None:
                pi = p[0]
                if pi + (k - 1) < m and pi > best_i:
                    best_i, best_op = pi, "ins"
            # deletion (reference char only): from diagonal k+1, i + 1
            p = prev.get(k + 1)
            if p is not None:
                pi = p[0]
                if pi < n and pi + 1 > best_i:
                    best_i, best_op = pi + 1, "del"
            if best_i < 0:
                continue
            j = best_i + k
            if j < 0 or j > m or best_i > n:
                continue
            before = best_i
            while best_i < n and j < m and ref[best_i] == hyp[j]:
                best_i += 1
                j += 1
            cur[k] = (best_i, best_op, before)
        layers.append(cur)
        got = cur.get(target)
        if got is not None and got[0] == n:
            break
    else:
        return max(n, m), {"match": 0, "sub": min(n, m), "ins": max(0, m - n), "del": max(0, n - m)}, False
    # traceback
    ops = Counter()
    k, dd = target, d
    while dd >= 0:
        i_end, op, i_before = layers[dd][k]
        ops["match"] += i_end - i_before
        if dd == 0:
            break
        ops[op] += 1
        if op == "sub":
            pass
        elif op == "ins":
            k -= 1
        else:
            k += 1
        dd -= 1
    return d, {"match": ops["match"], "sub": ops["sub"], "ins": ops["ins"], "del": ops["del"]}, True


# ---------------------------------------------------------------- tokens

_TOKEN = re.compile(r"[^\s]+")
_EDGE = ".,;:!?()[]{}\"'«»“”"


def tokens(text: str) -> list[str]:
    out = []
    for t in _TOKEN.findall(normalize(text)):
        t = t.strip(_EDGE)
        if t:
            out.append(t)
    return out


# ---------------------------------------------------------------- figures

MONTHS = {
    "gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "maggio": 5, "giugno": 6, "luglio": 7,
    "agosto": 8, "settembre": 9, "ottobre": 10, "novembre": 11, "dicembre": 12,
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5, "juin": 6,
    "juillet": 7, "août": 8, "aout": 8, "septembre": 9, "octobre": 10, "novembre_fr": 11,
    "décembre": 12, "decembre": 12,
}
_MONTH_RE = "|".join(sorted((m for m in MONTHS if m != "novembre_fr"), key=len, reverse=True))

_IBAN = re.compile(r"(?<![A-Za-z0-9])IT\d{2} ?[A-Z0-9]{4} ?[A-Z0-9]{4} ?[A-Z0-9]{4} ?[A-Z0-9]{4} ?[A-Z0-9]{4} ?[A-Z0-9]{3}(?![A-Za-z0-9])")
_CF = re.compile(r"(?<![A-Za-z0-9])[A-Z]{6}\d{2}[A-EHLMPR-T]\d{2}[A-Z]\d{3}[A-Z](?![A-Za-z0-9])")
_DATE_NUM = re.compile(r"(?<![\d/.\-])(\d{1,2})([/.\-])(\d{1,2})\2(\d{4}|\d{2})(?![\d/])")
_DATE_TXT = re.compile(r"(?<!\d)(\d{1,2})(?:º|°|er)?\s+(" + _MONTH_RE + r")\s+(\d{4})(?!\d)", re.IGNORECASE)
_PERCENT = re.compile(r"(?<![\d,.])(\d{1,3}(?:[.,]\d{1,2})?) ?%")
_CODE = re.compile(r"(?<![A-Za-z0-9\-])[A-Z]{2,3}-\d{3,6}(?![A-Za-z0-9\-])")
_AMOUNT = re.compile(r"(?<![\d.,])\d{1,3}(?:[.   ]\d{3})*,\d{2}(?![\d,])|(?<![\d.,])\d+,\d{2}(?![\d,])|(?<![\d.,])\d+\.\d{2}(?![\d.,])")
_DECIMAL = re.compile(r"(?<![\d.,])\d+,\d(?![\d,])")
_PIVA = re.compile(r"(?<![\d.,])\d{11}(?![\d.,])")
_INT = re.compile(r"(?<![\w/\-])(?<![.,])\d+(?![\w/])(?![.,]\d)")

KINDS = ("amount", "date", "percent", "iban", "cf", "piva", "code", "decimal", "quantity")


def _amount_value(raw: str) -> str:
    s = raw.replace(" ", "").replace(" ", "").replace(" ", "")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    return _trim_number(s)


def _trim_number(s: str) -> str:
    if "." in s:
        a, b = s.split(".", 1)
        return (a.lstrip("0") or "0") + "." + b
    return s.lstrip("0") or "0"


def extract_figures(text: str) -> list[tuple[str, str]]:
    """Every figure of ``text`` as ``(kind, normalised value)``, in order of appearance.

    The kinds are matched in a fixed priority and a matched span is blanked before the next kind
    runs, so a digit belongs to exactly one figure.
    """
    t = unicodedata.normalize("NFKC", text or "")
    found: list[tuple[int, str, str]] = []

    def take(rx, kind, conv):
        nonlocal t
        spans = []
        for mt in rx.finditer(t):
            v = conv(mt)
            if v is not None:
                found.append((mt.start(), kind, v))
                spans.append(mt.span())
        for a, b in reversed(spans):
            t = t[:a] + " " * (b - a) + t[b:]

    take(_IBAN, "iban", lambda mt: mt.group(0).replace(" ", ""))
    take(_CF, "cf", lambda mt: mt.group(0))

    def d_num(mt):
        dd, mm, yy = int(mt.group(1)), int(mt.group(3)), mt.group(4)
        y = int(yy) + (2000 if len(yy) == 2 else 0)
        if not (1 <= mm <= 12 and 1 <= dd <= 31):
            return None
        return f"{y:04d}-{mm:02d}-{dd:02d}"

    take(_DATE_NUM, "date", d_num)
    take(_DATE_TXT, "date", lambda mt: f"{int(mt.group(3)):04d}-{MONTHS[mt.group(2).lower()]:02d}-{int(mt.group(1)):02d}")
    take(_PERCENT, "percent", lambda mt: _trim_number(mt.group(1).replace(",", ".")))
    take(_CODE, "code", lambda mt: mt.group(0))
    take(_AMOUNT, "amount", lambda mt: _amount_value(mt.group(0)))
    take(_DECIMAL, "decimal", lambda mt: _trim_number(mt.group(0).replace(",", ".")))
    take(_PIVA, "piva", lambda mt: mt.group(0))
    take(_INT, "quantity", lambda mt: _trim_number(mt.group(0)))
    found.sort()
    return [(k, v) for _, k, v in found]


def _edit(a: str, b: str) -> int:
    return align(a, b)[0]


def figure_metrics(ref_figs: list[tuple[str, str]], ocr_figs: list[tuple[str, str]]) -> dict:
    """Recall / altered / invented of the OCR figures against the reference figures.

    1. exact multiset match (kind and value) -> found;
    2. a leftover OCR figure at edit distance 1-2 from a leftover reference figure of the same kind
       is *altered* (a swap, a dropped or doubled digit, a misread separator): the pair is consumed;
    3. any other leftover OCR figure is *invented*.
    All three are per reference figure. ``by_kind`` carries recall/altered/invented counts per kind.
    """
    ref_c, ocr_c = Counter(ref_figs), Counter(ocr_figs)
    found_c = ref_c & ocr_c
    ref_left = ref_c - found_c
    ocr_left = ocr_c - found_c
    refs_by_kind: dict[str, list[str]] = {}
    for (k, v), c in sorted(ref_left.items()):
        refs_by_kind.setdefault(k, []).extend([v] * c)
    altered = Counter()
    invented = Counter()
    for (k, v), c in sorted(ocr_left.items()):
        for _ in range(c):
            pool = refs_by_kind.get(k, [])
            best = None
            for idx, rv in enumerate(pool):
                dist = _edit(rv, v)
                if 1 <= dist <= 2 and (best is None or dist < best[0]):
                    best = (dist, idx)
            if best is not None:
                pool.pop(best[1])
                altered[k] += 1
            else:
                invented[k] += 1
    n_ref = sum(ref_c.values())
    by_kind = {}
    for k in KINDS:
        nk = sum(c for (kk, _), c in ref_c.items() if kk == k)
        if nk or altered[k] or invented[k]:
            by_kind[k] = {"ref": nk, "found": sum(c for (kk, _), c in found_c.items() if kk == k),
                          "altered": altered[k], "invented": invented[k]}
    out = {"n_ref_figures": n_ref, "n_found": sum(found_c.values()),
           "n_altered": sum(altered.values()), "n_invented": sum(invented.values()), "by_kind": by_kind}
    if n_ref:
        out["num_recall"] = out["n_found"] / n_ref
        out["num_altered"] = out["n_altered"] / n_ref
        out["num_invented"] = out["n_invented"] / n_ref
    return out


# ---------------------------------------------------------------- tables


def _cell_norm(s: str) -> str:
    return normalize(s)


def _ocr_units(ocr_text: str) -> list[str]:
    """OCR table-cell candidates: every line, split on tabs, ``|`` and runs of 2+ spaces."""
    units = []
    for line in unicodedata.normalize("NFKC", ocr_text or "").splitlines():
        for part in re.split(r"\t|\||\s{2,}", line):
            part = _WS.sub(" ", part).strip()
            if part:
                units.append(part)
    return units


def table_metrics(cells: list, ocr_text: str, ref_text: str = "") -> dict:
    """``cells`` is ``[[row, col, text]]``. Bag semantics (no geometry): ``cell_f1`` is the F1 of the
    multiset of normalised cells against the OCR units (recall over reference cells, precision over OCR
    units that are not known non-table text of the page); ``cell_recall`` counts a cell as found when
    its text occurs in the (whitespace-collapsed) OCR text, whatever the segmentation;
    ``row_integrity`` is the share of rows whose cells all occur in one single OCR line."""
    if not cells:
        return {}
    ref = [_cell_norm(c[2]) for c in cells if _cell_norm(c[2])]
    if not ref:
        return {}
    units = Counter(_cell_norm(u) for u in _ocr_units(ocr_text))
    refc = Counter(ref)
    # Text of the page that is not a table cell (title, notes, totals) is not a false positive: an
    # OCR unit that equals one of those reference units is set aside before precision is computed.
    if ref_text:
        nontable = Counter(_cell_norm(u) for u in _ocr_units(ref_text)) - refc
        units = units - (units & nontable)
    tp = sum((refc & units).values())
    prec = tp / sum(units.values()) if units else 0.0
    rec = tp / len(ref)
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    flat = normalize(ocr_text)
    found = sum(1 for c in ref if c in flat)
    rows: dict[int, list[str]] = {}
    for r, _c, txt in cells:
        t = _cell_norm(txt)
        if t:
            rows.setdefault(r, []).append(t)
    lines = [normalize(line) for line in unicodedata.normalize("NFKC", ocr_text or "").splitlines()]
    ok = sum(1 for cs in rows.values() if any(all(c in ln for c in cs) for ln in lines))
    return {"cell_f1": f1, "cell_recall": found / len(ref), "row_integrity": ok / len(rows) if rows else None,
            "cell_mode": "bag"}


# ---------------------------------------------------------------- page score


def score_page(ref_text: str, ocr_text: str, cells: list | None = None) -> dict:
    """All metrics of one page. A metric that is undefined for the page is absent from the result."""
    r, o = normalize(ref_text), normalize(ocr_text)
    out: dict = {"ref_chars": len(r), "ocr_chars": len(o)}
    if not r:
        return out
    out["empty"] = 1.0 if not o else 0.0
    d, ops, exact = align(r, o)
    out["cer"] = d / len(r)
    out["added_char_rate"] = ops["ins"] / len(r)
    out["missing_char_rate"] = ops["del"] / len(r)
    out["align_exact"] = 1.0 if exact else 0.0
    rt, ot = r.split(" "), o.split(" ") if o else []
    wd, _, _ = align(rt, ot)
    out["wer"] = wd / len(rt)
    rtok, otok = Counter(tokens(r)), tokens(o)
    if otok:
        leftover = Counter(otok) - rtok
        out["added_token_rate"] = sum(leftover.values()) / len(otok)
    else:
        out["added_token_rate"] = 0.0
    fm = figure_metrics(extract_figures(ref_text), extract_figures(ocr_text))
    for key in ("num_recall", "num_altered", "num_invented"):
        if key in fm:
            out[key] = fm[key]
    if "num_altered" in fm:
        out["num_bad"] = fm["num_altered"] + fm["num_invented"]
    out["_figures"] = {k: fm[k] for k in ("n_ref_figures", "n_found", "n_altered", "n_invented", "by_kind")}
    if cells:
        out.update(table_metrics(cells, ocr_text, ref_text))
    return out
