# SPDX-License-Identifier: AGPL-3.0-only
"""`sintomi_triage`: a conservative, deterministic triage helper.

Given the symptoms in the person's words (plus age, days, temperature,
pregnancy…), it returns, in this order:
1. RED FLAGS that need the emergency number NOW or the emergency department,
   or a doctor today — matched on keyword groups, never by the model alone;
2. the symptom areas recognised, with the usual causes to DISCUSS with a
   doctor (hypotheses, not diagnoses), the questions that change the picture,
   sensible self-care and when to see a doctor.

Content: our own Italian summaries (MIT) of public guidance — NHS 111 / NHS
inform "when to get help" pages (OGL v3), MedlinePlus (public domain), CDC
sepsis and stroke (BE-FAST) material, the McIsaac/Centor sore-throat score,
NICE NG51 (sepsis) and NG143 (fever in under 5s) red flags. Numbers: France
15 (SAMU) / 112, 3114 (suicide), 116 117 (garde); Italy 112 (118 where the
NUE is not active), 116 117 (guardia medica).

It errs on the side of caution: a single red-flag match is enough to put the
emergency first. It is not a diagnosis and it says so.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " " + re.sub(r"[^a-z0-9]+", " ", s).strip() + " "


def _has(text: str, words: Sequence[str]) -> bool:
    """Any of the phrases, as word prefixes («dolor» matches dolore/dolori)."""
    return any(re.search(r" " + re.escape(fold(w).strip()), text) for w in words)


NUMERI = {
    "FR": {"emergenza": "15 (SAMU) o 112", "medico_notte": "116 117 (médecin de garde) o la pharmacie de garde",
           "suicidio": "3114 (numero nazionale prevenzione suicidio, 24/7)",
           "veleni": "il centre antipoison della tua regione (o il 15)"},
    "IT": {"emergenza": "112 (o 118 dove il NUE non è attivo)",
           "medico_notte": "116117 (guardia medica / continuità assistenziale)",
           "suicidio": "112; Telefono Amico 02 2327 2327",
           "veleni": "un Centro Antiveleni (es. Niguarda Milano 02 6610 1029)"},
}

LIVELLI = {"emergenza": "🚨 CHIAMA SUBITO", "ps": "🏥 VAI IN PRONTO SOCCORSO (oggi, ora)",
           "medico_oggi": "📞 SENTI UN MEDICO OGGI", "medico": "🩺 PRENOTA UN MEDICO"}
ORD = {"emergenza": 0, "ps": 1, "medico_oggi": 2, "medico": 3}


@dataclass
class Flag:
    livello: str
    testo: str
    tutti: List[List[str]]          # every group must match (AND of ORs)
    nessuno: List[str] = field(default_factory=list)


CHEST = ["dolore al petto", "dolore toracico", "male al petto", "oppressione al petto", "peso al petto",
         "stretta al petto", "dolore torace", "petto che fa male", "douleur thoracique", "chest pain", "angina"]
BREATH = ["fiato corto", "mancanza di fiato", "non riesco a respirare", "fatica a respirare", "difficolta a respirare",
          "dispnea", "affanno", "soffoco", "respiro corto", "essoufflement", "short of breath", "respiro sibilante"]

FLAGS: List[Flag] = [
    Flag("emergenza", "Dolore/oppressione al petto: può essere un infarto. Chiama ORA, non guidare, non aspettare "
         "che passi.", [CHEST]),
    Flag("emergenza", "Segni di ictus (BE-FAST): bocca storta, braccio o gamba deboli, parola impastata, perdita "
         "improvvisa della vista o dell'equilibrio. Chiama ORA e annota l'ora di inizio.",
         [["bocca storta", "viso storto", "faccia storta", "paralisi", "braccio debole", "gamba debole",
           "non riesco a muovere", "parlo male", "parola impastata", "parole confuse", "non riesco a parlare",
           "formicolio a meta", "meta del corpo", "vista improvvisamente", "perdita della vista", "vedo doppio",
           "afasia", "emiparesi", "ictus", "stroke", "avc"]]),
    Flag("emergenza", "Grave difficoltà a respirare, labbra bluastre o non riuscire a finire una frase.",
         [BREATH, ["grave", "molto", "non riesco", "labbra blu", "labbra viola", "cianosi", "a riposo",
                   "non finisco le frasi", "peggiora", "improvvis"]]),
    Flag("emergenza", "Possibile reazione allergica grave (anafilassi): gonfiore di labbra/lingua/gola, difficoltà a "
         "respirare o deglutire, svenimento. Se c'è l'adrenalina autoiniettabile usala, poi chiama.",
         [["gonfiore della lingua", "lingua gonfia", "labbra gonfie", "gola chiusa", "gola che si chiude",
           "gonfiore della gola", "gonfiore al viso", "orticaria", "anafilassi", "shock anafilattico", "edema"],
          ["respir", "deglut", "svenim", "gola", "lingua", "puntura", "dopo aver mangiato", "allergi"]]),
    Flag("emergenza", "Svenimento con perdita di coscienza non spiegata, convulsioni, confusione improvvisa o "
         "sonnolenza estrema.", [["svenut", "perso conoscenza", "perdita di coscienza", "convulsion", "crisi epilettica",
                                   "confus", "non risponde", "incosciente", "sincope"]]),
    Flag("emergenza", "Mal di testa improvviso e violentissimo («il peggiore della vita», a colpo di tuono): può "
         "essere un'emorragia cerebrale.", [["mal di testa", "cefalea", "dolore alla testa", "emicrania"],
                                            ["improvviso", "fortissimo", "peggiore", "esplosivo", "colpo di tuono",
                                             "violentissimo", "mai avuto"]]),
    Flag("emergenza", "Febbre con collo rigido, fastidio alla luce o macchie sulla pelle che non scompaiono "
         "premendo un bicchiere: sospetta meningite.",
         [["febbre", "febbricola", "temperatura alta"], ["collo rigido", "rigidita nucale", "torcicollo",
                                                          "fastidio alla luce", "fotofobia", "macchie", "petecchie",
                                                          "chiazze viola"]]),
    Flag("emergenza", "Possibile sepsi: febbre o brividi con respiro molto veloce, confusione, pelle chiazzata o "
         "pallida/fredda, battito molto rapido, pochissima urina.",
         [["febbre", "brividi", "infezione", "temperatura molto bassa"],
          ["confus", "respiro veloce", "respiro rapido", "pelle chiazzata", "marezzata", "battito velocissimo",
           "non urino", "pochissima urina", "sto malissimo", "mai stato cosi male"]]),
    Flag("emergenza", "Sangue abbondante: vomito con sangue o «fondi di caffè», feci nere come pece, emorragia che "
         "non si ferma.", [["vomito con sangue", "vomito sangue", "fondi di caffe", "feci nere", "feci color pece",
                            "melena", "emorragia", "sanguina molto", "non si ferma", "sangue abbondante",
                            "tossisco sangue", "emottisi"]]),
    Flag("emergenza", "Pensieri di farsi del male o di togliersi la vita: chiama ora, non restare solo.",
         [["suicid", "uccidermi", "farla finita", "togliermi la vita", "farmi del male", "non voglio piu vivere",
           "autolesion"]]),
    Flag("emergenza", "Possibile intossicazione o ingestione di farmaci/sostanze in quantità.",
         [["overdose", "intossica", "ho ingerito", "ho preso troppe", "troppe pastiglie", "avvelenament",
           "monossido", "candeggina"]]),
    Flag("ps", "Dolore addominale forte e continuo, addome duro, o dolore in basso a destra che peggiora: "
         "appendicite e altre urgenze chirurgiche vanno escluse.",
         [["mal di pancia", "dolore addominale", "dolore alla pancia", "dolore all addome", "dolore al ventre",
           "pancia dura", "addome"], ["forte", "fortissimo", "insopportabile", "duro", "in basso a destra",
                                      "peggiora", "continuo", "non passa", "febbre"]]),
    Flag("ps", "Gamba gonfia, calda e dolente (soprattutto il polpaccio, da un lato): sospetta trombosi; se c'è "
         "anche fiato corto o dolore al petto è un'emergenza.",
         [["polpaccio", "gamba gonfia", "gonfiore alla gamba", "gamba dolente"], ["gonf", "calda", "rossa", "dolor"]]),
    Flag("ps", "Trauma alla testa con vomito, sonnolenza, confusione o in terapia anticoagulante.",
         [["botta in testa", "trauma cranico", "caduto battendo la testa", "colpo alla testa", "sbattuto la testa"]]),
    Flag("ps", "Disidratazione importante: non riesci a bere, non urini da più di 8-12 ore, vertigini in piedi.",
         [["vomito", "diarrea", "non riesco a bere"], ["non urino", "non riesco a tenere", "vomito tutto",
                                                        "disidrat", "vertigini", "sangue"]]),
    Flag("medico_oggi", "Febbre alta (≥39 °C) che non scende coi farmaci, o febbre da più di 3 giorni.",
         [["febbre"], ["39", "40", "41", "alta", "non scende", "da 3", "da tre", "da 4", "da quattro", "da 5",
                       "da una settimana", "da 4 giorni", "da 5 giorni"]]),
    Flag("medico_oggi", "Mal di gola con difficoltà a deglutire la saliva, voce «di patata», bocca che non si apre "
         "o un lato del collo gonfio: va escluso un ascesso.",
         [["mal di gola", "gola"], ["non riesco a deglutire", "non riesco ad aprire la bocca", "sbavo", "saliva",
                                    "collo gonfio", "un lato", "voce strana"]]),
    Flag("medico_oggi", "Bruciore a urinare con febbre, brividi o dolore al fianco/schiena: possibile infezione "
         "che sale al rene.", [["bruciore", "brucia", "cistite", "urinare", "pipi"],
                               ["febbre", "brividi", "fianco", "schiena", "lombare", "vomito"]]),
    Flag("medico", "Perdita di peso non voluta, sudorazioni notturne, stanchezza che dura settimane: "
         "servono degli esami.", [["perso peso", "perdita di peso", "dimagrito senza", "sudorazioni notturne",
                                    "sudo di notte"]]),
]

AREE: Dict[str, Dict[str, object]] = {
    "gola": {
        "parole": ["mal di gola", "gola", "faringite", "tonsill", "deglutire"],
        "ipotesi": "virale (raffreddore, influenza, COVID: la maggior parte), faringite streptococcica (febbre, "
                   "placche, linfonodi del collo gonfi e dolenti, SENZA tosse), mononucleosi (giovani, stanchezza "
                   "marcata), reflusso o aria secca se senza febbre.",
        "domande": ["Hai tosse e naso che cola? (fanno pensare a un virus)", "Hai placche bianche sulle tonsille "
                    "o linfonodi gonfi sotto la mandibola?", "Temperatura massima misurata?", "Da quanti giorni?"],
        "cura": "liquidi caldi, miele, pastiglie; paracetamolo o ibuprofene se servono e se non hai controindicazioni. "
                "In Italia e in Francia il medico o il farmacista possono fare il test rapido per lo streptococco "
                "(TDR): l'antibiotico serve solo se positivo.",
        "medico": "febbre >3 giorni, placche + febbre senza tosse (test rapido), dolore solo da un lato che peggiora.",
    },
    "respiro": {
        "parole": ["tosse", "raffreddore", "naso", "catarro", "bronch", "respir", "influenza", "covid", "sinusite"],
        "ipotesi": "infezione virale delle vie aeree (raffreddore, influenza, COVID), bronchite acuta (la tosse può "
                   "durare 3 settimane), sinusite; più raramente polmonite (febbre alta, fiato corto, dolore "
                   "respirando) o asma.",
        "domande": ["Hai fiato corto o dolore quando respiri profondamente?", "Febbre? Quanto?",
                    "Il catarro è con sangue?", "Hai fatto un test COVID/influenza?"],
        "cura": "riposo, liquidi, lavaggi nasali; l'antibiotico non serve per i virus.",
        "medico": "fiato corto, febbre oltre 3 giorni, tosse oltre 3 settimane, peggioramento dopo un iniziale "
                  "miglioramento, malattie croniche (cuore, polmoni, immunodepressione).",
    },
    "febbre": {
        "parole": ["febbre", "febbricola", "brividi", "temperatura"],
        "ipotesi": "di solito un'infezione virale che passa in 2-3 giorni; batterica se localizzata (gola con "
                   "placche, urine, orecchio, polmone) o se dura.",
        "domande": ["Temperatura massima e da quanti giorni?", "Dove senti il problema (gola, torace, urine, "
                    "pancia, pelle)?", "Viaggi recenti fuori Europa?", "Prendi farmaci che abbassano le difese?"],
        "cura": "liquidi, riposo; paracetamolo per stare meglio (non serve «abbassare a tutti i costi» la febbre).",
        "medico": "≥39 °C che non scende, più di 3 giorni, rientro dai tropici (malaria), immunodepressione, "
                  "gravidanza.",
    },
    "pancia": {
        "parole": ["pancia", "addom", "stomaco", "nausea", "vomit", "diarrea", "gastr", "intestin", "stitich"],
        "ipotesi": "gastroenterite virale o alimentare (la più comune, 1-3 giorni), intolleranze, reflusso/gastrite, "
                   "colon irritabile; da escludere con un medico: appendicite, calcoli biliari o renali, "
                   "infezione urinaria.",
        "domande": ["Dove è il dolore e si sposta?", "C'è febbre?", "Sangue nelle feci o vomito?",
                    "Riesci a bere e urini normalmente?", "Altre persone che hanno mangiato lo stesso stanno male?"],
        "cura": "piccoli sorsi frequenti, sali di reidratazione orale (in farmacia), pasti leggeri quando torna "
                "la fame. Evita antidiarroici se c'è febbre o sangue.",
        "medico": "dolore forte o localizzato, sangue, febbre alta, disidratazione, oltre 3 giorni di diarrea "
                  "o oltre 24-48 h di vomito.",
    },
    "testa": {
        "parole": ["mal di testa", "cefalea", "emicrania", "testa"],
        "ipotesi": "cefalea tensiva (fascia stretta, stress, postura), emicrania (pulsante, un lato, nausea, "
                   "fastidio alla luce), da sinusite, da poco sonno/disidratazione/caffeina sospesa, da abuso "
                   "di analgesici (più di 10-15 giorni al mese).",
        "domande": ["È il primo così o è come i soliti?", "Inizio improvviso o graduale?", "Febbre, collo rigido, "
                    "disturbi della vista o della parola?", "Quanti giorni al mese prendi antidolorifici?"],
        "cura": "riposo al buio, idratazione, paracetamolo o ibuprofene; un diario degli attacchi aiuta il medico.",
        "medico": "cambiamento del tuo solito mal di testa, dopo i 50 anni se nuovo, peggiora settimana dopo "
                  "settimana, ti sveglia di notte.",
    },
    "urine": {
        "parole": ["bruciore", "cistite", "urin", "pipi", "minzion"],
        "ipotesi": "cistite (frequente nelle donne), uretrite o infezioni sessualmente trasmesse, prostatite "
                   "(uomini, con febbre), calcoli.",
        "domande": ["Febbre o dolore al fianco?", "Sangue nelle urine?", "(uomo) Difficoltà a urinare?",
                    "Possibile gravidanza?"],
        "cura": "bere molto. In farmacia (Francia e Italia) esiste lo stick per le urine.",
        "medico": "sempre per uomini, gravidanza, febbre, sangue, sintomi oltre 2 giorni o ricorrenti.",
    },
    "muscoli": {
        "parole": ["schiena", "lombare", "mal di schiena", "collo", "spalla", "ginocchio", "caviglia", "muscol",
                   "articolaz", "distorsione", "contrattura", "tendin"],
        "ipotesi": "contrattura o sovraccarico (la maggior parte, migliora in 1-6 settimane), distorsione, "
                   "tendinopatia, ernia del disco se il dolore scende lungo la gamba.",
        "domande": ["C'è stato un trauma?", "Il dolore scende sotto il ginocchio?", "Formicolii o debolezza?",
                    "Febbre o perdita di peso?"],
        "cura": "restare attivi con movimenti tollerati (il riposo a letto rallenta), calore per le contratture, "
                "ghiaccio nelle prime 48 h per le distorsioni, antidolorifici al bisogno.",
        "medico": "debolezza alla gamba, intorpidimento della zona genitale o difficoltà a controllare urina/feci "
                  "(→ pronto soccorso: sindrome della cauda equina), dolore notturno con febbre, dopo un trauma "
                  "importante.",
    },
    "pelle": {
        "parole": ["eruzione", "macchie", "prurito", "orticaria", "rash", "brufol", "pelle", "bolle", "vescicol"],
        "ipotesi": "reazione allergica/orticaria, dermatite da contatto, infezioni virali (es. herpes zoster: "
                   "vescicole a fascia da un lato), infezioni batteriche (zona rossa, calda, che si allarga).",
        "domande": ["Prurito o dolore?", "Nuovi farmaci, cibi, cosmetici?", "Febbre?", "La zona rossa si allarga?"],
        "cura": "evita il possibile fattore scatenante; un antistaminico da banco per l'orticaria.",
        "medico": "febbre, zona rossa che si allarga, vescicole a fascia (zoster: meglio entro 72 h), vicino "
                  "agli occhi.",
    },
    "cuore": {
        "parole": ["palpitaz", "batticuore", "cuore", "tachicard", "battito", "aritmi", "extrasistol"],
        "ipotesi": "extrasistoli benigne (caffeina, alcol, poco sonno, stress), tachicardia da febbre o "
                   "disidratazione, ansia; da escludere: aritmie come la fibrillazione atriale (battito "
                   "irregolare persistente), tiroide.",
        "domande": ["Il battito è regolare o irregolare?", "Quanto dura?", "Dolore al petto, svenimento o fiato "
                    "corto insieme?", "Caffè, alcol, integratori stimolanti?"],
        "cura": "riduci caffeina e alcol; se hai il bracciale, annota orari e FC.",
        "medico": "battito irregolare che dura, episodi ripetuti; con dolore toracico/svenimento è un'emergenza.",
    },
    "umore": {
        "parole": ["ansia", "attacchi di panico", "panico", "depress", "triste", "insonnia", "non dormo",
                   "stress", "burnout"],
        "ipotesi": "stress acuto, disturbo d'ansia, depressione, insonnia; anche tiroide, anemia e farmaci "
                   "possono contribuire.",
        "domande": ["Da quanto tempo?", "Riesci a lavorare e a fare le cose di sempre?",
                    "Hai pensieri di farti del male?"],
        "cura": "routine regolare di sonno, attività fisica, luce del mattino, ridurre alcol; per l'insonnia "
                "la prima scelta è la terapia cognitivo-comportamentale (CBT-I).",
        "medico": "sintomi da oltre 2 settimane o che limitano la vita: il medico di base è il primo passo, "
                  "anche per lo psicologo.",
    },
}


@dataclass
class Esito:
    flags: List[Tuple[str, str]]
    aree: List[str]


def valuta(sintomi: str, eta: Optional[int] = None, giorni: Optional[float] = None,
           febbre: Optional[float] = None, gravidanza: bool = False, condizioni: str = "") -> Esito:
    t = fold(sintomi)
    flags: List[Tuple[str, str]] = []
    for f in FLAGS:
        if all(_has(t, group) for group in f.tutti) and not (f.nessuno and _has(t, f.nessuno)):
            flags.append((f.livello, f.testo))
    if febbre is not None:
        if febbre >= 40:
            flags.append(("medico_oggi", "Febbre ≥ 40 °C: senti un medico oggi."))
        elif febbre >= 39 and (giorni or 0) >= 2:
            flags.append(("medico_oggi", "Febbre ≥ 39 °C da 2 o più giorni."))
        if febbre >= 38 and giorni is not None and giorni >= 3:
            flags.append(("medico_oggi", "Febbre da 3 o più giorni: serve una visita."))
        if febbre < 35.5:
            flags.append(("ps", "Temperatura sotto 35,5 °C (ipotermia) se misurata bene."))
        if febbre >= 38 and gravidanza:
            flags.append(("medico_oggi", "Febbre in gravidanza: chiama oggi il medico o l'ostetrica."))
        if febbre >= 38 and eta is not None and eta < 1:
            flags.append(("ps" if eta * 12 < 3 else "medico_oggi",
                          "Febbre in un bambino sotto 1 anno (sotto i 3 mesi = pronto soccorso)."))
        if febbre >= 38 and eta is not None and eta >= 75:
            flags.append(("medico_oggi", "Febbre sopra i 75 anni: le infezioni si complicano più facilmente."))
    if _has(fold(condizioni), ["immunodepress", "chemioterapia", "trapianto", "chemio", "neutropen"]) and (
            (febbre or 0) >= 38 or _has(t, ["febbre"])):
        flags.append(("ps", "Febbre con difese immunitarie basse (chemioterapia, trapianto…): urgenza."))
    if gravidanza and _has(t, ["sanguin", "perdite di sangue", "dolore addominale", "mal di pancia", "contrazioni",
                               "non sento muovere"]):
        flags.append(("ps", "In gravidanza: sanguinamento, dolore addominale o meno movimenti del bambino "
                            "vanno valutati subito."))
    if giorni is not None and giorni >= 21 and not flags:
        flags.append(("medico", "Sintomi da oltre 3 settimane: merita una visita anche se non sembrano gravi."))
    # dedupe, most urgent first
    seen, uniq = set(), []
    for lv, tx in sorted(flags, key=lambda x: ORD[x[0]]):
        if tx not in seen:
            seen.add(tx)
            uniq.append((lv, tx))
    aree = [k for k, a in AREE.items() if _has(t, a["parole"])]  # type: ignore[arg-type]
    return Esito(uniq, aree)


def formatta(e: Esito, paese: str = "FR") -> str:
    num = NUMERI.get(paese.upper(), NUMERI["FR"])
    out = ["# Triage (aiuto a orientarsi, NON una diagnosi)"]
    if e.flags:
        top = e.flags[0][0]
        out.append("")
        out.append("## Segnali d'allarme trovati")
        for lv, tx in e.flags:
            out.append(f"- {LIVELLI[lv]}: {tx}")
        if top == "emergenza":
            out.append(f"\n➜ Numero di emergenza: {num['emergenza']}.")
            if any("vita" in tx or "male" in tx for lv, tx in e.flags if lv == "emergenza"):
                out.append(f"➜ Supporto: {num['suicidio']}.")
            if any("intossicazione" in tx for _, tx in e.flags):
                out.append(f"➜ Intossicazioni: {num['veleni']}.")
        elif top in ("ps", "medico_oggi"):
            out.append(f"\n➜ Di notte o nel fine settimana: {num['medico_notte']}; se peggiora: {num['emergenza']}.")
    else:
        out.append("\nNessun segnale d'allarme riconosciuto nelle parole usate (questo NON esclude un problema: "
                   "conta come ti senti e come evolve).")
    for k in e.aree:
        a = AREE[k]
        out += ["", f"## Area: {k}", f"Cause frequenti da discutere col medico: {a['ipotesi']}",
                "Domande utili: " + " · ".join(a["domande"]),  # type: ignore[arg-type]
                f"Cosa fare intanto: {a['cura']}", f"Quando vedere un medico: {a['medico']}"]
    out += ["", "Regola generale: se i sintomi peggiorano rapidamente, compaiono segni nuovi o sei preoccupato, "
                f"chiama il medico o {num['medico_notte']}; in emergenza {num['emergenza']}.",
            "Fonti: riassunti propri da NHS 111/NHS inform (OGL v3), MedlinePlus (pubblico dominio), "
            "CDC (BE-FAST, sepsi), NICE NG51."]
    return "\n".join(out)
