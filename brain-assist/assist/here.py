"""Where is the caller *now*? One answer for every tool (SPEC §40).

"Che tempo fa?", "dove sono?", "una farmacia qui vicino": all of them need
the caller's position, and before this module each tool had its own guess
(the weather used the configured home, `location` the last Dawarich point,
which can be hours old). `here()` decides once, in this order:

1. **the phone, live** — when the turn's client declares the device tool
   `current_location` (Second Brain, ERI Chat). The tool is never offered to
   the model: a server tool that needs the position raises `WaitingForPhone`,
   the orchestrator asks the phone (a server-side device request, like the
   `timer` tool's `set_timer`), and when the answer arrives it runs the same
   tool again, which now finds the fix in `ToolContext.here`. The model only
   sees the final result. The phone answers within ~5 s, from the platform
   LocationManager (no Google services), and only while the app is in use;
   the person can switch it off per profile in the app.
2. **the last Dawarich point** of the caller (their own connector), with its
   age — younger than `HERE_DAWARICH_MAX_AGE_H` (default 12 h).
3. **home** (`WEATHER_HOME_LAT/LON/NAME`), said as such: it is not where the
   person is.

Unattended runs (no session: schedules, background tasks, the morning
brief) get home only.

Privacy (rules of SPEC §40.5):
- only the caller's OWN position. Another person's position goes through
  `location` and its consent rules, never through here();
- the live fix lives in the turn's `ToolContext` and dies with the turn: it
  is never written to the history (the device answer is folded into the
  asking tool's result, which contains places, not coordinates), never logged
  (the tool log records only that `device:current_location` ran) and never
  cached across turns;
- coordinates leave the server only towards the endpoints a tool needs
  (Open-Meteo, Overpass, Nominatim, OSRM if configured), all of them
  configurable to self-hosted instances.
"""
from __future__ import annotations

import logging
import math
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

log = logging.getLogger("brain-assist.here")

DEVICE_TOOL = "current_location"
# Device tools the model never sees (nor may call): only server tools ask
# for them, and their answer never reaches the conversation as such.
SERVER_ONLY_DEVICE_TOOLS = frozenset({DEVICE_TOOL})

LIVE_MAX_AGE_S = 10 * 60      # a phone fix older than this is not "live"
STALE_S = 30 * 60             # beyond: "do not say they are there now"


class WaitingForPhone(Exception):
    """Raised by here() when the phone has to be asked first. The
    orchestrator turns it into a device request and re-runs the tool."""


@dataclass
class Here:
    lat: float
    lon: float
    source: str                       # "phone" | "dawarich" | "home"
    age_s: Optional[float] = None     # None = not a measurement (home)
    accuracy_m: Optional[float] = None
    label: str = ""                   # a place name when known (Dawarich, home)
    phone_error: str = ""             # why the phone could not answer, if asked

    @property
    def live(self) -> bool:
        return self.source == "phone"

    @property
    def stale(self) -> bool:
        return self.source == "dawarich" and (self.age_s or 0) > STALE_S


def dawarich_max_age_s() -> float:
    try:
        return max(0.1, float(os.getenv("HERE_DAWARICH_MAX_AGE_H") or 12)) * 3600
    except ValueError:
        return 12 * 3600.0


def device_enabled() -> bool:
    """`HERE_PHONE_LOCATION=0` turns the live phone position off for the
    whole install (the phones' own switch is per profile, in the app)."""
    return (os.getenv("HERE_PHONE_LOCATION") or "1").strip().lower() not in ("0", "false", "no", "off")


# ── the phone's answer ─────────────────────────────────────────────────────

