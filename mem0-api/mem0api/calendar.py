"""CalDAV calendar read/write (/v1/calendar)."""

from brain_core.connectors.caldav import (
    collection_url as _caldav_collection_url,
    collections_home as _caldav_collections_home,
    creds_for as _caldav_creds,
    dav_root as _caldav_dav_root,
    has_calendar as _caldav_has_calendar,
    parse_collections as _caldav_parse_collections,
)
from brain_core.retrieval import calendar_sources
from brain_core.scopes import labels as _labels
from datetime import datetime, timedelta
from fastapi import APIRouter, HTTPException
from typing import Any, Dict, List, Optional, Tuple
from .config import CALDAV_FAMILY_CALENDARS, CALDAV_OWNER, NC_PASS, NC_URL, NC_USER, SHARED_SCOPE
from .identity import merge_scopes, norm_user, service_config
from .models import CalendarEventCreate, CalendarEventUpdate
from .swr import invalidate as swr_invalidate

router = APIRouter()

def _caldav_shared_borrowed(user: str) -> bool:
    """`user` e' lo scope condiviso che legge le collezioni in allowlist
    dell'agenda di CALDAV_OWNER (non ne ha una propria)."""
    return (CALDAV_OWNER != SHARED_SCOPE and _labels.shared_calendar_borrowed(
        user, shared_scope=SHARED_SCOPE, allowlist=CALDAV_FAMILY_CALENDARS,
        shared_has_own=bool(service_config(SHARED_SCOPE, "caldav"))))

def _cal_only(owner: str):
    """Filtro sulle collezioni di un'agenda: l'allowlist se `owner` la prende in
    prestito, altrimenti None (tutte)."""
    return CALDAV_FAMILY_CALENDARS if _caldav_shared_borrowed(owner) else None

def _caldav_creds_for(user: str) -> tuple:
    """(url, utente, password) del calendario DI `user`.

    La regola vive in brain_core (`connectors/caldav.creds_for`) perché la usa
    anche mem0-ingest: se i due servizi la scrivessero due volte e divergessero,
    l'ingest indicizzerebbe il calendario di un utente e /v1/ask ne leggerebbe
    un altro, senza che niente sollevi nulla.
    """
    u = (user or "").strip().lower()
    if _caldav_shared_borrowed(u):
        # Le credenziali del proprietario; `_cal_only` restringe poi alle
        # collezioni in allowlist. calendar_sources deduplica per credenziali,
        # quindi il proprietario stesso continua a vederle come sue.
        return _caldav_creds_for(CALDAV_OWNER)
    cfg = service_config(u, "caldav")
    # Chi non ha collegato un calendario non ne ha uno, anche se ha credenziali
    # Nextcloud che funzionerebbero: `_caldav_has_calendar` tiene l'insieme
    # identico a quello che l'ingest indicizza. Vedi la sua docstring — su
    # questo brain la scorciatoia attribuirebbe a `alice` l'agenda di `family`.
    if not _caldav_has_calendar(u, cfg, CALDAV_OWNER):
        return ("", "", "")
    return _caldav_creds(u, cfg, service_config(u, "nextcloud"),
                         (NC_URL, NC_USER, NC_PASS), CALDAV_OWNER)

_CALDAV_PROPFIND = (
    '<d:propfind xmlns:d="DAV:" xmlns:cs="http://calendarserver.org/ns/">'
    '<d:prop><d:resourcetype/><d:displayname/><cs:getctag/></d:prop></d:propfind>')


