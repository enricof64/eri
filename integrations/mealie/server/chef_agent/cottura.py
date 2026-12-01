# SPDX-License-Identifier: AGPL-3.0-only
"""Calcolatore di cottura di ERI Chef: temperature al cuore, tempi, sicurezza.

Funzioni pure, nessuna rete: app.py le espone come `calcola_cottura`,
`tabella_cotture` e `converti_forno`, i test le chiamano direttamente.

Da dove vengono i numeri
- Temperature al cuore «da chef» (al sangue 50-52 °C, media al sangue 54-57,
  media 60-63…): le tabelle di riferimento comuni nella cucina professionale.
- Minimi di sicurezza: USDA-FSIS (pollame 74 °C, maiale e tagli interi 63 °C
  + 3 min di riposo, macinato 71 °C, pesce 63 °C).
- Pastorizzazione in sottovuoto: tempi di mantenimento ricavati dalle tabelle
  di letalità FSIS (pollame: 7 log di Salmonella; carne: 6,5 log, Appendix A),
  interpolati in scala logaritmica e arrotondati per eccesso.
- Tempi: un modello di conduzione del calore (soluzione in serie per lastra,
  cilindro e sfera con scambio convettivo in superficie), con diffusività e
  conducibilità medie della carne e coefficienti di scambio tarati per metodo
  (bagno d'acqua ≈ 95 W/m²K come nelle tabelle pubblicate di sous vide, forno
  statico ≈ 20, ventilato ≈ 30, friggitrice ad aria ≈ 40). Il tempo scala col
  QUADRATO dello spessore: per questo chiediamo lo spessore, non solo il peso.
  Le cotture lunghe (brasati, pulled pork, polpo), le uova e le verdure non
  dipendono dalla temperatura al cuore: lì usiamo tabelle empiriche.

Ogni tempo è un INTERVALLO, mai un numero finto-preciso: forni di casa che
sbagliano di 10-20 °C, forma del pezzo, grasso e osso spostano tutto. Chi
comanda è il termometro a sonda; il calcolo dice quando cominciare a guardarlo.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .kitchen import _fold

# ── fisica ───────────────────────────────────────────────────────────────────

K_CARNE = 0.48        # conducibilità, W/(m·K)
ALFA = 1.3e-7         # diffusività termica, m²/s (carne magra e pesce, valore medio)
RHO = 1.06            # densità, g/cm³

FRIGO, AMBIENTE = 5.0, 18.0     # °C al cuore alla partenza
# Coefficiente di scambio (W/m²K) e, per padella e griglia, la temperatura
# «efficace» dell'ambiente: girando spesso la carne scalda da due lati.
H = {"forno_statico": 20.0, "forno_ventilato": 30.0, "friggitrice_aria": 40.0,
     "sottovuoto": 95.0, "vapore": 250.0, "bollito": 400.0, "padella": 80.0, "griglia": 70.0}
TE_PADELLA, TE_GRIGLIA = 180.0, 180.0

_J0 = (2.404826, 5.520078, 8.653728, 11.791534)
_J1 = (0.0, 3.831706, 7.015587, 10.173468)


def _bessel(x: float, order: int) -> float:
    t = 1.0 if order == 0 else x / 2
    s, k = 0.0, 0
    while k < 60:
        s += t
        k += 1
        t *= -(x * x / 4) / (k * (k + order))
    return s


def _bisect(f, a: float, b: float, n: int = 80) -> float:
    fa = f(a)
    for _ in range(n):
        m = (a + b) / 2
        fm = f(m)
        if (fm > 0) == (fa > 0):
            a, fa = m, fm
        else:
            b = m
    return (a + b) / 2


def _terms(forma: str, bi: float) -> List[Tuple[float, float]]:
    """(coefficiente, autovalore) della serie per il CENTRO del pezzo."""
    out = []
    if forma == "lastra":
        for n in range(6):
            lam = _bisect(lambda x: x * math.tan(x) - bi, n * math.pi + 1e-9, n * math.pi + math.pi / 2 - 1e-9)
            out.append((4 * math.sin(lam) / (2 * lam + math.sin(2 * lam)), lam))
    elif forma == "cilindro":
        for n in range(4):
            lam = _bisect(lambda x: x * _bessel(x, 1) - bi * _bessel(x, 0), _J1[n] + 1e-9, _J0[n] - 1e-9)
            j0, j1 = _bessel(lam, 0), _bessel(lam, 1)
            out.append((2 * j1 / (lam * (j0 * j0 + j1 * j1)), lam))
    else:                                       # sfera
        for n in range(6):
            lam = _bisect(lambda x: 1 - x / math.tan(x) - bi, n * math.pi + 1e-9, (n + 1) * math.pi - 1e-9)
            out.append((4 * (math.sin(lam) - lam * math.cos(lam)) / (2 * lam - math.sin(2 * lam)), lam))
    return out


def minuti_al_cuore(forma: str, dim_cm: float, h: float, t_amb: float, t0: float, t_cuore: float) -> float:
    """Minuti perché il centro di un pezzo (lastra: spessore; cilindro e sfera:
    diametro, in cm) passi da t0 a t_cuore in un ambiente a t_amb."""
    if not t0 < t_cuore < t_amb:
        raise ValueError("serve partenza < cuore < temperatura di cottura")
    r = dim_cm / 200.0                            # semispessore o raggio, m
    terms = _terms(forma, h * r / K_CARNE)
    target = (t_amb - t_cuore) / (t_amb - t0)

    def theta(fo: float) -> float:
        return min(1.0, sum(c * math.exp(-lam * lam * fo) for c, lam in terms))
    fo = _bisect(lambda f: theta(f) - target, 1e-6, 80.0)
    return fo * r * r / ALFA / 60.0


# ── pastorizzazione (sottovuoto) ─────────────────────────────────────────────

# °C → minuti di mantenimento a cuore raggiunto (FSIS, arrotondati per eccesso).
PAST_POLLAME = [(57.8, 82.0), (60.0, 36.0), (62.8, 13.0), (65.6, 4.5), (68.3, 1.6), (71.1, 0.5), (73.9, 0.0)]
PAST_CARNE = [(54.4, 112.0), (55.6, 72.0), (57.2, 36.0), (58.9, 18.0), (60.0, 12.0), (61.1, 8.0),
              (62.8, 4.0), (65.0, 1.5), (68.3, 0.4), (69.4, 0.0)]


def pastorizzazione_min(tabella: Sequence[Tuple[float, float]], t: float) -> Optional[float]:
    """Minuti di mantenimento al cuore per pastorizzare a `t` °C; None sotto
    il primo valore della tabella (lì NON si pastorizza in tempi ragionevoli)."""
    if t < tabella[0][0]:
        return None
    for (ta, ma), (tb, mb) in zip(tabella, tabella[1:]):
        if ta <= t <= tb:
            if mb <= 0:
                return ma * (tb - t) / (tb - ta)
            frac = (t - ta) / (tb - ta)
            return math.exp(math.log(ma) + frac * (math.log(mb) - math.log(ma)))
    return 0.0


# ── alimenti ─────────────────────────────────────────────────────────────────

Livelli = Tuple[Tuple[str, float, float], ...]    # (nome, cuore finale min, max)

MANZO: Livelli = (("al sangue", 50, 52), ("media al sangue", 54, 57), ("media", 60, 63), ("ben cotta", 68, 72))
AGNELLO: Livelli = (("al sangue", 52, 55), ("rosa", 57, 60), ("media", 60, 63), ("ben cotta", 68, 72))
MAIALE: Livelli = (("rosa", 63, 65), ("media", 65, 68), ("ben cotta", 70, 74))
MACINATO: Livelli = (("cotta (sicura)", 71, 74),)
PETTO: Livelli = (("cotto (succoso)", 74, 76),)
COSCIA: Livelli = (("morbida", 80, 87),)
POLLO: Livelli = (("cotto", 74, 82),)
SALMONE: Livelli = (("traslucido (mi-cuit)", 42, 46), ("media", 48, 52), ("ben cotto", 58, 63))
TONNO: Livelli = (("scottato (crudo al cuore)", 35, 40), ("rosa", 45, 50), ("ben cotto", 60, 63))
PESCE: Livelli = (("cotto (si sfalda)", 55, 60), ("ben cotto", 60, 63))

ALIAS_LIVELLO = {
    "blu": "al sangue", "bleu": "al sangue", "rare": "al sangue", "sangue": "al sangue",
    "medium rare": "media al sangue", "media-al sangue": "media al sangue", "mediamente al sangue": "media al sangue",
    "medio al sangue": "media al sangue", "cottura media al sangue": "media al sangue",
    "medium": "media", "medio": "media", "a puntino": "media", "rosata": "rosa", "rosato": "rosa", "pink": "rosa",
    "well done": "ben cotta", "ben cotto": "ben cotta", "cotta": "ben cotta", "cotto": "ben cotta",
    "mi-cuit": "traslucido (mi-cuit)", "mi cuit": "traslucido (mi-cuit)", "traslucido": "traslucido (mi-cuit)",
    "scottato": "scottato (crudo al cuore)",
}

METODI = ("forno_statico", "forno_ventilato", "cottura_inversa", "padella", "griglia", "friggitrice_aria",
          "sottovuoto", "vapore", "bollito", "brasato")
ALIAS_METODO = {
    "forno": "forno_statico", "statico": "forno_statico", "forno statico": "forno_statico",
    "ventilato": "forno_ventilato", "forno ventilato": "forno_ventilato", "termoventilato": "forno_ventilato",
    "reverse sear": "cottura_inversa", "inversa": "cottura_inversa", "cottura inversa": "cottura_inversa",
    "padella": "padella", "piastra": "padella", "ghisa": "padella", "saltata": "padella",
    "griglia": "griglia", "brace": "griglia", "barbecue": "griglia", "bbq": "griglia", "grigliata": "griglia",
    "friggitrice": "friggitrice_aria", "friggitrice ad aria": "friggitrice_aria", "air fryer": "friggitrice_aria",
    "airfryer": "friggitrice_aria",
    "sottovuoto": "sottovuoto", "sous vide": "sottovuoto", "sous-vide": "sottovuoto", "roner": "sottovuoto",
    "bassa temperatura": "sottovuoto", "cbt": "sottovuoto",
    "vapore": "vapore", "al vapore": "vapore", "bollito": "bollito", "bollire": "bollito", "lesso": "bollito",
    "in acqua": "bollito", "affogato": "bollito", "in camicia": "bollito",
    "brasato": "brasato", "brasare": "brasato", "stufato": "brasato", "stracotto": "brasato",
    "cottura lunga": "brasato", "pulled": "brasato",
}


@dataclass(frozen=True)
class Alimento:
    chiave: str
    nome: str
    categoria: str                 # manzo|agnello|maiale|macinato|pollame|pesce
    alias: Tuple[str, ...]
    livelli: Livelli
    livello: str                   # quello predefinito
    forma: str                     # bistecca (lastra) | arrosto (cilindro) | intero (pollo, pesce)
    spessore: Tuple[float, float]  # cm tipici (bistecca: spessore; arrosto/intero: diametro)
    area_cm2: float = 0            # bistecca: superficie tipica, per stimare lo spessore dal peso
    rapporto: float = 2.0          # arrosto: lunghezza/diametro
    osso: bool = False
    metodi: Tuple[str, ...] = ()
    forno: float = 180.0           # forno statico predefinito
    riposo: Tuple[int, int] = (5, 10)
    minimo: float = 0.0            # cuore minimo SEMPRE (fuori dal sottovuoto), 0 = nessuno


ALIMENTI: List[Alimento] = [
    Alimento("t-bone", "T-bone / fiorentina", "manzo", ("t-bone", "t bone", "tbone", "fiorentina", "porterhouse",
             "bistecca alla fiorentina"), MANZO, "media al sangue", "bistecca", (3.5, 6), 200, osso=True,
             metodi=("cottura_inversa", "griglia", "padella", "sottovuoto"), riposo=(3, 5)),
    Alimento("costata", "Costata (ribeye con osso)", "manzo", ("costata", "ribeye", "rib eye", "cote de boeuf",
             "côte de boeuf", "tomahawk"), MANZO, "media al sangue", "bistecca", (3, 6), 210, osso=True,
             metodi=("cottura_inversa", "griglia", "padella", "sottovuoto"), riposo=(3, 5)),
    Alimento("bistecca", "Bistecca senz'osso (controfiletto, entrecôte, tagliata)", "manzo",
             ("bistecca", "controfiletto", "entrecote", "entrecôte", "striploin", "sirloin", "tagliata",
              "picanha", "scamone", "bistecca di manzo", "lombata"), MANZO, "media al sangue", "bistecca",
             (2, 4), 150, metodi=("padella", "griglia", "cottura_inversa", "sottovuoto"), riposo=(3, 5)),
    Alimento("filetto", "Filetto di manzo (medaglione)", "manzo", ("filetto", "filetto di manzo", "medaglione",
             "tournedos", "filet mignon"), MANZO, "media al sangue", "bistecca", (3, 5), 45,
             metodi=("padella", "cottura_inversa", "griglia", "sottovuoto"), riposo=(3, 5)),
    Alimento("filetto intero", "Filetto di manzo intero (arrosto)", "manzo", ("filetto intero", "chateaubriand",
             "filetto alla wellington", "filetto in crosta"), MANZO, "media al sangue", "arrosto", (6, 10),
             rapporto=5, metodi=("forno_statico", "forno_ventilato", "sottovuoto"), forno=200, riposo=(10, 15)),
    Alimento("roast beef", "Roast beef (arrosto di manzo)", "manzo", ("roast beef", "roastbeef", "arrosto di manzo",
             "girello", "noce di manzo", "sottofesa"), MANZO, "media al sangue", "arrosto", (7, 12), rapporto=2,
             metodi=("forno_statico", "forno_ventilato", "sottovuoto"), forno=180, riposo=(10, 20)),
    Alimento("hamburger", "Hamburger / polpette (macinato)", "macinato", ("hamburger", "burger", "macinato",
             "polpette", "polpettone", "smash burger"), MACINATO, "cotta (sicura)", "bistecca", (1.5, 3), 110,
             metodi=("padella", "griglia", "forno_statico", "friggitrice_aria"), forno=200, riposo=(2, 3),
             minimo=71),
    Alimento("salsiccia", "Salsiccia", "macinato", ("salsiccia", "salsicce", "luganega", "würstel crudo"),
             MACINATO, "cotta (sicura)", "arrosto", (2.5, 3.5), rapporto=6,
             metodi=("padella", "griglia", "forno_statico", "friggitrice_aria"), forno=200, riposo=(2, 3),
             minimo=71),
    Alimento("lonza di maiale", "Lonza / arista di maiale", "maiale", ("lonza", "lonza di maiale", "arista",
             "carré di maiale", "carre di maiale", "arrosto di maiale", "pork loin"), MAIALE, "rosa", "arrosto",
             (6, 10), rapporto=3, metodi=("forno_statico", "forno_ventilato", "sottovuoto"), forno=180,
             riposo=(10, 15), minimo=63),
    Alimento("filetto di maiale", "Filetto di maiale", "maiale", ("filetto di maiale", "filettino di maiale",
             "pork tenderloin"), MAIALE, "rosa", "arrosto", (4, 6), rapporto=6,
             metodi=("forno_statico", "forno_ventilato", "padella", "sottovuoto", "friggitrice_aria"),
             forno=200, riposo=(5, 10), minimo=63),
    Alimento("braciola di maiale", "Braciola / costoletta di maiale", "maiale", ("braciola", "braciola di maiale",
             "costoletta di maiale", "bistecca di maiale", "pork chop", "nodino"), MAIALE, "rosa", "bistecca",
             (2, 4), 110, osso=True, metodi=("padella", "griglia", "cottura_inversa", "sottovuoto",
                                             "friggitrice_aria"), riposo=(3, 5), minimo=63),
    Alimento("petto di pollo", "Petto di pollo", "pollame", ("petto di pollo", "petti di pollo", "chicken breast",
             "fesa di pollo", "filetti di pollo", "filetto di pollo", "bistecca di pollo", "fettine di pollo",
             "hamburger di pollo", "burger di pollo", "polpette di pollo", "straccetti di pollo"), PETTO, "cotto (succoso)", "bistecca", (2, 4), 75,
             metodi=("forno_statico", "forno_ventilato", "padella", "griglia", "friggitrice_aria", "sottovuoto",
                     "vapore", "bollito"), forno=200, riposo=(3, 5), minimo=74),
    Alimento("coscia di pollo", "Coscia / sovracoscia di pollo", "pollame", ("coscia di pollo", "cosce di pollo",
             "sovracoscia", "sovracosce", "fusello", "fuselli", "chicken thigh", "coscia"), COSCIA, "morbida",
             "bistecca", (3, 5), 90, osso=True, metodi=("forno_statico", "forno_ventilato", "friggitrice_aria",
                                                      "griglia", "padella", "sottovuoto"), forno=200,
             riposo=(5, 5), minimo=74),
    Alimento("pollo intero", "Pollo intero", "pollame", ("pollo intero", "pollo arrosto", "pollo", "galletto",
             "pollastro", "whole chicken", "faraona"), POLLO, "cotto", "intero", (6, 10), osso=True,
             metodi=("forno_statico", "forno_ventilato", "friggitrice_aria"), forno=200, riposo=(10, 20),
             minimo=74),
    Alimento("tacchino", "Fesa / petto di tacchino (arrosto)", "pollame", ("fesa di tacchino", "petto di tacchino",
             "tacchino", "arrosto di tacchino"), PETTO, "cotto (succoso)", "arrosto", (7, 11), rapporto=2.5,
             metodi=("forno_statico", "forno_ventilato", "sottovuoto"), forno=170, riposo=(10, 15), minimo=74),
    Alimento("agnello cosciotto", "Cosciotto d'agnello", "agnello", ("cosciotto", "agnello cosciotto",
             "cosciotto d'agnello", "cosciotto di agnello", "coscia d'agnello", "leg of lamb"), AGNELLO, "rosa",
             "arrosto", (8, 12), rapporto=2, osso=True, metodi=("forno_statico", "forno_ventilato", "sottovuoto"),
             forno=180, riposo=(15, 20)),
    Alimento("costolette d'agnello", "Costolette / carré d'agnello", "agnello", ("costolette d'agnello",
             "costolette di agnello", "scottadito", "carré d'agnello", "carre d'agnello", "carré di agnello",
             "agnello"), AGNELLO, "rosa", "bistecca", (1.5, 5), 40, osso=True,
             metodi=("padella", "griglia", "cottura_inversa", "forno_statico", "sottovuoto"), forno=200,
             riposo=(3, 5)),
    Alimento("salmone", "Salmone (filetto / trancio)", "pesce", ("salmone", "salmone filetto", "filetto di salmone",
             "trancio di salmone", "salmon"), SALMONE, "media", "bistecca", (2, 4), 55,
             metodi=("forno_statico", "forno_ventilato", "padella", "friggitrice_aria", "sottovuoto", "vapore"),
             forno=200, riposo=(2, 3)),
    Alimento("tonno", "Tonno (trancio)", "pesce", ("tonno", "trancio di tonno", "filetto di tonno", "tataki"), TONNO,
             "scottato (crudo al cuore)", "bistecca", (2, 4), 70, metodi=("padella", "griglia", "sottovuoto"),
             riposo=(1, 2)),
    Alimento("orata", "Orata / branzino interi", "pesce", ("orata", "orata intera", "branzino", "spigola",
             "branzino intero", "pesce intero", "dentice", "sarago", "ombrina"), PESCE, "cotto (si sfalda)",
             "bistecca", (2.5, 5), 110, osso=True, metodi=("forno_statico", "forno_ventilato", "griglia",
                                                          "vapore", "friggitrice_aria"), forno=200,
             riposo=(2, 3)),
    Alimento("filetto di pesce", "Filetto di pesce bianco (merluzzo, orata, branzino…)", "pesce",
             ("filetto di pesce", "filetti di pesce", "filetto di orata", "filetto di branzino", "filetto di merluzzo", "filetto di spigola",
              "filetto di nasello", "merluzzo",
              "nasello", "baccalà", "baccala", "pesce spada", "rombo", "halibut", "persico"), PESCE,
             "cotto (si sfalda)", "bistecca", (1, 3), 60,
             metodi=("forno_statico", "forno_ventilato", "padella", "vapore", "friggitrice_aria", "sottovuoto"),
             forno=200, riposo=(1, 2)),
]

# Cotture lunghe: la tenerezza (collagene → gelatina) conta più del cuore.
# (temperatura, ore base min/max per il primo kg, ore in più per kg min/max, segno di cottura)
LUNGHE: Dict[str, Dict[str, object]] = {
    "spalla di maiale": {
        "nome": "Spalla di maiale (pulled pork)", "categoria": "maiale",
        "alias": ("spalla di maiale", "spalla", "pulled pork", "coppa di maiale", "pork shoulder", "stinco",
                  "stinco di maiale"),
        "metodi": {"brasato": ("forno 120-135 °C, coperta o avvolta dopo 3 h", 3.0, 4.0, 1.5, 2.0,
                               "cuore 93-96 °C: l'osso esce pulito e la carne si sfilaccia"),
                   "sottovuoto": ("bagno a 74 °C", 18.0, 24.0, 0.0, 0.0,
                                  "si sfilaccia; poi rosola o caramella in forno caldo")},
        "riposo": (30, 60),
        "nota": "Lo «stallo» verso 65-75 °C (l'evaporazione raffredda la superficie) può durare 1-3 h: "
                "non alzare il forno, avvolgi in carta da macellaio o alluminio se serve.",
    },
    "costine": {
        "nome": "Costine di maiale (ribs)", "categoria": "maiale",
        "alias": ("costine", "costine di maiale", "ribs", "spare ribs", "puntine"),
        "metodi": {"brasato": ("forno 140-150 °C, avvolte in alluminio per 2/3 del tempo", 2.5, 3.5, 0.0, 0.5,
                               "l'osso ruota e la carne si stacca piegando il carré"),
                   "sottovuoto": ("bagno a 74 °C", 12.0, 18.0, 0.0, 0.0, "poi glassa in forno a 220 °C 10 min")},
        "riposo": (10, 15), "nota": "",
    },
    "brasato di manzo": {
        "nome": "Brasato / stracotto di manzo (guancia, cappello del prete, reale, spezzatino)",
        "categoria": "manzo",
        "alias": ("brasato", "brasato di manzo", "stracotto", "guancia", "guancia di manzo", "guanciale di manzo",
                  "cappello del prete", "reale", "spezzatino", "stufato", "ossobuco", "bollito misto", "lesso",
                  "manzo bollito", "short ribs", "punta di petto", "brisket"),
        "metodi": {"brasato": ("fornello a fuoco minimo o forno 150-160 °C, coperto, liquido a metà altezza",
                               2.5, 3.0, 0.5, 1.0, "una forchetta entra e esce senza resistenza"),
                   "bollito": ("acqua che sobbolle appena (non a bollore pieno)", 2.5, 3.0, 0.5, 0.75,
                               "la forchetta entra senza resistenza"),
                   "sottovuoto": ("bagno a 68 °C (oppure 80-85 °C per 8-12 h, più sfilacciato)", 24.0, 36.0,
                                  0.0, 0.0, "tenero ma ancora rosato e compatto")},
        "riposo": (10, 15), "nota": "Il giorno dopo è più buono: raffredda nel suo fondo, sgrassa, riscalda.",
    },
    "polpo": {
        "nome": "Polpo", "categoria": "pesce",
        "alias": ("polpo", "polipo", "piovra", "moscardini", "octopus"),
        "metodi": {"bollito": ("acqua a bollore leggero, tuffato 3 volte per arricciare i tentacoli", 0.6, 0.8,
                               0.35, 0.5, "una forchetta entra facilmente nella parte spessa del tentacolo; "
                                          "lascialo poi intiepidire 15-30 min nell'acqua"),
                   "sottovuoto": ("bagno a 77 °C (85 °C: 3-4 h, più morbido)", 5.0, 6.0, 0.0, 0.0,
                                  "tenero e compatto; poi griglia o padella rovente 1-2 min")},
        "riposo": (15, 30),
        "nota": "Congelato e scongelato è più tenero (il ghiaccio rompe le fibre): nessun bisogno di batterlo.",
    },
}

# Uova da frigo, taglia M (53-63 g), messe con un mestolo nell'acqua che bolle.
UOVA = {
    "alla coque": ("bollito", 3.0, 4.0, "albume appena rappreso, tuorlo liquido"),
    "barzotto": ("bollito", 5.5, 6.5, "albume sodo, tuorlo cremoso (mollet)"),
    "sodo": ("bollito", 8.0, 10.0, "tutto rappreso; oltre 11 min il tuorlo diventa verdastro"),
    "in camicia": ("bollito", 3.0, 4.0, "acqua a 85-90 °C (non bollente) con un filo d'aceto, uovo freschissimo"),
    "a bassa temperatura": ("sottovuoto", 45.0, 60.0, "bagno a 63-64 °C, nel guscio: tuorlo denso, albume tremolante"),
}
ALIAS_UOVA = {"coque": "alla coque", "bazzotto": "barzotto", "mollet": "barzotto", "morbido": "barzotto",
              "duro": "sodo", "sode": "sodo", "camicia": "in camicia", "poche": "in camicia",
              "pochè": "in camicia", "poached": "in camicia", "63": "a bassa temperatura",
              "64": "a bassa temperatura", "cbt": "a bassa temperatura", "sottovuoto": "a bassa temperatura",
              "sous vide": "a bassa temperatura", "bassa temperatura": "a bassa temperatura"}

# Verdure: (metodo, temperatura o mezzo, taglio, minuti min, max)
VERDURE: Dict[str, Tuple[Tuple[str, ...], List[Tuple[str, str, str, int, int]]]] = {
    "patate": (("patate", "patata", "patatine"), [
        ("forno_ventilato", "200-220 °C, un filo d'olio, girate a metà", "spicchi o cubi da 3 cm", 35, 45),
        ("friggitrice_aria", "190-200 °C, scuoti il cestello a metà", "spicchi o bastoncini da 1,5 cm", 18, 25),
        ("bollito", "partenza in acqua FREDDA salata, tempo dal bollore", "intere medie (150 g)", 25, 35),
        ("vapore", "vapore pieno", "cubi da 3 cm", 15, 20)]),
    "carote": (("carote", "carota"), [
        ("forno_ventilato", "200 °C", "bastoncini da 1,5 cm", 25, 35),
        ("vapore", "vapore pieno", "rondelle da 1 cm", 8, 12),
        ("bollito", "acqua bollente salata", "rondelle da 1 cm", 8, 12),
        ("padella", "coperte con un dito d'acqua, poi scoperte a glassare", "rondelle da 1 cm", 10, 15)]),
    "zucchine": (("zucchine", "zucchina"), [
        ("forno_ventilato", "200-220 °C", "rondelle o bastoncini da 1-1,5 cm", 15, 25),
        ("padella", "fuoco vivo, senza coperchio", "rondelle da 5 mm", 6, 10),
        ("griglia", "griglia rovente", "fette da 5 mm per il lungo", 4, 6),
        ("friggitrice_aria", "180-190 °C", "bastoncini da 1,5 cm", 10, 14),
        ("vapore", "vapore pieno", "rondelle da 1 cm", 5, 8)]),
    "broccoli": (("broccoli", "broccolo", "cavolfiore", "cimette", "romanesco"), [
        ("vapore", "vapore pieno", "cimette medie", 5, 8),
        ("bollito", "acqua bollente salata, poi in acqua e ghiaccio", "cimette medie", 4, 6),
        ("forno_ventilato", "200-220 °C", "cimette medie", 20, 30),
        ("friggitrice_aria", "190 °C", "cimette medie", 10, 14)]),
    "asparagi": (("asparagi", "asparago"), [
        ("vapore", "vapore pieno (punte in alto)", "interi medi", 5, 8),
        ("bollito", "in piedi, punte fuori dall'acqua", "interi medi", 6, 10),
        ("griglia", "griglia o piastra rovente", "interi medi", 5, 8),
        ("forno_ventilato", "200 °C", "interi medi", 12, 18)]),
    "peperoni": (("peperoni", "peperone"), [
        ("forno_ventilato", "220-240 °C, poi chiusi in un sacchetto 10 min per spellarli", "interi", 30, 40),
        ("griglia", "brace o fiamma viva, girandoli", "interi", 15, 25),
        ("padella", "fuoco medio, coperti per i primi 5 min", "a falde", 15, 20)]),
    "melanzane": (("melanzane", "melanzana"), [
        ("forno_ventilato", "200-220 °C", "fette da 1 cm", 20, 25),
        ("forno_statico", "200 °C, polpa incisa a rombi", "a metà per il lungo", 35, 45),
        ("griglia", "griglia rovente", "fette da 1 cm", 6, 8),
        ("friggitrice_aria", "190 °C", "cubi da 2 cm", 15, 20)]),
    "zucca": (("zucca", "butternut"), [
        ("forno_ventilato", "200 °C", "cubi da 2-3 cm o fette da 1,5 cm", 25, 35),
        ("vapore", "vapore pieno", "cubi da 2-3 cm", 10, 15),
        ("friggitrice_aria", "190 °C", "cubi da 2 cm", 15, 20)]),
    "fagiolini": (("fagiolini", "cornetti"), [
        ("bollito", "acqua bollente salata, poi in acqua e ghiaccio", "interi spuntati", 6, 10),
        ("vapore", "vapore pieno", "interi spuntati", 8, 12)]),
}


def _match(alias_map: Dict[str, str], text: str) -> Optional[str]:
    """La chiave il cui alias più LUNGO compare nel testo (come parola intera)."""
    f = " " + re.sub(r"[^a-z0-9']+", " ", _fold(text)) + " "
    best, best_len = None, 0
    for alias, key in alias_map.items():
        a = " " + re.sub(r"[^a-z0-9']+", " ", _fold(alias)).strip() + " "
        if a.strip() and a in f and len(a) > best_len:
            best, best_len = key, len(a)
    return best


def _food_aliases() -> Dict[str, str]:
    out: Dict[str, str] = {}
    for a in ALIMENTI:
        for x in a.alias + (a.chiave,):
            out[x] = "a:" + a.chiave
    for k, v in LUNGHE.items():
        for x in tuple(v["alias"]) + (k,):            # type: ignore[arg-type]
            out[x] = "l:" + k
    out.update({"uovo": "u:uova", "uova": "u:uova", "egg": "u:uova", "eggs": "u:uova"})
    for k, (al, _) in VERDURE.items():
        for x in al + (k,):
            out[x] = "v:" + k
    return out


def supportati() -> str:
    cat: Dict[str, List[str]] = {}
    for a in ALIMENTI:
        cat.setdefault(a.categoria, []).append(a.chiave)
    for k, v in LUNGHE.items():
        cat.setdefault(str(v["categoria"]), []).append(k)
    cat["uova"] = ["uova"]
    cat["verdure"] = list(VERDURE)
    return "; ".join(f"{c}: {', '.join(v)}" for c, v in cat.items())


def trova(alimento: str) -> Tuple[str, str]:
    """("a"|"l"|"u"|"v", chiave) oppure ValueError con l'elenco dei supportati."""
    hit = _match(_food_aliases(), alimento or "")
    if hit is None:
        raise ValueError(f"alimento non riconosciuto: «{alimento}». Supportati — {supportati()}. "
                         "Scegli il più vicino o usa temperatura_cuore con un taglio simile.")
    kind, key = hit.split(":", 1)
    return kind, key


