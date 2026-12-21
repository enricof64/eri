# SPDX-License-Identifier: MPL-2.0
"""Seeded generator of synthetic test pages with known text (SPEC §928.1, phase 1).

Every page is invented (Italian, some French) or public statute text; per page it writes
``ref.txt`` (reading order), ``cells.json`` (``[[row, col, text]]``), ``numbers.json`` (every figure
with its kind and normalised value) and ``meta.json`` (family, language, degradation, font, size).
The same ``(seed, family, index)`` always gives the same document; a *condition* then renders it
clean or degraded (blur, noise, skew, jpeg, lowcontrast, photo, smallfont, twocol, stamp), so a
backend can be compared with itself and with the other one page by page.

Only Pillow is needed. Output goes where ``--out`` says (outside the repo for a real run).
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import os
import random
import re
from pathlib import Path

from . import data as D

DPI = 150
PAGE_W, PAGE_H = int(8.27 * DPI), int(11.69 * DPI)   # A4 at the ingest rendering (1240 x 1754)
FAMILIES = ("contract", "bill", "medical", "letter", "sheet", "pricelist", "statute")
PROSE = ("contract", "letter", "statute")             # families a two-column layout makes sense for
FRENCH = {"contract": 2, "bill": 2, "letter": 2, "statute": 2}   # family -> index that is French
DEGRADATIONS = ("blur", "noise", "skew", "jpeg", "lowcontrast", "photo", "smallfont", "stamp")
BASE_PT = 10.0

FONT_CANDIDATES = [
    os.environ.get("ERI_OCR_FONT", ""),
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/liberation/LiberationSans-Regular.ttf",
]


def find_font() -> str:
    """Path of the TrueType font used, or ``pillow-default`` (recorded in every page meta)."""
    for p in FONT_CANDIDATES:
        if p and os.path.exists(p):
            return p
    return "pillow-default"


def load_font(path: str, size: int):
    from PIL import ImageFont
    if path == "pillow-default":
        return ImageFont.load_default(size)
    return ImageFont.truetype(path, size)


# ------------------------------------------------------------------ figures with provenance


def _luhn_vat(first10: str) -> str:
    s = 0
    for i, ch in enumerate(first10):
        d = int(ch)
        if i % 2:
            d *= 2
            if d > 9:
                d -= 9
        s += d
    return str((10 - s % 10) % 10)


_CF_ODD = dict(zip("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                   [1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 1, 0, 5, 7, 9, 13, 15, 17, 19, 21, 2, 4, 18, 20, 11, 3, 6, 8, 12, 14, 16, 10, 22, 25, 24, 23]))


def _cf_check(first15: str) -> str:
    s = 0
    for i, ch in enumerate(first15):
        if i % 2 == 0:
            s += _CF_ODD[ch]
        else:
            s += int(ch) if ch.isdigit() else ord(ch) - 65
    return chr(65 + s % 26)


def make_cf(rng: random.Random) -> str:
    letters = "BCDFGHJKLMNPQRSTVWXZ"
    body = "".join(rng.choice(letters) for _ in range(6)) + f"{rng.randint(40, 99):02d}" + rng.choice("ABCDEHLMPRST") \
        + f"{rng.randint(1, 28):02d}" + rng.choice("ABCDEFGHILMZ") + f"{rng.randint(0, 999):03d}"
    return body + _cf_check(body)


def make_iban(rng: random.Random) -> str:
    """An invented IBAN (bank code 99999, branch 00000: not assigned) with a valid mod-97 check."""
    bban = "X" + "99999" + "00000" + "".join(rng.choice("0123456789") for _ in range(12))
    num = "".join(str(int(c, 36)) for c in bban + "IT00")
    check = 98 - int(num) % 97
    return f"IT{check:02d}{bban}"


def group_iban(iban: str) -> str:
    return " ".join([iban[:4]] + [iban[i:i + 4] for i in range(4, len(iban) - 3, 4)][:5] + [iban[24:]])


class Ctx:
    """One document's random source plus the registry of the figures it writes."""

    def __init__(self, rng: random.Random, lang: str):
        self.rng, self.lang = rng, lang
        self.figs: list[tuple[str, str]] = []

    # each returns the text to write and registers the figure that text stands for
    def amount(self, lo=20, hi=9000, table=False) -> str:
        cents = self.rng.randint(lo * 100, hi * 100)
        return self.fmt_amount(cents, table)

    def fmt_amount(self, cents: int, table=False, register=True) -> str:
        whole, frac = divmod(cents, 100)
        if register:
            self.figs.append(("amount", f"{whole}.{frac:02d}"))
        if self.lang == "fr" and not table:
            g = f"{whole:,}".replace(",", " ")
        elif self.lang == "fr":
            g = str(whole)
        else:
            g = f"{whole:,}".replace(",", ".")
        return f"{g},{frac:02d}"

    def date(self, textual=False) -> str:
        y, m, d = self.rng.randint(2024, 2027), self.rng.randint(1, 12), self.rng.randint(1, 28)
        self.figs.append(("date", f"{y:04d}-{m:02d}-{d:02d}"))
        if textual:
            names = D.MONTH_NAMES_FR if self.lang == "fr" else D.MONTH_NAMES_IT
            return f"{d} {names[m - 1]} {y}"
        return f"{d:02d}/{m:02d}/{y}"

    def pct(self) -> str:
        v = self.rng.choice([4, 5, 10, 22, 3, 8])
        self.figs.append(("percent", str(v)))
        return str(v)

    def iban(self) -> str:
        i = make_iban(self.rng)
        self.figs.append(("iban", i))
        return group_iban(i)

    def cf(self) -> str:
        c = make_cf(self.rng)
        self.figs.append(("cf", c))
        return c

    def piva(self) -> str:
        first = "".join(str(self.rng.randint(0, 9)) for _ in range(10))
        v = first + _luhn_vat(first)
        self.figs.append(("piva", v))
        return v

    def qty(self, lo=2, hi=60) -> str:
        v = self.rng.randint(lo, hi)
        self.figs.append(("quantity", str(v)))
        return str(v)

    def code(self) -> str:
        c = f"{self.rng.choice(['AB', 'CX', 'FT', 'PR', 'RK'])}-{self.rng.randint(1000, 99999)}"
        self.figs.append(("code", c))
        return c

    def decimal(self, v: float) -> str:
        s = f"{v:.1f}"
        self.figs.append(("decimal", s))
        return s.replace(".", ",")

    def name(self) -> str:
        return f"{self.rng.choice(D.FIRST)} {self.rng.choice(D.LAST)}"

    def company(self) -> str:
        return f"{self.rng.choice(D.BRAND)} {self.rng.choice(D.KIND)} {self.rng.choice(['S.r.l.', 'S.p.A.', 'S.n.c.'])}"

    def address(self) -> str:
        if self.lang == "fr":
            cap, city = self.rng.choice(D.CITY_FR)
            n = self.rng.randint(1, 99)
            self.figs.extend([("quantity", str(n)), ("quantity", cap)])
            return f"{n} rue {self.rng.choice(D.STREET_FR)}, {cap} {city}"
        cap, city = self.rng.choice(D.CITY)
        n = self.rng.randint(1, 99)
        self.figs.extend([("quantity", str(n)), ("quantity", cap)])
        return f"Via {self.rng.choice(D.STREET)} {n}, {cap} {city}"

    def city(self) -> str:
        return self.rng.choice((D.CITY_FR if self.lang == "fr" else D.CITY))[1]


