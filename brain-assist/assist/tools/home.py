"""home_state / home_control su Home Assistant (REST /api/states, /api/services).

Due perimetri distinti:

- CONTROLLO (home_control) deliberatamente stretto (SPEC 1.5): luci,
  prese/interruttori, clima, media player. Lista bianca di domini e servizi,
  invariata.
- LETTURA (home_state) un po' piu' larga: oltre ai domini comandabili vede i
  sensori utili della casa (temperatura, umidita', CO2, rumore, pressione,
  batterie, consumi, luminosita', particolato), porte/finestre, perdite
  d'acqua, fumo, problemi, tapparelle, aspirapolvere, meteo. Sola lettura.
- SICUREZZA in sola lettura (autorizzato dal proprietario il 07/10): lo stato della
  centrale d'allarme (`alarm_control_panel.*`), lo stato delle telecamere
  (`camera.*`) e dei loro interruttori di modalita' privacy. Si VEDONO, non si
  comandano con home_control: rifiuta qualunque servizio d'allarme e gli
  interruttori di privacy (vedi DENY in `_allowed`).
- PRIVACY DELLE TELECAMERE comandabile (decisione del proprietario dell'08/11,
  SPEC §187, supera il 07/10 SOLO per la privacy): lo strumento dedicato
  `camera_privacy` accende/spegne gli interruttori `switch.<cam>_privacy` /
  `switch.<cam>_privacy_mode` (mai `*_privacy_zones`, che sono zone di
  rilevamento), di una telecamera o di tutte, sempre in due passi (bozza, poi
  il «sì» della persona) e rileggendo lo stato. Sirene, serrature e allarme
  restano NON comandabili.

Serrature, sirene, campanello, sensori di intrusione/autoprotezione e il
resto dei sensori della centrale restano invisibili (DENY). Il "rumore di sistema"
(CPU del router, metriche del server ERI, system_monitor, telefoni...) resta
nascosto salvo che la domanda lo nomini esplicitamente.

PROPRIETARI e ALTRI (multi-user audit 2026-10-11, finding 25). Chi e' in
`HOME_OWNERS` (default `MAIL_OWNERS`, cioe' il proprietario) o ha un token
`all` ha tutto quanto sopra. Tutti gli altri profili (il partner, nell'app
o in DM; un gruppo condiviso; una conversazione condivisa, giudicata da chi
scrive) hanno un perimetro piu' stretto:
- i sensori dei TELEFONI e dei device tracker (batteria, posizione, stato
  del pieghevole...) non si vedono mai, nemmeno nominandoli (`PERSONAL`, piu'
  `HOME_PERSONAL_PATTERN`);
- home_control solo su `HOME_PARTNER_DOMAINS` (default luci, clima, media)
  nelle stanze condivise: `HOME_PARTNER_AREAS` se impostata, altrimenti ogni
  stanza tranne `HOME_PRIVATE_AREAS` (default studio/ufficio/server); senza
  stanza in HA = no. `HOME_PARTNER_ENTITIES` aggiunge entita' singole.
- camera_look (tools/camera.py) non e' offerto a una persona che non e'
  proprietaria; il gruppo WhatsApp della coppia lo mantiene (deciso il 07/10,
  e le risposte le leggono entrambi).

CREDENZIALI PER PERSONA (SPEC §31.3, decisione del proprietario dell'11/10). Il
controllo d'accesso sta in Home Assistant, non nel Second Brain: ogni persona
collega il PROPRIO Home Assistant (URL + token di accesso a lunga durata) in
Impostazioni -> I miei collegamenti, i "moduli collegati" (connettore `home_assistant`), e ogni chiamata
fatta per lei usa quel token, quindi vede e comanda esattamente cio' che il suo
utente HA puo'. Chi agisce: `caller.acting_user` (in una conversazione
condivisa chi scrive; nel gruppo WhatsApp della coppia il mittente).
`HA_URL`/`HA_TOKEN` dell'ambiente sono un ripiego SOLO per l'utente primario;
chiunque altro senza connettore riceve "collega il tuo account" e Home
Assistant non viene chiamato. Il perimetro "ALTRI" qui sopra si applica
soltanto quando si usano le credenziali globali per un profilo non
proprietario (in pratica: il gruppo della coppia quando scrive il primario);
con il token della persona decide Home Assistant. Restano per tutti la lista
bianca di home_control e le esclusioni di sicurezza (DENY).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
import uuid
import unicodedata
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

import os

from .. import brain, caller, dates, http, mail_rules
from ..config import settings
from . import ServerTool, ToolContext, clip, register, report

log = logging.getLogger("brain-assist.home")

DOMAINS = ("light", "switch", "climate", "media_player")
READ_DOMAINS = DOMAINS + ("sensor", "binary_sensor", "cover", "vacuum", "weather",
                          "alarm_control_panel", "camera")
SERVICES = {
    "light": {"turn_on", "turn_off", "toggle"},
    "switch": {"turn_on", "turn_off", "toggle"},
    "climate": {"set_temperature", "set_hvac_mode", "turn_on", "turn_off"},
    "media_player": {"media_play", "media_pause", "media_stop", "volume_set",
                     "volume_mute", "media_next_track", "media_previous_track",
                     "turn_on", "turn_off"},
}
# Interruttori/sensori che in realta' riguardano sicurezza o telecamere
# (privacy mode, sirene, allarme, campanello video): fuori portata anche in
# sola lettura, qualunque sia il dominio.
# Marche/nomi dell'installazione (centrale d'allarme, telecamere) si aggiungono
# con `HA_DENY_EXTRA` (regex), non nel sorgente.
_DENY_BASE = (r"alarm|allarm|siren|sirena|lock|serratur|camera_privacy|privacy|"
              r"cam\b|telecamer|detection|motion|record|doorbell|campanell|"
              r"intrusion|autoprotect")
_DENY_EXTRA = (os.getenv("HA_DENY_EXTRA") or "").strip()
DENY = re.compile(_DENY_BASE + (f"|{_DENY_EXTRA}" if _DENY_EXTRA else ""), re.I)

# Eccezioni di SOLA LETTURA alla DENY (mai in `_allowed`): la centrale
# d'allarme, le telecamere e i loro interruttori di privacy. Il campanello
# resta fuori anche qui.
SEC_HIDE = re.compile(r"doorbell|campanell", re.I)
PRIVACY_SWITCH = re.compile(r"^switch\.(\w+?)_privacy(?:_mode)?$")

ALARM_IT = {"disarmed": "disinserito", "armed_away": "INSERITO (totale, fuori casa)",
            "armed_home": "INSERITO (parziale, in casa)", "armed_night": "INSERITO (notte)",
            "armed_vacation": "INSERITO (vacanza)", "armed_custom_bypass": "INSERITO (personalizzato)",
            "triggered": "SCATTATO", "arming": "in inserimento", "disarming": "in disinserimento",
            "pending": "in attesa (ritardo d'ingresso)", "unavailable": "non disponibile",
            "unknown": "stato sconosciuto"}
CAMERA_IT = {"recording": "registra", "streaming": "in diretta", "idle": "accesa, in attesa",
             "unavailable": "non disponibile", "unknown": "stato sconosciuto", "off": "spenta"}

# Sensori in sola lettura: classi utili per "com'e' la casa".
SENSOR_CLASSES = {"temperature", "humidity", "carbon_dioxide", "pressure",
                  "atmospheric_pressure", "sound_pressure", "battery", "power", "energy",
                  "pm25", "pm10", "illuminance"}
SENSOR_UNITS = {"°C", "ppm", "dB", "dBA"}   # ripiego per sensori senza device_class
BINARY_CLASSES = {"door", "window", "opening", "garage_door", "moisture", "smoke",
                  "carbon_monoxide", "gas", "problem"}
# Rumore interno/di sistema: visibile solo se la domanda lo nomina.
# Nomi propri dell'installazione (stanze, persone, citta' negli id delle
# entita') si aggiungono con `HA_NOISE_EXTRA` (regex), non nel sorgente.
_NOISE_BASE = (r"^sensor\.(eri_|system_monitor_)|router|adguard|electricity_maps|"
               r"zigbee2mqtt|threshold|iphone|ipad|pixel_?\d|galaxy|fold\d|_apparent|"
               r"meter_index|rpi_|raspberry")
_NOISE_EXTRA = (os.getenv("HA_NOISE_EXTRA") or "").strip()
NOISE = re.compile(_NOISE_BASE + (f"|{_NOISE_EXTRA}" if _NOISE_EXTRA else ""), re.I)

# Interruttori di configurazione dei dispositivi (non "cose accese").
CONFIG = re.compile(r"device_mode|led_in_dark|led_if_on|indicator|firmware|_identify|"
                    r"power_on_behavior|child_lock", re.I)

# Sinonimi italiano -> parole che compaiono negli id, nei nomi (spesso inglesi)
# e nelle device_class di Home Assistant.
SYN: Dict[str, Tuple[str, ...]] = {
    "temperatura": ("temperature", "temperatura", "climate", "termostat"),
    "temperature": ("temperature", "temperatura", "climate"),
    "gradi": ("temperature", "temperatura", "climate"),
    "caldo": ("temperature", "climate"), "freddo": ("temperature", "climate"),
    "termostato": ("climate", "thermostat"), "termostati": ("climate", "thermostat"),
    "riscaldamento": ("climate", "valve", "thermostat"),
    "termosifone": ("climate", "valve"), "termosifoni": ("climate", "valve"),
    "valvole": ("valve", "climate"), "valvola": ("valve", "climate"),
    "umidita": ("humidity", "umidit"), "umido": ("humidity",),
    "co2": ("carbon_dioxide", "co2"), "anidride": ("carbon_dioxide",),
    "aria": ("carbon_dioxide", "humidity", "pm25", "pm10"),
    "rumore": ("sound_pressure", "noise"), "rumoroso": ("sound_pressure", "noise"),
    "pressione": ("pressure", "atmospheric_pressure"),
    "batteria": ("battery",), "batterie": ("battery",), "pile": ("battery",),
    "consumo": ("power", "energy", "consumption"), "consumi": ("power", "energy", "consumption"),
    "potenza": ("power",), "watt": ("power",), "energia": ("energy",),
    "elettricita": ("electricity", "energy", "power"), "luce": ("light", "illuminance"),
    "gas": ("gas",), "luminosita": ("illuminance",), "polveri": ("pm25", "pm10"),
    "finestra": ("window", "finestr"), "finestre": ("window", "finestr"),
    "porta": ("door", "porta"), "porte": ("door", "porta"),
    "aperta": ("door", "window", "opening"), "aperte": ("door", "window", "opening"),
    "acqua": ("moisture", "acqua", "water"), "perdita": ("moisture", "leak"),
    "perdite": ("moisture", "leak"), "allagamento": ("moisture", "leak"),
    "fumo": ("smoke",), "problemi": ("problem",), "problema": ("problem",),
    "tapparelle": ("cover",), "tapparella": ("cover",), "persiane": ("cover",),
    "aspirapolvere": ("vacuum", "aspirapolvere"), "robot": ("vacuum",),
    "meteo": ("weather",), "netatmo": ("netatmo", "weather_station"),
    "fuori": ("outdoor", "outside"), "esterno": ("outdoor", "outside"),
    "esterna": ("outdoor", "outside"),
    "cucina": ("kitchen", "cucina"), "salotto": ("living", "salotto", "salone", "sala"),
    "soggiorno": ("living", "salotto", "salone"), "sala": ("living", "sala", "salone"),
    "salone": ("living", "salone"),
    "camera": ("bedroom", "camera"), "letto": ("bedroom", "letto"),
    "ospiti": ("guest", "ospiti"), "bagno": ("bathroom", "bagno"),
    "wc": ("toilet", "wc"), "corridoio": ("corridor", "corridoio"),
    "ingresso": ("entrance", "ingresso"), "tv": ("tv",),
    "giardino": ("garden", "giardino"),
}
STOP = {"in", "di", "del", "della", "dello", "dei", "delle", "la", "il", "lo", "le", "gli",
        "a", "al", "alla", "c", "e", "che", "ci", "casa", "quanti", "quanto", "quale",
        "quali", "com", "come", "e'", "c'e", "ce", "sono", "stato", "da", "per", "nel",
        "nella", "mia", "mio", "nostra", "nostro", "tutta", "tutte", "tutti", "ora", "adesso",
        "qual", "cosa", "the", "of", "sensore", "sensori", "dimmi", "fa"}
_GENERIC = set(SYN) | {w for v in SYN.values() for w in v} | SENSOR_CLASSES | BINARY_CLASSES

# Telefoni e device tracker: dati della PERSONA (batteria, posizione, stato
# del telefono), non della casa. Mai visibili a chi non e' proprietario.
PERSONAL = re.compile(r"^device_tracker\.|^person\.|mobile_app|iphone|ipad|\bfold\d|fold\d_|"
                      r"pixel_?\d|galaxy|_phone\b|\bphone_|sm_[a-z]\d", re.I)


def _env_set(name: str, default: str) -> set:
    return {x.strip().lower() for x in (os.getenv(name) or default).split(",") if x.strip()}


def home_owners() -> set:
    from .. import authz
    return set(authz.owners("HOME_OWNERS", "MAIL_OWNERS"))


def full_home(p: Any) -> bool:
    """Owner (HOME_OWNERS) or an `all` token. In a shared conversation the
    person writing counts (`speaker`), never the group."""
    if p is None:
        return False
    if getattr(p, "unrestricted", False):
        return True
    return (getattr(p, "speaker", "") or p.user_id) in home_owners()


def personal(e: dict) -> bool:
    hay = e.get("entity_id", "") + " " + _name(e)
    if PERSONAL.search(hay):
        return True
    extra = (os.getenv("HOME_PERSONAL_PATTERN") or "").strip()
    try:
        return bool(extra) and re.search(extra, hay, re.I) is not None
    except re.error:
        return False


def partner_may_control(e: dict, area: str) -> bool:
    """home_control for a non-owner: an explicit entity, or an allowed
    domain in a shared room (see the module docstring)."""
    eid = e.get("entity_id", "")
    if eid.lower() in _env_set("HOME_PARTNER_ENTITIES", ""):
        return True
    if eid.split(".")[0] not in _env_set("HOME_PARTNER_DOMAINS", "light,climate,media_player"):
        return False
    a = _norm(area or "").strip()
    if not a:
        return False
    rooms = {_norm(x) for x in _env_set("HOME_PARTNER_AREAS", "")}
    if rooms:
        return a in rooms
    return a not in {_norm(x) for x in _env_set("HOME_PRIVATE_AREAS", "studio,ufficio,office,server")}


# ── credenziali: quelle di chi agisce (SPEC §31.3) ─────────────────────────

CONNECTOR = "home_assistant"


class HaCreds(NamedTuple):
    url: str
    token: str
    user: str
    own: bool          # True = connettore della persona; False = ripiego globale (primario)


class NotLinked(Exception):
    """Chi agisce non ha (ancora) collegato Home Assistant: non si chiama nulla."""


def _clean(v: Any) -> str:
    return re.sub(r"[\r\n\x00]", "", str(v or "")).strip()[:4096]


def _norm_url(u: str) -> str:
    return (u or "").strip().rstrip("/").lower()


def _url_allowed(url: str) -> bool:
    """A personal connector's URL must be the server's (`HA_URL`) or one of
    `HA_ALLOWED_URLS`: brain-assist must not become a proxy to addresses
    chosen by a user (same rule as ERI Chef)."""
    ok = {_norm_url(settings().ha_url)} | {_norm_url(x) for x in
                                            (os.getenv("HA_ALLOWED_URLS") or "").split(",")}
    ok.discard("")
    return _norm_url(url) in ok


def link_text(user: str) -> str:
    return ("Home Assistant not linked for this profile"
            + (f" ({user})" if user else "") + ": link your Home Assistant account in "
            "Moduli collegati (dashboard → Impostazioni → I miei collegamenti → Home Assistant: "
            "long-lived access token, from Home Assistant → Profilo → Sicurezza). I did not use anyone else's account. "
            "Tell the user in one sentence.")


async def available(p) -> bool:
    """Home Assistant is linked for this installation (HA_URL + token) or
    for this profile (connector with a token). Any error = no: the
    tool then is not offered (user sees "link your account")."""
    s = settings()
    if s.ha_url and s.ha_token:
        return True
    if p is None:
        return False
    from ..mcp_client import userconn
    try:
        cfg = (await asyncio.wait_for(userconn.connections(CONNECTOR), 1.5)).get(p.user_id) or {}
        return bool(_clean(cfg.get("token")))
    except Exception:  # noqa: BLE001
        return False


async def ha_creds(ctx: ToolContext) -> HaCreds:
    """The Home Assistant credentials of who is acting. NotLinked = don't call.

    1. the person's `home_assistant` connector (mem0-api registry);
    2. only for the primary user, `HA_URL`/`HA_TOKEN` from environment (even
       if registry doesn't respond: owner's behavior must not depend on
       mem0-api);
    3. otherwise NotLinked, with message "link your account"."""
    from ..mcp_client import userconn
    reg = await brain.registry()
    user = caller.acting_user(ctx.principal, ctx.channel, reg)
    s = settings()
    cfg: Dict[str, Any] = {}
    down = False
    if user:
        try:
            cfg = (await userconn.connections(CONNECTOR)).get(user) or {}
        except userconn.Unavailable:
            down = True
    token = _clean(cfg.get("token"))
    if token:
        url = _clean(cfg.get("url")).rstrip("/") or s.ha_url
        if not url:
            raise NotLinked("Home Assistant: your connected module is missing the URL. Complete "
                            "i Moduli collegati (Impostazioni → I miei collegamenti → Home Assistant).")
        if not _url_allowed(url):
            raise NotLinked("Home Assistant: your connected module's URL is not among those "
                            "authorized by the admin (HA_ALLOWED_URLS). Nothing executed.")
        return HaCreds(url, token, user, True)
    if user and user == await caller.primary_user() and s.ha_url and s.ha_token:
        return HaCreds(s.ha_url, s.ha_token, user, False)
    if down:
        raise NotLinked("Home Assistant: connected modules registry not responding, try again "
                        "shortly. Nothing executed.")
    raise NotLinked(link_text(user))


def restricted(p: Any, c: HaCreds) -> bool:
    """The "OTHERS" perimeter (finding 25) applies only if a non-owner
    profile uses global credentials. With the person's token,
    Home Assistant decides."""
    return not c.own and not full_home(p)


_STATES: Dict[str, Tuple[float, Any]] = {}
_AREAS: Dict[str, Tuple[float, Any]] = {}


def reset_cache() -> None:
    """Empty caches of states and areas (used by tests)."""
    _STATES.clear()
    _AREAS.clear()


def _ckey(c: HaCreds) -> str:
    """Cache per account: states seen with one person's token must never
    serve another person's request."""
    return c.url + "|" + hashlib.sha256(c.token.encode()).hexdigest()[:24]


