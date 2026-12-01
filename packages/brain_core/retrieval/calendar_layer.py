# SPDX-License-Identifier: AGPL-3.0-only
"""Dagli eventi CalDAV normalizzati ai risultati del layer `calendar` di /v1/ask.

Sta qui, e non dentro `mem0-api/server.py`, per la stessa ragione della
fusione: dentro server.py non è collaudabile senza tirare su FastAPI, mem0,
psycopg2 e un server CalDAV. E i difetti di questo pezzo sono tutti del tipo
che NON solleva eccezioni — un evento duplicato, una data letta male, cinquanta
compleanni che sfrattano tutto il resto dai dodici risultati — cioè quelli che
un test è l'unico modo di vedere.
"""
from datetime import date
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from .timeframe import fold_text


def calendar_sources(users: Sequence[str],
                     creds_for: Callable[[str], Tuple[str, str, str]]) -> List[Tuple[str, tuple]]:
    """[(proprietario, credenziali)] da interrogare per una domanda di `users`.

    `users` è lo scope di chi fa la domanda — sé stesso più i contenitori
    condivisi — nello stesso ordine con cui /v1/ask interroga le memorie. Il
    calendario segue quella regola e non una variabile d'ambiente: ancorarlo a
    CALDAV_OWNER è il difetto che questa funzione esiste per rendere visibile,
    perché non ne produce nessuno. Bob riceveva l'agenda di `family`, mai la
    propria, e la risposta arrivava senza errori né log — dati di qualcun altro
    presentati come suoi.

    Le credenziali si deduplicano perché due scope possono risolvere alla stessa
    agenda: l'utente storico e `family` ripiegano entrambi sulle NC_* del
    compose, e interrogarla due volte costerebbe una seconda chiamata CalDAV da
    ~1 s per gli stessi identici eventi. Vince il primo in `users`, cioè il
    richiedente: se l'agenda è anche sua, è sua, non «condivisa».
    """
    out: List[Tuple[str, tuple]] = []
    seen = set()
    for uid in users:
        creds = tuple(creds_for(uid))
        if not all(creds) or creds in seen:
            continue
        seen.add(creds)
        out.append((uid, creds))
    return out


#: Quanti eventi al massimo il layer immette nella fusione. La fusione
#: restituisce dodici risultati in tutto: senza tetto, una finestra da un mese
#: con quaranta eventi li occuperebbe tutti e /v1/ask smetterebbe di essere
#: unificato. Otto lascia comunque spazio a memorie, documenti e task.
MAX_EVENTS = 8


def _day(iso: str) -> str:
    """Il giorno YYYY-MM-DD di un DTSTART, che può essere data o data+ora."""
    s = (iso or "")[:10]
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        try:
            date.fromisoformat(s)
            return s
        except ValueError:
            return ""
    return ""


def _time(ev: Dict) -> str:
    if ev.get("all_day"):
        return ""
    s = ev.get("start") or ""
    return s[11:16] if len(s) >= 16 and s[10] == "T" else ""


def event_text(ev: Dict) -> str:
    """Una riga leggibile da un modello: cosa, quando, dove.

    La data ci sta DENTRO, non solo nel campo `date`: chi consuma /v1/ask
    (l'MCP, /v1/ask/answer) impagina il solo `text` negli estratti, quindi un
    evento senza data nel testo diventa «hai SEMINARIO» senza dire quando.
    """
    day = _day(ev.get("start") or "")
    hhmm = _time(ev)
    when = day + (f" {hhmm}" if hhmm else "")
    parts = [f"Evento: {(ev.get('summary') or '(senza titolo)').strip()}"]
    if when:
        parts.append(f"Quando: {when}" + (" (giornata intera)" if ev.get("all_day") and day else ""))
    if (ev.get("location") or "").strip():
        parts.append(f"Dove: {ev['location'].strip()[:120]}")
    if (ev.get("calendar") or "").strip():
        parts.append(f"Calendario: {ev['calendar'].strip()}")
    desc = " ".join((ev.get("description") or "").split())
    if desc:
        parts.append(desc[:300])
    return "\n".join(parts)


def dedup_key(ev: Dict) -> str:
    """Identità di un appuntamento: titolo normalizzato + istante di inizio.

    NON l'UID. Lo stesso appuntamento copiato in due calendari (per esempio
    uno personale e uno condiviso) arriva due volte, con UID DIVERSI. Non è la
    stessa risorsa CalDAV vista due volte: è lo stesso appuntamento in due
    calendari, che per chi fa la domanda è un evento solo. Una deduplica per
    UID lo lascia passare tutte e due le volte, ed è quello che faceva la prima
    versione di questa funzione: due dei dodici risultati di /v1/ask spesi per
    la stessa frase.

    L'istante di inizio nella chiave è ciò che tiene distinte le ricorrenze:
    un compleanno annuale ha lo stesso titolo in venti occorrenze.

    Il prezzo: due appuntamenti davvero diversi con lo stesso titolo alla stessa
    ora vengono fusi. Sono indistinguibili anche per un umano che legga la
    risposta, quindi mostrarne uno solo non toglie informazione.
    """
    title = " ".join((ev.get("summary") or "").lower().split())
    return f"{title}|{(ev.get('start') or '').strip()}"