def _alimento(key: str) -> Alimento:
    return next(a for a in ALIMENTI if a.chiave == key)


def metodo_di(text: str) -> Optional[str]:
    t = _fold(text).replace("_", " ").strip()
    if not t:
        return None
    if t.replace(" ", "_") in METODI:
        return t.replace(" ", "_")
    m = _match(ALIAS_METODO, t)
    if m is None:
        raise ValueError(f"metodo non riconosciuto: «{text}». Metodi: " + ", ".join(METODI))
    return m


# ── formattazione ────────────────────────────────────────────────────────────

def _r(x: float) -> int:
    """Arrotondamento da cucina: al minuto sotto i 20, ai 5 min sopra, ai 15 sopra le 4 h."""
    if x < 20:
        return max(1, int(round(x)))
    step = 15 if x >= 240 else 5
    return int(round(x / step) * step)


def fmt_min(m: float) -> str:
    m = int(m)
    if m < 90:
        return f"{m} min"
    h, mi = divmod(m, 60)
    return f"{h} h" + (f" {mi:02d}" if mi else "")


def fmt_range(a: float, b: float) -> str:
    a, b = _r(a), _r(b)
    if b <= a:
        b = a + (1 if a < 20 else 5)
    if a < 90 and b < 90:
        return f"{a}-{b} min"
    return f"{fmt_min(a)} – {fmt_min(b)}"