def _h(c: HaCreds) -> dict:
    return {"Authorization": f"Bearer {c.token}"}


async def _states(c: HaCreds) -> List[dict]:
    k = _ckey(c)
    hit = _STATES.get(k)
    if hit and hit[0] > time.time():
        return hit[1]
    r = await http.client().get(f"{c.url}/api/states", headers=_h(c), timeout=5)
    if r.status_code in (401, 403) and c.own:
        raise NotLinked("Home Assistant ha rifiutato il token del tuo modulo collegato (HTTP "
                        f"{r.status_code}): rigeneralo in Home Assistant → Profilo → Sicurezza e "
                        "aggiornalo nei Moduli collegati (Impostazioni → I miei collegamenti). "
                        "Nulla è stato eseguito.")
    r.raise_for_status()
    _STATES[k] = (time.time() + 2, r.json())
    return _STATES[k][1]


_AREA_TPL = ("{% for a in areas() %}{% for e in area_entities(a) %}"
             "{{ e }}\t{{ area_name(a) }}\n{% endfor %}{% endfor %}")


async def _areas(c: HaCreds) -> Dict[str, str]:
    """entity_id -> nome della stanza, dal registro delle aree di HA (via
    /api/template). Se l'API non risponde si prosegue senza stanze."""
    k = _ckey(c)
    hit = _AREAS.get(k)
    if hit and hit[0] > time.time():
        return hit[1]
    data: Dict[str, str] = {}
    ttl = 600
    try:
        r = await http.client().post(f"{c.url}/api/template", headers=_h(c),
                                     json={"template": _AREA_TPL}, timeout=5)
        if r.status_code < 400:
            for line in r.text.splitlines():
                eid, _, area = line.partition("\t")
                if eid.strip() and area.strip():
                    data[eid.strip()] = area.strip()
        else:
            ttl = 60
    except Exception:  # noqa: BLE001  - le stanze sono un di piu'
        ttl = 60
    _AREAS[k] = (time.time() + ttl, data)
    return data


