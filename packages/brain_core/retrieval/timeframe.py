# SPDX-License-Identifier: AGPL-3.0-only
"""Riconoscimento dell'intervallo di date in una domanda in linguaggio naturale.

Nasce da un difetto di `/v1/ask`: alla domanda «appuntamenti in calendario
questa settimana» il brain rispondeva con vecchi PDF che avevano «calendar» nel
titolo, e con ZERO eventi — pur avendone indicizzati a centinaia
(`payload->>'source' = 'calendar'`).

Il motivo non è che la ricerca sia tarata male: è che «questa settimana» non
assomiglia al testo di nessun evento. Una domanda per intervallo di date non è
una domanda di similarità, e nessuna quantità di reranking la risolve. Serve
tradurre l'espressione temporale in due date e poi CHIEDERE gli eventi in quel
range, che è un'operazione esatta.

Questo modulo fa solo la traduzione (pura, senza I/O, quindi collaudabile):
    parse_timeframe("cosa ho questa settimana", date(2026, 9, 3))
    -> Timeframe(date(2026, 8, 31), date(2026, 9, 6), "questa settimana")

Le lingue coperte sono italiano, inglese e francese.
"""
import re
import unicodedata
from datetime import date, timedelta
from typing import NamedTuple, Optional


class Timeframe(NamedTuple):
    """Intervallo INCLUSIVO su entrambi gli estremi (giorni interi)."""
    start: date
    end: date
    label: str
    #: True se l'intervallo è stato letto nella domanda; False se è la finestra
    #: di ripiego usata quando la domanda parla di calendario ma non di quando.
    explicit: bool = True
    #: True quando la finestra è stata aperta all'INDIETRO perché la domanda
    #: guarda al passato senza dire quanto indietro («quando ho visto X
    #: l'ultima volta»). Chi consuma il Timeframe deve trattarla diversamente:
    #: non è «elencami cosa c'è in quel periodo», è «cerca X in quel periodo».
    #: Vedi `calendar_window` per il perché.
    retrospective: bool = False


# Termini che dichiarano che la domanda riguarda l'agenda. Servono da soli
# (senza espressione temporale) per far scattare la finestra di ripiego: «cosa
# ho in agenda?» non nomina nessuna data ma vuole ovviamente gli eventi.
# NON contengono parole generiche come "quando" o "data", che comparirebbero in
# qualunque domanda su una fattura o un contratto.
CALENDAR_TERMS = frozenset("""
calendario calendar calendrier agenda appuntamento appuntamenti
evento eventi event events evenement evenements impegno impegni
riunione riunioni meeting meetings incontro incontri
rdv rendezvous appointment appointments visita visite
compleanno compleanni birthday birthdays anniversario anniversari
prenotazione prenotazioni programma programmi
""".split())

# Un mese nominato ("a settembre", "in October") vale come intervallo.
_MONTHS = {}
for _i, _names in enumerate([
    ("gennaio", "january", "janvier"),
    ("febbraio", "february", "fevrier"),
    ("marzo", "march", "mars"),
    ("aprile", "april", "avril"),
    ("maggio", "may", "mai"),
    ("giugno", "june", "juin"),
    ("luglio", "july", "juillet"),
    ("agosto", "august", "aout"),
    ("settembre", "september", "septembre"),
    ("ottobre", "october", "octobre"),
    ("novembre", "november", "novembre"),
    ("dicembre", "december", "decembre"),
], start=1):
    for _n in _names:
        _MONTHS[_n] = _i


def fold_text(text: str) -> str:
    """Minuscolo, senza accenti, punteggiatura → spazi, delimitato da spazi.

    Gli accenti cadono di proposito: «più» e «piu», «février» e «fevrier»
    devono contare come la stessa parola, perché chi scrive da telefono spesso
    li omette e una regola che dipende da un accento smette di funzionare senza
    dare nessun segnale.

    È pubblica perché il confronto fra i termini della domanda e il testo di un
    evento (`calendar_layer.events_to_items`) DEVE usare la stessa
    normalizzazione di chi quei termini li ha estratti: due normalizzazioni
    diverse non sollevano niente, semplicemente smettono di trovare «Bob»
    dentro «Bob Esempio» il giorno che una delle due cambia.
    """
    n = unicodedata.normalize("NFKD", (text or "").lower())
    n = "".join(c for c in n if not unicodedata.combining(c))
    return " " + re.sub(r"[^\w\s]", " ", n).replace("_", " ") + " "