def _c(x: float) -> str:
    return f"{x:g}".replace(".", ",")


# ── il piano ─────────────────────────────────────────────────────────────────

@dataclass
class Piano:
    alimento: str
    metodo: str
    livello: str = ""
    cuore_finale: Optional[Tuple[float, float]] = None
    estrai_a: Optional[float] = None            # cuore a cui togliere dal calore
    temperatura: str = ""                       # forno/bagno/acqua
    tempo: Optional[Tuple[float, float]] = None  # minuti della fase principale
    tempo_testo: str = ""                       # al posto di fmt_range (uova: mezzi minuti)
    totale: Optional[Tuple[int, int]] = None    # minuti dall'inizio al piatto (riposo compreso)
    riposo: Optional[Tuple[int, int]] = None
    pastorizzazione: Optional[float] = None     # minuti di mantenimento in sottovuoto
    passi: List[str] = field(default_factory=list)
    sicurezza: List[str] = field(default_factory=list)
    avvisi: List[str] = field(default_factory=list)
    ipotesi: List[str] = field(default_factory=list)

    def testo(self) -> str:
        head = [f"# {self.alimento} — {self.metodo.replace('_', ' ')}" + (f", {self.livello}" if self.livello else "")]
        k = []
        if self.cuore_finale:
            a, b = self.cuore_finale
            k.append(f"cuore finale {_c(a)}-{_c(b)} °C" if a != b else f"cuore {_c(a)} °C")
        if self.estrai_a is not None:
            k.append(f"togli dal calore a {_c(self.estrai_a)} °C")
        if self.temperatura:
            k.append(self.temperatura)
        if self.tempo:
            k.append("cottura " + (self.tempo_testo or fmt_range(*self.tempo)))
        if self.riposo and self.riposo[1]:
            k.append("riposo " + (f"{self.riposo[0]} min" if self.riposo[0] == self.riposo[1]
                                  else f"{self.riposo[0]}-{self.riposo[1]} min"))
        if self.totale:
            k.append("in tavola in " + fmt_range(*self.totale))
        if k:
            head.append("In breve: " + " · ".join(k) + ".")
        out = head + ["## Passi"] + [f"{i}. {p}" for i, p in enumerate(self.passi, 1)]
        if self.avvisi:
            out += ["## Attenzione"] + [f"- {x}" for x in self.avvisi]
        if self.sicurezza:
            out += ["## Sicurezza"] + [f"- {x}" for x in self.sicurezza]
        if self.ipotesi:
            out += ["## Ipotesi del calcolo"] + [f"- {x}" for x in self.ipotesi]
        return "\n".join(out)


