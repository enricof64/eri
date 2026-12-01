"""Lab results: analyte catalog, unit normalisation, flags and trends.

The model reads the report (photo or PDF) and passes each line as it is
written (name, value, unit, the lab's reference range). Here we:
- recognise the analyte from its Italian/French/English names and
  abbreviations (Hb, GOT/AST/ASAT, PCR/CRP…);
- convert the value to ONE canonical unit per analyte, so that results from
  different labs (mg/dL in Italy, mmol/L or g/L in France) form one series;
- flag it against the LAB'S OWN range when given (always preferred), else
  against an indicative adult range from this catalog, marked as such.

Indicative ranges are typical adult values (sources: MedlinePlus lab test
pages, NIH ODS fact sheets, ESC/EAS 2019 lipid guidelines, KDIGO, Endocrine
Society): they vary by lab, method, age and sex, and the tool says so. They
are our own summary — no copyrighted table is reproduced.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# conversion to the canonical unit: factor (canonical = x * f) or (a, b) affine
Conv = Any


@dataclass
class Analita:
    key: str
    nome: str
    unita: str
    alias: List[str]
    conv: Dict[str, Conv] = field(default_factory=dict)
    rif: Optional[Tuple[Optional[float], Optional[float]]] = None
    rif_m: Optional[Tuple[Optional[float], Optional[float]]] = None
    rif_f: Optional[Tuple[Optional[float], Optional[float]]] = None
    gruppo: str = ""
    nota: str = ""


def _u(*names: str) -> List[str]:
    return list(names)


COUNT = {"10^9/l": 1, "10^3/ul": 1, "10^3/mm3": 1, "/ul": 0.001, "/mm3": 0.001, "10^6/l": 0.001}
RBC = {"10^12/l": 1, "10^6/ul": 1, "10^6/mm3": 1}

CATALOGO: List[Analita] = [
    # ── emocromo ──
    Analita("emoglobina", "Emoglobina", "g/dL", _u("hb", "hgb", "emoglobina", "hemoglobine", "hemoglobin",
            "haemoglobin"), {"g/l": 0.1, "mmol/l": 1.611}, rif_m=(13.5, 17.5), rif_f=(12.0, 15.5), gruppo="emocromo"),
    Analita("ematocrito", "Ematocrito", "%", _u("hct", "ht", "ematocrito", "hematocrite", "hematocrit"),
            {"l/l": 100}, rif_m=(40, 52), rif_f=(36, 46), gruppo="emocromo"),
    Analita("globuli_rossi", "Globuli rossi", "10^12/L", _u("rbc", "gr", "globuli rossi", "eritrociti", "hematies",
            "erythrocytes", "red blood cells", "red cells"), RBC, rif_m=(4.5, 5.9), rif_f=(4.0, 5.2), gruppo="emocromo"),
    Analita("mcv", "MCV (volume corpuscolare medio)", "fL", _u("mcv", "vcm", "volume corpuscolare medio",
            "volume globulaire moyen", "mean corpuscular volume"), {"um3": 1}, rif=(80, 100), gruppo="emocromo"),
    Analita("mch", "MCH", "pg", _u("mch", "tcmh", "contenuto emoglobinico medio",
            "teneur corpusculaire moyenne en hemoglobine"), rif=(27, 33), gruppo="emocromo"),
    Analita("mchc", "MCHC", "g/dL", _u("mchc", "ccmh", "concentrazione emoglobinica media",
            "concentration corpusculaire moyenne en hemoglobine"), {"g/l": 0.1}, rif=(32, 36), gruppo="emocromo"),
    Analita("rdw", "RDW", "%", _u("rdw", "rdw-cv", "idr", "indice di distribuzione eritrocitaria",
            "indice de distribution des globules rouges"), rif=(11.5, 14.5), gruppo="emocromo"),
    Analita("globuli_bianchi", "Globuli bianchi", "10^9/L", _u("wbc", "gb", "globuli bianchi", "leucociti",
            "leucocytes", "white blood cells", "white cells"), COUNT, rif=(4.0, 10.0), gruppo="emocromo"),
    Analita("neutrofili", "Neutrofili", "10^9/L", _u("neutrofili", "neu", "neut", "polynucleaires neutrophiles",
            "neutrophiles", "neutrophils"), COUNT, rif=(1.8, 7.5), gruppo="emocromo",
            nota="valore assoluto; la percentuale da sola dice poco"),
    Analita("linfociti", "Linfociti", "10^9/L", _u("linfociti", "lym", "lymphocytes", "linf"), COUNT,
            rif=(1.0, 4.0), gruppo="emocromo"),
    Analita("monociti", "Monociti", "10^9/L", _u("monociti", "mono", "monocytes"), COUNT, rif=(0.2, 1.0),
            gruppo="emocromo"),
    Analita("eosinofili", "Eosinofili", "10^9/L", _u("eosinofili", "eos", "polynucleaires eosinophiles",
            "eosinophiles", "eosinophils"), COUNT, rif=(0.0, 0.5), gruppo="emocromo"),
    Analita("basofili", "Basofili", "10^9/L", _u("basofili", "baso", "polynucleaires basophiles", "basophiles",
            "basophils"), COUNT, rif=(0.0, 0.1), gruppo="emocromo"),
    Analita("piastrine", "Piastrine", "10^9/L", _u("plt", "piastrine", "plaquettes", "platelets", "trombociti"),
            COUNT, rif=(150, 400), gruppo="emocromo"),
    # ── glucidi e lipidi ──
    Analita("glicemia", "Glicemia (a digiuno)", "mg/dL", _u("glicemia", "glucosio", "glucose", "glycemie",
            "glicemia a digiuno", "glucose a jeun", "glycemie a jeun", "glucosio a digiuno", "fasting glucose", "glu"), {"mmol/l": 18.016, "g/l": 100},
            rif=(70, 99), gruppo="metabolismo", nota="100-125 a digiuno = alterata glicemia; ≥126 confermata = diabete"),
    Analita("hba1c", "Emoglobina glicata (HbA1c)", "%", _u("hba1c", "emoglobina glicata", "emoglobina glicosilata",
            "hemoglobine glyquee", "glycated hemoglobin", "a1c"), {"mmol/mol": (0.09148, 2.152)}, rif=(None, 5.6),
            gruppo="metabolismo", nota="5,7-6,4% = prediabete; ≥6,5% = diabete (ADA)"),
    Analita("colesterolo_totale", "Colesterolo totale", "mg/dL", _u("colesterolo totale", "colesterolo",
            "cholesterol total", "cholesterol", "cholesterol totale", "total cholesterol", "ct"),
            {"mmol/l": 38.67, "g/l": 100}, rif=(None, 200), gruppo="lipidi"),
    Analita("hdl", "Colesterolo HDL", "mg/dL", _u("hdl", "colesterolo hdl", "hdl cholesterol", "hdl-c",
            "cholesterol hdl", "hdl colesterolo"), {"mmol/l": 38.67, "g/l": 100}, rif_m=(40, None), rif_f=(50, None),
            gruppo="lipidi"),
    Analita("ldl", "Colesterolo LDL", "mg/dL", _u("ldl", "colesterolo ldl", "ldl cholesterol", "ldl-c",
            "cholesterol ldl", "ldl colesterolo", "ldl calcolato"), {"mmol/l": 38.67, "g/l": 100}, rif=(None, 115),
            gruppo="lipidi", nota="l'obiettivo dipende dal rischio cardiovascolare (ESC/EAS 2019: <116 rischio basso, "
                                  "<100 moderato, <70 alto, <55 molto alto)"),
    Analita("trigliceridi", "Trigliceridi", "mg/dL", _u("trigliceridi", "triglycerides", "triglycerides",
            "tg", "trigs"), {"mmol/l": 88.57, "g/l": 100}, rif=(None, 150), gruppo="lipidi"),
    Analita("non_hdl", "Colesterolo non-HDL", "mg/dL", _u("non hdl", "colesterolo non hdl", "non-hdl cholesterol",
            "cholesterol non hdl"), {"mmol/l": 38.67, "g/l": 100}, rif=(None, 130), gruppo="lipidi"),
    Analita("apob", "Apolipoproteina B", "mg/dL", _u("apob", "apo b", "apolipoproteina b", "apolipoproteine b",
            "apolipoprotein b"), {"g/l": 100}, rif=(None, 100), gruppo="lipidi"),
    Analita("lpa", "Lipoproteina(a)", "mg/dL", _u("lp(a)", "lpa", "lipoproteina a", "lipoproteine a",
            "lipoprotein a"), {"g/l": 100}, rif=(None, 50), gruppo="lipidi",
            nota="in gran parte genetica: basta misurarla una volta; in nmol/L non si converte con un fattore fisso"),
    # ── rene ed elettroliti ──
    Analita("creatinina", "Creatinina", "mg/dL", _u("creatinina", "creatinine", "creatininemia", "creat"),
            {"umol/l": 1 / 88.42, "mg/l": 0.1}, rif_m=(0.7, 1.3), rif_f=(0.5, 1.1), gruppo="rene",
            nota="aumenta con la massa muscolare, la creatina in integratore e la carne cotta del giorno prima"),
    Analita("egfr", "eGFR (filtrato stimato)", "mL/min/1.73m²", _u("egfr", "vfg", "filtrato glomerulare",
            "debit de filtration glomerulaire", "dfg", "gfr", "ckd-epi"), {"ml/min": 1, "ml/min/1.73m2": 1},
            rif=(90, None), gruppo="rene", nota="60-89 lieve riduzione: conta solo se persiste o con altri segni (KDIGO)"),
    Analita("urea", "Urea (azotemia)", "mg/dL", _u("urea", "azotemia", "uree", "uremia", "blood urea"),
            {"mmol/l": 6.006, "g/l": 100}, rif=(15, 50), gruppo="rene"),
    Analita("acido_urico", "Acido urico", "mg/dL", _u("acido urico", "uricemia", "acide urique", "uric acid",
            "urate"), {"umol/l": 1 / 59.48, "mg/l": 0.1}, rif_m=(3.5, 7.2), rif_f=(2.6, 6.0), gruppo="rene"),
    Analita("sodio", "Sodio", "mmol/L", _u("sodio", "sodium", "natremia", "natremie", "na"), {"meq/l": 1},
            rif=(135, 145), gruppo="elettroliti"),
    Analita("potassio", "Potassio", "mmol/L", _u("potassio", "potassium", "kaliemia", "kaliemie", "k"),
            {"meq/l": 1}, rif=(3.5, 5.1), gruppo="elettroliti",
            nota="un prelievo difficile (emolisi) lo fa salire falsamente"),
    Analita("cloro", "Cloro", "mmol/L", _u("cloro", "cloruri", "chlore", "chlorure", "chloride", "cl"),
            {"meq/l": 1}, rif=(98, 107), gruppo="elettroliti"),
    Analita("calcio", "Calcio", "mg/dL", _u("calcio", "calcemia", "calcium", "calcemie", "ca"),
            {"mmol/l": 4.008, "mg/l": 0.1, "meq/l": 2.004}, rif=(8.6, 10.2), gruppo="elettroliti"),
    Analita("magnesio", "Magnesio", "mg/dL", _u("magnesio", "magnesemia", "magnesium", "magnesemie", "mg"),
            {"mmol/l": 2.431, "mg/l": 0.1, "meq/l": 1.2155}, rif=(1.7, 2.4), gruppo="elettroliti"),
    Analita("fosforo", "Fosforo", "mg/dL", _u("fosforo", "fosfatemia", "phosphore", "phosphate", "phosphorus"),
            {"mmol/l": 3.097, "mg/l": 0.1}, rif=(2.5, 4.5), gruppo="elettroliti"),
    # ── fegato ──
    Analita("ast", "AST (GOT)", "U/L", _u("ast", "got", "asat", "sgot", "tgo", "aspartato aminotransferasi",
            "aspartate aminotransferase", "transaminasi got"), {"ui/l": 1, "ukat/l": 60}, rif=(None, 40),
            gruppo="fegato", nota="sale anche dopo allenamenti intensi (muscolo)"),
    Analita("alt", "ALT (GPT)", "U/L", _u("alt", "gpt", "alat", "sgpt", "tgp", "alanina aminotransferasi",
            "alanine aminotransferase", "transaminasi gpt"), {"ui/l": 1, "ukat/l": 60}, rif_m=(None, 41),
            rif_f=(None, 33), gruppo="fegato"),
    Analita("ggt", "Gamma-GT", "U/L", _u("ggt", "gamma gt", "gammagt", "gamma-gt", "gamma glutamil transferasi",
            "gamma glutamyl transferase", "ygt"), {"ui/l": 1, "ukat/l": 60}, rif_m=(None, 60), rif_f=(None, 40),
            gruppo="fegato", nota="sensibile ad alcol e ad alcuni farmaci"),
    Analita("alp", "Fosfatasi alcalina", "U/L", _u("fosfatasi alcalina", "alp", "pal", "phosphatases alcalines",
            "alkaline phosphatase", "falc"), {"ui/l": 1, "ukat/l": 60}, rif=(40, 130), gruppo="fegato"),
    Analita("bilirubina_totale", "Bilirubina totale", "mg/dL", _u("bilirubina totale", "bilirubina",
            "bilirubine totale", "total bilirubin", "bilirubin"), {"umol/l": 1 / 17.1, "mg/l": 0.1},
            rif=(0.3, 1.2), gruppo="fegato", nota="lievi aumenti isolati, col digiuno, spesso = sindrome di Gilbert"),
    Analita("bilirubina_diretta", "Bilirubina diretta", "mg/dL", _u("bilirubina diretta", "bilirubina coniugata",
            "bilirubine conjuguee", "bilirubine directe", "direct bilirubin"), {"umol/l": 1 / 17.1, "mg/l": 0.1},
            rif=(None, 0.3), gruppo="fegato"),
    Analita("albumina", "Albumina", "g/dL", _u("albumina", "albumine", "albumin", "albuminemia"),
            {"g/l": 0.1}, rif=(3.5, 5.2), gruppo="fegato"),
    Analita("proteine_totali", "Proteine totali", "g/dL", _u("proteine totali", "protidemia", "proteines totales",
            "protides totaux", "total protein"), {"g/l": 0.1}, rif=(6.4, 8.3), gruppo="fegato"),
    # ── ferro e vitamine ──
    Analita("ferritina", "Ferritina", "ng/mL", _u("ferritina", "ferritine", "ferritin"), {"ug/l": 1, "pmol/l": 0.445},
            rif_m=(30, 400), rif_f=(15, 150), gruppo="ferro",
            nota="<30 suggerisce carenza di ferro; sale con infiammazione, infezioni, alcol, fegato"),
    Analita("sideremia", "Ferro (sideremia)", "µg/dL", _u("sideremia", "ferro", "ferro sierico", "fer serique",
            "fer", "serum iron", "iron"), {"umol/l": 5.585}, rif=(60, 170), gruppo="ferro",
            nota="varia molto nella giornata e coi pasti: da sola non diagnostica"),
    Analita("transferrina", "Transferrina", "mg/dL", _u("transferrina", "transferrine", "transferrin"),
            {"g/l": 100}, rif=(200, 360), gruppo="ferro"),
    Analita("saturazione_transferrina", "Saturazione della transferrina", "%",
            _u("saturazione transferrina", "saturazione della transferrina", "tsat", "coefficient de saturation",
               "coefficient de saturation de la transferrine", "cst", "transferrin saturation"),
            rif=(20, 45), gruppo="ferro"),
    Analita("vitamina_d", "Vitamina D (25-OH)", "ng/mL", _u("vitamina d", "25-oh vitamina d", "25 oh vitamina d",
            "25(oh)d", "25-oh-d", "vitamine d", "25 oh vitamine d", "vitamin d", "calcifediolo", "25-idrossivitamina d",
            "25 hydroxy vitamin d"), {"nmol/l": 1 / 2.496}, rif=(20, 100), gruppo="vitamine",
            nota="<12 ng/mL (30 nmol/L) carenza; ≥20 (50 nmol/L) adeguata per IOM/EFSA; alcune società indicano ≥30"),
    Analita("vitamina_b12", "Vitamina B12", "pg/mL", _u("vitamina b12", "b12", "cobalamina", "vitamine b12",
            "cobalamine", "vitamin b12", "cyanocobalamin"), {"pmol/l": 1 / 0.738, "ng/l": 1}, rif=(200, 900),
            gruppo="vitamine", nota="200-300 pg/mL zona grigia: si chiarisce con omocisteina o acido metilmalonico"),
    Analita("folati", "Folati", "ng/mL", _u("folati", "acido folico", "folato", "folates", "folate", "acide folique",
            "folic acid", "folati sierici"), {"nmol/l": 1 / 2.266, "ug/l": 1}, rif=(4, 20), gruppo="vitamine"),
    Analita("omocisteina", "Omocisteina", "µmol/L", _u("omocisteina", "homocysteine", "homocysteinemie"),
            {"umol/l": 1}, rif=(5, 15), gruppo="vitamine"),
    # ── tiroide ──
    Analita("tsh", "TSH", "mUI/L", _u("tsh", "tireotropina", "thyreostimuline", "thyrotropin", "tsh reflex",
            "tsh us"), {"mu/l": 1, "uui/ml": 1, "uu/ml": 1, "miu/l": 1, "mui/l": 1}, rif=(0.4, 4.0), gruppo="tiroide",
            nota="la biotina (vitamina B7/H) ad alte dosi falsa molti dosaggi ormonali: sospenderla 2-3 giorni prima"),
    Analita("ft4", "FT4 (tiroxina libera)", "ng/dL", _u("ft4", "t4 libera", "fT4", "t4l", "tiroxina libera",
            "thyroxine libre", "free t4"), {"pmol/l": 1 / 12.87, "pg/ml": 0.1, "ng/l": 0.1}, rif=(0.9, 1.7),
            gruppo="tiroide"),
    Analita("ft3", "FT3 (triiodotironina libera)", "pg/mL", _u("ft3", "t3 libera", "t3l", "triiodotironina libera",
            "triiodothyronine libre", "free t3"), {"pmol/l": 1 / 1.536, "ng/l": 1}, rif=(2.0, 4.4), gruppo="tiroide"),
    # ── infiammazione, muscolo, ormoni ──
    Analita("pcr", "Proteina C reattiva (PCR)", "mg/L", _u("pcr", "crp", "proteina c reattiva", "proteine c reactive",
            "c-reactive protein", "pcr us", "hs-crp", "pcr hs"), {"mg/dl": 10}, rif=(None, 5), gruppo="infiammazione"),
    Analita("ves", "VES", "mm/h", _u("ves", "velocita di eritrosedimentazione", "vs", "vitesse de sedimentation",
            "esr"), {"mm": 1}, rif=(None, 20), gruppo="infiammazione", nota="aumenta con l'età e nelle donne"),
    Analita("ck", "CK (creatinchinasi)", "U/L", _u("ck", "cpk", "creatinchinasi", "creatina chinasi",
            "creatine kinase", "creatine phosphokinase"), {"ui/l": 1, "ukat/l": 60}, rif_m=(39, 308), rif_f=(26, 192),
            gruppo="muscolo", nota="sale molto dopo sforzi intensi o nuovi: ripetere dopo 5-7 giorni di riposo"),
    Analita("testosterone", "Testosterone totale", "ng/dL", _u("testosterone", "testosterone totale",
            "testosterone total", "total testosterone"), {"nmol/l": 28.84, "ng/ml": 100}, rif_m=(264, 916),
            rif_f=(15, 70), gruppo="ormoni", nota="dosare al mattino (7-10), a digiuno; ripetere se basso"),
    Analita("cortisolo", "Cortisolo", "µg/dL", _u("cortisolo", "cortisol", "cortisolemia"),
            {"nmol/l": 1 / 27.59, "ng/ml": 0.1}, rif=(6, 23), gruppo="ormoni",
            nota="intervallo riferito al prelievo del mattino"),
    Analita("insulina", "Insulina", "µUI/mL", _u("insulina", "insuline", "insulin", "insulinemia"),
            {"mui/l": 1, "uu/ml": 1, "pmol/l": 1 / 6.0}, rif=(2, 25), gruppo="metabolismo"),
    Analita("psa", "PSA totale", "ng/mL", _u("psa", "psa totale", "antigene prostatico specifico", "psa total",
            "prostate specific antigen"), {"ug/l": 1}, rif=(None, 4), gruppo="ormoni",
            nota="la finasteride lo dimezza circa; sale dopo bici, eiaculazione, prostatiti"),
    Analita("inr", "INR", "", _u("inr", "pt inr", "tempo di protrombina inr"), rif=(0.8, 1.2), gruppo="coagulazione",
            nota="in terapia con anticoagulanti l'intervallo bersaglio lo decide il medico (spesso 2-3)"),
]

BY_KEY = {a.key: a for a in CATALOGO}


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("’", "'")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9()+\-/ ]", " ", s)).strip()


def _alias_index() -> List[Tuple[str, str]]:
    out = []
    for a in CATALOGO:
        for al in a.alias + [a.nome, a.key.replace("_", " ")]:
            out.append((fold(al), a.key))
    out.sort(key=lambda x: -len(x[0]))
    return out


ALIASES = _alias_index()


SUFFIX_OK = re.compile(r"^(\s*\(|\s+-|\s+(siero|sierico|sierica|plasma|plasmatico|plasmatica|serum|sang|sangue|"
                       r"metodo|dosaggio|totale sierico|a digiuno|a jeun|fasting|basale)\b)")


def trova(nome: str) -> Optional[Analita]:
    """The catalog analyte for a name as written on a report, or None."""
    f = fold(nome)
    if not f:
        return None
    for al, key in ALIASES:
        if f == al:
            return BY_KEY[key]
    # «Colesterolo HDL (metodo diretto)», «Glicemia - siero»: an alias followed by a qualifier only
    for al, key in ALIASES:
        if len(al) >= 3 and f.startswith(al) and SUFFIX_OK.match(f[len(al):]):
            return BY_KEY[key]
    return None


SUPERSCRIPT = str.maketrans({"³": "^3", "⁶": "^6", "⁹": "^9", "¹": "^1", "²": "^2"})


def norm_unit(u: str) -> str:
    s = (u or "").strip().lower().translate(SUPERSCRIPT).replace("^1^2", "^12")
    s = s.replace("μ", "u").replace("µ", "u").replace("mcg", "ug").replace(" ", "").replace("*", "")
    s = re.sub(r"^x", "", s)
    s = s.replace("10e", "10^").replace("10exp", "10^").replace("giga/l", "10^9/l").replace("tera/l", "10^12/l")
    s = re.sub(r"^10(3|6|9|12)/", r"10^\1/", s)
    s = s.replace("iu", "ui")
    return s


def _apply(c: Conv, x: float) -> float:
    if isinstance(c, tuple):
        return c[0] * x + c[1]
    return x * c


def converti(a: Analita, valore: float, unita: str) -> Tuple[Optional[float], str]:
    """(value in the canonical unit, note). None if the unit is unknown."""
    u = norm_unit(unita)
    if not u or u == norm_unit(a.unita):
        return valore, ""
    if u in a.conv:
        return round(_apply(a.conv[u], valore), 4), f"convertito da {unita}"
    return None, f"unità «{unita}» non convertibile in {a.unita}: tenuto il valore com'è"


VAL_RX = re.compile(r"^\s*([<>≤≥]=?)?\s*([-+]?\d+(?:[.,]\d+)?)\s*$")


def parse_valore(v: Any) -> Tuple[Optional[float], str, str]:
    """(number, qualifier '<' '>' or '', text). «< 0,5» → (0.5, '<', ''), «negativo» → (None, '', 'negativo')."""
    if isinstance(v, bool):
        return None, "", str(v)
    if isinstance(v, (int, float)):
        return float(v), "", ""
    s = str(v or "").strip()
    m = VAL_RX.match(s.replace(" ", "")) if s else None
    if m:
        q = (m.group(1) or "").replace("≤", "<").replace("≥", ">").replace("=", "")
        return float(m.group(2).replace(",", ".")), q, ""
    # «1.234,5» or «1,234.5» thousands
    t = s.replace(".", "").replace(",", ".") if re.match(r"^\d{1,3}(\.\d{3})+(,\d+)?$", s) else None
    if t:
        try:
            return float(t), "", ""
        except ValueError:
            pass
    return None, "", s


def parse_range(rif_min: Any, rif_max: Any, rif_testo: str) -> Tuple[Optional[float], Optional[float]]:
    lo = parse_valore(rif_min)[0] if rif_min not in (None, "") else None
    hi = parse_valore(rif_max)[0] if rif_max not in (None, "") else None
    t = (rif_testo or "").strip().replace(",", ".")
    if lo is None and hi is None and t:
        m = re.search(r"([-+]?\d+(?:\.\d+)?)\s*[-–—]\s*([-+]?\d+(?:\.\d+)?)", t)
        if m:
            lo, hi = float(m.group(1)), float(m.group(2))
        else:
            m = re.search(r"(<|≤|inferiore a|fino a|inf\.?\s*a)\s*([-+]?\d+(?:\.\d+)?)", t, re.I)
            if m:
                hi = float(m.group(2))
            m = re.search(r"(>|≥|superiore a|sup\.?\s*a)\s*([-+]?\d+(?:\.\d+)?)", t, re.I)
            if m:
                lo = float(m.group(2))
    return lo, hi


def default_range(a: Analita, sesso: str = "") -> Optional[Tuple[Optional[float], Optional[float]]]:
    s = (sesso or "").strip().lower()[:1]
    if s == "m" and a.rif_m:
        return a.rif_m
    if s == "f" and a.rif_f:
        return a.rif_f
    if a.rif:
        return a.rif
    if a.rif_m and a.rif_f:            # sex unknown: the union, so we never cry wolf
        lo = [x for x in (a.rif_m[0], a.rif_f[0]) if x is not None]
        hi = [x for x in (a.rif_m[1], a.rif_f[1]) if x is not None]
        return (min(lo) if lo else None, max(hi) if hi else None)
    return None


def flag(v: Optional[float], lo: Optional[float], hi: Optional[float], qual: str = "") -> str:
    """'' in range, 'H' high, 'L' low, '?' cannot tell."""
    if v is None or (lo is None and hi is None):
        return "?" if v is None else ""
    if hi is not None and (v > hi or (v == hi and qual == ">")):
        return "H"
    if lo is not None and (v < lo or (v == lo and qual == "<")):
        return "L"
    return ""


def fmt_num(x: Optional[float]) -> str:
    if x is None:
        return "—"
    if abs(x) >= 100:
        s = f"{x:.0f}"
    elif abs(x) >= 10:
        s = f"{x:.1f}".removesuffix(".0")
    else:
        s = f"{x:.2f}".rstrip("0").rstrip(".")
    return s.replace(".", ",")


def fmt_range(lo: Optional[float], hi: Optional[float]) -> str:
    if lo is None and hi is None:
        return "—"
    if lo is None:
        return f"< {fmt_num(hi)}"
    if hi is None:
        return f"> {fmt_num(lo)}"
    return f"{fmt_num(lo)}–{fmt_num(hi)}"


def normalizza(r: Dict[str, Any], data: str, laboratorio: str, sesso: str = "") -> Dict[str, Any]:
    """One result line from the model → the record we store (and preview)."""
    nome = str(r.get("nome") or "").strip()[:80]
    a = trova(nome)
    val, qual, txt = parse_valore(r.get("valore"))
    unita = str(r.get("unita") or "").strip()[:24]
    lo, hi = parse_range(r.get("rif_min"), r.get("rif_max"), str(r.get("rif_testo") or ""))
    rec: Dict[str, Any] = {"nome": nome, "analita": a.key if a else "x:" + fold(nome)[:40],
                           "valore": val, "qualificatore": qual, "testo": txt[:60], "unita": unita,
                           "rif_min": lo, "rif_max": hi, "rif_testo": str(r.get("rif_testo") or "")[:60],
                           "data": data, "laboratorio": laboratorio[:80], "nota": str(r.get("nota") or "")[:200],
                           "in_catalogo": a is not None}
    std, conv_note, rlo, rhi = val, "", lo, hi
    if a is not None and val is not None:
        std, conv_note = converti(a, val, unita)
        if std is None:
            std = val
        elif conv_note:
            rlo = converti(a, lo, unita)[0] if lo is not None else None
            rhi = converti(a, hi, unita)[0] if hi is not None else None
    rec.update(valore_std=std, unita_std=(a.unita if a and not conv_note.startswith("unità") else unita),
               rif_min_std=rlo, rif_max_std=rhi, conversione=conv_note)
    if lo is None and hi is None and a is not None:
        d = default_range(a, sesso)
        if d:
            rec.update(rif_min_std=d[0], rif_max_std=d[1], rif_indicativo=True)
    rec["flag"] = flag(rec["valore_std"], rec.get("rif_min_std"), rec.get("rif_max_std"), qual)
    return rec


FLAG_TXT = {"H": "↑ alto", "L": "↓ basso", "": "nella norma", "?": "—"}


def label(key: str) -> str:
    a = BY_KEY.get(key)
    return a.nome if a else key.removeprefix("x:")


def riga(rec: Dict[str, Any]) -> str:
    v = rec.get("valore_std")
    val = (rec.get("qualificatore") or "") + fmt_num(v) if v is not None else (rec.get("testo") or "—")
    rng = fmt_range(rec.get("rif_min_std"), rec.get("rif_max_std"))
    if rec.get("rif_indicativo"):
        rng += " (indicativo)"
    f = FLAG_TXT.get(rec.get("flag", ""), "")
    return f"| {label(rec['analita'])} | {val} {rec.get('unita_std') or ''} | {rng} | {f} |"


def trend(series: List[Dict[str, Any]]) -> str:
    """Oldest → newest values of one analyte (canonical unit)."""
    pts = [(s["data"], s.get("valore_std")) for s in series if s.get("valore_std") is not None]
    if len(pts) < 2:
        return ""
    (d0, v0), (_, v1) = pts[0], pts[-1]
    if v0 == 0:
        return ""
    pct = (v1 - v0) / abs(v0) * 100
    arrow = "↗" if pct > 5 else "↘" if pct < -5 else "→"
    return f"{arrow} {pct:+.0f}% dal {d0}"