def _caldav_calendars(creds: Optional[tuple] = None, only=None):
    """I calendari di un'agenda (sync — chiamare solo da endpoint sync, FastAPI
    li manda nel threadpool).

    `creds` assente = le credenziali del compose, cioè il comportamento che
    avevano gli endpoint /v1/calendar/* prima che il calendario diventasse
    per-utente. /v1/ask passa invece quelle di chi fa la domanda.

    Le collezioni si enumerano per HREF, con un PROPFIND, e non più con
    `client.principal().calendars()`. Non è un dettaglio di stile: python-caldav
    ricostruisce l'URL di ogni calendario dal suo display name, e su un nome che
    contiene caratteri da codificare produce un URL che il server non risolve.
    Gli import da Google Calendar, per esempio, rispondevano **404** a ogni
    `search()`, gli altri calendari no: i loro eventi sparivano in silenzio,
    perché `_calendar_events` mette l'errore in `calendar_errors` e risponde
    comunque 200. Vedi `brain_core.connectors.caldav.parse_collections` per la
    codifica esatta; è la stessa enumerazione che l'ingest fa da sempre, ed è il
    motivo per cui l'ingest quei due calendari li ha sempre indicizzati.
    """
    import caldav
    import httpx as _httpx
    url, user, password = creds if creds is not None else (NC_URL, NC_USER, NC_PASS)
    if not (url and user and password):
        raise HTTPException(503, "Nextcloud CalDAV is not configured")
    client = caldav.DAVClient(url=_caldav_dav_root(url),
                              username=user, password=password)
    home, origin = _caldav_collections_home(url, user)
    r = _httpx.request("PROPFIND", home, content=_CALDAV_PROPFIND, auth=(user, password),
                       headers={"Depth": "1", "Content-Type": "application/xml"}, timeout=30)
    if r.status_code >= 400:
        raise HTTPException(502, f"CalDAV PROPFIND {home}: HTTP {r.status_code}")
    # Senza display name non sono calendari mostrabili né selezionabili per nome
    # (inbox, outbox, trashbin): è lo stesso filtro di prima, spostato qui.
    # `only`: allowlist delle collezioni condivise (vedi `_cal_only`). None =
    # tutte; un insieme = solo quelle che vi compaiono per nome o per URI.
    return [caldav.Calendar(client=client, url=_caldav_collection_url(href, origin), name=name)
            for href, name, _ctag in _caldav_parse_collections(r.text, home)
            if name and (only is None or _labels.collection_is_shared(href, name, only))]


def _caldav_sources(user_id: str) -> List[Tuple[str, tuple]]:
    """[(proprietario, credenziali)] delle agende leggibili da `user_id`.

    Stessa identica risoluzione del layer `calendar` di /v1/ask — `merge_scopes`
    più `creds_for`, deduplicata — e per la stessa ragione: fino al 2026-09-03
    gli endpoint /v1/calendar/* e /v1/today leggevano le NC_* del compose
    QUALUNQUE fosse l'utente. La dashboard di Bob mostrava l'agenda di
    `family` come se fosse la sua, e il suo calendario personale non compariva
    da nessuna parte. Nessuna eccezione, nessun log, HTTP 200: il difetto è
    interamente nella risposta.

    L'ordine conta e non è casuale: il richiedente è sempre in testa (è
    l'invariante di `merge_scopes`), quindi le scritture — che devono finire su
    UNA agenda sola — vanno sulla propria se ce l'ha, e sulla condivisa solo se
    non ne ha una. Prima di questo cambio finivano sempre sulla condivisa.
    """
    return calendar_sources(merge_scopes((user_id or "").strip().lower()),
                            _caldav_creds_for)

# ── Nextcloud calendar proxy (CalDAV read/write) ─────────────────────────────
# Sync endpoints on purpose: python-caldav is sync, FastAPI threadpools them.

def _cal_local_tz():
    return datetime.now().astimezone().tzinfo

def _cal_parse_when(s: str, all_day: bool):
    from datetime import date as _date
    s = (s or "").strip()
    if all_day or len(s) <= 10:
        return _date.fromisoformat(s[:10])
    dt = datetime.fromisoformat(s)
    return dt.replace(tzinfo=_cal_local_tz()) if dt.tzinfo is None else dt

def _cal_norm_vevent(comp, cal_name: str) -> Dict[str, Any]:
    def _txt(k):
        v = comp.get(k)
        return str(v) if v is not None else ""
    dtstart, dtend = comp.get("DTSTART"), comp.get("DTEND")
    all_day = bool(dtstart is not None and not isinstance(dtstart.dt, datetime))
    def _iso(d):
        return d.dt.isoformat() if d is not None else ""
    return {"uid": _txt("UID"), "calendar": cal_name, "summary": _txt("SUMMARY"),
            "start": _iso(dtstart), "end": _iso(dtend), "all_day": all_day,
            "location": _txt("LOCATION"), "description": _txt("DESCRIPTION"),
            # TRANSP:TRANSPARENT = «Mostra come: Libero» (also what the Google mirror writes): not busy.
            "transparent": _txt("TRANSP").upper() == "TRANSPARENT"}

def _cal_find_event(uid: str, user_id: str):
    """L'evento e il calendario che lo contiene, cercandolo in TUTTE le agende
    leggibili da `user_id` e non solo nella prima.

    Modificare o cancellare deve poter agire su un appuntamento del calendario
    condiviso anche quando chi lo fa ha un'agenda propria: cercarlo nella sola
    agenda di scrittura darebbe un 404 su un evento che l'utente sta vedendo.
    """
    for _owner, creds in _caldav_sources(user_id):
        for cal in _caldav_calendars(creds, only=_cal_only(_owner)):
            try:
                return cal.event_by_uid(uid), cal
            except Exception:
                continue
    raise HTTPException(404, f"event '{uid}' not found in any calendar",
                        headers={"X-Error-Code": "calendar.event_not_found"})