SONDA = ("Termometro a sonda: inseriscilo di lato nel punto più spesso, lontano da osso e grasso; "
         "i tempi dicono quando iniziare a misurare, la sonda dice quando togliere.")

SICUREZZA = {
    "manzo": "Tagli interi: i batteri stanno in superficie e la rosolatura li elimina, al sangue va bene per "
             "persone sane. Gravidanza, bambini piccoli, anziani, immunodepressi: almeno 63 °C (USDA-FSIS).",
    "agnello": "Tagli interi: come il manzo, superficie ben rosolata. Per persone fragili almeno 63 °C (USDA-FSIS).",
    "maiale": "Maiale: 63 °C al cuore + 3 min di riposo (USDA-FSIS, tagli interi): rosa è sicuro. "
              "Macinato e salsiccia: 71 °C.",
    "macinato": "Macinato: i batteri della superficie finiscono dentro, quindi 71 °C al cuore SEMPRE "
                "(USDA-FSIS), anche per l'hamburger «rosa».",
    "pollame": "Pollame: 74 °C al cuore (USDA-FSIS, istantaneo). Sotto i 74 °C è sicuro solo con il tempo "
               "di pastorizzazione del sottovuoto. Non lavare il pollo crudo: schizzi = contaminazione.",
    "pesce": "USDA indica 63 °C. Cotture più basse o crudo solo con pesce abbattuto (−20 °C per almeno 24 h, "
             "Reg. UE 853/2004, contro l'Anisakis) o acquistato già abbattuto; sconsigliato in gravidanza.",
}


