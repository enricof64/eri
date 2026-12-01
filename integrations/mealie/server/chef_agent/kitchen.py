# SPDX-License-Identifier: AGPL-3.0-only
"""Kitchen arithmetic for ERI Chef: quantities, units, scaling, conversions.

Pure functions, no I/O: the API layer (app.py) and the tests use them directly.
Italian first (the user cooks in Italian), with the English and French spellings
recipe sites use, so a recipe imported from Serious Eats or Marmiton converts too.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from fractions import Fraction
from typing import Dict, List, Optional, Tuple

# ── units ────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Unit:
    key: str          # canonical id
    label: str        # how we write it (Italian)
    kind: str         # mass | volume | count
    factor: float     # grams for mass, millilitres for volume, 1 for count


UNITS: Dict[str, Unit] = {u.key: u for u in [
    Unit("mg", "mg", "mass", 0.001),
    Unit("g", "g", "mass", 1.0),
    Unit("hg", "hg", "mass", 100.0),
    Unit("kg", "kg", "mass", 1000.0),
    Unit("oz", "oz", "mass", 28.3495),
    Unit("lb", "lb", "mass", 453.592),
    Unit("ml", "ml", "volume", 1.0),
    Unit("cl", "cl", "volume", 10.0),
    Unit("dl", "dl", "volume", 100.0),
    Unit("l", "l", "volume", 1000.0),
    Unit("tsp", "cucchiaino", "volume", 5.0),
    Unit("tbsp", "cucchiaio", "volume", 15.0),
    Unit("cup", "tazza", "volume", 240.0),
    Unit("floz", "fl oz", "volume", 29.5735),
    Unit("pint", "pinta", "volume", 473.176),
    Unit("quart", "quart", "volume", 946.353),
    Unit("gallon", "gallone", "volume", 3785.41),
    Unit("pinch", "pizzico", "count", 1.0),
    Unit("clove", "spicchio", "count", 1.0),
    Unit("bunch", "mazzetto", "count", 1.0),
    Unit("can", "lattina", "count", 1.0),
    Unit("pack", "confezione", "count", 1.0),
    Unit("slice", "fetta", "count", 1.0),
    Unit("leaf", "foglia", "count", 1.0),
    Unit("sprig", "rametto", "count", 1.0),
    Unit("piece", "pezzo", "count", 1.0),
    Unit("head", "cespo", "count", 1.0),
    Unit("serving", "porzione", "count", 1.0),
    Unit("splash", "goccio", "count", 1.0),
]}

# Plural labels for the count units and the spoons/cups.
PLURAL = {"cucchiaino": "cucchiaini", "cucchiaio": "cucchiai", "tazza": "tazze",
          "pizzico": "pizzichi", "spicchio": "spicchi", "mazzetto": "mazzetti",
          "lattina": "lattine", "confezione": "confezioni", "fetta": "fette",
          "foglia": "foglie", "rametto": "rametti", "pezzo": "pezzi", "cespo": "cespi",
          "porzione": "porzioni", "goccio": "gocci", "pinta": "pinte", "gallone": "galloni"}

ALIASES: Dict[str, str] = {}


def _alias(key: str, *names: str) -> None:
    for n in names:
        ALIASES[n] = key


_alias("mg", "mg", "milligrammo", "milligrammi", "milligram", "milligrams", "milligramme", "milligrammes")
_alias("g", "g", "gr", "grammo", "grammi", "gram", "grams", "gramme", "grammes")
_alias("hg", "hg", "etto", "etti", "ettogrammo", "ettogrammi")
_alias("kg", "kg", "chilo", "chili", "chilogrammo", "chilogrammi", "kilo", "kilogram", "kilograms",
       "kilogramme", "kilogrammes")
_alias("oz", "oz", "oncia", "once", "ounce", "ounces")
_alias("lb", "lb", "lbs", "libbra", "libbre", "pound", "pounds", "livre", "livres")
_alias("ml", "ml", "millilitro", "millilitri", "millilitre", "millilitres", "milliliter", "milliliters")
_alias("cl", "cl", "centilitro", "centilitri", "centilitre", "centilitres")
_alias("dl", "dl", "decilitro", "decilitri", "decilitre", "decilitres")
_alias("l", "l", "lt", "litro", "litri", "litre", "litres", "liter", "liters")
_alias("tsp", "tsp", "cucchiaino", "cucchiaini", "teaspoon", "teaspoons", "c.c.", "cc",
       "cuillere a cafe", "cuilleres a cafe", "cac")
_alias("tbsp", "tbsp", "tbs", "cucchiaio", "cucchiai", "tablespoon", "tablespoons", "c.s.", "cs",
       "cuillere a soupe", "cuilleres a soupe", "cas")
_alias("cup", "cup", "cups", "tazza", "tazze", "tasse", "tasses")
_alias("floz", "fl oz", "floz", "fl. oz", "fluid ounce", "fluid ounces")
_alias("pint", "pint", "pints", "pinta", "pinte")
_alias("quart", "quart", "quarts", "qt")
_alias("gallon", "gallon", "gallons", "gal", "gallone", "galloni")
_alias("pinch", "pinch", "pinches", "pizzico", "pizzichi", "pincee", "pincees")
_alias("clove", "clove", "cloves", "spicchio", "spicchi", "gousse", "gousses")
_alias("bunch", "bunch", "bunches", "mazzetto", "mazzetti", "mazzo", "mazzi", "botte", "bottes")
_alias("can", "can", "cans", "lattina", "lattine", "barattolo", "barattoli", "boite", "boites")
_alias("pack", "pack", "packs", "confezione", "confezioni", "bustina", "bustine", "sachet", "sachets")
_alias("slice", "slice", "slices", "fetta", "fette", "tranche", "tranches")
_alias("leaf", "leaf", "leaves", "foglia", "foglie", "feuille", "feuilles")
_alias("sprig", "sprig", "sprigs", "rametto", "rametti", "brin", "brins")
_alias("piece", "piece", "pieces", "pezzo", "pezzi")
_alias("head", "head", "heads", "cespo", "cespi", "testa", "teste")
_alias("serving", "serving", "servings", "porzione", "porzioni")
_alias("splash", "splash", "splashes", "goccio", "gocci")


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s.strip().lower().replace("’", "'"))


def unit_of(name: Optional[str]) -> Optional[Unit]:
    """The unit called `name` (any supported spelling), or None."""
    if not name:
        return None
    k = _fold(name).rstrip(".")
    key = ALIASES.get(k) or ALIASES.get(k + ".") or ALIASES.get(k.replace(".", ""))
    return UNITS.get(key) if key else None


# Mealie's seeded units are English: their names, mapped to ours.
MEALIE_UNIT = {"gram": "g", "kilogram": "kg", "milligram": "mg", "ounce": "oz", "pound": "lb",
               "millilitre": "ml", "milliliter": "ml", "litre": "l", "liter": "l",
               "teaspoon": "tsp", "tablespoon": "tbsp", "cup": "cup", "fluid ounce": "floz",
               "pint": "pint", "quart": "quart", "us gallon": "gallon", "pinch": "pinch",
               "clove": "clove", "bunch": "bunch", "can": "can", "pack": "pack", "head": "head",
               "serving": "serving", "splash": "splash"}


def unit_label(name: Optional[str], qty: Optional[float] = None) -> str:
    """Italian label for a unit name (ours or Mealie's English one)."""
    if not name:
        return ""
    u = unit_of(name) or UNITS.get(MEALIE_UNIT.get(_fold(name), ""))
    if u is None:
        return name.strip()
    if qty is not None and qty > 1 and u.label in PLURAL:
        return PLURAL[u.label]
    return u.label


# ── quantities ───────────────────────────────────────────────────────────────

VULGAR = {"½": 0.5, "⅓": 1 / 3, "⅔": 2 / 3, "¼": 0.25, "¾": 0.75, "⅕": 0.2, "⅛": 0.125,
          "⅜": 0.375, "⅝": 0.625, "⅞": 0.875, "⅙": 1 / 6, "⅚": 5 / 6}
_NUM = r"(?:\d+(?:[.,]\d+)?(?:\s+\d+/\d+)?|\d+/\d+|[½⅓⅔¼¾⅕⅛⅜⅝⅞⅙⅚]|\d+\s*[½⅓⅔¼¾⅕⅛⅜⅝⅞⅙⅚])"
QTY_RX = re.compile(r"^\s*(" + _NUM + r")(?:\s*[-–]\s*(" + _NUM + r"))?\s*")


def parse_number(s: str) -> Optional[float]:
    """"1,5" → 1.5, "1 1/2" → 1.5, "½" → 0.5, "2½" → 2.5."""
    s = (s or "").strip()
    if not s:
        return None
    total = 0.0
    for ch, v in VULGAR.items():
        if ch in s:
            total += v
            s = s.replace(ch, " ")
    parts = s.split()
    try:
        for p in parts:
            if "/" in p:
                total += float(Fraction(p))
            else:
                total += float(p.replace(",", "."))
    except (ValueError, ZeroDivisionError):
        return None
    return total


@dataclass
class Line:
    qty: Optional[float]
    qty_max: Optional[float]
    unit: Optional[Unit]
    rest: str                 # the ingredient and its notes
    raw: str


_QB = re.compile(r"\b(q\.?\s?b\.?|quanto basta|a piacere|to taste|as needed)\b", re.I)


def parse_line(text: str) -> Line:
    """"200 g di farina 00" → (200, None, g, "farina 00"). Lines without a
    leading quantity (sale q.b.) keep qty None and are never scaled."""
    raw = (text or "").strip()
    m = QTY_RX.match(raw)
    if not m:
        return Line(None, None, None, raw, raw)
    qty = parse_number(m.group(1))
    qmax = parse_number(m.group(2)) if m.group(2) else None
    rest = raw[m.end():]
    unit = None
    # longest unit spelling first ("cucchiaio raso" → cucchiaio; "fl oz" before "oz")
    low = _fold(rest)
    for name in sorted(ALIASES, key=len, reverse=True):
        if low.startswith(name) and (len(low) == len(name) or not low[len(name)].isalpha()):
            unit = UNITS[ALIASES[name]]
            rest = rest[len(name):]
            break
    rest = re.sub(r"^\s*(?:(?:di|de|du|des|of)\s+|d['’]\s*)", "", rest.strip(), flags=re.I).strip()
    return Line(qty, qmax, unit, rest, raw)


def fmt_number(x: float, unit: Optional[Unit] = None) -> str:
    """Kitchen rounding: grams and millilitres as whole numbers above 10 (5 g
    steps above 100), spoons and cups in quarters, pieces in halves; Italian
    decimal comma."""
    if x is None:
        return ""
    if unit is not None and unit.key in ("g", "ml") and x >= 10:
        step = 5 if x >= 100 else 1
        x = round(x / step) * step
        return str(int(x))
    if unit is not None and unit.key in ("tsp", "tbsp", "cup"):
        x = round(x * 4) / 4
    elif unit is None or unit.kind == "count":
        x = round(x * 2) / 2 if x >= 1 else round(x * 4) / 4
    else:
        x = round(x, 2 if x < 10 else 1)
    if x == 0:
        return "un pizzico" if unit is None else "0"
    if abs(x - round(x)) < 1e-9:
        return str(int(round(x)))
    whole, frac = int(math.floor(x)), x - math.floor(x)
    nice = {0.25: "¼", 0.5: "½", 0.75: "¾"}
    for v, s in nice.items():
        if abs(frac - v) < 1e-6 and (unit is None or unit.key in ("tsp", "tbsp", "cup") or unit.kind == "count"):
            return f"{whole}{s}" if whole else s
    return f"{x:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def scale_line(text: str, factor: float) -> str:
    """One ingredient line multiplied by `factor` (q.b. lines unchanged)."""
    ln = parse_line(text)
    if ln.qty is None or _QB.search(ln.raw):
        return ln.raw
    q = ln.qty * factor
    out = fmt_number(q, ln.unit)
    if ln.qty_max is not None:
        out += "-" + fmt_number(ln.qty_max * factor, ln.unit)
    unit = ""
    if ln.unit is not None:
        unit = ln.unit.label
        if q > 1 and unit in PLURAL:
            unit = PLURAL[unit]
    return " ".join(x for x in (out, unit, ln.rest) if x)


# ── conversions ──────────────────────────────────────────────────────────────

# Density in g/ml for volume <-> mass, averaged from the usual kitchen tables
# (King Arthur, USDA, Cucchiaio d'Argento). Aliases in Italian, English, French.
DENSITY: List[Tuple[Tuple[str, ...], float]] = [
    (("farina", "flour", "farine", "semola", "semolina"), 0.53),
    (("zucchero a velo", "powdered sugar", "icing sugar", "sucre glace"), 0.50),
    (("zucchero di canna", "brown sugar", "cassonade", "sucre roux"), 0.83),
    (("zucchero", "sugar", "sucre"), 0.85),
    (("burro", "butter", "beurre"), 0.96),
    (("acqua", "water", "eau", "brodo", "stock", "broth", "bouillon", "vino", "wine", "vin"), 1.0),
    (("latte", "milk", "lait"), 1.03),
    (("panna", "cream", "creme", "crème"), 1.0),
    (("yogurt", "yaourt"), 1.03),
    (("olio", "oil", "huile"), 0.92),
    (("miele", "honey", "miel"), 1.42),
    (("sciroppo d'acero", "maple syrup", "sirop d'erable"), 1.32),
    (("riso", "rice", "riz"), 0.85),
    (("cacao", "cocoa", "cacao en poudre"), 0.42),
    (("amido", "fecola", "maizena", "cornstarch", "starch", "fecule"), 0.60),
    (("farina di mandorle", "almond flour", "poudre d'amande"), 0.40),
    (("parmigiano", "parmesan", "grana", "pecorino"), 0.40),
    (("pangrattato", "breadcrumbs", "chapelure"), 0.45),
    (("fiocchi d'avena", "avena", "oats", "rolled oats", "flocons d'avoine"), 0.36),
    (("sale fino", "sale", "salt", "sel"), 1.20),
    (("lievito", "baking powder", "levure"), 0.90),
]


def density_of(food: str) -> Optional[Tuple[str, float]]:
    f = _fold(food)
    if not f:
        return None
    for names, d in DENSITY:          # most specific first (list order)
        for n in names:
            if _fold(n) in f:
                return names[0], d
    return None


def convert(qty: float, src: str, dst: str, food: str = "") -> str:
    """Text answer for a conversion; raises ValueError when impossible."""
    s, d = _fold(src), _fold(dst)
    temps = {"c": "C", "°c": "C", "celsius": "C", "gradi": "C", "f": "F", "°f": "F",
             "fahrenheit": "F", "gas": "GAS", "gas mark": "GAS", "thermostat": "TH", "th": "TH"}
    if s in temps and d in temps:
        a, b = temps[s], temps[d]
        c = (qty if a == "C" else (qty - 32) * 5 / 9 if a == "F"
             else _gas_to_c(qty) if a == "GAS" else qty * 30)
        out = (c if b == "C" else c * 9 / 5 + 32 if b == "F"
               else _c_to_gas(c) if b == "GAS" else c / 30)
        sym = {"C": "°C", "F": "°F", "GAS": "(gas mark)", "TH": "(thermostat)"}
        return f"{fmt_number(qty)} {sym[a]} = {round(out) if b in ('C', 'F') else round(out, 1)} {sym[b]}"
    us, ud = unit_of(src), unit_of(dst)
    if us is None or ud is None:
        raise ValueError(f"unità non riconosciuta: {src if us is None else dst}")
    if us.kind == "count" or ud.kind == "count":
        raise ValueError("unità a pezzi (spicchio, mazzetto…): non convertibili in peso o volume")
    base = qty * us.factor
    note = ""
    if us.kind != ud.kind:
        den = density_of(food)
        if den is None:
            raise ValueError("da volume a peso serve l'ingrediente (es. farina, zucchero, burro)")
        name, rho = den
        base = base * rho if us.kind == "volume" else base / rho
        note = f" (densità di «{name}» ≈ {rho:g} g/ml, valore medio: pesare è sempre più preciso)"
    out = base / ud.factor
    return (f"{fmt_number(qty, us)} {unit_label(us.key, qty)} = "
            f"{fmt_number(out, ud)} {unit_label(ud.key, out)}{note}")


GAS = [(1, 140), (2, 150), (3, 170), (4, 180), (5, 190), (6, 200), (7, 220), (8, 230), (9, 240)]


def _gas_to_c(g: float) -> float:
    return min(GAS, key=lambda p: abs(p[0] - g))[1]


def _c_to_gas(c: float) -> float:
    return min(GAS, key=lambda p: abs(p[1] - c))[0]