def _attrs(e: dict) -> dict:
    return e.get("attributes") or {}


def _name(e: dict) -> str:
    return _attrs(e).get("friendly_name") or e.get("entity_id", "")


def _denied(e: dict) -> bool:
    return bool(DENY.search(e.get("entity_id", "")) or DENY.search(_name(e)))


def _allowed(e: dict) -> bool:
    """Perimetro di CONTROLLO: invariato (solo i 4 domini comandabili)."""
    return (e.get("entity_id", "").split(".")[0] in DOMAINS and not _denied(e)
            and not _security(e))


def is_alarm(e: dict) -> bool:
    return e.get("entity_id", "").startswith("alarm_control_panel.")


def is_camera(e: dict) -> bool:
    return e.get("entity_id", "").startswith("camera.") and not SEC_HIDE.search(
        e["entity_id"] + " " + _name(e))


def is_privacy(e: dict) -> bool:
    return bool(PRIVACY_SWITCH.match(e.get("entity_id", ""))) and not SEC_HIDE.search(
        e["entity_id"] + " " + _name(e))


def _security(e: dict) -> bool:
    """Entita' di sicurezza visibili in SOLA LETTURA."""
    return is_alarm(e) or is_camera(e) or is_privacy(e)


def privacy_for(cam: dict, states: List[dict]) -> Optional[dict]:
    """L'interruttore di privacy della telecamera: `switch.<prefisso>_privacy`
    dove `camera.<prefisso>_...` (es. camera.cam_kitchen_hd_stream ->
    switch.cam_kitchen_privacy). Il prefisso piu' lungo vince."""
    obj = cam.get("entity_id", "").split(".", 1)[-1]
    best, blen = None, 0
    for e in states:
        m = PRIVACY_SWITCH.match(e.get("entity_id", ""))
        if m and obj.startswith(m.group(1) + "_") and len(m.group(1)) > blen:
            best, blen = e, len(m.group(1))
    return best