def _livello(a_livelli: Livelli, richiesto: str, predefinito: str) -> Tuple[str, float, float]:
    names = {n: (n, lo, hi) for n, lo, hi in a_livelli}
    r = _fold(richiesto).replace("_", " ").strip()
    if not r:
        return names[predefinito]
    if r in names:
        return names[r]
    hit = _match({**{n: n for n in names}, **{k: v for k, v in ALIAS_LIVELLO.items() if v in names}}, r)
    if hit:
        return names[hit]
    raise ValueError(f"cottura «{richiesto}» non prevista per questo alimento: "
                     + ", ".join(names) + " (oppure indica temperatura_cuore)")


def _carryover(t_amb: float, target: float, dim_cm: float) -> float:
    """Quanto sale ancora il cuore durante il riposo: di più con pezzi grandi e calore forte."""
    return max(0.5, min(7.0, 0.5 + (t_amb - target) / 50.0 * min(dim_cm, 10.0) / 4.0))


def _dimensione(a: Alimento, peso_g: Optional[float], spessore_cm: Optional[float]) -> Tuple[float, str, bool]:
    """Dimensione caratteristica in cm (lastra: spessore; arrosto/intero: diametro), descrizione, stimata?"""
    lo, hi = a.spessore
    if spessore_cm:
        return float(spessore_cm), f"{'diametro' if a.forma != 'bistecca' else 'spessore'} {_c(spessore_cm)} cm (dato)", False
    if peso_g:
        kg = peso_g / 1000.0
        if a.forma == "bistecca":
            d = peso_g / (RHO * a.area_cm2)
            d = max(lo * 0.6, min(hi * 1.3, d))
            return round(d, 1), f"spessore stimato {_c(round(d, 1))} cm dal peso ({_c(peso_g)} g)", True
        if a.forma == "intero":                   # pollo intero: il peso È il dato giusto
            d = 8.0 * (kg / 1.5) ** (1 / 3)
            return round(d, 1), f"pezzo da {_c(peso_g)} g (diametro utile ≈ {_c(round(d, 1))} cm)", False
        d = 100 * (4 * kg / (a.rapporto * math.pi * RHO * 1000)) ** (1 / 3)
        return round(d, 1), f"diametro stimato {_c(round(d, 1))} cm dal peso ({_c(peso_g)} g)", True
    d = (lo + hi) / 2
    return d, f"{'spessore' if a.forma == 'bistecca' else 'diametro'} tipico {_c(d)} cm (né peso né spessore dati)", True


def _forma_fisica(a: Alimento) -> str:
    return "lastra" if a.forma == "bistecca" else "cilindro"


def _tempo(a: Alimento, dim: float, h: float, t_amb: float, t0: float, t_cuore: float,
           stimato: bool) -> Tuple[int, int]:
    base = minuti_al_cuore(_forma_fisica(a), dim, h, t_amb, t0, t_cuore)
    lo, hi = 0.85, 1.2
    if stimato:
        lo, hi = 0.8, 1.3
    if a.osso:
        hi += 0.1                                  # l'osso rallenta la zona vicina
    return _r(base * lo), _r(base * hi)


def _requisiti(metodo: str) -> List[Tuple[str, Tuple[str, ...], str]]:
    """(utensile, parole chiave, alternativa) che il metodo richiede."""
    return {
        "sottovuoto": [("roner (circolatore per bassa temperatura)",
                        ("roner", "sous vide", "sous-vide", "circolatore", "bassa temperatura", "cbt", "thermomix",
                         "bimby", "anova"), "cottura inversa in forno a 100-110 °C: risultato molto simile")],
        "friggitrice_aria": [("friggitrice ad aria", ("friggitrice", "air fryer", "airfryer", "air-fryer"),
                              "forno ventilato a temperatura 10-20 °C più alta, tempi +20-30%")],
        "cottura_inversa": [("forno", ("forno",), "padella con coperchio a fuoco basso, girando ogni minuto")],
        "forno_statico": [("forno", ("forno",), "friggitrice ad aria se il pezzo ci sta, −20 °C")],
        "forno_ventilato": [("forno", ("forno",), "friggitrice ad aria se il pezzo ci sta")],
        "vapore": [("vaporiera o cestello", ("vapor", "cestello", "varoma", "bimby", "thermomix"),
                    "un colino di metallo sopra una pentola con il coperchio")],
        "griglia": [("griglia / barbecue / piastra", ("griglia", "barbecue", "bbq", "brace", "piastra", "kamado"),
                     "padella in ghisa rovente")],
    }.get(metodo, [])


def _check_utensili(metodo: str, utensili: Optional[Sequence[str]], piano: Piano) -> None:
    if not utensili:
        return                                     # sconosciuti: non inventiamo mancanze
    have = " | ".join(_fold(u) for u in utensili)
    for nome, keys, alt in _requisiti(metodo):
        if not any(k in have for k in keys):
            piano.avvisi.append(f"Non risulta che tu abbia: {nome}. Alternativa: {alt}.")
    if not any(k in have for k in ("termometro", "sonda", "thermapen", "meater")):
        piano.avvisi.append("Non risulta un termometro a sonda fra i tuoi utensili: con questi tempi vai a "
                            "occhio, conviene comprarne uno (10-20 €).")


# ── calcolo principale ───────────────────────────────────────────────────────

def calcola(alimento: str, peso_g: Optional[float] = None, spessore_cm: Optional[float] = None,
            cottura: str = "", temperatura_cuore: Optional[float] = None, metodo: str = "",
            partenza: str = "frigo", temperatura_forno: Optional[float] = None,
            utensili: Optional[Sequence[str]] = None) -> Piano:
    """Il piano di cottura; ValueError con un messaggio leggibile se i dati non bastano."""
    if peso_g is not None and not 10 <= peso_g <= 15000:
        raise ValueError("peso_g fuori scala (10 g - 15 kg)")
    if spessore_cm is not None and not 0.3 <= spessore_cm <= 25:
        raise ValueError("spessore_cm fuori scala (0,3 - 25 cm)")
    p = _fold(partenza or "frigo")
    if "congel" in p or "surgel" in p:
        raise ValueError("partenza da congelato: scongela in frigo (24 h ogni 2-2,5 kg) e ricalcola con "
                         "partenza=frigo. Solo in sottovuoto si può partire da congelato: tempi circa +50%.")
    t0 = AMBIENTE if p.startswith(("amb", "temp")) else FRIGO
    kind, key = trova(alimento)
    met = metodo_di(metodo or "")
    if kind == "u":
        return _uova(cottura, met)
    if kind == "v":
        return _verdura(key, met)
    if kind == "l":
        return _lunga(key, met, peso_g)
    return _carne(_alimento(key), peso_g, spessore_cm, cottura, temperatura_cuore, met, t0,
                  temperatura_forno, utensili)


def _consigliato(a: Alimento, dim: float) -> str:
    if a.forma == "bistecca" and a.categoria in ("manzo", "agnello", "maiale") and dim >= 3.5 \
            and "cottura_inversa" in a.metodi:
        return "cottura_inversa"
    return a.metodi[0]