#: Alias storico, usato in tutto il modulo.
_fold = fold_text


def _words(text: str) -> set:
    return set(_fold(text).split())


def has_calendar_intent(query: str) -> bool:
    return bool(_words(query) & CALENDAR_TERMS)


def _week(d: date, offset_weeks: int = 0) -> Timeframe:
    monday = d - timedelta(days=d.weekday()) + timedelta(weeks=offset_weeks)
    return Timeframe(monday, monday + timedelta(days=6), "")


def _month_bounds(year: int, month: int) -> Timeframe:
    first = date(year, month, 1)
    nxt = date(year + (month == 12), (month % 12) + 1, 1)
    return Timeframe(first, nxt - timedelta(days=1), "")


def parse_timeframe(query: str, today: Optional[date] = None) -> Optional[Timeframe]:
    """Traduce l'espressione temporale della domanda in un intervallo di giorni.

    Restituisce None quando la domanda non ne contiene nessuna: è un segnale
    utile quanto un intervallo, perché è quello che tiene il layer calendario
    spento sulle domande che non c'entrano.

    L'ordine dei controlli è dal più specifico al più generico, altrimenti
    «settimana prossima» verrebbe intercettato dalla regola di «settimana».
    """
    today = today or date.today()
    q = _fold(query)

    def has(*needles: str) -> bool:
        return any(f" {n} " in q for n in needles)

    # ── giorni singoli ──────────────────────────────────────────────────────
    if has("dopodomani", "day after tomorrow", "apres demain"):
        d = today + timedelta(days=2)
        return Timeframe(d, d, "dopodomani")
    if has("domani", "tomorrow", "demain"):
        d = today + timedelta(days=1)
        return Timeframe(d, d, "domani")
    if has("ieri", "yesterday", "hier"):
        d = today - timedelta(days=1)
        return Timeframe(d, d, "ieri")
    if has("oggi", "today", "aujourd hui", "in giornata", "stasera", "stamattina",
           "questo pomeriggio", "tonight", "this evening"):
        return Timeframe(today, today, "oggi")

    # ── settimane ───────────────────────────────────────────────────────────
    # "la settimana prossima" e "la prossima settimana" sono entrambe correnti:
    # l'aggettivo sta prima o dopo il nome a seconda di chi scrive.
    if has("settimana prossima", "prossima settimana", "next week",
           "semaine prochaine", "prochaine semaine"):
        w = _week(today, 1)
        return w._replace(label="settimana prossima")
    if has("settimana scorsa", "scorsa settimana", "settimana passata",
           "last week", "semaine derniere", "derniere semaine"):
        w = _week(today, -1)
        return w._replace(label="settimana scorsa")
    if has("questa settimana", "sta settimana", "this week", "cette semaine",
           "in settimana", "della settimana", "settimana corrente"):
        w = _week(today)
        return w._replace(label="questa settimana")

    # ── fine settimana ──────────────────────────────────────────────────────
    if has("weekend", "week end", "fine settimana", "finesettimana"):
        # il sabato che viene; se oggi è già sabato o domenica, questo.
        sat = today + timedelta(days=(5 - today.weekday()) % 7)
        return Timeframe(sat, sat + timedelta(days=1), "weekend")

    # ── mesi ────────────────────────────────────────────────────────────────
    if has("mese prossimo", "prossimo mese", "next month", "mois prochain"):
        m = _month_bounds(today.year + (today.month == 12), (today.month % 12) + 1)
        return m._replace(label="mese prossimo")
    if has("mese scorso", "scorso mese", "last month", "mois dernier"):
        prev = date(today.year, today.month, 1) - timedelta(days=1)
        return _month_bounds(prev.year, prev.month)._replace(label="mese scorso")
    if has("questo mese", "this month", "ce mois", "del mese", "mese corrente"):
        return _month_bounds(today.year, today.month)._replace(label="questo mese")

    # ── "prossimi N giorni / settimane / mesi" ──────────────────────────────
    m = re.search(r"\b(?:prossim\w+|next|prochain\w*)\s+(\d{1,3})\s+"
                  r"(giorn\w+|settiman\w+|mes\w+|day|days|week|weeks|month|months|"
                  r"jour\w*|semaine\w*|mois)\b", q)
    if not m:
        m = re.search(r"\b(\d{1,3})\s+(giorn\w+|settiman\w+|mes\w+|day|days|week|weeks|"
                      r"month|months|jour\w*|semaine\w*|mois)\s+(?:prossim\w+|"
                      r"a venire|to come|next|prochain\w*)\b", q)
    if m:
        n = int(m.group(1))
        unit = m.group(2)
        if unit.startswith(("settiman", "week", "semaine")):
            days = n * 7
        elif unit.startswith(("mes", "month", "mois")):
            days = n * 30
        else:
            days = n
        days = max(1, min(days, 400))
        return Timeframe(today, today + timedelta(days=days), f"prossimi {days} giorni")

    if has("prossimi giorni", "nei prossimi giorni", "coming days", "jours a venir"):
        return Timeframe(today, today + timedelta(days=7), "prossimi 7 giorni")
    if has("prossime settimane", "coming weeks"):
        return Timeframe(today, today + timedelta(days=21), "prossime settimane")

    # ── data esplicita ──────────────────────────────────────────────────────
    m = re.search(r"\b(\d{4})\s(\d{1,2})\s(\d{1,2})\b", q)      # ISO (i '-' sono già spazi
    if m:                                                        # dopo _fold)
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return Timeframe(d, d, d.isoformat())
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})\s(\d{1,2})\s(\d{4})\b", q)      # gg/mm/aaaa
    if m:
        try:
            d = date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
            return Timeframe(d, d, d.isoformat())
        except ValueError:
            pass

    # ── mese nominato ───────────────────────────────────────────────────────
    # "a settembre" detto a settembre significa questo mese; detto a novembre
    # significa il settembre che viene, non quello passato. È la convenzione
    # dell'agenda: si guarda avanti salvo che il verbo dica il contrario, e qui
    # non abbiamo il verbo — quindi avanti, che è il caso utile.
    for name, num in _MONTHS.items():
        if f" {name} " in q:
            year = today.year if num >= today.month else today.year + 1
            ym = re.search(rf"\b{name}\s+(\d{{4}})\b", q)
            if ym:
                year = int(ym.group(1))
            return _month_bounds(year, num)._replace(label=name)

    return None