def _readable(e: dict) -> bool:
    """Perimetro di LETTURA, senza contare il filtro del rumore."""
    if _security(e):
        return True
    if _denied(e):
        return False
    dom = e.get("entity_id", "").split(".")[0]
    if dom in DOMAINS or dom in ("cover", "vacuum", "weather"):
        return True
    a = _attrs(e)
    if dom == "sensor":
        return a.get("device_class") in SENSOR_CLASSES or a.get("unit_of_measurement") in SENSOR_UNITS
    if dom == "binary_sensor":
        return a.get("device_class") in BINARY_CLASSES
    return False


def _norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t.lower())
    return "".join(c for c in t if not unicodedata.combining(c)).replace("’", "'")


def _tokens(q: str) -> List[str]:
    out = []
    for w in re.split(r"[\s,;:?!./'-]+", _norm(q)):
        if len(w) > 1 and w not in STOP:
            out.append(w)
    return out


def _hay(e: dict, area: str) -> str:
    a = _attrs(e)
    eid = e.get("entity_id", "")
    parts = [eid, eid.replace("_", " "), _name(e), a.get("device_class") or "",
             a.get("attribution") or "", area, eid.split(".")[0]]
    if eid.startswith("climate."):
        parts.append("temperature thermostat")
    return _norm(" ".join(parts))


def _hit(word: str, hay: str) -> bool:
    """The word appears at the START of a word in the text ("door" must not
    find "outdoor", "finestr" must find "finestra")."""
    return re.search(r"(?<![a-z0-9])" + re.escape(word), hay) is not None


def _score(toks: List[str], hay: str) -> int:
    return sum(1 for t in toks if any(_hit(s, hay) for s in (t,) + SYN.get(t, ())))


def _named(toks: List[str], e: dict) -> bool:
    """Does the question explicitly name the entity (not just its class)?"""
    h = _norm(e.get("entity_id", "") + " " + _name(e))
    return any(t not in _GENERIC and len(t) >= 3 and _hit(t, h) for t in toks)