def _carne(a: Alimento, peso_g, spessore_cm, cottura, temperatura_cuore, met, t0, t_forno, utensili) -> Piano:
    dim, dim_txt, stimato = _dimensione(a, peso_g, spessore_cm)
    avvisi: List[str] = []
    scelto = met
    if met is None:
        met = _consigliato(a, dim)
    elif met in ("forno_statico", "forno_ventilato") and a.forma == "bistecca" \
            and a.categoria in ("manzo", "agnello") and "cottura_inversa" in a.metodi:
        # Una bistecca «al forno» da chef è la cottura inversa (reverse sear).
        avvisi.append("Per una bistecca il forno si usa in cottura inversa (reverse sear): forno basso fino "
                      "quasi al punto, poi rosolatura violenta. Cottura più uniforme, niente anello grigio.")
        met = "cottura_inversa" if met == "forno_statico" else "cottura_inversa_ventilato"
    if met not in a.metodi and met != "cottura_inversa_ventilato":
        raise ValueError(f"metodo «{met.replace('_', ' ')}» non previsto per {a.nome}: "
                         + ", ".join(m.replace('_', ' ') for m in a.metodi))
    if met == "padella" and a.forma == "bistecca" and dim >= 4.5 and a.categoria in ("manzo", "agnello", "maiale"):
        avvisi.append(f"Con {_c(dim)} cm in sola padella l'esterno si secca prima che il cuore arrivi: "
                      "meglio la cottura inversa (forno basso + padella).")

    # livello e cuore finale
    nome_l, lo, hi = _livello(a.livelli, cottura, a.livello)
    sicurezza = [SICUREZZA[a.categoria]]
    if temperatura_cuore is not None:
        lo = hi = float(temperatura_cuore)
        nome_l = f"cuore {_c(temperatura_cuore)} °C"
    if met != "sottovuoto" and a.minimo and lo < a.minimo:
        avvisi.append(f"Fuori dal sottovuoto {a.nome.lower()} va portato ad almeno {_c(a.minimo)} °C al cuore: "
                      f"alzo l'obiettivo. Per tenerlo più basso serve la pastorizzazione a tempo (metodo sottovuoto).")
        lo, hi = a.minimo, max(hi, a.minimo + 2)
    target = (lo + hi) / 2

    piano = Piano(alimento=a.nome, metodo=met.replace("_ventilato", "") if met.startswith("cottura_inversa") else met,
                  livello=nome_l, cuore_finale=(lo, hi), avvisi=avvisi, sicurezza=sicurezza)
    if scelto is None:
        piano.ipotesi.append(f"Metodo scelto per te: {piano.metodo.replace('_', ' ')} (il migliore per questo "
                             f"taglio e spessore). Altri: " + ", ".join(m.replace('_', ' ') for m in a.metodi
                                                                     if m != piano.metodo) + ".")
    piano.ipotesi.append(dim_txt + ("; misura lo spessore col righello per una stima più stretta" if stimato else ""))
    piano.ipotesi.append(f"partenza {_c(t0)} °C al cuore ({'frigo' if t0 == FRIGO else 'ambiente'})"
                         + ("; 30-60 min fuori dal frigo scaldano solo la superficie" if t0 == FRIGO else ""))
    if a.osso:
        piano.ipotesi.append("con osso: tempo massimo allungato del 10%")

    if met == "sottovuoto":
        _sottovuoto(a, piano, dim, t0, lo, hi, stimato, temperatura_cuore)
    elif met.startswith("cottura_inversa"):
        _inversa(a, piano, dim, t0, target, stimato, ventilato=met.endswith("ventilato"), t_forno=t_forno)
    elif met in ("padella", "griglia"):
        _fuoco(a, piano, met, dim, t0, target, stimato)
    else:
        _ambiente(a, piano, met, dim, t0, target, stimato, t_forno)

    if t0 == AMBIENTE:
        piano.sicurezza.append("Carne cruda fuori dal frigo al massimo 2 h (1 h se fa più di 32 °C).")
    if met != "sottovuoto":
        piano.passi.append(SONDA)
    piano.ipotesi.append("tempi da modello di conduzione del calore"
                         + ("; il tuo forno può sbagliare di 10-20 °C (un termometro da forno lo verifica)"
                            if "forno" in met or met.startswith("cottura_inversa") else ""))
    _check_utensili(met.replace("_ventilato", "") if met.startswith("cottura_inversa") else met, utensili, piano)
    return piano


def _inversa(a: Alimento, piano: Piano, dim: float, t0: float, target: float, stimato: bool,
             ventilato: bool, t_forno: Optional[float]) -> None:
    tf = float(t_forno) if t_forno else (110.0 if ventilato else 120.0)
    if not 80 <= tf <= 150:
        piano.avvisi.append(f"Cottura inversa: il forno va tenuto fra 95 e 135 °C; {_c(tf)} °C è fuori, uso 120.")
        tf = 120.0
    h = H["forno_ventilato" if ventilato else "forno_statico"]
    # La rosolatura finale aggiunge 3-5 °C e il riposo 1-2: si esce dal forno ~6 °C prima.
    pull = round(target - 6)
    if piano.cuore_finale and a.minimo:
        pull = max(pull, a.minimo - 3)
    t_in = _tempo(a, dim, h, tf, t0, pull, stimato)
    rest = (2, 5)
    sear = (2, 4)
    piano.estrai_a = pull
    piano.temperatura = f"forno {'ventilato' if ventilato else 'statico'} {_c(tf)} °C"
    piano.tempo = t_in
    piano.riposo = rest
    piano.totale = (t_in[0] + sear[0] + rest[0] + 10, t_in[1] + sear[1] + rest[1] + 15)
    piano.passi += [
        "Asciuga bene la carne e sala in anticipo (ideale: la sera prima, in frigo scoperta su una griglia).",
        f"Forno {'ventilato' if ventilato else 'statico'} a {_c(tf)} °C (va bene 110-125), carne su una griglia "
        f"sopra la leccarda, sonda al cuore.",
        f"Togli dal forno a {_c(pull)} °C al cuore: circa {fmt_range(*t_in)}. Inizia a controllare a "
        f"{fmt_min(_r(t_in[0] * 0.8))}.",
        "Padella di ghisa o ferro rovente (fumante) con un filo d'olio di semi: 45-60 s per lato, poi i bordi "
        "(grasso e osso) in piedi. Ultimo minuto: burro, aglio in camicia, timo, arrosa.",
        f"Riposo breve {rest[0]}-{rest[1]} min (il forno basso ha già fatto riposare le fibre), poi taglia contro "
        f"fibra; sale in fiocchi.",
    ]
    if a.osso:
        piano.passi[-1] = piano.passi[-1].replace("poi taglia", "stacca la carne dall'osso e taglia")


def _fuoco(a: Alimento, piano: Piano, met: str, dim: float, t0: float, target: float, stimato: bool) -> None:
    te = TE_PADELLA if met == "padella" else TE_GRIGLIA
    carry = _carryover(160, target, dim)
    pull = round(target - carry) if not a.minimo else max(a.minimo, round(target - carry))
    if a.categoria == "pesce":
        pull = round(target - 1)
    t = _tempo(a, dim, H[met], te, t0, pull, stimato)
    piano.estrai_a = pull
    piano.tempo = t
    piano.riposo = a.riposo
    piano.totale = (t[0] + a.riposo[0] + 5, t[1] + a.riposo[1] + 10)
    piano.temperatura = "padella rovente, poi fuoco medio-alto" if met == "padella" else "brace viva + zona indiretta"
    if a.categoria == "pesce":
        fuoco = ("Padella antiaderente o di ferro, fuoco medio-alto, un filo d'olio" if met == "padella"
                 else "Griglia pulita, unta e ben calda")
        piano.passi += [
            "Asciuga bene il pesce; sala all'ultimo momento.",
            f"{fuoco}: parti dalla pelle per 2/3 del tempo senza toccarlo, poi giralo.",
            f"Togli a {_c(pull)} °C al cuore: circa {fmt_range(*t)} in tutto.",
        ]
        return
    flip = "girando ogni 30-60 s (cottura più uniforme)" if a.forma == "bistecca" and a.categoria != "pollame" \
        else "girando a metà"
    piano.passi += [
        "Asciuga la carne, sala (o 1 h prima, o all'ultimo momento: non a metà).",
        ("Padella di ghisa o ferro molto calda con un filo d'olio di semi" if met == "padella" else
         "Griglia con zona diretta (brace viva) e zona indiretta (senza brace)") + f", {flip}.",
        f"Togli a {_c(pull)} °C al cuore: circa {fmt_range(*t)} in tutto"
        + ("; se fuori è già scura e dentro manca molto, sposta in zona indiretta / abbassa il fuoco." if dim >= 3 else "."),
        f"Riposo {a.riposo[0]}-{a.riposo[1]} min su una griglia (non sul tagliere: bagna la crosta)."
        + (f" Salirà ancora di circa {_c(round(carry))} °C." if not a.minimo else ""),
    ]