def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def parse_fix(result: Any, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The phone's `current_location` result -> {lat, lon, accuracy_m, age_s,
    coarse}, or None when unusable. Accepts the JSON object or its string."""
    import json
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return None
    if not isinstance(result, dict):
        return None
    lat, lon = _num(result.get("lat")), _num(result.get("lon"))
    if lat is None or lon is None or not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        return None
    if lat == 0 and lon == 0:
        return None                     # "null island": a broken fix, not a place
    now = time.time() if now is None else now
    age = _num(result.get("age_s"))
    if age is None:
        t = _num(result.get("time_ms"))
        age = (now - t / 1000.0) if t else None
    age = max(0.0, age) if age is not None else 0.0
    acc = _num(result.get("accuracy_m"))
    return {"lat": lat, "lon": lon, "accuracy_m": acc if acc is not None and acc >= 0 else None,
            "age_s": age, "coarse": bool(result.get("coarse")),
            "at": now}


def phone_error_text(error: Any) -> str:
    """The phone's error as a short reason for the model (stable code first,
    see the app's DeviceErrors: `permission_required[location]: ...`)."""
    e = str(error or "").strip()
    code = e.split(":", 1)[0].split("[", 1)[0].strip().lower()
    return {
        "permission_required": "permesso di posizione non concesso sul telefono (l'utente può "
                               "toccare «Consenti» sotto la risposta)",
        "disabled": "l'utente ha spento «Condividi la posizione con ERI» nell'app",
        "timeout": "il telefono non ha trovato la posizione in tempo",
        "unavailable": "localizzazione spenta o non disponibile sul telefono",
        "background": "l'app non era in primo piano",
    }.get(code, "il telefono non ha dato la posizione")


def accept_phone_answer(ctx: Any, ok: bool, result: Any, error: Any) -> None:
    """Record the phone's answer on the TURN (never on the session)."""
    st = ctx.here
    st["asked"], st["pending"] = True, False
    fix = parse_fix(result) if ok else None
    if fix is not None and fix["age_s"] <= LIVE_MAX_AGE_S:
        st["fix"] = fix
        st.pop("error", None)
    else:
        st["fix"] = None
        st["error"] = phone_error_text(error) if not ok else (
            "posizione del telefono troppo vecchia" if fix is not None
            else "risposta del telefono non valida")
    # what happened, never where
    log.info("HERE phone answer ok=%s usable=%s", bool(ok), st["fix"] is not None)


# ── here() ─────────────────────────────────────────────────────────────────

def _caller(ctx: Any) -> str:
    """The person asking: the speaker of a shared account, the recognised
    sender of a couple group, else the token's user. "" = nobody known."""
    ch = getattr(ctx, "channel", None) or {}
    if ch.get("role") == "couple_group":
        return (ch.get("sender_user") or "").strip().lower()
    p = ctx.principal
    return (getattr(p, "speaker", "") or p.user_id or "").strip().lower()


def _phone_offered(ctx: Any) -> bool:
    sess = getattr(ctx, "session", None)
    return bool(sess is not None and DEVICE_TOOL in (getattr(sess, "device_tools", None) or {}))


def _home() -> Optional[Here]:
    from .services_app import home
    h = home()
    if h is None:
        return None
    return Here(h["lat"], h["lon"], "home", None, None, h.get("name") or "")


async def _dawarich(uid: str) -> Optional[Here]:
    from . import brain
    from . import location as loc
    from .errors import ApiError
    try:
        reg = await brain.registry()
        if (reg.get("users", {}).get(uid) or {}).get("kind", "human") != "human" \
                or uid not in reg.get("users", {}):
            return None                         # a group or an agent has no position
        conf = await loc.dawarich_conf(uid)
        if conf is None:
            return None
        pts = await loc.latest_points(conf, 1)
    except ApiError:
        return None
    if not pts:
        return None
    p = pts[0]
    c = loc._coords(p)
    if c is None:
        return None
    age = max(0.0, time.time() - loc._ts(p))
    if age > dawarich_max_age_s():
        return None
    acc = _num(p.get("accuracy"))
    return Here(c[0], c[1], "dawarich", age, acc if acc and acc > 0 else None, loc.place_of(p))