def _num(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _when(iso: Optional[str]) -> str:
    """«oggi alle 17:59» / «domenica 4 ottobre alle 17:59»: the day of the week
    is computed by code, NEVER by the model (which got it wrong)."""
    return dates.quando_iso(iso)


def _since(iso: Optional[str]) -> str:
    w = _when(iso)
    return f"since {w}" if w else "since an unknown time"


_BIN = {"door": ("open", "closed"), "window": ("open", "closed"),
        "opening": ("open", "closed"), "garage_door": ("open", "closed"),
        "moisture": ("WATER DETECTED", "dry"), "smoke": ("SMOKE DETECTED", "ok"),
        "carbon_monoxide": ("CO DETECTED", "ok"), "gas": ("GAS DETECTED", "ok"),
        "problem": ("problem", "ok")}


def _fmt(e: dict) -> str:
    a = _attrs(e)
    eid = e["entity_id"]
    name = _name(e)
    st = e.get("state")
    if st in ("unavailable", "unknown"):
        since = _when(e.get("last_changed"))
        what = "unavailable" if st == "unavailable" else "state unknown"
        return f"{name} [{eid}]: {what}" + (f" since {since}" if since else "")
    dom = eid.split(".")[0]
    extra = ""
    if dom == "alarm_control_panel":
        # HA's last_changed resets on every HA reboot: it's "at least since",
        # not when the alarm was armed.
        w = _when(e.get("last_changed"))
        return (f"{name} [{eid}]: {ALARM_IT.get(st, st)}"
                + (f" (at least since {w}; time may be from Home Assistant restart)"
                   if w else ""))
    if dom == "camera":
        return f"{name} [{eid}]: {CAMERA_IT.get(st, st)}"
    if is_privacy(e):
        what = "ON (camera not in frame, not recording)" if st == "on" else "off (camera active)"
        return f"{name}: privacy mode {what} ({_since(e.get('last_changed'))})"
    if dom == "climate":
        extra = f" (current {a.get('current_temperature')}°C, target {a.get('temperature')}°C)"
    elif dom == "media_player" and a.get("media_title"):
        extra = f" ({a.get('media_title')})"
    elif dom == "light" and st == "on" and a.get("brightness"):
        extra = f" ({round(a['brightness'] / 2.55)}%)"
    elif dom == "sensor":
        unit = a.get("unit_of_measurement") or ""
        w = _when(e.get("last_changed"))
        return f"{name}: {st}{(' ' + unit) if unit and unit != '%' else unit}" + (f" (updated {w})" if w else "")
    elif dom == "binary_sensor":
        on, off = _BIN.get(a.get("device_class"), ("on", "off"))
        return f"{name}: {on if st == 'on' else off} ({_since(e.get('last_changed'))})"
    elif dom == "cover" and a.get("current_position") is not None:
        extra = f" ({a['current_position']}%)"
    elif dom == "vacuum" and a.get("battery_level") is not None:
        extra = f" (battery {a['battery_level']}%)"
    elif dom == "weather":
        extra = f" ({a.get('temperature')}°, humidity {a.get('humidity')}%)"
    return f"{name} [{eid}]: {st}{extra}"


def _room_summary(ents: List[dict], areas: Dict[str, str]) -> List[str]:
    """One line per room: temperature, humidity, CO2, noise. Prefers sensors;
    if a room has only thermostat, uses its temperature."""
    rooms: Dict[str, Dict[str, str]] = {}
    keys = {"temperature": ("", "°C"), "humidity": ("humidity ", "%"),
            "carbon_dioxide": ("CO2 ", " ppm"), "sound_pressure": ("rumore ", " dB")}
    for e in ents:
        eid = e["entity_id"]
        a = _attrs(e)
        room = areas.get(eid)
        if not room:
            continue
        r = rooms.setdefault(room, {})
        if eid.startswith("sensor.") and a.get("device_class") in keys:
            k = a["device_class"]
            if e.get("state") in ("unavailable", "unknown"):
                r.setdefault("_na", "")
                continue
            if k not in r:
                r[k] = f"{keys[k][0]}{e['state']}{keys[k][1]}"
        elif eid.startswith("climate.") and _num(a.get("current_temperature")) is not None:
            r.setdefault("_clima", f"{a['current_temperature']}°C")
    out = []
    for room in sorted(rooms):
        r = rooms[room]
        vals = [r[k] for k in keys if k in r]
        if "temperature" not in r and "_clima" in r:
            vals.insert(0, r["_clima"] + " (termostato)")
        if not vals and "_na" not in r:
            continue
        if "_na" in r:
            vals.append("alcuni sensori non disponibili")
        out.append(f"- {room}: " + ", ".join(vals))
    return out


def _alerts(ents: List[dict]) -> List[str]:
    """Cose che meritano attenzione: aperture, perdite, problemi, batterie basse."""
    out, low = [], []
    for e in ents:
        a = _attrs(e)
        dc = a.get("device_class")
        if e["entity_id"].startswith("binary_sensor.") and e.get("state") == "on":
            out.append(_fmt(e))
        elif e["entity_id"].startswith("sensor.") and dc == "battery":
            v = _num(e.get("state"))
            if v is not None and v <= 15:
                low.append(f"{_name(e).removesuffix(' Battery').removesuffix(' Battery Level')} {v:g}%")
    if low:
        out.append("Batterie basse: " + ", ".join(low[:10]) + (" …" if len(low) > 10 else ""))
    return out


def _group(ents: List[dict], areas: Dict[str, str], cap: int = 40) -> str:
    if not areas:
        return "\n".join(_fmt(e) for e in ents[:cap])
    by: Dict[str, List[dict]] = {}
    for e in ents[:cap]:
        by.setdefault(areas.get(e["entity_id"]) or "Senza stanza", []).append(e)
    order = sorted(by, key=lambda k: (k == "Senza stanza", k))
    return "\n".join(f"[{room}]\n" + "\n".join(_fmt(e) for e in by[room]) for room in order)


_ALARM_WORD = re.compile(r"^(?:allarm|antifurt|alarm)")
_CAM_WORD = re.compile(r"^(?:telecamer|videocamer|privacy|cam$|cameras?$)")


def camera_status(states: List[dict]) -> List[Tuple[dict, Optional[dict]]]:
    """Telecamere visibili con il rispettivo interruttore di privacy (o None)."""
    return [(c, privacy_for(c, states)) for c in states if is_camera(c)]


def _cam_line(cam: dict, priv: Optional[dict]) -> str:
    st = cam.get("state")
    line = f"- {_name(cam)} [{cam['entity_id']}]: {CAMERA_IT.get(st, st)}"
    if priv is not None and priv.get("state") == "on":
        line += " — modalità privacy ATTIVA (non inquadra)"
    elif priv is not None and priv.get("state") == "off":
        line += " — privacy disattivata"
    return line


def _security_text(states: List[dict], alarm: bool, cams: bool, toks: List[str]) -> str:
    parts = []
    if alarm:
        panels = [e for e in states if is_alarm(e)]
        if panels:
            parts.append(alarm_summary(panels) + "\nAllarme (sola lettura):\n"
                         + "\n".join("- " + _fmt(e) for e in panels))
        else:
            parts.append("Nessuna centrale d'allarme in Home Assistant.")
    if cams:
        cs = camera_status(states)
        # "telecamera cucina": se le altre parole restringono, si restringe
        rest = [t for t in toks if not (_ALARM_WORD.match(t) or _CAM_WORD.match(t))]
        if rest:
            narrow = [(c, p) for c, p in cs if _score(rest, _hay(c, "")) == len(rest)]
            cs = narrow or cs
        if cs:
            n_priv = sum(1 for _, p in cs if p is not None and p.get("state") == "on")
            head = f"Telecamere ({len(cs)}"
            head += (", tutte in modalità privacy" if n_priv == len(cs) else
                     f", {n_priv} in modalità privacy" if n_priv else "") + "):"
            parts.append(head + "\n" + "\n".join(_cam_line(c, p) for c, p in cs))
        else:
            parts.append("Nessuna telecamera in Home Assistant.")
    return "\n\n".join(parts)


_ARMED = ("armed_away", "armed_home", "armed_night", "armed_vacation", "armed_custom_bypass")


def alarm_summary(panels: List[dict]) -> str:
    """One line that answers «l'allarme è inserito?» before the details."""
    sts = [p.get("state") for p in panels]
    if "triggered" in sts:
        return "In short: the alarm has GONE OFF (SCATTATO)."
    armed = [p for p in panels if p.get("state") in _ARMED]
    if armed:
        return "In short: the alarm IS armed — " + ", ".join(
            f"{_name(p)}: {ALARM_IT[p['state']]}" for p in armed) + "."
    if any(st in ("arming", "pending") for st in sts):
        return "In short: the alarm is being armed (in inserimento)."
    if all(st == "disarmed" for st in sts):
        return "In short: the alarm is NOT armed (disinserito)."
    return "In short: alarm state uncertain: " + ", ".join(
        f"{_name(p)} {ALARM_IT.get(p.get('state'), p.get('state'))}" for p in panels) + "."


def _security_line(states: List[dict]) -> str:
    """Una riga per la panoramica: allarme e telecamere."""
    bits = []
    panels = [e for e in states if is_alarm(e)]
    if panels:
        bits.append("allarme " + ", ".join(
            f"{_name(e)} {ALARM_IT.get(e.get('state'), e.get('state'))}" for e in panels))
    cs = camera_status(states)
    if cs:
        n_priv = sum(1 for _, p in cs if p is not None and p.get("state") == "on")
        bits.append(f"telecamere {len(cs)}" + (f", {n_priv} in modalità privacy" if n_priv else ""))
    return ("Sicurezza (sola lettura): " + "; ".join(bits)) if bits else ""


def _linked(fn):
    """Handler wrapper: NotLinked (nessun connettore, token rifiutato) diventa
    il testo per il modello, senza che Home Assistant venga chiamato."""
    async def run(ctx: ToolContext, args: Dict[str, Any]) -> str:
        try:
            return await fn(ctx, args)
        except NotLinked as e:
            report(err="home.not_linked")
            return str(e)
    run.__name__ = fn.__name__
    return run


@_linked
async def _home_state(ctx: ToolContext, args: Dict[str, Any]) -> str:
    domain = (args.get("domain") or "").strip()
    q = (args.get("query") or "").strip()
    only_on = bool(args.get("only_on"))
    report(source=f"home-assistant:{domain if domain in READ_DOMAINS else 'all'}")
    c = await ha_creds(ctx)
    states = await _states(c)
    if restricted(ctx.principal, c):
        states = [e for e in states if not personal(e)]
    toks = _tokens(q)

    if only_on or (domain in DOMAINS and not toks):
        # Historical behavior: only what can be commanded.
        ents = [e for e in states if _allowed(e)]
        if domain in DOMAINS:
            ents = [e for e in ents if e["entity_id"].startswith(domain + ".")]
        if toks:
            ents = [e for e in ents if _score(toks, _hay(e, "")) == len(toks)]
        before = ents
        if only_on:
            ents = [e for e in ents if e.get("state") not in (
                "off", "unavailable", "unknown", "idle", "standby", "paused")]
        report(results=len(ents))
        if not ents:
            what = {"light": "lights", "switch": "switches/plugs", "climate": "thermostats",
                    "media_player": "media players"}.get(domain, "entities")
            return (f"Final result: none of the {len(before)} {what} are on." if only_on
                    else f"No {what} match.")
        return clip(f"{len(ents)} entities:\n" + "\n".join(_fmt(e) for e in ents[:40]), 3000)

    want_alarm = domain == "alarm_control_panel" or any(_ALARM_WORD.match(t) for t in toks)
    want_cams = domain == "camera" or any(_CAM_WORD.match(t) for t in toks)
    if want_alarm or want_cams:
        out = _security_text(states, want_alarm, want_cams, toks)
        report(results=sum(1 for e in states if (want_alarm and is_alarm(e))
                           or (want_cams and is_camera(e))))
        return clip(out, 3000)

    areas = await _areas(c)
    ents = [e for e in states if _readable(e)]
    if domain in READ_DOMAINS:
        ents = [e for e in ents if e["entity_id"].startswith(domain + ".")]

    if not toks:
        quiet = [e for e in ents if not NOISE.search(e["entity_id"] + " " + _name(e))]
        if domain:
            report(results=len(quiet))
            if not quiet:
                return "No entities match."
            return clip(f"{len(quiet)} entities:\n" + _group(quiet, areas), 3000)
        # Home overview: climate per room + things to note + what's on.
        rooms = _room_summary(quiet, areas)
        alerts = _alerts(quiet)
        on = [e for e in quiet if _allowed(e) and e.get("state") in ("on", "playing")
              and not CONFIG.search(e["entity_id"])]
        report(results=len(quiet))
        parts = []
        if rooms:
            parts.append("Climate per room:\n" + "\n".join(rooms))
        else:
            temps = [e for e in quiet if _attrs(e).get("device_class") in
                     ("temperature", "humidity", "carbon_dioxide")]
            if temps:
                parts.append("Environment sensors:\n" + "\n".join(_fmt(e) for e in temps[:20]))
        if alerts:
            parts.append("To note:\n" + "\n".join(alerts))
        sec = _security_line(states)
        if sec:
            parts.append(sec)
        parts.append(f"On now: {len(on)} " + ("(" + ", ".join(_name(e) for e in on[:12])
                                                     + (" …" if len(on) > 12 else "") + ")" if on else ""))
        parts.append("For details: query with room or sensor type (e.g. 'kitchen', 'co2').")
        return clip("\n\n".join(parts), 3000)

    scored = []
    for e in ents:
        if NOISE.search(e["entity_id"] + " " + _name(e)) and not _named(toks, e):
            continue
        s = _score(toks, _hay(e, areas.get(e["entity_id"], "")))
        if s:
            scored.append((s, e))
    best = max((s for s, _ in scored), default=0)
    ents = [e for s, e in scored if s == best]
    # batteries last: rarely the answer, often many
    ents.sort(key=lambda e: _attrs(e).get("device_class") == "battery")
    # "problems" that are off are noise: shown only if on or explicitly named
    ents = [e for e in ents if not (_attrs(e).get("device_class") == "problem" and e.get("state") == "off"
                                    and not _named(toks, e) and "problem" not in toks)]
    report(results=len(ents))
    if not ents:
        return f"No entities match '{q}'."
    return clip(f"{len(ents)} entities for '{q}':\n" + _group(ents, areas), 3000)


register(ServerTool(
    "home_state",
    "Home state (Home Assistant), read-only: lights, switches, climate, media player, "
    "sensors (temperature, humidity, CO2, noise, batteries, power), doors/windows, water leaks, blinds, "
    "vacuum, alarm status and cameras (privacy). Without args: summary per room. query: room, sensor type or name (e.g. "
    "'kitchen temperature', 'alarm', 'cameras'); only_on: only what's on.",
    {"type": "object", "properties": {
        "domain": {"type": "string", "enum": list(READ_DOMAINS)},
        "query": {"type": "string", "description": "room, sensor type or name, e.g. 'kitchen', 'co2'"},
        "only_on": {"type": "boolean"}}},
    _home_state, source="home-assistant", feature="home",
    ability="smart home (lights, climate, devices)", idempotency="natural"))


@_linked
async def _home_control(ctx: ToolContext, args: Dict[str, Any]) -> str:
    eid = (args.get("entity_id") or "").strip()
    action = (args.get("action") or "").strip()
    domain = eid.split(".")[0] if "." in eid else ""
    report(source=f"home-assistant:{domain or '?'}")
    c = await ha_creds(ctx)
    if domain not in SERVICES or action not in SERVICES[domain]:
        return f"Action not allowed: {action} on {eid or '?'} (allowed: lights, switches, climate, media)."
    ent = next((e for e in await _states(c) if e.get("entity_id") == eid), None)
    if ent is None:
        return f"Entity {eid} not found: use home_state first."
    limited = restricted(ctx.principal, c)
    if not _allowed(ent) or (limited and personal(ent)):
        return f"{eid} is outside allowed scope (security/cameras: read-only)."
    if limited and not partner_may_control(ent, (await _areas(c)).get(eid, "")):
        report(err="partner.denied")
        return (f"{eid} is not among devices this profile can control "
                "(lights, climate and media in shared rooms).")
    data: Dict[str, Any] = {"entity_id": eid}
    v = args.get("value")
    if action == "set_temperature" and v is not None:
        data["temperature"] = float(v)
    elif action == "set_hvac_mode" and v:
        data["hvac_mode"] = str(v)
    elif action == "volume_set" and v is not None:
        fv = float(v)
        data["volume_level"] = fv / 100 if fv > 1 else fv
    elif action == "volume_mute":
        data["is_volume_muted"] = str(v).lower() not in ("false", "0", "no") if v is not None else True
    elif action == "turn_on" and domain == "light" and v is not None:
        data["brightness_pct"] = max(1, min(int(float(v)), 100))
    r = await http.client().post(f"{c.url}/api/services/{domain}/{action}",
                                 headers=_h(c), json=data, timeout=8)
    if r.status_code in (401, 403) and c.own:
        report(err=f"http_{r.status_code}")
        return (f"Home Assistant rejected the action with this profile's account (HTTP "
                f"{r.status_code}): your Home Assistant user doesn't have this permission, or the token "
                "in Connected modules is no longer valid.")
    if r.status_code >= 400:
        report(err=f"http_{r.status_code}")
        return f"Home Assistant responded HTTP {r.status_code}."
    _STATES.pop(_ckey(c), None)
    changed = [e for e in (r.json() or []) if isinstance(e, dict) and e.get("entity_id") == eid]
    return "Done: " + (_fmt(changed[0]) if changed else f"{action} on {eid}")


register(ServerTool(
    "home_control",
    "Control a home device. entity_id from home_state. action: turn_on/turn_off/toggle "
    "(value = brightness % for lights), set_temperature (value=°C), set_hvac_mode, "
    "media_play/media_pause/volume_set (value 0-100). Alarm, locks, cameras and "
    "privacy mode NOT controllable.",
    {"type": "object", "properties": {
        "entity_id": {"type": "string"},
        "action": {"type": "string"},
        "value": {"type": "string", "description": "number or mode, if the action requires it"}},
     "required": ["entity_id", "action"]},
    _home_control, source="home-assistant", feature="home", idempotency="key", idem_fields=("entity_id", "action", "value"), idem_when=lambda a: str(a.get("action") or "") == "toggle"))


# ── camera_privacy (owner decision of 2026-11-08, SPEC §187) ────────────────
# «I leave home: turn on all the cameras» → privacy OFF (they record and
# notify); «I'm back: privacy mode» → privacy ON (no recording, no battery
# drain). Only the privacy switches of the cameras (`PRIVACY_SWITCH`: never
# `*_privacy_zones`, which are detection zones), never sirens, locks or the
# alarm. Two steps like calendar_add: a draft (and a Yes/No card), then the
# person's explicit «sì» in a later turn; the states are read back.

PRIVACY_TTL_S = 600
# Never through this tool, whatever the switch is called.
_PRIV_UNSAFE = re.compile(r"siren|sirena|lock|serratur|alarm|allarm|doorbell|campanell|"
                          r"intrusion|autoprotect", re.I)
# Opt-outs: privacy switches this install does not want ERI to change (regex
# on entity id + name). `HA_DENY_EXTRA` names brands/devices hidden from the
# home in general (often the camera brand itself), so it cannot be the opt-out
# here: it would block every camera. `HA_PRIVACY_DENY` is read on every call;
# an invalid regex blocks every camera (fail closed).
_CAM_ALL = re.compile(r"^\s*(?:all|tutte?|tutti|everything|\*)?\s*$", re.I)
_CAM_NOISE = re.compile(r"^(?:telecamer|videocamer|cam$|cameras?$|privacy$|tutt)")


def privacy_controllable(e: dict) -> bool:
    if not is_privacy(e):
        return False
    hay = e.get("entity_id", "") + " " + _name(e)
    if _PRIV_UNSAFE.search(hay):
        return False
    deny = (os.getenv("HA_PRIVACY_DENY") or "").strip()
    try:
        return not (deny and re.search(deny, hay, re.I))
    except re.error:
        return False


def _cam_of(sw: dict, states: List[dict]) -> Optional[dict]:
    m = PRIVACY_SWITCH.match(sw.get("entity_id", ""))
    if not m:
        return None
    return next((c for c in states if is_camera(c)
                 and c["entity_id"].split(".", 1)[1].startswith(m.group(1) + "_")), None)


def _cam_label(sw: dict, cam: Optional[dict], areas: Dict[str, str]) -> str:
    room = areas.get(sw["entity_id"]) or (areas.get(cam["entity_id"]) if cam else "")
    name = re.sub(r"\s*privacy(?:\s*mode)?\s*$", "", _name(sw), flags=re.I).strip() or sw["entity_id"]
    return f"{room} ({name})" if room and room.lower() != name.lower() else name


def _cam_names(v: Any) -> List[str]:
    if isinstance(v, list):
        names = [str(x).strip() for x in v if str(x).strip()]
    else:
        names = [x.strip() for x in re.split(r",|;| e ", str(v or "")) if x.strip()]
    return [] if any(_CAM_ALL.match(n) for n in names) or not names else names[:8]


def _pick_privacy(switches: List[Tuple[dict, Optional[dict]]], names: List[str],
                  areas: Dict[str, str]) -> Tuple[List[Tuple[dict, Optional[dict]]], List[str]]:
    """(chosen, names that matched nothing). No names = all of them."""
    if not names:
        return switches, []
    chosen: List[Tuple[dict, Optional[dict]]] = []
    missing = []
    for n in names:
        toks = [t for t in _tokens(n) if not _CAM_NOISE.match(t)]
        hit = [(s, c) for s, c in switches if n in (s["entity_id"], (c or {}).get("entity_id"))]
        if not hit and toks:
            scored = [(_score(toks, _hay(s, areas.get(s["entity_id"], "")) + " "
                              + (_hay(c, areas.get(c["entity_id"], "")) if c else "")), s, c)
                      for s, c in switches]
            best = max((x for x, _, _ in scored), default=0)
            hit = [(s, c) for x, s, c in scored if x and x == best]
        if not hit:
            missing.append(n)
        for sc in hit:
            if sc not in chosen:
                chosen.append(sc)
    return chosen, missing


class _PrivDraft(NamedTuple):
    user: str
    turn_id: str
    on: bool
    switches: Tuple[str, ...]
    created: float


PRIV_DRAFTS: Dict[str, _PrivDraft] = {}


def _purge_drafts() -> None:
    now = time.time()
    for k in [k for k, d in PRIV_DRAFTS.items() if now - d.created > PRIVACY_TTL_S]:
        PRIV_DRAFTS.pop(k, None)


def _what(on: bool) -> str:
    return ("privacy ATTIVATA (spenta: non registra, non notifica)" if on
            else "privacy DISATTIVATA (attiva: registra e notifica)")


async def _set_switch(c: HaCreds, eid: str, on: bool) -> str:
    """"" = HA accepted the command, else the reason in Italian (per camera)."""
    try:
        r = await http.client().post(f"{c.url}/api/services/switch/{'turn_on' if on else 'turn_off'}",
                                     headers=_h(c), json={"entity_id": eid}, timeout=12)
    except Exception as e:  # noqa: BLE001 — a sleeping battery camera must not fail the others
        return f"non raggiungibile ({type(e).__name__})"
    if r.status_code in (401, 403):
        return f"rifiutato da Home Assistant (HTTP {r.status_code}: permesso mancante)"
    if r.status_code >= 400:
        return f"non raggiungibile (HTTP {r.status_code})"
    return ""


@_linked
async def _camera_privacy(ctx: ToolContext, args: Dict[str, Any]) -> str:
    report(source="home-assistant:camera_privacy")
    if (ctx.channel or {}).get("role") == "secretary":
        report(err="role.denied")
        return "camera_privacy: not available in this conversation."
    c = await ha_creds(ctx)
    if restricted(ctx.principal, c):
        report(err="partner.denied")
        return ("camera_privacy: only the owner can change the cameras' privacy mode with this "
                "account. Nothing changed.")
    _purge_drafts()
    cid = str(args.get("confirm_id") or "").strip()
    if cid:
        return await _privacy_apply(ctx, c, cid)

    st = str(args.get("state") or "").strip().lower()
    if st not in ("on", "off"):
        return ("state is required: 'on' = privacy mode on (cameras off, not recording), "
                "'off' = privacy mode off (cameras active, recording and notifying).")
    on = st == "on"
    states = await _states(c)
    areas = await _areas(c)
    switches = [(s, _cam_of(s, states)) for s in states if privacy_controllable(s)]
    if not switches:
        report(results=0)
        return "No camera with a controllable privacy mode in Home Assistant. Nothing changed."
    chosen, missing = _pick_privacy(switches, _cam_names(args.get("cameras")), areas)
    if not chosen:
        return ("No camera matches " + ", ".join(f"«{m}»" for m in missing) + ". Available: "
                + ", ".join(_cam_label(s, cm, areas) for s, cm in switches) + ". Nothing changed.")
    lines, todo = [], []
    for s, cam in chosen:
        lab = _cam_label(s, cam, areas)
        cur = s.get("state")
        if cur in ("unavailable", "unknown"):
            lines.append(f"- {lab}: non raggiungibile ora (forse addormentata), ci provo comunque")
            todo.append(s["entity_id"])
        elif (cur == "on") == on:
            lines.append(f"- {lab}: già così ({_what(on)})")
        else:
            lines.append(f"- {lab}: → {_what(on)}")
            todo.append(s["entity_id"])
    if missing:
        lines.append("Not found: " + ", ".join(f"«{m}»" for m in missing))
    report(results=len(todo))
    if not todo:
        return "Nothing to change, every camera asked is already as requested:\n" + "\n".join(lines)
    d_id = uuid.uuid4().hex[:8]
    user = getattr(ctx.principal, "user_id", "")
    PRIV_DRAFTS[d_id] = _PrivDraft(user, ctx.turn_id, on, tuple(todo), time.time())
    head = ("Attivo la privacy (telecamere spente)" if on
            else "Disattivo la privacy (telecamere attive)")
    text = f"{head}: " + ", ".join(_cam_label(s, cam, areas) for s, cam in chosen
                                   if s["entity_id"] in todo)
    ctx.confirm = {"id": d_id, "tool": "camera_privacy", "text": text}
    return (f"DRAFT, NOTHING CHANGED YET: {text}\n" + "\n".join(lines)
            + "\nAsk the user to confirm («Confermi?»). Only if their NEXT message is a yes, call "
            f"camera_privacy again with confirm_id=\"{d_id}\" (valid 10 minutes).")


async def _privacy_apply(ctx: ToolContext, c: HaCreds, cid: str) -> str:
    d = PRIV_DRAFTS.get(cid)
    if d is None or d.user != getattr(ctx.principal, "user_id", ""):
        return "Draft expired or unknown: prepare a new one (call camera_privacy with state)."
    if d.turn_id and d.turn_id == ctx.turn_id:
        return "Do not confirm on your own: ask the user and wait for their answer."
    if not mail_rules.is_confirmation(ctx.user_text):
        return ("Nothing changed: the user's message is not an explicit confirmation (yes). "
                "Ask again or prepare a new draft.")
    PRIV_DRAFTS.pop(cid, None)          # one draft, one change: even if it fails
    _STATES.pop(_ckey(c), None)
    states = await _states(c)
    areas = await _areas(c)
    by_id = {e["entity_id"]: e for e in states}
    # the switches may have changed since the draft: checked again
    targets = [by_id[e] for e in d.switches if e in by_id and privacy_controllable(by_id[e])]
    errs = await asyncio.gather(*(_set_switch(c, s["entity_id"], d.on) for s in targets))
    _STATES.pop(_ckey(c), None)
    try:
        after = {e["entity_id"]: e for e in await _states(c)}
    except Exception:  # noqa: BLE001 — the commands went out; say the check failed
        after = {}
    lines, ok = [], 0
    want = "on" if d.on else "off"
    for s, err in zip(targets, errs):
        lab = _cam_label(s, _cam_of(s, states), areas)
        now = (after.get(s["entity_id"]) or {}).get("state")
        if err:
            lines.append(f"- {lab}: {err}, NON cambiata")
        elif now == want:
            ok += 1
            lines.append(f"- {lab}: {_what(d.on)} (verificato)")
        elif now in ("unavailable", "unknown", None):
            lines.append(f"- {lab}: comando inviato, ma non raggiungibile per la verifica")
        else:
            lines.append(f"- {lab}: comando inviato, ma lo stato letto è ancora «{now}»")
    for e in d.switches:
        if e not in {s["entity_id"] for s in targets}:
            lines.append(f"- {e}: non più disponibile, NON cambiata")
    log.info("camera_privacy: user=%s privacy=%s %s", d.user, want,
             ", ".join(f"{s['entity_id']}={err or (after.get(s['entity_id']) or {}).get('state')}"
                       for s, err in zip(targets, errs)))
    report(results=ok, err=None if ok == len(d.switches) else "camera_privacy.partial")
    return (f"Done, {ok} of {len(d.switches)} cameras verified:\n" + "\n".join(lines)
            + "\nTell the user which cameras changed and which did not, in a few words.")


register(ServerTool(
    "camera_privacy",
    "Switch the home cameras' privacy mode (asks the user to confirm first). state 'on' = privacy "
    "on: camera off, not recording, not notifying, saves battery (e.g. «sono a casa», «metti le "
    "telecamere in privacy», «disattiva le telecamere»). state 'off' = privacy off: camera active, "
    "recording and notifying (e.g. «esco, attiva tutte le telecamere»). cameras: 'all' (default) or "
    "room/camera names. Two steps: the first call returns a draft; only after the user's yes call "
    "again with confirm_id. Sirens, locks and the alarm are NOT controllable.",
    {"type": "object", "properties": {
        "state": {"type": "string", "enum": ["on", "off"],
                  "description": "privacy mode: on = cameras off; off = cameras active and recording"},
        "cameras": {"type": "string",
                    "description": "'all' (default) or comma-separated room/camera names"},
        "confirm_id": {"type": "string", "description": "only after the user's yes, from the draft"}}},
    _camera_privacy, source="home-assistant", feature="home",
    # offered to the home's owners only (HOME_OWNERS, `all` tokens): the owner's
    # decision, and the restricted perimeter would refuse it anyway
    allow=full_home, ability="camera privacy mode on/off", idempotency="natural"))