def _ambiente(a: Alimento, piano: Piano, met: str, dim: float, t0: float, target: float, stimato: bool,
              t_forno: Optional[float]) -> None:
    """Forno statico/ventilato, friggitrice ad aria, vapore, acqua."""
    if met in ("vapore", "bollito"):
        te = 100.0 if met == "vapore" else 90.0
        lab = "vapore pieno" if met == "vapore" else "acqua a 85-90 °C (sobbollire, mai bollore pieno)"
    else:
        base = a.forno
        if met == "forno_ventilato":
            base -= 20
        elif met == "friggitrice_aria":
            base = min(200.0, base - 10)
        te = float(t_forno) if t_forno else base
        if not 60 < te <= 280:
            raise ValueError("temperatura_forno fuori scala (60-280 °C)")
        lab = {"forno_statico": "forno statico", "forno_ventilato": "forno ventilato",
               "friggitrice_aria": "friggitrice ad aria"}[met] + f" {_c(te)} °C"
    if target >= te - 3:
        raise ValueError(f"con {_c(te)} °C il cuore non arriva a {_c(target)} °C: alza la temperatura")
    carry = 0.5 if met in ("vapore", "bollito") else _carryover(te, target, dim)
    if a.categoria == "pesce":
        carry = min(carry, 2.0)
    pull = round(target - carry)
    if a.minimo and pull < a.minimo:
        pull = a.minimo
        piano.cuore_finale = (round(pull + max(0.0, carry - 1)), round(pull + carry + 1))
    t = _tempo(a, dim, H[met], te, t0, pull, stimato)
    piano.estrai_a = pull
    piano.temperatura = lab
    piano.tempo = t
    piano.riposo = a.riposo
    piano.totale = (t[0] + a.riposo[0] + 10, t[1] + a.riposo[1] + 15)
    steps: List[str] = []
    if met.startswith("forno") or met == "friggitrice_aria":
        steps.append(f"Preriscalda {'il forno' if met.startswith('forno') else 'la friggitrice 3-5 min'} a {_c(te)} °C"
                     + (", griglia a metà altezza." if met.startswith("forno") else "; un solo strato, non affollare."))
        if a.categoria in ("manzo", "agnello", "maiale") and a.forma == "arrosto":
            steps.append("Rosola prima il pezzo in padella su tutti i lati (6-8 min), per crosta e sapore.")
        if a.forma == "intero" and a.categoria == "pollame":
            steps.append("Asciuga bene la pelle (meglio: una notte scoperto in frigo), sala, legane le cosce; "
                         "petto in alto.")
    else:
        steps.append("Porta l'acqua a bollore e metti il pezzo nel cestello, coperchio chiuso." if met == "vapore"
                     else "Porta il liquido (brodo o acqua salata e aromi) a 85-90 °C e immergi il pezzo.")
    where = " nel punto più spesso della coscia, senza toccare l'osso (e controlla anche il petto)" \
        if a.forma == "intero" and a.categoria == "pollame" else ""
    if a.chiave == "orata":
        where = " dietro la testa, nella parte più spessa del dorso"
    steps.append(f"Togli a {_c(pull)} °C al cuore{where}: circa {fmt_range(*t)}. Inizia a controllare a "
                 f"{fmt_min(_r(t[0] * 0.8))}." + (" Gira a metà." if met == "friggitrice_aria" else ""))
    if a.riposo[1]:
        steps.append(f"Riposo {a.riposo[0]}-{a.riposo[1]} min coperto lento con alluminio"
                     + (f": il cuore sale ancora di circa {_c(round(carry))} °C." if carry >= 1.5 else "."))
    piano.passi += steps


def _bagno(a: Alimento, lo: float, hi: float) -> float:
    """Bagno predefinito: il cuore finale voluto; per il pollame 60 °C (petto) o 74 °C (coscia)."""
    if a.categoria != "pollame":
        return (lo + hi) / 2
    return 74.0 if a.chiave == "coscia di pollo" else 60.0


def _sottovuoto(a: Alimento, piano: Piano, dim: float, t0: float, lo: float, hi: float, stimato: bool,
                t_richiesta: Optional[float]) -> None:
    bath = round(t_richiesta if t_richiesta is not None else _bagno(a, lo, hi), 1)
    if a.categoria == "pollame" and bath < 58:
        piano.avvisi.append("Pollame in sottovuoto sotto i 58 °C non si pastorizza in tempi sicuri: uso 58 °C.")
        bath = 58.0
    piano.cuore_finale = (bath, bath)
    base = minuti_al_cuore("lastra" if a.forma == "bistecca" else "cilindro", dim, H["sottovuoto"], bath + 0.0001,
                           t0, bath - 0.5)
    k_lo, k_hi = (0.9, 1.2) if not stimato else (0.8, 1.35)
    heat = (_r(base * k_lo), _r(base * k_hi))
    piano.temperatura = f"bagno a {_c(bath)} °C"
    piano.estrai_a = None
    tab = PAST_POLLAME if a.categoria == "pollame" else PAST_CARNE
    past = pastorizzazione_min(tab, bath)
    hold = (0.0, 0.0)
    if past is not None and a.categoria in ("pollame", "maiale") and past > 0:
        hold = (math.ceil(past), math.ceil(past))
        piano.pastorizzazione = math.ceil(past)
    if a.categoria == "pesce":
        maxw = 30 if bath < 50 else 45
        window = f"dopo il riscaldamento al massimo {maxw} min in più (il pesce si sfalda)"
    elif a.chiave == "coscia di pollo":
        window = "per una coscia morbida resta 3-4 h in tutto; poi pelle croccante in padella o forno a 240 °C"
    elif a.categoria == "pollame":
        window = "dopo la pastorizzazione puoi tenerlo fino a 2-3 h in più senza danni"
    else:
        window = ("puoi lasciarlo nel bagno fino a 3-4 h dopo che il cuore è in temperatura "
                  "(oltre, la consistenza diventa pastosa)")
    if bath < 54.5:
        window = "NON superare 4 h in tutto, riscaldamento compreso: sotto i 54,5 °C i batteri non muoiono"
    piano.tempo = (heat[0] + int(hold[0]), heat[1] + int(hold[1]))
    piano.riposo = (0, 0)
    piano.totale = (piano.tempo[0] + 20, piano.tempo[1] + 30)
    piano.passi += [
        f"Porta il bagno a {_c(bath)} °C. Sala, sigilla sottovuoto (o sacchetto zip col metodo dell'immersione).",
        f"Il cuore arriva a {_c(bath)} °C in circa {fmt_range(*heat)} (da {'frigo' if t0 == FRIGO else 'ambiente'})."
        + (f" Poi mantieni {hold[0]:g} min per la pastorizzazione." if hold[1] else ""),
        f"Finestra: {window}.",
        "Asciuga con carta e rosola fortissimo 45-60 s per lato (padella fumante, cannello o brace): nessun riposo "
        "necessario." if a.categoria != "pesce" else "Pelle in padella rovente 1-2 min, oppure servi così con un filo d'olio.",
    ]
    if past is not None and hold[1]:
        piano.sicurezza.append(f"Pastorizzazione a {_c(bath)} °C: {hold[0]:g} min con il cuore già a temperatura "
                               f"(tabelle di letalità USDA-FSIS, {'7 log Salmonella' if tab is PAST_POLLAME else '6,5 log'}).")
    elif a.categoria in ("manzo", "agnello") and bath < 54.5:
        piano.sicurezza.append("Sotto 54,5 °C la carne non si pastorizza: va bene per tagli interi e persone sane, "
                               "consumala subito.")
    elif past is not None and past > 0 and a.categoria in ("manzo", "agnello"):
        piano.sicurezza.append(f"Per persone fragili: dopo il riscaldamento mantieni {math.ceil(past)} min a "
                               f"{_c(bath)} °C per pastorizzare (USDA-FSIS, 6,5 log).")
    piano.ipotesi.append("bagno ben circolato (roner), sacchetto senz'aria; tempi a 0,5 °C dal bagno")


# ── cotture a tabella ────────────────────────────────────────────────────────

def _lunga(key: str, met: Optional[str], peso_g: Optional[float]) -> Piano:
    d = LUNGHE[key]
    metodi: Dict[str, tuple] = d["metodi"]          # type: ignore[assignment]
    if met in ("forno_statico", "forno_ventilato") and "brasato" in metodi:
        met = "brasato"
    if met is None:
        met = next(iter(metodi))
    if met not in metodi:
        raise ValueError(f"metodo «{met.replace('_', ' ')}» non previsto per {d['nome']}: "
                         + ", ".join(m.replace('_', ' ') for m in metodi))
    how, a0, a1, k0, k1, segno = metodi[met]
    kg = (peso_g or 1000) / 1000.0
    extra = max(0.0, kg - 1.0)
    t = (_r((a0 + k0 * extra) * 60), _r((a1 + k1 * extra) * 60))
    rest = d["riposo"]                               # type: ignore[assignment]
    piano = Piano(alimento=str(d["nome"]), metodo=met, temperatura=how, tempo=t, riposo=rest,   # type: ignore[arg-type]
                  totale=(t[0] + rest[0], t[1] + rest[1]))                                   # type: ignore[index]
    piano.passi += [f"Cuoci: {how}.", f"Tempo indicativo {fmt_range(*t)} per {_c(round(kg, 2))} kg.",
                    f"Pronto quando: {segno}. Qui conta la tenerezza, non i minuti."]
    if d["nota"]:
        piano.passi.append(str(d["nota"]))
    if str(d["categoria"]) in SICUREZZA:
        piano.sicurezza.append(SICUREZZA[str(d["categoria"])] if d["categoria"] != "pesce"
                               else "Polpo: cotto a lungo, nessun problema di Anisakis.")
    piano.ipotesi.append("cottura lunga: tempi empirici di cucina (il collagene si scioglie col tempo, sopra 70 °C)"
                         + ("" if peso_g else "; peso non dato, considerato 1 kg"))
    return piano