async def here(ctx: Any, *, allow_phone: bool = True, prefer_home: bool = False,
               phone_only: bool = False) -> Optional[Here]:
    """The caller's position for a tool (see the module docstring).

    Raises `WaitingForPhone` once per turn when the phone should be asked
    (the orchestrator asks it and runs the tool again). `prefer_home`: the
    person asked about home explicitly ("a casa"). `phone_only`: only a live
    fix counts (the `location` tool has its own Dawarich answer). None =
    nothing known."""
    ch = getattr(ctx, "channel", None) or {}
    # `ctx` None: un job senza sessione (briefing), che chiede solo la casa
    if ch.get("role") == "secretary" or getattr(getattr(ctx, "principal", None), "user_id", "") == "secretary":
        return None                             # the secretary never knows where anyone is
    fake = ch.get("eval_here") if ch.get("eval") else None
    if isinstance(fake, dict) and fake.get("lat") is not None and fake.get("lon") is not None:
        # SPEC §180.9: an eval turn's fixed, public position (from the set
        # file), as a live phone fix: the cases never depend on a device
        return Here(float(fake["lat"]), float(fake["lon"]), "phone", 0.0, 20.0)
    if prefer_home:
        return _home()
    st = ctx.here
    fix = st.get("fix")
    if fix:
        return Here(fix["lat"], fix["lon"], "phone", fix["age_s"] + max(0.0, time.time() - fix["at"]),
                    fix.get("accuracy_m"))
    if st.get("pending") and not _prefetching():
        raise WaitingForPhone()                 # asked by another tool of this step
    phone_error = st.get("error", "")
    if (allow_phone and not st.get("asked") and device_enabled() and _phone_offered(ctx)
            and not _prefetching()):
        st["asked"] = st["pending"] = True      # one request per turn, whatever happens
        raise WaitingForPhone()
    if phone_only:
        return None
    # Unattended runs (schedules, background tasks, the morning brief) have no
    # session: they never read where the person is, only home. Their tools
    # may sit next to read_url (egress.PUBLIC_TOOLS has weather).
    uid = _caller(ctx) if getattr(ctx, "session", None) is not None else ""
    h = await _dawarich(uid) if uid else None
    if h is None:
        h = _home()
    if h is not None:
        h.phone_error = phone_error
    return h


def _prefetching() -> bool:
    """Prefetched tools run before the model, outside any step: no device
    round trip there (the router does not prefetch them when the phone can
    answer, see router.route)."""
    from .tools import current_call_id
    return current_call_id().startswith("pre")


# ── how the model is told ──────────────────────────────────────────────────

def ago(seconds: Optional[float]) -> str:
    from .location import ago as _ago
    return _ago(seconds)


def describe(h: Optional[Here]) -> str:
    """One line for the model: source, age, accuracy, and how far to trust it."""
    if h is None:
        return "Posizione dell'utente sconosciuta (nessun telefono, nessun GPS recente, casa non configurata)."
    if h.source == "phone":
        acc = f", precisione ~{int(round(h.accuracy_m))} m" if h.accuracy_m else ""
        return f"Posizione: dal telefono, {ago(h.age_s)}{acc}."
    note = f" (telefono: {h.phone_error})" if h.phone_error else ""
    if h.source == "dawarich":
        acc = f", precisione ~{int(round(h.accuracy_m))} m" if h.accuracy_m else ""
        s = f"Posizione: ultimo punto GPS (Dawarich) di {ago(h.age_s)}{acc}{note}."
        if h.stale:
            s += (" ATTENZIONE: è un dato vecchio, l'utente potrebbe essersi spostato: dillo "
                  "e chiedi conferma se conta.")
        return s
    return (f"Posizione: casa configurata{(' (' + h.label + ')') if h.label else ''}, NON la posizione "
            f"reale dell'utente{note}: dillo nella risposta.")
