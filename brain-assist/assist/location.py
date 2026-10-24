"""Posizione delle persone di casa: consenso, credenziali Dawarich, lettura.

Chiesto dal proprietario il 2026-10-07: «dove sono?», «dov'è Bob adesso?».

Tre regole, in quest'ordine:

1. **Consenso.** Chiedere la posizione di UN'ALTRA persona richiede che lei
   condivida con la famiglia (`share_with: ["family"]`). L'impostazione sta sul
   server (`LOCATION_SHARING_STORE`, default `/data/location_sharing.json`) e la
   cambia solo la persona stessa (o l'amministratore, e in quel caso la persona
   riceve una notifica). Due consensi distinti (audit 2026-10-11, finding 12):
   `share_with` apre la posizione ATTUALE; lo storico («dov'era ieri», «alle
   10», i punti della mappa) richiede in piu' `share_history: true`.
   Default: SPENTO per tutti (opt-in). `LOCATION_SHARE_DEFAULT_USERS` puo'
   accendere di default la sola posizione attuale per alcuni utenti; lo
   storico resta sempre una scelta esplicita.
   Pubblico: chi chiede deve essere MEMBRO di un gruppo con cui la persona
   condivide (registro, `memberships`); chi non si sa chi sia (mittente
   sconosciuto in un gruppo) non vede nessuno.
   Il consenso si controlla PRIMA delle credenziali: a chi non ha il consenso
   non si dice nemmeno se l'altra persona ha Dawarich.
2. **Credenziali della persona.** Ognuno ha il proprio account Dawarich: il
   connettore `dawarich` per-utente del registro di mem0-api
   (`GET /v1/internal/connections/dawarich`, token di servizio). Nessun
   ripiego sull'account di un altro.
3. **Onesta' sull'eta'.** Il «tempo reale» e' l'ultimo punto che il telefono
   ha mandato: si dice sempre quanto e' vecchio, e oltre `STALE_S` si avverte
   il modello di non dire «e' li' adesso».

Ogni lettura della posizione di un'altra persona si registra
(`LOCATION_LOOKUP_LOG`, JSONL, MAI coordinate) e, se la persona lo vuole
(default si'), le arriva una notifica «ERI ha mostrato la tua posizione a …».
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import brain, dates, http
from .auth import Principal, require_principal
from .config import settings
from .errors import ApiError

log = logging.getLogger("brain-assist.location")

SHARE_TARGETS = ("family",)
STALE_S = 30 * 60            # oltre: "non dire che e' li' adesso"
MOVING_MPS = 0.8             # ~3 km/h: sotto e' rumore del GPS
NOTIFY_THROTTLE_S = 15 * 60  # una notifica per coppia chi-chiede/chi-e'-cercato
CRED_TTL_S = 60.0


# ── consenso (file JSON in /data, come le preferenze delle notifiche) ───────

def _store_path() -> str:
    return os.getenv("LOCATION_SHARING_STORE", "/data/location_sharing.json")


def _log_path() -> str:
    return os.getenv("LOCATION_LOOKUP_LOG", "/data/location_lookups.jsonl")


_LOCK = asyncio.Lock()


def _load() -> Dict[str, Any]:
    try:
        with open(_store_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        # Fail-closed: un file illeggibile non deve accendere la condivisione
        # di nessuno. I default restano quelli del codice.
        log.exception("consenso posizione illeggibile: %s", _store_path())
        return {}


def _save(d: Dict[str, Any]) -> None:
    path = _store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


async def _default_on_users() -> List[str]:
    """Users whose CURRENT position is shared until they choose: only the
    ones listed in LOCATION_SHARE_DEFAULT_USERS. Unset/empty = nobody (it was
    the install's primary user until 2026-10-11: sharing by default is not
    consent)."""
    raw = os.getenv("LOCATION_SHARE_DEFAULT_USERS") or ""
    return [u.strip().lower() for u in raw.split(",") if u.strip()]


async def sharing(user_id: str) -> Dict[str, Any]:
    """Impostazione EFFETTIVA (scelta esplicita o default)."""
    raw = ((_load().get("users") or {}).get(user_id) or {})
    if isinstance(raw.get("share_with"), list):
        share = [s for s in raw["share_with"] if s in SHARE_TARGETS]
        explicit = True
    else:
        share = ["family"] if user_id in await _default_on_users() else []
        explicit = False
    nol = raw.get("notify_on_lookup")
    # history only together with an audience, and only when chosen explicitly
    hist = bool(share) and raw.get("share_history") is True
    return {"user_id": user_id, "share_with": share, "share_history": hist,
            "notify_on_lookup": True if nol is None else bool(nol),
            "explicit": explicit, "updated": raw.get("updated"),
            "updated_by": raw.get("updated_by")}


async def set_sharing(user_id: str, by: str, share_with: Optional[List[str]] = None,
                      notify_on_lookup: Optional[bool] = None,
                      share_history: Optional[bool] = None) -> Dict[str, Any]:
    if share_with is not None:
        bad = [s for s in share_with if s not in SHARE_TARGETS]
        if bad:
            raise ApiError(422, "location.share_with",
                           f"unknown target(s) {bad} (allowed: {list(SHARE_TARGETS)} or [])")
    async with _LOCK:
        d = _load()
        cur = d.setdefault("users", {}).setdefault(user_id, {})
        if share_with is not None:
            cur["share_with"] = sorted(set(share_with))
        if notify_on_lookup is not None:
            cur["notify_on_lookup"] = bool(notify_on_lookup)
        if share_history is not None:
            cur["share_history"] = bool(share_history)
        cur["updated"] = time.time()
        cur["updated_by"] = by
        d["version"] = 1
        _save(d)
    log.info("LOCATION_SHARING user=%s by=%s share_with=%s history=%s notify=%s", user_id, by,
             share_with, share_history, notify_on_lookup)
    return await sharing(user_id)


async def access_denied(requester: str, target: str, history: bool) -> Optional[str]:
    """Why `requester` may NOT see `target`'s position, or None if allowed.
    For another person only (one's own position needs no consent).

    - `denied_consent`: the target shares with nobody;
    - `denied_history`: the target shares the current position, not history;
    - `denied_audience`: the requester is unknown or not a member of any
      group the target shares with."""
    s = await sharing(target)
    if not s["share_with"]:
        return "denied_consent"
    if history and not s["share_history"]:
        return "denied_history"
    reg = await brain.registry()
    me = (reg.get("users", {}).get(requester) or {}) if requester else {}
    groups = {str(g or "").strip().lower() for g in me.get("memberships") or []}
    if not requester or not groups.intersection(s["share_with"]):
        return "denied_audience"
    return None


async def guard_app_lookup(p: Principal, uid: str, history: bool, what: str) -> None:
    """App routes that read a position for `uid` (already through
    `p.ensure`): another person needs consent + audience exactly like the
    `location` tool; a shared group or an agent has no position (the
    `user_id=family` points route used to bypass consent). Every lookup of
    another person is logged and notified."""
    if uid == p.user_id and await _human(uid):
        return
    if not await _human(uid):
        raise ApiError(403, "location.not_personal", "location exists only for personal profiles")
    requester = p.user_id if await _human(p.user_id) else ""
    why = await access_denied(requester, uid, history)
    if why:
        log_lookup(requester, uid, why, role="app", channel=what)
        raise ApiError(403, f"location.{why}", "this person does not share their location with you")
    log_lookup(requester, uid, "shown", role="app", channel=what, requester_name=p.display_name)
    try:
        await notify_located(uid, p.display_name or requester, requester)
    except Exception:  # noqa: BLE001 — a failed notice must not fail the read
        log.exception("notifica di posizione a %s fallita", uid)


# ── registro delle letture (chi ha chiesto la posizione di chi) ─────────────

def log_lookup(requester: str, target: str, outcome: str, *, role: str = "",
               channel: str = "", requester_name: str = "") -> None:
    """Una riga per lettura della posizione di un ALTRO. Mai coordinate."""
    rec = {"ts": time.time(), "requester": requester or "?", "requester_name": requester_name,
           "target": target, "outcome": outcome, "role": role, "channel": channel}
    log.info("LOCATION_LOOKUP requester=%s target=%s outcome=%s role=%s channel=%s",
             rec["requester"], target, outcome, role, channel)
    try:
        path = _log_path()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        log.exception("registro letture posizione non scrivibile: %s", _log_path())


def recent_lookups(target: str, limit: int = 20) -> List[Dict[str, Any]]:
    try:
        with open(_log_path(), encoding="utf-8") as f:
            lines = f.readlines()[-2000:]
    except FileNotFoundError:
        return []
    out = []
    for ln in reversed(lines):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("target") == target:
            out.append({k: r.get(k) for k in ("ts", "requester", "requester_name", "outcome",
                                               "role", "channel")})
            if len(out) >= limit:
                break
    return out


_LAST_NOTIFY: Dict[Tuple[str, str], float] = {}


async def notify_located(target: str, requester_label: str, requester_key: str) -> bool:
    """Avvisa la persona cercata (se lo vuole). Al massimo una notifica ogni
    `NOTIFY_THROTTLE_S` per la stessa coppia: le letture si registrano tutte,
    le notifiche no (tre domande di fila non sono tre eventi diversi)."""
    if not (await sharing(target))["notify_on_lookup"]:
        return False
    key = (requester_key, target)
    now = time.time()
    if now - _LAST_NOTIFY.get(key, 0) < NOTIFY_THROTTLE_S:
        return False
    _LAST_NOTIFY[key] = now
    from .notify import notify
    res = await notify(target, {"title": "Posizione condivisa",
                                "body": f"ERI ha mostrato la tua posizione a {requester_label}."},
                       category="message", source="location")
    return res.delivered


def reset_state() -> None:
    _LAST_NOTIFY.clear()
    _CRED.update({"exp": 0.0, "users": {}})
    _GEO.clear()


# ── credenziali Dawarich della persona (registro di mem0-api) ───────────────
_CRED: Dict[str, Any] = {"exp": 0.0, "users": {}}


async def dawarich_conf(user_id: str) -> Optional[Dict[str, str]]:
    """{url, token, host} del connettore `dawarich` di QUESTA persona, o None."""
    if _CRED["exp"] < time.time():
        d = await brain._req("GET", brain._m("/v1/internal/connections/dawarich"), timeout=8)
        _CRED["users"] = {u: c for u, c in (d.get("users") or {}).items() if isinstance(c, dict)}
        _CRED["exp"] = time.time() + CRED_TTL_S
    c = _CRED["users"].get(user_id) or {}
    if not c.get("token") or not c.get("url"):
        return None
    return {"url": str(c["url"]).rstrip("/"), "token": str(c["token"]),
            "host": str(c.get("host") or "")}


async def _dawarich_get(conf: Dict[str, str], params: Dict[str, Any]) -> List[dict]:
    headers = {"X-Forwarded-Proto": "https"}
    if conf.get("host"):
        # Rails host authorization: Dawarich risponde solo se crede di essere
        # raggiunto dal suo nome pubblico in https (vedi mem0-api).
        headers["Host"] = conf["host"]
    try:
        r = await http.client().get(f"{conf['url']}/api/v1/points", headers=headers, timeout=15,
                                    params={"api_key": conf["token"], **params})
    except httpx.TimeoutException:
        raise ApiError(504, "dawarich.timeout", "Dawarich non risponde")
    except httpx.HTTPError as e:
        # Il token va in query: mai nel messaggio d'errore.
        raise ApiError(502, "dawarich.unreachable",
                       f"Dawarich irraggiungibile ({type(e).__name__})".replace(conf["token"], "***"))
    if r.status_code in (401, 403):
        raise ApiError(502, "dawarich.auth", "la chiave API Dawarich e' stata rifiutata")
    if r.status_code >= 400:
        raise ApiError(502, "dawarich.error", f"Dawarich HTTP {r.status_code}")
    try:
        data = r.json()
    except ValueError:
        raise ApiError(502, "dawarich.error", "risposta di Dawarich non JSON")
    return data if isinstance(data, list) else []


async def latest_points(conf: Dict[str, str], n: int = 2) -> List[dict]:
    """Gli ultimi `n` punti, dal piu' recente."""
    pts = await _dawarich_get(conf, {"per_page": n, "order": "desc"})
    return sorted((p for p in pts if _ts(p)), key=_ts, reverse=True)


async def points_between(conf: Dict[str, str], start: datetime, end: datetime,
                         max_pages: int = 5) -> List[dict]:
    """Punti fra `start` e `end` (aware), in ordine di tempo. Tetto: 5 pagine
    da 1000, cioe' una giornata intera anche col tracciamento fitto."""
    out: List[dict] = []
    for page in range(1, max_pages + 1):
        batch = await _dawarich_get(conf, {
            "start_at": start.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_at": end.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "per_page": 1000, "page": page, "order": "asc"})
        out.extend(batch)
        if len(batch) < 1000:
            break
    s, e = start.timestamp(), end.timestamp()
    return sorted((p for p in out if s <= _ts(p) <= e), key=_ts)


# ── nomi dei luoghi ─────────────────────────────────────────────────────────

def _ts(p: dict) -> int:
    try:
        return int(p.get("timestamp") or 0)
    except (TypeError, ValueError):
        return 0


def _coords(p: dict) -> Optional[Tuple[float, float]]:
    try:
        return float(p["latitude"]), float(p["longitude"])
    except (KeyError, TypeError, ValueError):
        return None


def _s(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def place_from_props(props: Dict[str, Any], fallback: Optional[dict] = None) -> str:
    """'Nome del posto, via civico, citta'' dal geocoding di Photon (quello che
    Dawarich salva in `geodata`, o una chiamata nostra)."""
    fb = fallback or {}
    name = _s(props.get("name"))
    street = _s(props.get("street"))
    if street and _s(props.get("housenumber")):
        street = f"{street} {_s(props['housenumber'])}"
    city = _s(props.get("city")) or _s(props.get("town")) or _s(props.get("village")) \
        or _s(fb.get("city")) or _s(props.get("county"))
    country = _s(props.get("country")) or _s(fb.get("country_name")) or _s(fb.get("country"))
    parts: List[str] = []
    for v in (name, street, city, country):
        if v and v not in parts:
            parts.append(v)
    return ", ".join(parts[:3])


def place_of(p: dict) -> str:
    props = ((p.get("geodata") or {}).get("properties") or {}) if isinstance(p.get("geodata"), dict) else {}
    return place_from_props(props, p)


def area_of(p: dict) -> str:
    """Etichetta piu' grossa, per il riepilogo di una giornata: il posto (o la
    via) e la citta', senza civico (camminando il civico cambia a ogni punto)."""
    props = ((p.get("geodata") or {}).get("properties") or {}) if isinstance(p.get("geodata"), dict) else {}
    head = _s(props.get("name")) or _s(props.get("street"))
    city = _s(props.get("city")) or _s(p.get("city"))
    parts = [x for x in (head, city) if x]
    return ", ".join(dict.fromkeys(parts))


_GEO: Dict[Tuple[float, float], Tuple[float, str]] = {}


async def reverse_geocode(lat: float, lon: float) -> str:
    """Photon, solo quando Dawarich non ha ancora geocodificato il punto (lo fa
    in differita, a 1 punto/s su komoot). `PHOTON_URL` vuota = spento."""
    base = os.getenv("PHOTON_URL", "https://photon.komoot.io").strip().rstrip("/")
    if not base:
        return ""
    key = (round(lat, 4), round(lon, 4))
    hit = _GEO.get(key)
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        r = await http.client().get(f"{base}/reverse", params={"lat": lat, "lon": lon, "limit": 1},
                                    timeout=4)
        feats = ((r.json() or {}).get("features") or []) if r.status_code == 200 else []
    except (httpx.HTTPError, ValueError):
        return ""
    name = place_from_props((feats[0] or {}).get("properties") or {}) if feats else ""
    if len(_GEO) > 500:
        _GEO.clear()
    _GEO[key] = (time.time() + 86400, name)
    return name


# ── formattazione ───────────────────────────────────────────────────────────

def ago(seconds: Optional[float]) -> str:
    """Quanto e' vecchio il punto, arrotondato al piu' vicino (troncare lo
    farebbe sembrare piu' fresco: l'errore nella direzione sbagliata)."""
    if seconds is None:
        return "in un momento sconosciuto"
    s = max(0, int(seconds))
    if s < 90:
        return "adesso"
    if s < 3600:
        m = round(s / 60)
        if m >= 60:
            return "1 ora fa"
        return "1 minuto fa" if m == 1 else f"{m} minuti fa"
    if s < 6 * 3600:
        h, m = divmod(round(s / 60), 60)
        hs = "1 ora" if h == 1 else f"{h} ore"
        if m < 5:
            return f"{hs} fa"
        if m > 55:
            h += 1
            return "1 ora fa" if h == 1 else f"{h} ore fa"
        return f"{hs} e {m} minuti fa"
    if s < 86400:
        h = round(s / 3600)
        return f"{h} ore fa"
    d = round(s / 86400)
    return "1 giorno fa" if d == 1 else f"{d} giorni fa"


def _hhmm(ts: int, tz: ZoneInfo) -> str:
    return datetime.fromtimestamp(ts, tz).strftime("%H:%M")


def _when(ts: int, tz: ZoneInfo, now: float) -> str:
    d = datetime.fromtimestamp(ts, tz).date()
    today = datetime.fromtimestamp(now, tz).date()
    if d == today:
        return f"alle {_hhmm(ts, tz)}"
    if d == today - timedelta(days=1):
        return f"ieri alle {_hhmm(ts, tz)}"
    # giorno della settimana dal codice: «04/10» faceva inventare il giorno al modello
    return f"{dates.giorno(d, datetime.fromtimestamp(now, tz))} alle {_hhmm(ts, tz)}"


def _dist_m(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    x = (lo2 - lo1) * math.cos((la1 + la2) / 2)
    return 6371000.0 * math.hypot(x, la2 - la1)


def speed_mps(p: dict, prev: Optional[dict] = None) -> Optional[float]:
    """Velocita' del punto. Il campo `velocity` di Dawarich e' in m/s (dal
    telefono, Location.getSpeed); se manca o e' negativo si ricava dai due
    ultimi punti, ma solo se sono vicini nel tempo."""
    try:
        v = float(p.get("velocity"))
        if v >= 0 and math.isfinite(v):
            return v
    except (TypeError, ValueError):
        pass
    if prev is not None:
        a, b, dt = _coords(p), _coords(prev), _ts(p) - _ts(prev)
        if a and b and 0 < dt <= 600:
            return _dist_m(a, b) / dt
    return None


def battery_text(p: dict) -> str:
    b = p.get("battery")
    st = (p.get("battery_status") or "").lower()
    if not isinstance(b, (int, float)) or b < 0:
        return ""
    extra = {"charging": " (in carica)", "full": " (carica)"}.get(st, "")
    return f"batteria {int(b)}%{extra}"


def describe_latest(pts: List[dict], name: str, place: str, now: float, tz: ZoneInfo) -> str:
    p = pts[0]
    ts = _ts(p)
    age = now - ts
    head = f"{name}: ultima posizione {ago(age)} ({_when(ts, tz, now)})"
    where = place or _coords_text(p)
    bits = [f"{head} — {where}."]
    det = []
    acc = p.get("accuracy")
    if isinstance(acc, (int, float)) and acc > 0:
        det.append(f"precisione ~{int(round(acc))} m")
    bt = battery_text(p)
    if bt:
        det.append(bt)
    v = speed_mps(p, pts[1] if len(pts) > 1 else None)
    if v is not None and age <= 15 * 60:
        det.append(f"in movimento, ~{round(v * 3.6)} km/h" if v >= MOVING_MPS else "fermo")
    if det:
        bits.append(" · ".join(det).capitalize() + ".")
    if age > STALE_S:
        bits.append(f"ATTENZIONE: il punto ha {ago(age).removesuffix(' fa')}; il telefono non ha "
                    "mandato posizioni piu' recenti. Non dire che e' li' adesso: di' dov'era e quando.")
    return " ".join(bits)


def _coords_text(p: dict) -> str:
    c = _coords(p)
    # ~100 m: basta per capire la zona, senza fingere una precisione da GPS.
    return f"luogo senza nome (coordinate {c[0]:.3f}, {c[1]:.3f})" if c else "luogo sconosciuto"


def pick_at(pts: List[dict], target: datetime) -> Optional[dict]:
    """L'ultimo punto non dopo `target`; se non c'e', il primo dopo."""
    t = target.timestamp()
    before = [p for p in pts if _ts(p) <= t]
    return before[-1] if before else (pts[0] if pts else None)


def describe_at(p: Optional[dict], place: str, name: str, target: datetime, now: float,
                tz: ZoneInfo) -> str:
    label = target.strftime("%H:%M") + ("" if target.date() == datetime.fromtimestamp(now, tz).date()
                                        else f" di {dates.giorno(target, datetime.fromtimestamp(now, tz))}")
    if p is None:
        return f"{name}: nessun punto GPS intorno alle {label}."
    dt = abs(_ts(p) - target.timestamp())
    gap = "" if dt < 10 * 60 else f" (punto piu' vicino: {_hhmm(_ts(p), tz)})"
    return f"{name} alle {label}: {place or _coords_text(p)}{gap}."


def describe_day(pts: List[dict], name: str, day_label: str, tz: ZoneInfo, max_items: int = 10) -> str:
    if not pts:
        return f"{name}, {day_label}: nessun punto GPS registrato."
    segs: List[List[Any]] = []   # [label, t_start, t_end]
    for p in pts:
        lab = area_of(p)
        if not lab:
            if segs:
                segs[-1][2] = _ts(p)
            continue
        if segs and segs[-1][0] == lab:
            segs[-1][2] = _ts(p)
        else:
            segs.append([lab, _ts(p), _ts(p)])
    if not segs:
        return (f"{name}, {day_label}: {len(pts)} punti GPS, nessuno ancora con il nome del luogo "
                "(Dawarich li geocodifica in differita).")
    # Le soste brevi (< 10 min) in mezzo sono passaggi: si tolgono e si
    # riuniscono i vicini uguali, cosi' una passeggiata non fa 40 righe.
    if len(segs) > max_items:
        keep = [s for i, s in enumerate(segs)
                if i in (0, len(segs) - 1) or s[2] - s[1] >= 600]
        merged: List[List[Any]] = []
        for s in keep:
            if merged and merged[-1][0] == s[0]:
                merged[-1][2] = s[2]
            else:
                merged.append(list(s))
        segs = merged
    more = ""
    if len(segs) > max_items:
        more = f" (+{len(segs) - max_items} tappe brevi)"
        segs = segs[:max_items - 1] + [segs[-1]]
    lines = []
    for lab, a, b in segs:
        span = _hhmm(a, tz) if b - a < 300 else f"{_hhmm(a, tz)}–{_hhmm(b, tz)}"
        lines.append(f"{span} {lab}")
    return f"{name}, {day_label}: " + " · ".join(lines) + more


# ── API dell'app: GET/PUT /v1/app/location/sharing ──────────────────────────

router = APIRouter(prefix="/v1/app/location")


class SharingIn(BaseModel):
    share_with: Optional[List[str]] = Field(None, max_length=4)
    notify_on_lookup: Optional[bool] = None
    # separate consent for the history (past days, times, map points)
    share_history: Optional[bool] = None
    # Solo l'amministratore puo' cambiare l'impostazione di un altro.
    user_id: Optional[str] = Field(None, max_length=64)


async def _human(uid: str) -> bool:
    reg = await brain.registry()
    return (reg.get("users", {}).get(uid) or {}).get("kind", "human") == "human" \
        and uid in reg.get("users", {})


async def _is_admin(p: Principal) -> bool:
    """A PERSON administrator of the registry (authz, harness review #5). A
    token with scope `all` is a service: it never changes anybody's consent."""
    from . import authz
    return await authz.is_admin(p)


async def _target_for_settings(p: Principal, user_id: Optional[str]) -> str:
    uid = (user_id or "").strip().lower() or p.user_id
    if uid != p.user_id and not await _is_admin(p):
        raise ApiError(403, "location.not_yours",
                       "only the person (or an administrator) can change this setting")
    if not await _human(uid):
        raise ApiError(403, "location.not_personal", "location sharing exists only for personal profiles")
    return uid


async def _view(uid: str) -> Dict[str, Any]:
    s = await sharing(uid)
    try:
        has = await dawarich_conf(uid) is not None
    except ApiError:
        has = None   # registro irraggiungibile: non si sa
    return {**s, "targets": list(SHARE_TARGETS), "dawarich_connected": has,
            "recent_lookups": recent_lookups(uid, 10)}


@router.get("/sharing")
async def get_sharing(user_id: Optional[str] = None, p: Principal = Depends(require_principal)):
    return await _view(await _target_for_settings(p, user_id))


@router.put("/sharing")
async def put_sharing(req: SharingIn, p: Principal = Depends(require_principal)):
    uid = await _target_for_settings(p, req.user_id)
    await set_sharing(uid, p.user_id, req.share_with, req.notify_on_lookup, req.share_history)
    if uid != p.user_id:
        # L'amministratore ha toccato il consenso di un altro: la persona deve
        # saperlo, sempre (non e' una lettura, non c'e' limite di frequenza).
        from .notify import notify
        reg = await brain.registry()
        who = (reg.get("users", {}).get(p.user_id) or {}).get("display_name") or p.user_id
        state = "attivato" if (await sharing(uid))["share_with"] else "disattivato"
        await notify(uid, {"title": "Condivisione posizione",
                           "body": f"{who} ha {state} la condivisione della tua posizione con la famiglia."},
                     category="message", source="location")
    return await _view(uid)


def tz() -> ZoneInfo:
    return ZoneInfo(settings().timezone)