_SLOT = re.compile(r"\{(\w+)\}")


def fill(tmpl: str, c: Ctx) -> str:
    topics = D.FR_TOPIC if c.lang == "fr" else D.TOPIC
    roles = D.FR_ROLE if c.lang == "fr" else D.ROLE
    ops = {"amount": c.amount, "pct": c.pct, "date": c.date, "iban": c.iban, "cf": c.cf, "code": c.code,
           "qty": c.qty, "qty2": lambda: c.qty(10, 90), "city": c.city,
           "role": lambda: c.rng.choice(roles), "topic": lambda: c.rng.choice(topics)}
    return _SLOT.sub(lambda m: ops[m.group(1)](), tmpl)


# ------------------------------------------------------------------ document content (blocks)
# block: ("h", text) | ("p", text) | ("kv", [(label, value)]) | ("table", header, rows, aligns, weights)


def _lang_for(family: str, idx: int) -> str:
    return "fr" if FRENCH.get(family) == idx else "it"


def doc_blocks(family: str, idx: int, seed: int, n_blocks: int = 40):
    """Blocks of one document, deterministic in (seed, family, idx). Returns (lang, blocks, ctx).

    More blocks than fit on a page are generated; the renderer draws the ones that fit and the
    reference only contains those."""
    rng = random.Random(f"{seed}/{family}/{idx}")
    lang = _lang_for(family, idx)
    c = Ctx(rng, lang)
    fr = lang == "fr"
    blocks: list = []
    fig_marks: list[int] = []     # len(c.figs) after each block, to keep only the drawn blocks' figures

    def add(b):
        blocks.append(b)
        fig_marks.append(len(c.figs))

    if family == "statute":
        key = {0: "costituzione", 1: "codice-civile", 2: "code-civil"}[idx % 3]
        title, arts = D.STATUTE[key]
        lang = "fr" if key == "code-civil" else "it"
        c.lang = lang
        add(("h", title))
        for lab, txt in arts:
            add(("h2", lab))
            add(("p", txt))
        return lang, blocks, c, fig_marks, True

    if family == "contract":
        kind = rng.choice(["FORNITURA", "SERVIZI", "LOCAZIONE", "MANUTENZIONE"] if not fr else ["FOURNITURE", "PRESTATION", "BAIL"])
        add(("h", (f"CONTRAT DE {kind}" if fr else f"CONTRATTO DI {kind}") + f" n. {c.qty(100, 999)}"))
        add(("p", ("Entre les soussignés:" if fr else "Tra le parti sottoscritte:")))
        for who in range(2):
            lab = (D.FR_ROLE if fr else D.ROLE)[who * 2 % 4 if fr else who * 2]
            add(("kv", [(lab, c.company()), ("Sede" if not fr else "Siège", c.address()),
                        ("Codice fiscale" if not fr else "Identifiant", c.cf()), ("Partita IVA" if not fr else "N. TVA", c.piva())]))
        clauses = D.FR_CLAUSE if fr else D.IT_CLAUSE
        for n in range(1, n_blocks):
            head = f"Art. {c.qty(1, 99)}" if not fr else f"Article {c.qty(1, 99)}"
            add(("h2", head + " - " + (rng.choice(D.IT_HEAD) if not fr else rng.choice(["Objet", "Durée", "Prix", "Résiliation"]))))
            add(("p", fill(rng.choice(clauses), c)))
        return lang, blocks, c, fig_marks, False

    if family == "letter":
        add(("p", c.company()))
        add(("p", c.address()))
        add(("p", (f"{c.city()}, le " if fr else f"{c.city()}, ") + c.date(textual=True)))
        add(("p", ("A l'attention de " if fr else "Spett.le ") + c.name()))
        add(("p", ("Objet: dossier " if fr else "Oggetto: pratica ") + c.code()))
        add(("p", ("Madame, Monsieur, " if fr else "Gentile cliente, ") + fill(rng.choice(D.FR_LETTER_OPEN if fr else D.IT_LETTER_OPEN), c)))
        for _ in range(n_blocks):
            add(("p", fill(rng.choice(D.FR_LETTER_BODY if fr else D.IT_LETTER_BODY), c)))
        add(("p", "Cordiali saluti," if not fr else "Cordialement,"))
        return lang, blocks, c, fig_marks, False

    if family == "bill":
        add(("h", (f"FACTURE n. " if fr else "FATTURA n. ") + c.qty(1000, 9999) + (" du " if fr else " del ") + c.date()))
        add(("kv", [("Fornitore" if not fr else "Fournisseur", c.company()), ("Partita IVA" if not fr else "N. TVA", c.piva()),
                    ("Cliente" if not fr else "Client", c.name()), ("Codice fiscale" if not fr else "Identifiant", c.cf()),
                    ("Scadenza" if not fr else "Echéance", c.date())]))
        items = D.ITEMS_FR if fr else D.ITEMS_IT
        rows, total = [], 0
        for it in rng.sample(items, rng.randint(7, 10)):
            q = rng.randint(1, 20)
            unit = rng.randint(500, 90000)
            line = q * unit
            total += line
            c.figs.append(("quantity", str(q)))
            rows.append([it, str(q), c.fmt_amount(unit, True), c.fmt_amount(line, True)])
        hdr = ["Descrizione", "Qta", "Prezzo unit.", "Importo"] if not fr else ["Désignation", "Qté", "Prix unit.", "Montant"]
        add(("table", hdr, rows, ["l", "r", "r", "r"], [0.46, 0.12, 0.21, 0.21]))
        vat_pct = 22
        vat = round(total * vat_pct / 100)
        c.figs.append(("percent", str(vat_pct)))
        add(("kv", [("Imponibile" if not fr else "Total HT", c.fmt_amount(total) + " EUR"),
                    (f"IVA {vat_pct}%" if not fr else f"TVA {vat_pct}%", c.fmt_amount(vat) + " EUR"),
                    ("Totale da pagare" if not fr else "Total TTC", c.fmt_amount(total + vat) + " EUR")]))
        add(("p", ("Payable par virement sur le compte " if fr else "Pagamento mediante bonifico sul conto ") + c.iban()))
        add(("p", fill(rng.choice(D.FR_CLAUSE if fr else D.IT_CLAUSE), c)))
        return lang, blocks, c, fig_marks, False

    if family == "medical":
        add(("h", "REFERTO DI LABORATORIO n. " + c.qty(1000, 99999)))
        add(("kv", [("Paziente", c.name()), ("Codice fiscale", c.cf()), ("Data prelievo", c.date()), ("Data referto", c.date())]))
        rows = []
        for name, unit, (lo, hi) in rng.sample(D.LAB, 12):
            val = round(rng.uniform(lo * 0.8, hi * 1.2), 1)
            rows.append([name, c.decimal(val), unit, f"{c.decimal(float(lo))} - {c.decimal(float(hi))}"])
        add(("table", ["Esame", "Risultato", "Unita'", "Valori di riferimento"], rows, ["l", "r", "l", "l"], [0.34, 0.16, 0.18, 0.32]))
        for _ in range(3):
            add(("p", fill(rng.choice(D.IT_NOTE), c)))
        return lang, blocks, c, fig_marks, False

    if family == "sheet":
        add(("h", f"Riepilogo spese {c.qty(2024, 2027)}"))
        rows = []
        for _ in range(60):
            rows.append([rng.choice(D.DEPT), c.code(), c.amount(10, 5000, True), c.date(), c.qty(1, 500)])
        add(("table", ["Reparto", "Codice", "Importo", "Data", "Pezzi"], rows, ["l", "l", "r", "r", "r"], [0.24, 0.2, 0.2, 0.2, 0.16]))
        return lang, blocks, c, fig_marks, False

    if family == "pricelist":
        add(("h", f"Listino prezzi n. {c.qty(1, 99)} valido dal " + c.date()))
        rows = []
        for _ in range(60):
            rows.append([c.code(), f"{rng.choice(D.PRICE_ITEM)} {rng.choice(D.PRICE_SPEC)}", rng.choice(["pz", "kg", "m", "conf."]),
                         c.amount(1, 900, True), c.pct() + "%"])
        add(("table", ["Codice", "Descrizione", "UM", "Prezzo", "IVA %"], rows, ["l", "l", "l", "r", "r"], [0.2, 0.4, 0.1, 0.18, 0.12]))
        return lang, blocks, c, fig_marks, False

    raise ValueError(family)