def _cal_pick_calendar(user_id: str, name: Optional[str]):
    """Il calendario su cui creare un evento per `user_id`.

    Con un nome, si cerca in tutte le agende leggibili: un evento può nascere
    legittimamente sul calendario condiviso. Senza nome vince la prima agenda,
    che per `_caldav_sources` è la PROPRIA di chi scrive — prima del 2026-09-03
    era sempre e comunque quella del compose, anche per chi ne aveva una sua.
    """
    src = _caldav_sources(user_id)
    if not src:
        raise HTTPException(503, "Nextcloud CalDAV is not configured")
    for _owner, creds in src:
        cals = _caldav_calendars(creds, only=_cal_only(_owner))
        if not name:
            if cals:
                return cals[0]
            continue
        hit = next((c for c in cals if c.name == name), None)
        if hit is not None:
            return hit
    raise HTTPException(404, f"calendar '{name}' not found",
                        headers={"X-Error-Code": "calendar.not_found"})

@router.get("/v1/calendar/calendars")
def calendar_list_calendars(user_id: str = ""):
    u = norm_user(user_id)
    sources = _caldav_sources(u)
    # 503 e non una lista vuota: «non hai nessun calendario» e «non hai nessun
    # calendario CONFIGURATO» si leggono uguali nella UI, e il secondo è un
    # problema da risolvere, non uno stato normale.
    if not sources:
        raise HTTPException(503, "Nextcloud CalDAV is not configured")
    out = []
    for owner, creds in sources:
        # `owner` sul calendario, non solo il nome: due agende possono avere due
        # calendari con lo stesso display name, e senza il proprietario la UI
        # non potrebbe distinguerli né dire quale è condiviso.
        out.extend({"name": c.name, "url": str(c.url), "owner": owner}
                   for c in _caldav_calendars(creds, only=_cal_only(owner)))
    return {"calendars": out}

def _calendar_events(start: Optional[str] = None, end: Optional[str] = None,
                     calendar: Optional[str] = None,
                     creds: Optional[tuple] = None, only=None):
    """Eventi normalizzati nel range (default oggi-7 → +30gg), ricorrenze espanse.

    Separata dall'endpoint perché `creds` non può essere un parametro di query:
    è la porta d'ingresso per /v1/ask, che deve leggere il calendario DI CHI FA
    LA DOMANDA e non quello del compose. Con `creds=None` il comportamento è
    identico a prima.
    """
    tz = _cal_local_tz()
    d_start = (datetime.fromisoformat(start).replace(tzinfo=tz) if start
               else datetime.now(tz) - timedelta(days=7))
    d_end = (datetime.fromisoformat(end).replace(tzinfo=tz) if end
             else datetime.now(tz) + timedelta(days=30))
    if d_start.tzinfo is None: d_start = d_start.replace(tzinfo=tz)
    if d_end.tzinfo is None: d_end = d_end.replace(tzinfo=tz)
    out, cal_errors = [], []
    for cal in _caldav_calendars(creds, only=only):
        if calendar and cal.name != calendar:
            continue
        try:
            for ev in cal.search(start=d_start, end=d_end, event=True, expand=True):
                for comp in ev.icalendar_instance.walk("VEVENT"):
                    out.append(_cal_norm_vevent(comp, cal.name))
        except Exception as e:
            cal_errors.append(f"{cal.name}: {e}")
    out.sort(key=lambda x: x["start"])
    res: Dict[str, Any] = {"start": d_start.isoformat(), "end": d_end.isoformat(),
                           "count": len(out), "events": out}
    if cal_errors:
        res["calendar_errors"] = cal_errors
    return res

def _calendar_events_scoped(user_id: str, start: Optional[str] = None,
                            end: Optional[str] = None, calendar: Optional[str] = None):
    """Gli eventi di TUTTE le agende leggibili da `user_id`, in una lista sola.

    È l'ingresso degli endpoint e di /v1/today. `_calendar_events` resta a una
    agenda per volta perché /v1/ask le interroga in parallelo e marca ogni
    evento col proprio proprietario; qui le agende sono poche (una o due) e
    seriali, dentro un endpoint che gira già nel threadpool.
    """
    sources = _caldav_sources(user_id)
    if not sources:
        raise HTTPException(503, "Nextcloud CalDAV is not configured")
    events: List[Dict[str, Any]] = []
    errors: List[str] = []
    res: Dict[str, Any] = {}
    for owner, creds in sources:
        r = _calendar_events(start=start, end=end, calendar=calendar, creds=creds,
                             only=_cal_only(owner))
        res = {"start": r["start"], "end": r["end"]}
        events.extend({**ev, "owner": owner} for ev in r.get("events", []))
        errors.extend(f"{owner}: {e}" for e in r.get("calendar_errors", []))
    events.sort(key=lambda x: x["start"])
    res.update({"count": len(events), "events": events,
                "users": [o for o, _ in sources]})
    if errors:
        res["calendar_errors"] = errors
    return res