#: Finestra di ripiego per «cosa ho in agenda?»: da ieri (un evento di oggi
#: appena passato è ancora una risposta) a un mese avanti. Stesso default di
#: `/v1/calendar/events`.
FALLBACK_BACK_DAYS = 1
FALLBACK_FWD_DAYS = 30

#: Espressioni che dichiarano che la domanda guarda INDIETRO.
#:
#: Sono espressioni, non parole nude, e la differenza conta. «ultimo» da solo
#: compare in «l'ultimo giorno del mese», che è futuro; «passato» compare in
#: «il mese passato», che qui non arriva nemmeno perché `parse_timeframe` lo
#: intercetta prima con un intervallo esplicito. Quello che è inequivocabile è
#: il passato prossimo con la prima persona («ho visto», «ci siamo visti»,
#: «did I see») e le locuzioni di ultimità («ultima volta», «last time»).
RETROSPECTIVE_PATTERNS = (
    # italiano — il passato prossimo è il segnale più forte della lingua
    "ultima volta", "ultime volte", "volta scorsa", "scorsa volta",
    "l ultimo", "l ultima", "ultimo incontro", "ultima visita",
    "ho visto", "ho incontrato", "ho conosciuto", "ho sentito",
    "ci siamo visti", "ci siamo incontrati", "l ho vista", "l ho visto",
    "sono stato", "sono stata", "siamo stati", "siamo andati",
    "ho avuto", "abbiamo avuto", "e stata l ultima", "piu recente",
    "in passato", "ultimamente", "di recente", "recentemente",
    # inglese
    "last time", "last saw", "last met", "did i see", "did i meet",
    "have i seen", "have i met", "most recent", "i last",
    # francese
    "derniere fois", "dernier rendez vous", "ai je vu", "ai je rencontre",
    "on s est vus", "plus recent", "plus recente", "recemment",
)


