# SPDX-License-Identifier: AGPL-3.0-only
"""Interactions between the caller's medicines and supplements.

Two layers:
1. A CURATED table (below, our own wording, MIT): the clinically relevant
   pairs for the supplements people actually take, summarised from public
   domain sources — NIH Office of Dietary Supplements fact sheets
   ("Interactions with Medications" sections), NCCIH herb fact sheets, FDA
   safety communications (biotin and lab tests) — plus well-established
   pharmacology (DOAC + NSAID, ACE-inhibitor + potassium…). Every rule names
   its source. Offline, deterministic, tested.
2. openFDA drug labels (public domain, open.fda.gov/license): the
   "Drug interactions" section of the US label of each medicine, searched for
   the other item's English names. OPT-IN (`HEALTH_OPENFDA=on`; off by default: the
   generic names of a person's medicines leave the server for api.fda.gov), only
   the GENERIC name travels (never who asks), cached on disk 30 days.
   NLM's RxNav interaction API was retired in January 2024: not used.

Names: the person writes brands as they know them (Tachipirina, Doliprane,
Coumadin, Eutirox…); `risolvi` maps them to the active ingredient and to
classes (FANS, IPP, anticoagulante…). Unknown names are kept as written.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import httpx

log = logging.getLogger("health-agent.interazioni")


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


@dataclass
class Sostanza:
    key: str
    nome: str
    en: List[str]                       # names in US labels (openFDA search)
    alias: List[str] = field(default_factory=list)
    classi: List[str] = field(default_factory=list)


def S(key: str, nome: str, en: str, alias: str = "", classi: str = "") -> Sostanza:
    return Sostanza(key, nome, [x.strip() for x in en.split("|") if x.strip()],
                    [x.strip() for x in alias.split("|") if x.strip()],
                    [x.strip() for x in classi.split("|") if x.strip()])


# ── medicines (active ingredient, IT/FR brand names) ────────────────────────
FARMACI: List[Sostanza] = [
    S("warfarin", "warfarin", "warfarin", "coumadin|coumadine", "avk|anticoagulante"),
    S("acenocumarolo", "acenocumarolo", "acenocoumarol", "sintrom|minisintrom", "avk|anticoagulante"),
    S("fluindione", "fluindione", "fluindione", "previscan", "avk|anticoagulante"),
    S("apixaban", "apixaban", "apixaban", "eliquis", "doac|anticoagulante"),
    S("rivaroxaban", "rivaroxaban", "rivaroxaban", "xarelto", "doac|anticoagulante"),
    S("dabigatran", "dabigatran", "dabigatran", "pradaxa", "doac|anticoagulante"),
    S("edoxaban", "edoxaban", "edoxaban", "lixiana|savaysa", "doac|anticoagulante"),
    S("clopidogrel", "clopidogrel", "clopidogrel", "plavix", "antiaggregante"),
    S("aspirina", "acido acetilsalicilico", "aspirin", "aspirina|cardioaspirin|cardioaspirina|kardegic|aspegic|"
      "acido acetilsalicilico|asa", "antiaggregante"),
    S("ibuprofene", "ibuprofene", "ibuprofen", "brufen|moment|nurofen|advil|antalfebal|spidifen", "fans"),
    S("naprossene", "naprossene", "naproxen", "synflex|momendol|aleve|apranax", "fans"),
    S("ketoprofene", "ketoprofene", "ketoprofen", "oki|orudis|profenid|ketodol", "fans"),
    S("diclofenac", "diclofenac", "diclofenac", "voltaren|dicloreum|flector", "fans"),
    S("nimesulide", "nimesulide", "nimesulide", "aulin|nimesil", "fans"),
    S("paracetamolo", "paracetamolo", "acetaminophen", "tachipirina|efferalgan|doliprane|dafalgan|paracetamol|"
      "panadol|acetaminofene", ""),
    S("levotiroxina", "levotiroxina", "levothyroxine", "eutirox|tirosint|levothyrox|l-thyroxine|syntroid", ""),
    S("metformina", "metformina", "metformin", "glucophage|metforal|stagid|glucophage", "antidiabetico"),
    S("omeprazolo", "omeprazolo", "omeprazole", "losec|mopral|antra", "ipp"),
    S("esomeprazolo", "esomeprazolo", "esomeprazole", "nexium|lucen|inexium", "ipp"),
    S("pantoprazolo", "pantoprazolo", "pantoprazole", "pantorc|peptazol|inipomp|eupantol", "ipp"),
    S("lansoprazolo", "lansoprazolo", "lansoprazole", "lansox|ogast|lanzor", "ipp"),
    S("rabeprazolo", "rabeprazolo", "rabeprazole", "pariet", "ipp"),
    S("ramipril", "ramipril", "ramipril", "triatec", "ace_inibitore|antipertensivo"),
    S("enalapril", "enalapril", "enalapril", "enapren|renitec", "ace_inibitore|antipertensivo"),
    S("perindopril", "perindopril", "perindopril", "coversyl|coverlam", "ace_inibitore|antipertensivo"),
    S("lisinopril", "lisinopril", "lisinopril", "zestril|prinivil", "ace_inibitore|antipertensivo"),
    S("losartan", "losartan", "losartan", "lortaan|cozaar", "sartano|antipertensivo"),
    S("valsartan", "valsartan", "valsartan", "tareg|diovan|nisis", "sartano|antipertensivo"),
    S("irbesartan", "irbesartan", "irbesartan", "aprovel|karvea", "sartano|antipertensivo"),
    S("olmesartan", "olmesartan", "olmesartan", "olmetec|alteis|plaunac", "sartano|antipertensivo"),
    S("candesartan", "candesartan", "candesartan", "ratacand|atacand|kenzen", "sartano|antipertensivo"),
    S("spironolattone", "spironolattone", "spironolactone", "aldactone", "risparmiatore_k|diuretico"),
    S("idroclorotiazide", "idroclorotiazide", "hydrochlorothiazide", "esidrex|esidrix", "tiazidico|diuretico"),
    S("indapamide", "indapamide", "indapamide", "natrilix|fludex", "tiazidico|diuretico"),
    S("furosemide", "furosemide", "furosemide", "lasix", "diuretico"),
    S("amlodipina", "amlodipina", "amlodipine", "norvasc|amlor", "antipertensivo"),
    S("bisoprololo", "bisoprololo", "bisoprolol", "concor|cardicor|cardensiel", "betabloccante|antipertensivo"),
    S("simvastatina", "simvastatina", "simvastatin", "zocor|sinvacor", "statina|cyp3a4_statina"),
    S("atorvastatina", "atorvastatina", "atorvastatin", "torvast|lipitor|tahor", "statina|cyp3a4_statina"),
    S("rosuvastatina", "rosuvastatina", "rosuvastatin", "crestor|provisacor", "statina"),
    S("pravastatina", "pravastatina", "pravastatin", "pravaselect|elisor|vasten", "statina"),
    S("digossina", "digossina", "digoxin", "lanoxin|digoxine", ""),
    S("sertralina", "sertralina", "sertraline", "zoloft", "ssri|serotoninergico"),
    S("escitalopram", "escitalopram", "escitalopram", "cipralex|seroplex", "ssri|serotoninergico"),
    S("citalopram", "citalopram", "citalopram", "elopram|seropram", "ssri|serotoninergico"),
    S("fluoxetina", "fluoxetina", "fluoxetine", "prozac|fluoxeren", "ssri|serotoninergico"),
    S("paroxetina", "paroxetina", "paroxetine", "sereupin|daparox|deroxat|seroxat", "ssri|serotoninergico"),
    S("fluvoxamina", "fluvoxamina", "fluvoxamine", "fevarin|floxyfral", "ssri|serotoninergico"),
    S("venlafaxina", "venlafaxina", "venlafaxine", "efexor|effexor", "snri|serotoninergico"),
    S("duloxetina", "duloxetina", "duloxetine", "cymbalta", "snri|serotoninergico"),
    S("trazodone", "trazodone", "trazodone", "trittico", "serotoninergico|sedativo"),
    S("sumatriptan", "sumatriptan", "sumatriptan", "imigran|imigrane", "triptano|serotoninergico"),
    S("tramadolo", "tramadolo", "tramadol", "contramal|topalgic|ixprim", "oppioide|serotoninergico"),
    S("litio", "litio", "lithium", "carbolithium|teralithe", ""),
    S("alprazolam", "alprazolam", "alprazolam", "xanax", "benzodiazepina|sedativo"),
    S("lorazepam", "lorazepam", "lorazepam", "tavor|temesta|ativan", "benzodiazepina|sedativo"),
    S("diazepam", "diazepam", "diazepam", "valium|valium", "benzodiazepina|sedativo"),
    S("zolpidem", "zolpidem", "zolpidem", "stilnox", "sedativo"),
    S("ciprofloxacina", "ciprofloxacina", "ciprofloxacin", "ciproxin|ciflox", "chinolone"),
    S("levofloxacina", "levofloxacina", "levofloxacin", "levoxacin|tavanic", "chinolone"),
    S("doxiciclina", "doxiciclina", "doxycycline", "bassado|vibramycin|doxy", "tetraciclina"),
    S("minociclina", "minociclina", "minocycline", "minocin|mynocine", "tetraciclina"),
    S("claritromicina", "claritromicina", "clarithromycin", "klacid|zeclar|veclam", "macrolide_cyp3a4"),
    S("alendronato", "alendronato", "alendronate", "fosamax|alendros", "bifosfonato"),
    S("risedronato", "risedronato", "risedronate", "actonel|optinate", "bifosfonato"),
    S("contraccettivo", "contraccettivo ormonale", "ethinyl estradiol|oral contraceptive",
      "pillola|pillola anticoncezionale|contraccettivo orale|yaz|loette|leeloo|optilova|anello vaginale|"
      "nuvaring|estinette", "contraccettivo"),
    S("ciclosporina", "ciclosporina", "cyclosporine", "sandimmun|neoral|neoral", "immunosoppressore"),
    S("tacrolimus", "tacrolimus", "tacrolimus", "prograf|advagraf", "immunosoppressore"),
    S("isotretinoina", "isotretinoina", "isotretinoin", "roaccutane|aknemin|curacne|isotrex", "retinoide"),
    S("acitretina", "acitretina", "acitretin", "neotigason|soriatane", "retinoide"),
    S("sildenafil", "sildenafil", "sildenafil", "viagra|revatio", "pde5"),
    S("tadalafil", "tadalafil", "tadalafil", "cialis", "pde5"),
    S("nitroglicerina", "nitroglicerina / nitrati", "nitroglycerin|isosorbide",
      "trinitrina|nitroderm|isosorbide|carvasin|risordan|natispray", "nitrato"),
    S("prednisone", "prednisone", "prednisone", "deltacortene|cortancyl|prednisolone|solupred|medrol|"
      "metilprednisolone|desametasone|dexamethasone|bentelan|betametasone", "corticosteroide"),
    S("insulina", "insulina", "insulin", "lantus|humalog|novorapid|toujeo|tresiba|levemir", "antidiabetico"),
    S("gliclazide", "gliclazide", "gliclazide", "diamicron|glimepiride|amaryl", "antidiabetico|sulfonilurea"),
    S("finasteride", "finasteride", "finasteride", "proscar|propecia|chibro-proscar|dutasteride|avodart", ""),
    S("levodopa", "levodopa", "levodopa", "sinemet|madopar|modopar|stalevo", ""),
]

# ── supplements, foods, alcohol ─────────────────────────────────────────────
INTEGRATORI: List[Sostanza] = [
    S("vitamina_k", "vitamina K", "vitamin K|phytonadione|menaquinone", "vitamina k|vitamina k2|k2|mk-7|mk7|"
      "vitamina k1|fillochinone|menachinone"),
    S("omega3", "omega-3 (olio di pesce)", "fish oil|omega-3|omega 3|EPA|DHA", "omega 3|omega-3|omega3|olio di pesce|"
      "olio di krill|epa|dha|huile de poisson"),
    S("ginkgo", "ginkgo biloba", "ginkgo", "ginkgo|ginkgo biloba"),
    S("iperico", "iperico (erba di San Giovanni)", "St. John's wort|St John's wort|hypericum",
      "iperico|erba di san giovanni|millepertuis|hypericum"),
    S("calcio", "calcio", "calcium", "calcio|calcium|carbonato di calcio|citrato di calcio|cacit|orocal|calcium sandoz"),
    S("ferro", "ferro", "iron|ferrous", "ferro|fer|ferrograd|ferro-grad|sideral|tardyferon|fumafer|bisglicinato di ferro|"
      "solfato ferroso|ferrous sulfate"),
    S("magnesio", "magnesio", "magnesium", "magnesio|magnesium|magnesio supremo|magne b6|bisglicinato di magnesio|"
      "citrato di magnesio|magnesio pidolato|magnesio glicinato"),
    S("zinco", "zinco", "zinc", "zinco|zinc|zinco gluconato|zinco picolinato"),
    S("vitamina_d", "vitamina D", "vitamin D|cholecalciferol|calcifediol", "vitamina d|vitamina d3|colecalciferolo|"
      "dibase|zymad|uvedose|d3|vitamine d|calcifediolo|didrogyl"),
    S("vitamina_a", "vitamina A (retinolo)", "vitamin A|retinol", "vitamina a|retinolo|retinolo palmitato"),
    S("vitamina_e", "vitamina E (alte dosi)", "vitamin E|tocopherol", "vitamina e|tocoferolo"),
    S("vitamina_b12", "vitamina B12", "vitamin B12|cyanocobalamin", "vitamina b12|b12|cianocobalamina|metilcobalamina"),
    S("potassio", "potassio (integratore o sale iposodico)", "potassium", "potassio|potassium|sale iposodico|"
      "sale dietetico|potassio citrato|polase|kaleorid|diffu-k"),
    S("melatonina", "melatonina", "melatonin", "melatonina|melatonine|circadin|melatonin"),
    S("caffeina", "caffeina", "caffeine", "caffeina|caffe|caffè|cafeine|pre workout|pre-workout|guarana"),
    S("creatina", "creatina", "creatine", "creatina|creatine|creatina monoidrato"),
    S("ashwagandha", "ashwagandha", "ashwagandha|withania", "ashwagandha|withania|withania somnifera"),
    S("curcuma", "curcuma (curcumina)", "turmeric|curcumin", "curcuma|curcumina|turmeric|curcumin"),
    S("biotina", "biotina (vitamina B7/H)", "biotin", "biotina|biotine|vitamina b7|vitamina h|biotin"),
    S("serotoninergici_integratori", "triptofano / 5-HTP / SAMe", "tryptophan|5-HTP|SAMe",
      "triptofano|5-htp|5 htp|griffonia|same|s-adenosilmetionina"),
    S("riso_rosso", "lievito di riso rosso (monacolina K)", "red yeast rice|monacolin",
      "riso rosso|lievito di riso rosso|monacolina|monacolina k|armolipid|levure de riz rouge"),
    S("berberina", "berberina", "berberine", "berberina|berberine"),
    S("aglio", "aglio (estratto, alte dosi)", "garlic", "aglio|estratto di aglio|garlic"),
    S("pompelmo", "pompelmo (succo)", "grapefruit", "pompelmo|succo di pompelmo|pamplemousse|grapefruit"),
    S("alcol", "alcol", "alcohol|ethanol", "alcol|alcool|vino|birra|superalcolici"),
    S("niacina", "niacina (acido nicotinico, alte dosi)", "niacin|nicotinic acid", "niacina|acido nicotinico|"
      "vitamina b3|vitamina pp"),
    S("vitamina_c", "vitamina C", "vitamin C|ascorbic acid", "vitamina c|acido ascorbico"),
    S("valeriana", "valeriana / passiflora / melissa", "valerian", "valeriana|passiflora|melissa|escolzia"),
    S("ginseng", "ginseng", "ginseng", "ginseng"),
]

ALL: Dict[str, Sostanza] = {s.key: s for s in FARMACI + INTEGRATORI}


def _index() -> List[Tuple[str, str]]:
    out = []
    for s in ALL.values():
        for a in [s.key.replace("_", " "), s.nome] + s.alias + s.en:
            f = fold(a)
            if f:
                out.append((f, s.key))
    out.sort(key=lambda x: -len(x[0]))
    return out


_IDX = _index()


def risolvi(nome: str) -> Optional[Sostanza]:
    f = fold(nome)
    if not f:
        return None
    for al, key in _IDX:
        if f == al:
            return ALL[key]
    for al, key in _IDX:            # «Eutirox 75 mcg», «Ferro bisglicinato 30 mg»
        if len(al) >= 3 and re.search(rf"(^| ){re.escape(al)}( |$)", f):
            return ALL[key]
    return None


# ── curated rules ───────────────────────────────────────────────────────────
# a, b: substance keys or classes ("@fans"). gravita: alta | moderata | bassa.

@dataclass
class Regola:
    a: str
    b: str
    gravita: str
    effetto: str
    consiglio: str
    fonte: str


ODS = "NIH Office of Dietary Supplements, fact sheet"
R = Regola
REGOLE: List[Regola] = [
    R("@avk", "vitamina_k", "alta", "la vitamina K riduce l'effetto degli antagonisti della vitamina K (INR più basso)",
      "non iniziare/sospendere integratori di vitamina K da solo; tieni stabile l'apporto (anche verdure a foglia) "
      "e avvisa chi controlla l'INR", f"{ODS} Vitamin K"),
    R("@avk", "iperico", "alta", "l'iperico accelera il metabolismo del warfarin: INR più basso, rischio trombosi",
      "da evitare; parlane col medico", "NCCIH, St. John's Wort"),
    R("@doac", "iperico", "alta", "l'iperico riduce i livelli di apixaban/rivaroxaban/dabigatran/edoxaban",
      "da evitare", "NCCIH, St. John's Wort; RCP dei DOAC"),
    R("@anticoagulante", "@fans", "alta", "più rischio di sanguinamento (gastrointestinale soprattutto)",
      "evita i FANS da banco; per dolore/febbre il paracetamolo è di solito preferito, a dose corretta: "
      "chiedi al medico", "RCP degli anticoagulanti"),
    R("@anticoagulante", "@antiaggregante", "alta", "rischio di sanguinamento additivo",
      "solo se prescritti insieme dal medico", "RCP degli anticoagulanti"),
    R("@anticoagulante", "omega3", "moderata", "a dosi alte (≥3 g/die) possibile aumento del rischio di sanguinamento",
      "dosi alimentari ok; integratori ad alte dosi solo dopo averne parlato col medico", f"{ODS} Omega-3"),
    R("@anticoagulante", "ginkgo", "moderata", "possibile aumento del rischio di sanguinamento",
      "meglio evitarlo", "NCCIH, Ginkgo"),
    R("@anticoagulante", "vitamina_e", "moderata", "dosi alte di vitamina E possono aumentare il sanguinamento",
      "evita dosi sopra i livelli alimentari", f"{ODS} Vitamin E"),
    R("@anticoagulante", "curcuma", "moderata", "la curcumina ad alte dosi può aumentare l'effetto anticoagulante",
      "in cucina va bene; integratori concentrati da evitare o da concordare", "NCCIH, Turmeric"),
    R("@anticoagulante", "aglio", "bassa", "estratti concentrati di aglio possono aumentare il sanguinamento",
      "in cucina va bene", "NCCIH, Garlic"),
    R("@antiaggregante", "omega3", "bassa", "effetto antiaggregante additivo a dosi alte",
      "dosi moderate in genere senza problemi; segnalalo al medico", f"{ODS} Omega-3"),
    R("@avk", "paracetamolo", "moderata", "dosi regolari di paracetamolo (>2 g/die per più giorni) possono alzare l'INR",
      "uso occasionale ok; se lo prendi per più giorni fai controllare l'INR", "RCP del warfarin"),
    R("iperico", "@serotoninergico", "alta", "rischio di sindrome serotoninergica",
      "non associare", "NCCIH, St. John's Wort"),
    R("iperico", "@contraccettivo", "alta", "l'iperico riduce l'efficacia della contraccezione ormonale",
      "non associare o usa un metodo di barriera", "NCCIH, St. John's Wort"),
    R("iperico", "@immunosoppressore", "alta", "riduce molto i livelli di ciclosporina/tacrolimus", "da evitare",
      "NCCIH, St. John's Wort"),
    R("iperico", "digossina", "alta", "riduce i livelli di digossina", "da evitare", "NCCIH, St. John's Wort"),
    R("serotoninergici_integratori", "@serotoninergico", "alta", "rischio di sindrome serotoninergica",
      "non associare senza il medico", "NCCIH; RCP degli SSRI"),
    R("levotiroxina", "calcio", "moderata", "il calcio riduce l'assorbimento della levotiroxina",
      "distanziali di almeno 4 ore (levotiroxina a digiuno, 30-60 min prima di colazione)", f"{ODS} Calcium"),
    R("levotiroxina", "ferro", "moderata", "il ferro riduce l'assorbimento della levotiroxina",
      "distanzia di almeno 4 ore", f"{ODS} Iron"),
    R("levotiroxina", "magnesio", "moderata", "sali di magnesio/antiacidi riducono l'assorbimento",
      "distanzia di almeno 4 ore", f"{ODS} Magnesium"),
    R("levotiroxina", "caffeina", "bassa", "il caffè preso insieme riduce l'assorbimento",
      "aspetta 30-60 minuti dopo la compressa", "RCP della levotiroxina"),
    R("levotiroxina", "ashwagandha", "moderata", "l'ashwagandha può aumentare gli ormoni tiroidei",
      "evitala o fai controllare il TSH", f"{ODS} Ashwagandha"),
    R("levotiroxina", "biotina", "moderata", "la biotina falsa il dosaggio di TSH/FT4 (non la terapia)",
      "sospendila 2-3 giorni prima degli esami", "FDA Safety Communication, biotin (2017, agg. 2019)"),
    R("@chinolone", "calcio", "alta", "il calcio lega l'antibiotico e lo rende inefficace",
      "antibiotico 2 h prima o 6 h dopo il calcio", f"{ODS} Calcium"),
    R("@chinolone", "ferro", "alta", "il ferro lega l'antibiotico", "antibiotico 2 h prima o 6 h dopo", f"{ODS} Iron"),
    R("@chinolone", "magnesio", "alta", "il magnesio lega l'antibiotico", "antibiotico 2 h prima o 6 h dopo",
      f"{ODS} Magnesium"),
    R("@chinolone", "zinco", "alta", "lo zinco lega l'antibiotico", "antibiotico 2 h prima o 6 h dopo",
      f"{ODS} Zinc"),
    R("@chinolone", "caffeina", "bassa", "la ciprofloxacina rallenta l'eliminazione della caffeina",
      "riduci il caffè se senti agitazione o insonnia", "RCP della ciprofloxacina"),
    R("@tetraciclina", "calcio", "alta", "il calcio (anche latticini) lega l'antibiotico",
      "distanzia di 2-3 ore", f"{ODS} Calcium"),
    R("@tetraciclina", "ferro", "alta", "il ferro lega l'antibiotico", "distanzia di 2-3 ore", f"{ODS} Iron"),
    R("@tetraciclina", "magnesio", "alta", "il magnesio lega l'antibiotico", "distanzia di 2-3 ore",
      f"{ODS} Magnesium"),
    R("@tetraciclina", "zinco", "alta", "lo zinco lega l'antibiotico", "distanzia di 2-3 ore", f"{ODS} Zinc"),
    R("@bifosfonato", "calcio", "moderata", "il calcio impedisce l'assorbimento del bifosfonato",
      "bifosfonato a digiuno con acqua, calcio almeno 30-60 minuti dopo (meglio a un altro pasto)", f"{ODS} Calcium"),
    R("@bifosfonato", "ferro", "moderata", "ne riduce l'assorbimento", "distanzia", f"{ODS} Iron"),
    R("@bifosfonato", "magnesio", "moderata", "ne riduce l'assorbimento", "distanzia di almeno 2 ore",
      f"{ODS} Magnesium"),
    R("metformina", "vitamina_b12", "bassa", "la metformina, nel lungo periodo, abbassa la vitamina B12",
      "controlla la B12 ogni 1-2 anni; integrare se bassa", f"{ODS} Vitamin B12"),
    R("@ipp", "vitamina_b12", "bassa", "gli inibitori di pompa, per anni, riducono l'assorbimento della B12",
      "controlla la B12 se li prendi da più di 2 anni", f"{ODS} Vitamin B12"),
    R("@ipp", "magnesio", "bassa", "uso prolungato degli IPP → possibile magnesio basso",
      "se prendi IPP da oltre un anno chiedi un controllo del magnesio", f"{ODS} Magnesium"),
    R("@ipp", "ferro", "bassa", "meno acidità = meno assorbimento del ferro", "da considerare se il ferro non sale",
      f"{ODS} Iron"),
    R("@tiazidico", "calcio", "moderata", "i tiazidici trattengono calcio: rischio di calcio alto con integratori",
      "integratori di calcio solo se indicati e con controlli", f"{ODS} Calcium"),
    R("@tiazidico", "vitamina_d", "moderata", "con dosi alte di vitamina D rischio di ipercalcemia",
      "dosi standard ok; alte dosi solo con controllo del calcio", f"{ODS} Vitamin D"),
    R("@ace_inibitore", "potassio", "alta", "rischio di potassio alto (iperkaliemia), anche con sale iposodico al potassio",
      "niente integratori di potassio o sale iposodico senza il medico", f"{ODS} Potassium"),
    R("@sartano", "potassio", "alta", "rischio di iperkaliemia", "niente integratori di potassio senza il medico",
      f"{ODS} Potassium"),
    R("@risparmiatore_k", "potassio", "alta", "rischio di iperkaliemia grave", "evitare", f"{ODS} Potassium"),
    R("@fans", "@ace_inibitore", "moderata", "i FANS riducono l'effetto antipertensivo e possono danneggiare il rene "
      "(soprattutto con diuretico e disidratazione)", "uso breve e idratazione; evita l'uso prolungato",
      "RCP degli ACE-inibitori"),
    R("@fans", "@sartano", "moderata", "come con gli ACE-inibitori: pressione e rene",
      "uso breve e idratazione", "RCP dei sartani"),
    R("@fans", "@corticosteroide", "moderata", "più rischio di ulcera e sanguinamento gastrico",
      "solo se indicato, eventualmente con gastroprotezione", "RCP dei FANS"),
    R("@fans", "@ssri", "moderata", "più rischio di sanguinamento gastrointestinale",
      "preferisci il paracetamolo per l'uso occasionale", "RCP degli SSRI"),
    R("ibuprofene", "aspirina", "moderata", "l'ibuprofene può ridurre l'effetto antiaggregante dell'aspirina a basse dosi",
      "se lo prendi, aspirina almeno 30 minuti prima o 8 ore dopo l'ibuprofene; meglio chiedere al medico",
      "FDA, ibuprofen and low-dose aspirin (2006)"),
    R("@fans", "aspirina", "moderata", "FANS + aspirina: più rischio di ulcera e sanguinamento gastrico",
      "evita l'uso prolungato; chiedi al medico se prendi la cardioaspirina", "RCP dei FANS"),
    R("@fans", "@fans", "moderata", "due FANS insieme: più effetti avversi senza più beneficio", "non associarli",
      "RCP dei FANS"),
    R("paracetamolo", "alcol", "moderata", "con alcol regolare il paracetamolo è più tossico per il fegato",
      "non superare 3 g/die e limita l'alcol", "RCP del paracetamolo"),
    R("@cyp3a4_statina", "pompelmo", "moderata", "il pompelmo aumenta i livelli di simvastatina/atorvastatina "
      "(più dolori muscolari)", "evita il succo di pompelmo", "FDA, Grapefruit juice and medicines"),
    R("@cyp3a4_statina", "@macrolide_cyp3a4", "alta", "rischio di danno muscolare (rabdomiolisi)",
      "il medico di solito sospende la statina durante l'antibiotico", "RCP della simvastatina"),
    R("@statina", "riso_rosso", "alta", "il lievito di riso rosso contiene monacolina K = lovastatina: doppia statina",
      "non associare", "NCCIH, Red Yeast Rice"),
    R("@statina", "niacina", "moderata", "niacina ad alte dosi + statina: più rischio muscolare, nessun beneficio "
      "cardiovascolare aggiuntivo", "evitare dosi farmacologiche", f"{ODS} Niacin"),
    R("melatonina", "@sedativo", "moderata", "sedazione additiva", "evita guida e alcol; dosi basse", "NCCIH, Melatonin"),
    R("melatonina", "fluvoxamina", "alta", "la fluvoxamina aumenta molto i livelli di melatonina", "evitare",
      "NCCIH, Melatonin"),
    R("melatonina", "alcol", "bassa", "sedazione additiva, sonno peggiore", "evita l'alcol la sera", "NCCIH, Melatonin"),
    R("valeriana", "@sedativo", "moderata", "sedazione additiva", "non associare senza il medico", "NCCIH, Valerian"),
    R("alcol", "@sedativo", "alta", "depressione respiratoria e sedazione pericolose", "non associare",
      "RCP delle benzodiazepine"),
    R("alcol", "@oppioide", "alta", "depressione respiratoria", "non associare", "RCP degli oppioidi"),
    R("alcol", "metformina", "moderata", "l'alcol in eccesso aumenta il rischio di acidosi lattica e ipoglicemia",
      "alcol solo moderato e ai pasti", "RCP della metformina"),
    R("ferro", "calcio", "bassa", "il calcio riduce l'assorbimento del ferro", "prendili a pasti diversi",
      f"{ODS} Iron"),
    R("ferro", "zinco", "bassa", "competono nell'assorbimento a dosi alte", "distanziali", f"{ODS} Zinc"),
    R("ferro", "caffeina", "bassa", "caffè e tè ai pasti riducono l'assorbimento del ferro",
      "ferro lontano da caffè/tè, magari con vitamina C", f"{ODS} Iron"),
    R("ferro", "levodopa", "moderata", "il ferro riduce l'assorbimento della levodopa", "distanzia di 2 ore",
      f"{ODS} Iron"),
    R("@retinoide", "vitamina_a", "alta", "ipervitaminosi A (tossicità additiva)", "niente integratori di vitamina A",
      f"{ODS} Vitamin A"),
    R("@pde5", "@nitrato", "alta", "calo pressorio grave, potenzialmente mortale", "mai insieme",
      "RCP di sildenafil/tadalafil"),
    R("berberina", "@antidiabetico", "moderata", "effetto ipoglicemizzante additivo",
      "solo se concordato, controllando la glicemia", "NCCIH, Goldenseal/berberine"),
    R("berberina", "@immunosoppressore", "alta", "la berberina aumenta i livelli di ciclosporina", "evitare",
      "NCCIH, Goldenseal/berberine"),
    R("ashwagandha", "@sedativo", "moderata", "sedazione additiva", "attenzione", f"{ODS} Ashwagandha"),
    R("ashwagandha", "@immunosoppressore", "moderata", "può stimolare il sistema immunitario", "evitare",
      f"{ODS} Ashwagandha"),
    R("ginseng", "@avk", "moderata", "il ginseng può ridurre l'effetto del warfarin", "evitare o controllare l'INR",
      "NCCIH, Asian Ginseng"),
    R("ginseng", "@antidiabetico", "bassa", "può abbassare la glicemia", "controlla la glicemia",
      "NCCIH, Asian Ginseng"),
    R("creatina", "@fans", "bassa", "teoricamente più carico renale con uso prolungato di FANS e disidratazione",
      "idratati; con malattie renali niente creatina senza il medico", "ISSN position stand 2017 (creatina)"),
    R("litio", "@fans", "alta", "i FANS aumentano i livelli di litio (tossicità)", "evitare senza il medico",
      "RCP del litio"),
    R("litio", "caffeina", "bassa", "variazioni forti del caffè cambiano i livelli di litio", "consumo stabile",
      "RCP del litio"),
    R("@antidiabetico", "alcol", "moderata", "rischio di ipoglicemia (insulina, sulfoniluree)",
      "alcol solo ai pasti, controlla la glicemia", "RCP dell'insulina"),
]

# rules on ONE item (doses, lab interference): shown when it is on the list
AVVISI: Dict[str, str] = {
    "biotina": "Biotina: falsa molti esami del sangue (TSH, FT4, troponina, ormoni). Sospenderla 2-3 giorni "
               "prima del prelievo (FDA 2017/2019).",
    "creatina": "Creatina: fa salire la creatinina negli esami (non è danno renale): dillo al medico o "
                "sospendila 1-2 settimane prima se si valuta il rene (ISSN 2017).",
    "vitamina_a": "Vitamina A (retinolo): limite massimo 3000 µg/die (EFSA); da evitare in gravidanza ad alte dosi.",
    "zinco": "Zinco: oltre 25 mg/die (EFSA) per mesi può causare carenza di rame.",
    "magnesio": "Magnesio da integratori: limite 250 mg/die (EFSA); oltre, spesso diarrea.",
    "vitamina_d": "Vitamina D: limite massimo 100 µg/die = 4000 UI (EFSA); dosi più alte solo con controllo medico.",
    "ferro": "Ferro: integrarlo solo con carenza documentata (ferritina); il ferro in eccesso fa danni.",
    "finasteride": "Finasteride/dutasteride dimezzano circa il PSA: va detto a chi legge gli esami.",
    "ashwagandha": "Ashwagandha: rari casi di danno al fegato; da evitare in gravidanza e con malattie della tiroide "
                   "o autoimmuni (NIH ODS).",
    "riso_rosso": "Lievito di riso rosso: contiene lovastatina, con gli stessi effetti avversi di una statina.",
    "niacina": "Niacina (acido nicotinico): limite 10 mg/die (EFSA); dosi alte danno vampate e possono danneggiare "
               "il fegato.",
    "caffeina": "Caffeina: fino a 400 mg/die (≈4 espressi) per gli adulti sani, 200 mg in gravidanza (EFSA).",
    "melatonina": "Melatonina: in Italia gli integratori arrivano a 1 mg; a dosi superiori è un farmaco.",
}


def _members(token: str, items: Dict[str, Sostanza]) -> List[str]:
    """Item names (as the person wrote them) matching a rule side."""
    out = []
    for name, s in items.items():
        if s is None:
            continue
        if token.startswith("@") and token[1:] in s.classi:
            out.append(name)
        elif s.key == token:
            out.append(name)
    return out


@dataclass
class Esito:
    a: str
    b: str
    gravita: str
    effetto: str
    consiglio: str
    fonte: str


GRAV_ORD = {"alta": 0, "moderata": 1, "bassa": 2}


def controlla(nomi: Sequence[str]) -> Tuple[List[Esito], List[str], List[str]]:
    """(interactions, warnings on single items, unknown names)."""
    items: Dict[str, Optional[Sostanza]] = {n: risolvi(n) for n in nomi if str(n).strip()}
    unknown = [n for n, s in items.items() if s is None]
    found: Dict[Tuple[str, str, str], Esito] = {}
    for r in REGOLE:
        if not r.effetto:
            continue
        for x in _members(r.a, items):
            for y in _members(r.b, items):
                if x == y or items[x].key == items[y].key:
                    continue
                k = tuple(sorted((x, y))) + (r.effetto,)
                found.setdefault(k, Esito(x, y, r.gravita, r.effetto, r.consiglio, r.fonte))
    avvisi = []
    seen = set()
    for n, s in items.items():
        if s is not None and s.key in AVVISI and s.key not in seen:
            seen.add(s.key)
            avvisi.append(AVVISI[s.key])
    res = sorted(found.values(), key=lambda e: (GRAV_ORD.get(e.gravita, 9), e.a, e.b))
    return res, avvisi, unknown


# ── openFDA (optional) ──────────────────────────────────────────────────────

TRANSPORT: Optional[httpx.AsyncBaseTransport] = None   # tests put a MockTransport here
OPENFDA = "https://api.fda.gov/drug/label.json"
CACHE_DAYS = 30


def openfda_enabled() -> bool:
    # OPT-IN: the generic names of a person's medicines would leave the server, from
    # its public IP, to api.fda.gov. Off unless the operator writes HEALTH_OPENFDA=on.
    return os.environ.get("HEALTH_OPENFDA", "off").strip().lower() in ("on", "1", "true", "yes")


def _cache_dir() -> Path:
    from .store import data_dir
    return data_dir() / "cache" / "openfda"


async def label_interactions(generic_en: str) -> Optional[str]:
    """The «drug interactions» section of the US label for a generic name
    (English), from cache or openFDA. None when unavailable."""
    if not openfda_enabled() or not generic_en:
        return None
    name = generic_en.strip().lower()
    key = hashlib.sha256(name.encode()).hexdigest()[:24]
    path = _cache_dir() / f"{key}.json"
    try:
        if path.is_file() and time.time() - path.stat().st_mtime < CACHE_DAYS * 86400:
            return json.loads(path.read_text(encoding="utf-8")).get("text")
    except (OSError, ValueError):
        pass
    try:
        async with httpx.AsyncClient(timeout=8.0, transport=TRANSPORT) as c:
            r = await c.get(OPENFDA, params={"search": f'openfda.generic_name:"{name}"', "limit": 1})
        if r.status_code == 404:
            text = ""
        else:
            r.raise_for_status()
            res = (r.json().get("results") or [{}])[0]
            text = " ".join(res.get("drug_interactions") or [])[:20000]
    except Exception as e:  # noqa: BLE001 — openFDA is a bonus
        log.warning("openFDA non disponibile (%s)", type(e).__name__)
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"name": name, "text": text}), encoding="utf-8")
    except OSError:
        pass
    return text


def snippets(text: str, needles: Sequence[str], n: int = 2, width: int = 260) -> List[str]:
    """Sentences of a label that mention one of the needles."""
    out = []
    if not text:
        return out
    sentences = re.split(r"(?<=[.;])\s+", text)
    for s in sentences:
        low = s.lower()
        if any(re.search(rf"\b{re.escape(nd.lower())}", low) for nd in needles if nd):
            s = s.strip()
            out.append(s if len(s) <= width else s[:width].rstrip() + "…")
            if len(out) >= n:
                break
    return out