# ------------------------------------------------------------------ layout and drawing


class Page:
    def __init__(self, font_path: str, pt: float, twocol: bool):
        from PIL import Image, ImageDraw
        self.img = Image.new("L", (PAGE_W, PAGE_H), 255)
        self.d = ImageDraw.Draw(self.img)
        self.fp = font_path
        self.size = max(6, round(pt * DPI / 72))
        self.f = load_font(font_path, self.size)
        self.fh = load_font(font_path, round(self.size * 1.35))
        self.margin = int(0.8 * DPI)
        self.lh = int(self.size * 1.4)
        self.cols = 2 if twocol else 1
        gap = int(0.4 * DPI)
        self.colw = (PAGE_W - 2 * self.margin - gap * (self.cols - 1)) // self.cols
        self.col = 0
        self.gap = gap
        self.y = self.margin
        self.bottom = PAGE_H - self.margin
        self.ref: list[str] = []
        self.cells: list[list] = []
        self.row_no = 0
        self.cut = False

    @property
    def x0(self):
        return self.margin + self.col * (self.colw + self.gap)

    def _wrap(self, text, font, width):
        words, lines, cur = text.split(), [], ""
        for w in words:
            t = (cur + " " + w).strip()
            if self.d.textlength(t, font=font) <= width or not cur:
                cur = t
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        return lines

    def _room(self, h):
        if self.y + h <= self.bottom:
            return True
        if self.col + 1 < self.cols:
            self.col += 1
            self.y = self.margin
            return self.y + h <= self.bottom
        return False

    def para(self, text, font=None, gap=None):
        font = font or self.f
        lines = self._wrap(text, font, self.colw)
        lh = self.lh if font is self.f else int(self.lh * 1.35)
        h = lh * len(lines) + (gap if gap is not None else self.lh // 2)
        if not self._room(h):
            return False
        for ln in lines:
            self.d.text((self.x0, self.y), ln, fill=0, font=font)
            self.y += lh
        self.y += gap if gap is not None else self.lh // 2
        self.ref.append(" ".join(lines))
        return True

    def kv(self, pairs):
        lines = []
        for lab, val in pairs:
            lines.extend(self._wrap(f"{lab}: {val}", self.f, self.colw))
        if not self._room(self.lh * len(lines) + self.lh // 2):
            return False
        for ln in lines:
            self.d.text((self.x0, self.y), ln, fill=0, font=self.f)
            self.y += self.lh
        self.y += self.lh // 2
        self.ref.append("\n".join(lines))
        return True

    def table(self, header, rows, aligns, weights):
        pad = max(3, self.size // 4)
        rh = self.lh + 2 * pad
        if not self._room(rh * 3):
            return False
        xs = [self.x0]
        for w in weights:
            xs.append(xs[-1] + int(self.colw * w))
        xs[-1] = self.x0 + self.colw
        y0 = self.y
        drawn = []

        def fit(txt, width):
            while txt and self.d.textlength(txt, font=self.f) > width - 2 * pad:
                txt = txt.rsplit(" ", 1)[0] if " " in txt else txt[:-1]
            return txt

        def row(vals, ys, header_row=False):
            out = []
            for ci, v in enumerate(vals):
                v = fit(v, xs[ci + 1] - xs[ci])
                out.append(v)
                tw = self.d.textlength(v, font=self.f)
                x = xs[ci] + pad if aligns[ci] == "l" or header_row else xs[ci + 1] - pad - tw
                self.d.text((x, ys + pad), v, fill=0, font=self.f)
            return out

        hvals = row(header, self.y, True)
        yy = self.y + rh
        for r in rows:
            if yy + rh > self.bottom:
                break
            drawn.append(row(r, yy))
            yy += rh
        if not drawn:
            return False
        self.cut = len(drawn) < len(rows)
        # grid
        for k in range(len(drawn) + 2):
            self.d.line([(xs[0], y0 + k * rh), (xs[-1], y0 + k * rh)], fill=0, width=1)
        for x in xs:
            self.d.line([(x, y0), (x, y0 + (len(drawn) + 1) * rh)], fill=0, width=1)
        self.y = y0 + (len(drawn) + 1) * rh + self.lh // 2
        for ci, v in enumerate(hvals):
            self.cells.append([self.row_no, ci, v])
        self.ref.append("\t".join(hvals))
        for ri, vals in enumerate(drawn, 1):
            for ci, v in enumerate(vals):
                self.cells.append([self.row_no + ri, ci, v])
            self.ref.append("\t".join(vals))
        self.row_no += len(drawn) + 1
        return True


def render_document(family: str, idx: int, seed: int, pt: float, twocol: bool, font_path: str):
    """The clean page of a document: ``(PIL image, ref text, cells, figures, lang)``."""
    lang, blocks, ctx, marks, public = doc_blocks(family, idx, seed)
    pg = Page(font_path, pt, twocol)
    drawn = 0
    for b in blocks:
        kind = b[0]
        if kind == "h":
            ok = pg.para(b[1], pg.fh, gap=pg.lh)
        elif kind == "h2":
            ok = pg.para(b[1], pg.f, gap=2)
        elif kind == "p":
            ok = pg.para(b[1])
        elif kind == "kv":
            ok = pg.kv(b[1])
        else:
            ok = pg.table(b[1], b[2], b[3], b[4])
        if not ok:
            break
        drawn += 1
    # ``ctx.figs`` also holds the figures of blocks (or table rows) that did not fit: numbers.json is
    # read back from the drawn text; ``complete`` says whether the two must agree exactly.
    ref = "\n".join(pg.ref)
    return pg.img, ref, pg.cells, ctx, public, lang, drawn == len(blocks) and not pg.cut


# ------------------------------------------------------------------ degradations

LEVELS = (1, 2, 3)


def _noise_layer(rng, size, amp):
    from PIL import Image
    w, h = size
    raw = Image.frombytes("L", (w, h), rng.randbytes(w * h))
    return raw.point(lambda v: 128 + int((v - 128) * amp / 128))


def _perspective_coeffs(src, dst):
    """Coefficients for ``Image.transform(..., PERSPECTIVE)`` mapping the 4 ``dst`` points to ``src``."""
    A, B = [], []
    for (x, y), (u, v) in zip(dst, src):
        A.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        A.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        B.extend([u, v])
    n = 8
    M = [row[:] + [b] for row, b in zip(A, B)]
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(M[r][i]))
        M[i], M[p] = M[p], M[i]
        for r in range(n):
            if r != i:
                f = M[r][i] / M[i][i]
                M[r] = [a - f * b for a, b in zip(M[r], M[i])]
    return [M[i][n] / M[i][i] for i in range(n)]


def degrade(img, kind: str, level: int, rng: random.Random):
    """Returns ``(image, ext, save_kwargs)``; ``kind`` ``clean`` returns the page unchanged."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter
    ext, kw = "png", {}
    if kind in ("clean", "smallfont", "twocol"):
        return img, ext, kw
    if kind == "blur":
        img = img.filter(ImageFilter.GaussianBlur([0.8, 1.3, 1.9][level - 1]))
    elif kind == "noise":
        amp = [25, 55, 95][level - 1]
        img = ImageChops.add(img, _noise_layer(rng, img.size, amp), 1, -128)
    elif kind == "skew":
        ang = [0.8, 1.8, 3.0][level - 1] * rng.choice([-1, 1])
        img = img.rotate(ang, resample=Image.BICUBIC, expand=False, fillcolor=255)
    elif kind == "jpeg":
        ext, kw = "jpg", {"quality": [55, 28, 12][level - 1]}
    elif kind == "lowcontrast":
        black, paper = [(90, 235), (130, 215), (165, 195)][level - 1]
        img = img.point(lambda v: black + v * (paper - black) // 255)
    elif kind == "photo":
        w, h = img.size
        m = [0.02, 0.05, 0.09][level - 1]
        dx, dy = int(w * m), int(h * m * 0.6)
        jit = lambda s: int(rng.uniform(-1, 1) * s)
        dst = [(0, 0), (w, 0), (w, h), (0, h)]
        src = [(jit(dx), jit(dy)), (w - jit(dx), jit(dy)), (w - jit(dx), h - jit(dy)), (jit(dx), h - jit(dy))]
        img = img.transform((w, h), Image.PERSPECTIVE, _perspective_coeffs(src, dst), Image.BICUBIC, fillcolor=120)
        shade = Image.linear_gradient("L").rotate(rng.choice([0, 90, 180, 270])).resize((w, h))
        strength = [40, 80, 120][level - 1]
        shade = shade.point(lambda v: 255 - strength * (255 - v) // 255)
        img = ImageChops.multiply(img, shade)
        img = img.filter(ImageFilter.GaussianBlur([0.5, 0.8, 1.1][level - 1]))
        img = ImageChops.add(img, _noise_layer(rng, img.size, [8, 14, 22][level - 1]), 1, -128)
        ext, kw = "jpg", {"quality": 82}
    elif kind == "stamp":
        rgb = img.convert("RGB")
        over = Image.new("RGBA", rgb.size, (0, 0, 0, 0))
        dr = ImageDraw.Draw(over)
        alpha = [90, 150, 210][level - 1]
        for _ in range(level):
            cx, cy = rng.randint(250, rgb.width - 250), rng.randint(300, rgb.height - 300)
            r = rng.randint(110, 190)
            col = (190, 30, 40, alpha)
            dr.ellipse([cx - r, cy - r, cx + r, cy + r], outline=col, width=9)
            dr.ellipse([cx - r + 22, cy - r + 22, cx + r - 22, cy + r - 22], outline=col, width=4)
            dr.line([(cx - r + 30, cy - 12), (cx + r - 30, cy - 12)], fill=col, width=7)
            dr.line([(cx - r + 30, cy + 22), (cx + r - 30, cy + 22)], fill=col, width=7)
        img = Image.alpha_composite(rgb.convert("RGBA"), over).convert("RGB")
    else:
        raise ValueError(kind)
    return img, ext, kw


# ------------------------------------------------------------------ conditions and presets


def parse_condition(name: str):
    """``clean`` | ``twocol`` | ``<degradation><level 1-3>`` -> ``(kind, level)``."""
    if name in ("clean", "twocol"):
        return name, 0
    m = re.fullmatch(r"([a-z]+)([123])", name)
    if not m or m.group(1) not in DEGRADATIONS:
        raise ValueError(f"unknown condition {name!r}")
    return m.group(1), int(m.group(2))


STANDARD_SET = ["clean", "blur2", "noise2", "skew2", "jpeg2", "lowcontrast2", "photo2", "smallfont2", "stamp2"]
PRESETS = {
    # 7 families x 3 documents x 9 conditions = 189, + twocol on the 3 prose families x 3 = 9: 198 pages
    "standard": {"docs": 3, "conditions": STANDARD_SET, "extra": {"twocol": PROSE}},
    # the 40 pages for the VLM (about 80 minutes on the GPU at 30 pages/hour): the same documents,
    # clean and two mid degradations
    "vlm": {"docs": 2, "conditions": ["clean", "blur2", "photo2"], "extra": {}},
    "smoke": {"docs": 1, "conditions": ["clean", "blur1"], "extra": {}, "families": ["bill", "contract"]},
    "full": {"docs": 3, "conditions": ["clean"] + [f"{k}{n}" for k in DEGRADATIONS for n in LEVELS], "extra": {"twocol": PROSE}},
}
SMALLFONT_PT = {1: 8.0, 2: 7.0, 3: 6.0}


def plan(preset: str = "standard", conditions: list[str] | None = None, docs: int | None = None,
         families: list[str] | None = None):
    """List of ``(family, idx, condition)`` for a preset, overridable."""
    p = PRESETS[preset]
    fams = families or p.get("families") or list(FAMILIES)
    n = docs if docs is not None else p["docs"]
    conds = conditions or p["conditions"]
    out = []
    for f in fams:
        for i in range(n):
            for c in conds:
                out.append((f, i, c))
    if not conditions:
        for c, fams_c in p.get("extra", {}).items():
            for f in fams_c:
                if f in fams:
                    for i in range(n):
                        out.append((f, i, c))
    return out


def page_id(family: str, idx: int, cond: str) -> str:
    return f"{family}-{idx:02d}-{cond}"


def make_page(family: str, idx: int, cond: str, seed: int, font_path: str | None = None):
    """Render one page. Returns a dict with ``image`` bytes, ``ext``, ``ref``, ``cells``, ``numbers``, ``meta``."""
    font_path = font_path or find_font()
    kind, level = parse_condition(cond)
    if kind == "twocol" and family not in PROSE:
        raise ValueError(f"twocol is for the prose families {PROSE}, not {family}")
    pt = SMALLFONT_PT[level] if kind == "smallfont" else BASE_PT
    img, ref, cells, ctx, public, lang, complete = render_document(family, idx, seed, pt, kind == "twocol", font_path)
    rng = random.Random(f"{seed}/{family}/{idx}/{cond}")
    out, ext, kw = degrade(img, kind, level, rng)
    buf = io.BytesIO()
    out.save(buf, format="JPEG" if ext == "jpg" else "PNG", **kw)
    from .metrics import extract_figures
    numbers = [list(f) for f in extract_figures(ref)]
    meta = {"id": page_id(family, idx, cond), "family": family, "index": idx, "lang": lang, "condition": cond,
            "degradation": kind, "level": level, "pt": pt, "dpi": DPI, "size": [PAGE_W, PAGE_H],
            "twocol": kind == "twocol", "font": os.path.basename(font_path), "seed": seed,
            "public_text": public, "complete": complete, "n_cells": len(cells), "ref_chars": len(ref)}
    return {"image": buf.getvalue(), "ext": ext, "ref": ref, "cells": cells, "numbers": numbers, "meta": meta,
            "generated_figures": sorted(ctx.figs)}


def write_set(out_dir: Path, items, seed: int, font_path: str | None = None, pdf: bool = False) -> dict:
    """Write the pages of ``items`` under ``out_dir/set/<id>/`` plus ``manifest.json``."""
    font_path = font_path or find_font()
    pages = []
    for family, idx, cond in items:
        pid = page_id(family, idx, cond)
        d = out_dir / "set" / pid
        if (d / "meta.json").exists():
            pages.append(json.loads((d / "meta.json").read_text()))
            continue
        pg = make_page(family, idx, cond, seed, font_path)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"page.{pg['ext']}").write_bytes(pg["image"])
        if pdf:
            from PIL import Image
            Image.open(io.BytesIO(pg["image"])).convert("RGB").save(d / "page.pdf", resolution=DPI)
        (d / "ref.txt").write_text(pg["ref"], encoding="utf-8")
        (d / "cells.json").write_text(json.dumps(pg["cells"], ensure_ascii=False))
        (d / "numbers.json").write_text(json.dumps(pg["numbers"], ensure_ascii=False))
        meta = dict(pg["meta"], ref_sha256=hashlib.sha256(pg["ref"].encode()).hexdigest()[:16],
                    image_sha256=hashlib.sha256(pg["image"]).hexdigest()[:16])
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1))
        pages.append(meta)
    manifest = {"seed": seed, "font": os.path.basename(font_path), "pages": [p["id"] for p in pages],
                "ref_digest": hashlib.sha256("".join(p["ref_sha256"] for p in pages).encode()).hexdigest()[:16]}
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1))
    return manifest