def is_retrospective(query: str) -> bool:
    """La domanda guarda al passato senza dire quanto indietro?

    Da sola questa funzione NON accende niente: è solo un modificatore della
    DIREZIONE del ripiego, che si applica a una finestra che si sarebbe aperta
    comunque. È una proprietà voluta — significa che un falso positivo qui non
    può accendere il layer su una domanda che non lo accendeva già, al massimo
    gira il verso di una finestra che era destinata a essere sbagliata in un
    verso o nell'altro.
    """
    q = _fold(query)
    return any(f" {p} " in q for p in RETROSPECTIVE_PATTERNS)


#: Parole che non possono essere il SOGGETTO di un evento, e che quindi vanno
#: tolte prima di cercare i termini della domanda nel titolo di un evento.
#: Funzionali, interrogative, ausiliari e verbi di incontro nelle tre lingue.
#: I termini di calendario e i nomi dei mesi si tolgono a parte, perché sono
#: già liste di questo modulo: «incontro» è nella domanda perché descrive il
#: TIPO di cosa cercata, non il suo soggetto, e un evento intitolato
#: «Incontro condominio» non è una risposta a «quando ho visto Bob».
STOPWORDS = frozenset("""
quando che cosa come chi dove perche qual quale quali quanto quanta quanti quante
ho hai ha abbiamo avete hanno avuto sono sei siamo siete stato stata stati state
era erano essere stare fare fatto fatta visto vista visti viste vedere
incontrato incontrata conosciuto sentito parlato andato andata andati stata
il lo la i gli le un uno una di del dello della dei degli delle da dal dallo
dalla dai dagli dalle in nel nello nella nei negli nelle con col su sul sullo
sulla sui sugli sulle per tra fra a al allo alla ai agli alle
mi ti si ci vi me te se ne lo non piu meno molto poco tanto gia ancora
mio mia miei mie tuo tua tuoi tue suo sua suoi sue nostro nostra nostri nostre
questo questa questi queste quello quella quelli quelle stesso stessa
ultimo ultima ultimi ultime volta volte scorso scorsa scorsi scorse passato
recente recenti recentemente ultimamente prossimo prossima prossimi prossime
e o ma se anche pero quindi allora ecco cioe circa verso dopo prima durante
when what who whom where why which how did do does done have has had was were
is are am been being see saw seen meet met know knew last time times recent
most the a an of in on at to with for from by about into over after before
i my me mine we our us you your it its they them their he she his her
and or but if then so than that this these those there here just still
quand quoi qui ou pourquoi quel quelle quels quelles combien comment
ai as avons avez ont eu suis est sommes etes sont etait etaient ete
je mon ma mes ton ta tes son sa ses notre nos votre vos leur leurs nous vous
le la les un une des du de dans avec pour sur sous par chez vers apres avant
dernier derniere derniers dernieres fois vu vue rencontre connu
et ou mais donc car ne pas plus moins tres deja encore
""".split())