def event_mentions(ev: Dict, terms: Sequence[str]) -> bool:
    """L'evento nomina almeno uno dei termini della domanda?

    Guarda titolo, descrizione, luogo e calendario — cioè tutto il testo che
    `event_text` mostrerebbe. Il confronto passa da `fold_text`, la stessa
    normalizzazione che ha prodotto i termini: due normalizzazioni diverse non
    solleverebbero niente, smetterebbero solo di trovare «Bob» dentro
    «Bob Esempio».

    Un termine lungo vale anche come prefisso («dentist» → «dentista»), uno
    corto no: su tre o quattro lettere il prefisso pesca qualunque cosa.
    """
    if not terms:
        return True
    hay = fold_text(" ".join(str(ev.get(k) or "") for k in
                             ("summary", "description", "location", "calendar")))
    return any(f" {t} " in hay or (len(t) >= 5 and f" {t}" in hay) for t in terms)


def events_to_items(events: Sequence[Dict], user_id: str, today: Optional[date] = None,
                    max_events: int = MAX_EVENTS,
                    match_terms: Sequence[str] = ()) -> List[Dict]:
    """Eventi CalDAV → item del layer `calendar`, i più vicini a oggi per primi.

    L'ordinamento è per DISTANZA da oggi, non cronologico. Su «cosa ho questo
    mese» chiesto il 28 la finestra parte dal 1º: in ordine cronologico gli otto
    posti se li prenderebbero gli eventi già passati, e la domanda riguarda
    quasi sempre quelli che devono ancora succedere. A parità di distanza vince
    il futuro, poi l'ordine cronologico, poi la chiave — deterministico, perché
    due giri della stessa query non devono dare due risposte diverse.

    `user_id` è il proprietario di DEFAULT. Da quando il calendario è per-utente
    (PR #8) una sola domanda interroga più agende — la propria e quelle degli
    scope condivisi — e gli eventi arrivano qui già mescolati: chi chiama marca
    ogni evento con `owner`, e quello vince sul default. Serve perché `user_id`
    dell'item è ciò che `normalise_by_scope` usa per distinguere il proprio dal
    condiviso, e ciò che l'MCP stampa come `[shared]`: attribuire tutto a un
    proprietario solo rimetterebbe l'etichetta sbagliata su metà degli eventi.

    `match_terms`, quando non è vuoto, tiene solo gli eventi che nominano uno
    di quei termini. Serve al ramo retrospettivo di `calendar_window`: lì la
    finestra da sola NON è la domanda. Su «quando ho visto Bob l'ultima
    volta» una finestra da un anno senza filtro immetterebbe nella fusione gli
    otto eventi più recenti qualunque essi siano — lo stesso falso positivo che
    in produzione produceva tre eventi futuri, solo girato all'indietro e
    quindi ancora più credibile. Vuoto = nessun filtro, che è il comportamento
    storico di ogni altro chiamante.
    """
    today = today or date.today()
    rows = []
    for ev in events:
        day = _day(ev.get("start") or "")
        if not day:
            continue
        if not event_mentions(ev, match_terms):
            continue
        delta = (date.fromisoformat(day) - today).days
        rows.append((abs(delta), 0 if delta >= 0 else 1, day,
                     dedup_key(ev), (ev.get("calendar") or ""),
                     str(ev.get("owner") or ""), ev))
    # Ordinare PRIMA di deduplicare, non dopo: deduplicando durante la scansione
    # il sopravvissuto di una coppia sarebbe quello arrivato per primo, cioè
    # dipenderebbe dall'ordine di iterazione dei calendari CalDAV — che non è
    # garantito. Con l'ordinamento davanti, il sopravvissuto è sempre lo stesso.
    # `owner` è in coda alla chiave per la stessa ragione, ora che un evento può
    # arrivare dall'agenda di due utenti diversi (lo stesso appuntamento sul
    # calendario personale e su quello di famiglia): senza, quale dei due
    # proprietari sopravvive dipenderebbe dall'ordine di `asyncio.gather`.
    rows.sort(key=lambda r: (r[0], r[1], r[2], r[3], r[4], r[5]))

    items, seen = [], set()
    for _, _, day, k, _cal, owner, ev in rows:
        if k in seen:
            continue
        seen.add(k)
        pos = len(items)
        if pos >= max_events:
            break
        items.append({
            "layer": "calendar",
            "id": f"calendar-{k}",
            "user_id": owner or user_id,
            "text": event_text(ev),
            # In-layer: il punteggio serve solo a ordinare fra eventi, e la
            # fusione poi usa il RANGO. Decrescente per conservare l'ordine
            # deciso qui sopra invece di lasciarlo ricalcolare a valle.
            "score": float(max_events - pos),
            "date": day,
            "meta": {"title": (ev.get("summary") or "").strip(),
                     "source": "caldav",
                     "calendar": ev.get("calendar"),
                     "uid": ev.get("uid"),
                     "start": ev.get("start"),
                     "all_day": bool(ev.get("all_day")),
                     "location": ev.get("location") or None},
        })
    return items


def window_iso(start: date, end: date, tzinfo=None):
    """Estremi da passare a /v1/calendar/events: giorni INTERI, fine inclusa.

    `end` come data nuda diventerebbe mezzanotte, e un evento del giorno finale
    resterebbe fuori: chiedendo «questa settimana» di lunedì, la domenica
    sparirebbe. Si chiude a 23:59:59 del giorno finale.
    """
    from datetime import datetime
    d0 = datetime.combine(start, datetime.min.time())
    d1 = datetime.combine(end, datetime.max.time())
    if tzinfo is not None:
        d0, d1 = d0.replace(tzinfo=tzinfo), d1.replace(tzinfo=tzinfo)
    return d0.isoformat(), d1.isoformat()