@router.get("/v1/calendar/events")
def calendar_list_events(start: Optional[str] = None, end: Optional[str] = None,
                         calendar: Optional[str] = None,
                         user_id: str = ""):
    """Eventi normalizzati nel range (default oggi-7 → +30gg), ricorrenze espanse.

    `user_id` non ha un default innocuo: senza, questo endpoint leggeva le NC_*
    del compose per chiunque, e la dashboard di un secondo utente mostrava
    l'agenda condivisa come propria.
    """
    return _calendar_events_scoped(norm_user(user_id), start=start, end=end,
                                   calendar=calendar)

@router.post("/v1/calendar/events")
def calendar_create_event(req: CalendarEventCreate):
    cal = _cal_pick_calendar(norm_user(req.user_id), req.calendar)
    dtstart = _cal_parse_when(req.start, req.all_day)
    if req.end:
        dtend = _cal_parse_when(req.end, req.all_day)
    elif req.all_day:
        dtend = dtstart + timedelta(days=1)   # DTEND esclusivo per gli all-day
    else:
        dtend = dtstart + timedelta(hours=1)
    kwargs: Dict[str, Any] = {"summary": req.summary, "dtstart": dtstart, "dtend": dtend}
    if req.location: kwargs["location"] = req.location
    if req.description: kwargs["description"] = req.description
    # Free/busy on the event itself: «Libero» is TRANSPARENT, the default (opaque) is busy.
    if req.transparent:
        kwargs["transp"] = "TRANSPARENT"
    ev = cal.save_event(**kwargs)
    swr_invalidate(f"today:{norm_user(req.user_id)}:events")
    comp = ev.icalendar_component
    if req.alarm_minutes is not None:
        _cal_add_alarm(ev, comp, req.summary, req.alarm_minutes)
    return _cal_norm_vevent(comp, cal.name)


def _cal_add_alarm(ev, comp, summary: str, minutes: int) -> bool:
    """Add a DISPLAY alarm `minutes` before the start. Best effort: the event
    exists anyway, a server that refuses alarms keeps it without one."""
    try:
        from icalendar import Alarm
        a = Alarm()
        a.add("ACTION", "DISPLAY")
        a.add("DESCRIPTION", summary or "Promemoria")
        a.add("TRIGGER", timedelta(minutes=-int(minutes)))
        comp.add_component(a)
        ev.save()
        return True
    except Exception as e:  # noqa: BLE001
        print(f"calendar: allarme non aggiunto all evento ({type(e).__name__})")
        return False

@router.patch("/v1/calendar/events/{uid}")
def calendar_update_event(uid: str, req: CalendarEventUpdate):
    ev, cal = _cal_find_event(uid, norm_user(req.user_id))
    comp = ev.icalendar_component
    cur_all_day = bool(comp.get("DTSTART") is not None
                       and not isinstance(comp.get("DTSTART").dt, datetime))
    all_day = req.all_day if req.all_day is not None else cur_all_day
    for key, val in (("SUMMARY", req.summary), ("LOCATION", req.location),
                     ("DESCRIPTION", req.description)):
        if val is not None:
            comp.pop(key, None)
            if val != "":
                comp.add(key, val)
    if req.start is not None or req.all_day is not None:
        start_src = req.start or (comp.get("DTSTART").dt.isoformat() if comp.get("DTSTART") else "")
        comp.pop("DTSTART", None)
        comp.add("DTSTART", _cal_parse_when(start_src, all_day))
    if req.end is not None or req.all_day is not None:
        end_src = req.end or (comp.get("DTEND").dt.isoformat() if comp.get("DTEND") else "")
        if end_src:
            comp.pop("DTEND", None)
            comp.add("DTEND", _cal_parse_when(end_src, all_day))
    ev.save()
    swr_invalidate(f"today:{norm_user(req.user_id)}:events")
    return _cal_norm_vevent(comp, cal.name)

@router.delete("/v1/calendar/events/{uid}")
def calendar_delete_event(uid: str, user_id: str = ""):
    ev, cal = _cal_find_event(uid, norm_user(user_id))
    ev.delete()
    swr_invalidate(f"today:{norm_user(user_id)}:events")
    return {"deleted": uid, "calendar": cal.name}