def content_terms(query: str, max_terms: int = 6) -> list:
    """I termini della domanda che possono comparire nel TITOLO di un evento.

    Serve al ramo retrospettivo e solo a quello. La differenza è di natura,
    non di grado: con una finestra esplicita («questa settimana») la finestra
    *è* la domanda, e restituire tutti gli eventi che ci cadono dentro è la
    risposta giusta. «Quando ho visto Bob l'ultima volta» non è invece una
    richiesta di elenco: è una ricerca per soggetto con una direzione
    temporale. Restituire gli otto eventi più recenti a prescindere dal
    soggetto è lo stesso falso positivo di prima, solo girato all'indietro.

    Se non resta nessun termine — «cosa ho fatto ultimamente?» — la lista è
    vuota e chi la consuma non filtra: quella domanda l'elenco lo vuole
    davvero.
    """
    out = []
    for w in _fold(query).split():
        if len(w) < 3 or w.isdigit():
            continue
        if w in STOPWORDS or w in CALENDAR_TERMS or w in _MONTHS:
            continue
        if w not in out:
            out.append(w)
        if len(out) >= max_terms:
            break
    return out


#: Quanto indietro guarda il ripiego retrospettivo. Un anno, perché «l'ultima
#: volta che ho visto X» con una finestra da tre mesi risponderebbe «non
#: risulta» a chiunque si veda meno di quattro volte l'anno — cioè darebbe una
#: negazione falsa, che è peggio del silenzio.
#:
#: Non è un tetto nuovo: `parse_timeframe` accetta già finestre fino a 400
#: giorni (`min(days, 400)` sul ramo «prossimi N giorni»), quindi una richiesta
#: CalDAV di quella ampiezza è già nel dominio ammesso e misurato di questo
#: codice. Il costo del ramo, comunque, non è la larghezza della finestra ma
#: quanti eventi entrano nella fusione: `content_terms` li riduce a quelli che
#: nominano davvero il soggetto, che è quasi sempre zero o uno.
RETRO_BACK_DAYS = 365
#: Un evento di oggi appena passato è ancora «l'ultima volta».
RETRO_FWD_DAYS = 0


def calendar_window(query: str, today: Optional[date] = None) -> Optional[Timeframe]:
    """La finestra su cui interrogare il calendario, o None per non interrogarlo.

    Due condizioni, in OR:
      - la domanda contiene un'espressione temporale → quella finestra;
      - la domanda nomina il calendario senza dire quando → finestra di ripiego,
        in avanti se la domanda guarda avanti e INDIETRO se guarda indietro
        (`retrospective`), che è il difetto chiuso qui sotto.

    Che una domanda temporale QUALSIASI accenda il layer (per esempio «quanto ho
    speso questa settimana», che è una domanda di finanza) è una scelta, non una
    svista: il costo è una chiamata CalDAV da ~1,1 s dentro un fan-out che ne
    dura già 1,5 per il layer documenti, quindi non allunga la richiesta, e al
    massimo due o tre eventi entrano nei dodici risultati. Il caso opposto —
    pretendere di riconoscere l'intento prima di guardare — è quello che oggi
    lascia senza risposta «cosa ho questa settimana», che di parole da
    calendario non ne ha nessuna.
    """
    today = today or date.today()
    tf = parse_timeframe(query, today)
    if tf is not None:
        return tf
    if has_calendar_intent(query):
        # Il ripiego ha una DIREZIONE, e prima non ce l'aveva. Una domanda come
        # «quando ho visto Bob ultima volta incontro» riceveva gli eventi dei
        # giorni successivi: eventi FUTURI per una domanda sul passato, e
        # nessuno su Bob. Il parser aveva fatto la cosa giusta — `parse_timeframe`
        # restituiva None, perché «ultima volta» non è un intervallo — ma
        # `has_calendar_intent` scattava su «incontro» e apriva l'unica
        # finestra che questa funzione sapeva aprire: ieri → +30 giorni.
        if is_retrospective(query):
            return Timeframe(today - timedelta(days=RETRO_BACK_DAYS),
                             today + timedelta(days=RETRO_FWD_DAYS),
                             "ultimi 12 mesi", explicit=False, retrospective=True)
        return Timeframe(today - timedelta(days=FALLBACK_BACK_DAYS),
                         today + timedelta(days=FALLBACK_FWD_DAYS),
                         "prossime settimane", explicit=False)
    return None
