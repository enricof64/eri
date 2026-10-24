"""Date in italiano per il modello, con il giorno della settimana CALCOLATO.

Perche' esiste: gli strumenti davano «04/10 17:59» e il modello ci ha messo
un giorno della settimana a caso («giovedì 4 ottobre», ed era domenica). Un
LLM non sa fare il calendario a mente: il giorno della settimana va scritto
dal codice, nel fuso di casa (`ASSIST_TZ`), cosi' il modello lo ripete e
basta.

    quando(dt)      -> "oggi alle 17:59" | "ieri alle 08:10"
                       | "domenica 4 ottobre alle 17:59" (| "... 2025 alle ...")
    giorno(d)       -> "domenica 4 ottobre" (anno solo se diverso da quello corrente)
    quando_iso(s)   -> come quando(), da una stringa ISO 8601 ("" se illeggibile)
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional, Union
from zoneinfo import ZoneInfo

from .config import settings

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto",
        "settembre", "ottobre", "novembre", "dicembre"]


def tz() -> ZoneInfo:
    try:
        return ZoneInfo(settings().timezone)
    except Exception:  # noqa: BLE001 — fuso sbagliato nell'ambiente: meglio Parigi che un crash
        return ZoneInfo("Europe/Paris")


def _now(now: Optional[datetime], zone: ZoneInfo) -> datetime:
    return (now or datetime.now(zone)).astimezone(zone)


def giorno(d: Union[date, datetime], now: Optional[datetime] = None,
           year: Optional[bool] = None) -> str:
    """«domenica 4 ottobre»; l'anno si aggiunge se diverso da quello di `now`
    (o sempre/mai con `year=True/False`)."""
    if isinstance(d, datetime):
        d = d.date()
    ref = _now(now, tz()).date()
    s = f"{GIORNI[d.weekday()]} {d.day} {MESI[d.month - 1]}"
    if year or (year is None and d.year != ref.year):
        s += f" {d.year}"
    return s


def quando(dt: datetime, now: Optional[datetime] = None, relative: bool = True) -> str:
    """Data e ora leggibili nel fuso di casa. `relative`: «oggi»/«ieri»/«domani»
    al posto della data quando si puo' (sono inequivocabili)."""
    zone = tz()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=zone)
    loc = dt.astimezone(zone)
    ref = _now(now, zone)
    hm = loc.strftime("%H:%M")
    if relative:
        delta = (loc.date() - ref.date()).days
        if delta == 0:
            return f"oggi alle {hm}"
        if delta == -1:
            return f"ieri alle {hm}"
        if delta == 1:
            return f"domani alle {hm}"
    return f"{giorno(loc, ref)} alle {hm}"


def quando_iso(iso: Optional[str], now: Optional[datetime] = None, relative: bool = True) -> str:
    if not iso:
        return ""
    try:
        dt = datetime.fromisoformat(str(iso).strip().replace("Z", "+00:00"))
    except ValueError:
        return ""
    return quando(dt, now, relative)