def _uova(cottura: str, met: Optional[str]) -> Piano:
    c = _fold(cottura)
    key = c if c in UOVA else next((v for k, v in ALIAS_UOVA.items() if k in c), None)
    if key is None and met == "sottovuoto":
        key = "a bassa temperatura"
    if key is None:
        if c:
            raise ValueError("cottura delle uova: " + ", ".join(UOVA))
        key = "barzotto"
    m, a, b, desc = UOVA[key]
    piano = Piano(alimento="Uova", metodo=m, livello=key, tempo=(a, b),
                  tempo_testo=f"{_c(a)}-{_c(b)} min" if m == "bollito" else fmt_range(a, b))
    if m == "sottovuoto":
        piano.temperatura = "bagno a 63-64 °C"
        piano.passi += ["Bagno a 63-64 °C, uova nel guscio direttamente in acqua.",
                        f"{fmt_range(a, b)}; poi rompile in una ciotolina e scola l'albume più liquido."]
    else:
        piano.temperatura = "acqua a 85-90 °C" if key == "in camicia" else "acqua a bollore"
        piano.passi += [f"{desc[0].upper() + desc[1:]}." if key == "in camicia" else
                        "Uova dal frigo, calate con un mestolo nell'acqua che bolle (non partenza a freddo).",
                        f"Cuoci {_c(a)}-{_c(b)} min: {desc}.",
                        "Taglia L (oltre 63 g): +30-60 s; dall'ambiente: −30 s."
                        + (" Poi in acqua e ghiaccio 2 min (si sgusciano meglio)." if key != "in camicia" else "")]
    piano.sicurezza.append("Tuorlo liquido = rischio Salmonella per gravidanza, bambini piccoli, anziani: per loro "
                           "uova pastorizzate o tuorlo rappreso.")
    return piano


def _verdura(key: str, met: Optional[str]) -> Piano:
    _, rows = VERDURE[key]
    if met == "forno_statico" and not any(r[0] == met for r in rows):
        met = "forno_ventilato"
    pick = [r for r in rows if r[0] == met] if met else rows[:1]
    if not pick:
        raise ValueError(f"per {key} conosco: " + ", ".join(r[0].replace('_', ' ') for r in rows))
    m, how, taglio, a, b = pick[0]
    piano = Piano(alimento=key.capitalize(), metodo=m, temperatura=how, tempo=(a, b))
    piano.passi += [f"Taglio: {taglio} (pezzi uguali = cottura uniforme).", f"{how[0].upper() + how[1:]}.",
                    f"{fmt_range(a, b)}: è pronta quando la punta di un coltello entra senza resistenza "
                    f"(al dente: togli al tempo minimo)."]
    if m in ("forno_statico", "forno_ventilato", "friggitrice_aria"):
        piano.passi.append("Un solo strato, ben distanziati: ammassati cuociono al vapore e non dorano.")
    altri = [r[0].replace('_', ' ') for r in rows if r[0] != m]
    if altri:
        piano.ipotesi.append("Altri metodi: " + ", ".join(altri) + ".")
    return piano


# ── tabella di riferimento ───────────────────────────────────────────────────

SPESSORI_SV = (1.0, 2.0, 3.0, 4.0, 5.0)
DIAMETRI_SV = (4.0, 6.0, 8.0, 10.0)


def tabella(alimento: str = "") -> str:
    """Testo: livelli → cuore, minimi di sicurezza, tempi di sottovuoto per spessore."""
    if not (alimento or "").strip():
        return "Alimenti supportati — " + supportati()
    kind, key = trova(alimento)
    if kind == "u":
        return "Uova (taglia M, dal frigo):\n" + "\n".join(
            f"- {k}: {_c(a)}-{_c(b)} min, {m.replace('_', ' ')} — {d}" for k, (m, a, b, d) in UOVA.items())
    if kind == "v":
        _, rows = VERDURE[key]
        return f"{key.capitalize()}:\n" + "\n".join(
            f"- {m.replace('_', ' ')}: {t}, {how} — {fmt_range(a, b)}" for m, how, t, a, b in rows)
    if kind == "l":
        d = LUNGHE[key]
        out = [f"{d['nome']} (cottura lunga: conta la tenerezza):"]
        for m, (how, a0, a1, k0, k1, segno) in d["metodi"].items():   # type: ignore[union-attr]
            per = f", +{_c(k0)}-{_c(k1)} h per kg in più" if k1 else ""
            out.append(f"- {m}: {how}; {_c(a0)}-{_c(a1)} h per 1 kg{per}. Pronto quando {segno}.")
        return "\n".join(out)
    a = _alimento(key)
    out = [f"{a.nome} — cuore FINALE (dopo il riposo):"]
    for n, lo, hi in a.livelli:
        out.append(f"- {n}: {_c(lo)}-{_c(hi)} °C" + (" (predefinita)" if n == a.livello else ""))
    out.append("Togli dal calore 2-6 °C prima (di più per pezzi grandi e forno caldo; 0 in sottovuoto)"
               + (f", ma mai sotto {_c(a.minimo)} °C fuori dal sottovuoto." if a.minimo else "."))
    out.append("Sicurezza: " + SICUREZZA[a.categoria])
    if "sottovuoto" in a.metodi:
        lv = [x for x in a.livelli if x[0] == a.livello][0]
        bath = _bagno(a, lv[1], lv[2])
        forma = "lastra" if a.forma == "bistecca" else "cilindro"
        lab = "spessore" if forma == "lastra" else "diametro"
        row = []
        for s in (SPESSORI_SV if forma == "lastra" else DIAMETRI_SV):
            t = minuti_al_cuore(forma, s, H["sottovuoto"], bath + 0.0001, FRIGO, bath - 0.5)
            row.append(f"{_c(s)} cm → {fmt_range(t * 0.9, t * 1.2)}")
        out.append(f"Sottovuoto a {_c(bath)} °C, dal frigo al cuore ({lab}): " + "; ".join(row) + ".")
        tab = PAST_POLLAME if a.categoria == "pollame" else PAST_CARNE
        temps = (58, 60, 62, 64, 66) if a.categoria == "pollame" else (55, 57, 60, 63)
        out.append("Pastorizzazione (minuti DOPO che il cuore è in temperatura, USDA-FSIS): "
                   + ", ".join(f"{t} °C {math.ceil(pastorizzazione_min(tab, t) or 0)} min" for t in temps)
                   + (" — obbligatoria per il pollame sotto 74 °C." if a.categoria == "pollame"
                      else " — consigliata per maiale e persone fragili; tagli interi di manzo sani: facoltativa."))
    return "\n".join(out)


# ── conversione forno ↔ ventilato ↔ friggitrice ──────────────────────────────

def converti_forno(temperatura: float, tempo_min: Optional[float], da: str, a: str) -> str:
    """Regole pratiche: ventilato ≈ statico −20 °C; friggitrice ad aria ≈ statico −20/−30 °C e tempi −20-30%."""
    def kind(s: str) -> str:
        f = _fold(s)
        if "frigg" in f or "air" in f:
            return "friggitrice"
        if "vent" in f or "fan" in f or "conve" in f:
            return "ventilato"
        if "stat" in f or f in ("forno", "tradizionale", "conventional"):
            return "statico"
        raise ValueError(f"tipo di forno non riconosciuto: «{s}» (statico, ventilato, friggitrice)")
    src, dst = kind(da), kind(a)
    to_static = {"statico": 0, "ventilato": 20, "friggitrice": 25}
    t_static = temperatura + to_static[src]
    t = t_static - to_static[dst]
    t = round(t / 5) * 5
    out = f"{_c(temperatura)} °C {src} ≈ {_c(t)} °C {dst}"
    if tempo_min:
        k = {"statico": 1.0, "ventilato": 0.9, "friggitrice": 0.75}
        f = k[dst] / k[src]
        lo, hi = tempo_min * f * 0.9, tempo_min * f * 1.1
        out += f"; {_c(tempo_min)} min → circa {fmt_range(lo, hi)}"
    if dst == "friggitrice":
        out += ". Friggitrice: un solo strato, gira o scuoti a metà, controlla 5 min prima"
    if t > 250 or t < 50:
        out += f". Attenzione: {_c(t)} °C è fuori dalla scala di molti apparecchi"
    return out + ". (Regola pratica: ogni apparecchio ha i suoi gradi, la prima volta controlla prima.)"
