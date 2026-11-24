"""Notifiche verso una persona: UnifiedPush e/o WhatsApp (P9, §4.4).

Un solo punto d'uscita per tutto cio' che il server manda di sua iniziativa
(job, push degli script, lavori in background, allarmi):

    res = await notify("alice", {"title": "...", "body": "...", "category": "job"})
    res.delivered  # True solo se ALMENO un canale ha consegnato

Regole (dalle lezioni della casa, P9 §3):
- **ogni consegna ha un esito esplicito** (`DeliveryResult`), con il dettaglio
  per canale; nessun canale riuscito = errore loggato e CONTATO
  (`STATS["failed"]`), mai un 200 silenzioso;
- il canale si sceglie per **categoria** (`briefing`, `reminder`, `alert`,
  `message`, `job`) secondo le preferenze dell'utente, salvate sul server e
  modificabili dall'app (`GET/PUT /v1/app/notify/prefs`);
- se il canale scelto non consegna (es. WhatsApp giu': e' gia' successo per
  settimane senza che nessuno lo vedesse) si **ripiega** sull'altro, e il
  ripiego e' scritto nell'esito (`fallback_used`);
- **ogni notifica e' archiviata** (`inbox.py`, sezione «Notifiche» dell'app)
  con il testo completo e l'esito, ANCHE se nessun canale l'ha consegnata:
  niente va perso. `source` dice chi l'ha mandata (job, rotta, lavoro...).

**Quale app** (2026-10-08): Second Brain, ERI Chat, ERI Note ed ERI Task hanno ognuna
il suo endpoint UnifiedPush. `notify(..., app=)` sceglie l'app; senza, la si
deduce dall'origine (`target_app`): una conversazione (`brain://chat/...`) o una
sessione Code (`brain://code/...`) vanno a ERI Chat, `brain://tasks...` a ERI
Task (2026-10-13), tutto il resto
(assistente/voce, allarmi, sistema, approvazioni delle azioni sul server) a
Second Brain. Se l'app scelta non ha registrazioni si ripiega su Second Brain
(`push.send_push`).

WhatsApp passa da un'interfaccia (`WhatsAppSender`): l'implementazione vera e'
il client del sidecar `wa-bridge` (ramo dei canali), che la registra con
`set_whatsapp_sender()`. Finche' non c'e', il `_NullWhatsApp` risponde «non
disponibile» e si ripiega su UnifiedPush.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import apns, inbox, push, webpush
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.notify")

# `approval` (2026-10-07): richieste di approvazione delle azioni sul server
# (approvals.py) e il loro esito. Sempre push: i tasti Approva/Nega esistono
# solo nell'app, e i dati della richiesta non vanno su WhatsApp.
CATEGORIES = ("briefing", "reminder", "alert", "message", "job", "approval")
CHANNELS = ("push", "whatsapp", "both")
PRIORITY_HINTS = ("info", "warning", "critical")
_NTFY_PRIORITY = {"1": "info", "2": "info", "3": "info", "4": "warning", "5": "critical",
                  "min": "info", "low": "info", "default": "info", "high": "warning",
                  "urgent": "critical", "max": "critical"}
# Default per categoria. Push ovunque: WhatsApp oggi e' giu', e per un allarme
# conta che arrivi (P9 §4.4: «ntfy/UnifiedPush prima»). Gli allarmi vanno su
# entrambi i canali quando WhatsApp torna, per ridondanza.
DEFAULTS: Dict[str, str] = {"briefing": "push", "reminder": "push", "alert": "both",
                            "message": "push", "job": "push", "approval": "push"}
# Categoria -> `type` del payload UnifiedPush (SPEC 4.A.1: decide il canale
# Android e quindi suono/importanza sul telefono).
PUSH_TYPE: Dict[str, str] = {"briefing": "briefing", "reminder": "reminder", "alert": "system",
                             "message": "assist", "job": "system", "approval": "approval"}


# Notification sources that belong to ERI Chat whatever their link.
CHAT_SOURCES = ("chat_turn", "eri-code")


def target_app(payload: Dict[str, Any], source: Optional[str] = None) -> str:
    """The app a notification belongs to, from its origin (see module doc)."""
    explicit = payload.get("app")
    if explicit:
        return push.norm_app(str(explicit))
    link = str(payload.get("deep_link") or "")
    if link.startswith(("brain://chat/", "brain://code/")):
        return "chat"
    if (source or "").split(":")[0] in CHAT_SOURCES:
        return "chat"
    if link.startswith("brain://notes"):
        return "notes"
    if link.startswith("brain://tasks"):
        return "tasks"
    return push.DEFAULT_APP


# ── WhatsApp (interfaccia) ──────────────────────────────────────────────────

@runtime_checkable
class WhatsAppSender(Protocol):
    """Contratto per il client del sidecar WhatsApp (ramo `feat/p9-canali`).

    `send_text` NON solleva: restituisce `{"ok": bool, "error"?: str, ...}`.
    `available` dice se il bridge e' collegato e se l'utente ha un numero
    associato (mappa identita' dei canali)."""

    async def available(self, user_id: str) -> bool: ...

    async def send_text(self, user_id: str, text: str) -> Dict[str, Any]: ...


class _NullWhatsApp:
    async def available(self, user_id: str) -> bool:
        return False

    async def send_text(self, user_id: str, text: str) -> Dict[str, Any]:
        return {"ok": False, "error": "whatsapp not available"}


_WA: WhatsAppSender = _NullWhatsApp()


def set_whatsapp_sender(sender: Optional[WhatsAppSender]) -> None:
    """Il sidecar registra qui il proprio client (None = torna al no-op)."""
    global _WA
    _WA = sender or _NullWhatsApp()


def whatsapp_sender() -> WhatsAppSender:
    return _WA


# ── preferenze (file JSON in /data) ─────────────────────────────────────────

def _prefs_path() -> str:
    return os.getenv("NOTIFY_PREFS_STORE", "/data/notify_prefs.json")


def default_briefing_time() -> str:
    t = os.getenv("BRIEFING_TIME", "08:30").strip()
    return t if _valid_hhmm(t) else "08:30"


def _valid_hhmm(t: str) -> bool:
    try:
        h, m = t.split(":")
        return len(h) == 2 and len(m) == 2 and 0 <= int(h) < 24 and 0 <= int(m) < 60
    except (ValueError, AttributeError):
        return False


_PREFS_LOCK = asyncio.Lock()


def _load_all() -> Dict[str, Any]:
    try:
        with open(_prefs_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.exception("preferenze notifiche illeggibili: %s", _prefs_path())
        return {}


def _save_all(data: Dict[str, Any]) -> None:
    path = _prefs_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def user_prefs(user_id: str) -> Dict[str, Any]:
    """Preferenze EFFETTIVE (default + scelte dell'utente)."""
    raw = ((_load_all().get("users") or {}).get(user_id) or {})
    cats = dict(DEFAULTS)
    for k, v in (raw.get("categories") or {}).items():
        if k in CATEGORIES and v in CHANNELS:
            cats[k] = v
    bt = raw.get("briefing_time")
    return {"categories": cats,
            "briefing_time": bt if isinstance(bt, str) and _valid_hhmm(bt) else default_briefing_time(),
            "briefing_enabled": raw.get("briefing_enabled"),   # None = default del server
            "explicit": sorted((raw.get("categories") or {}).keys())}


def users_with_prefs() -> List[str]:
    return sorted((_load_all().get("users") or {}).keys())


async def set_user_prefs(user_id: str, categories: Optional[Dict[str, str]] = None,
                         briefing_time: Optional[str] = None,
                         briefing_enabled: Optional[bool] = None) -> Dict[str, Any]:
    for k, v in (categories or {}).items():
        if k not in CATEGORIES:
            raise ApiError(422, "notify.category", f"unknown category '{k}' (use {', '.join(CATEGORIES)})")
        if v not in CHANNELS:
            raise ApiError(422, "notify.channel", f"unknown channel '{v}' (use {', '.join(CHANNELS)})")
    if briefing_time is not None and not _valid_hhmm(briefing_time):
        raise ApiError(422, "notify.briefing_time", "briefing_time must be HH:MM")
    async with _PREFS_LOCK:
        data = _load_all()
        users = data.setdefault("users", {})
        cur = users.setdefault(user_id, {})
        if categories:
            cur.setdefault("categories", {}).update(categories)
        if briefing_time is not None:
            cur["briefing_time"] = briefing_time
        if briefing_enabled is not None:
            cur["briefing_enabled"] = bool(briefing_enabled)
        cur["updated"] = time.time()
        data["version"] = 1
        _save_all(data)
    return user_prefs(user_id)


def user_section(user_id: str, name: str) -> Dict[str, Any]:
    """A named block of a user's preferences kept in the same file (e.g. the
    morning brief's sections, `agenda/prefs.py`). {} when absent."""
    raw = ((_load_all().get("users") or {}).get(user_id) or {})
    v = raw.get(name)
    return dict(v) if isinstance(v, dict) else {}


async def set_user_section(user_id: str, name: str, fields: Dict[str, Any]) -> Dict[str, Any]:
    """Merge `fields` into the named block (same lock and atomic write as the
    channel preferences)."""
    async with _PREFS_LOCK:
        data = _load_all()
        cur = data.setdefault("users", {}).setdefault(user_id, {})
        sec = cur.get(name) if isinstance(cur.get(name), dict) else {}
        sec.update(fields)
        cur[name] = sec
        cur["updated"] = time.time()
        data["version"] = 1
        _save_all(data)
    return user_section(user_id, name)


# ── esito e contatori ───────────────────────────────────────────────────────

@dataclass
class DeliveryResult:
    user_id: str
    category: str
    requested: str                       # canale chiesto (o da preferenza)
    delivered: bool = False
    channels: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    fallback_used: bool = False
    error: Optional[str] = None
    notification_id: Optional[str] = None   # id nell'archivio (None = non archiviata)
    app: str = "brain"                      # app the push was meant for

    @property
    def delivered_count(self) -> int:
        return sum(1 for c in self.channels.values() if c.get("ok"))

    def as_dict(self) -> Dict[str, Any]:
        return {"user_id": self.user_id, "category": self.category,
                "requested": self.requested, "delivered": self.delivered,
                "delivered_count": self.delivered_count, "fallback_used": self.fallback_used,
                "channels": self.channels, "error": self.error,
                "notification_id": self.notification_id, "app": self.app}


STATS: Dict[str, Any] = {"ok": 0, "failed": 0, "last_ok": None, "last_failed": None,
                         "last_error": None, "per_channel": {}}


def _count(res: DeliveryResult) -> None:
    now = time.time()
    if res.delivered:
        STATS["ok"] += 1
        STATS["last_ok"] = now
    else:
        STATS["failed"] += 1
        STATS["last_failed"] = now
        STATS["last_error"] = res.error
    for ch, r in res.channels.items():
        pc = STATS["per_channel"].setdefault(ch, {"ok": 0, "failed": 0, "last_ok": None,
                                                  "last_error": None})
        if r.get("ok"):
            pc["ok"] += 1
            pc["last_ok"] = now
        else:
            pc["failed"] += 1
            pc["last_error"] = r.get("error")


def reset_stats() -> None:
    STATS.update({"ok": 0, "failed": 0, "last_ok": None, "last_failed": None,
                  "last_error": None, "per_channel": {}})


# ── invio ───────────────────────────────────────────────────────────────────

async def _send_push(user_id: str, payload: Dict[str, Any], app: str = "brain") -> Dict[str, Any]:
    try:
        r = await push.send_push(user_id, payload, app=app)
    except Exception as e:  # noqa: BLE001 — un canale non deve far cadere l'altro
        log.exception("push verso %s fallito", user_id)
        return {"ok": False, "error": type(e).__name__}
    if not r.get("results"):
        return {"ok": False, "error": "no push registration for this user", "sent": 0}
    out = {"ok": r.get("sent", 0) > 0, "sent": r.get("sent", 0), "failed": r.get("failed", 0),
           "app": r.get("app", app), "app_fallback": bool(r.get("app_fallback"))}
    if not out["ok"]:
        errs = [x.get("error") or f"HTTP {x.get('status')}" for x in r.get("results") or []]
        out["error"] = "; ".join(sorted({str(e) for e in errs}))[:200] or "push failed"
    return out


async def _send_webpush(user_id: str, clean: Dict[str, Any], category: str, source: str) -> Optional[Dict[str, Any]]:
    """Web Push (SPEC §434) next to UnifiedPush: None when it is off or the person
    has no browser subscribed. Generic payload only (webpush.py)."""
    try:
        return await webpush.send_to_user(
            user_id, category=category, source=source, deep_link=clean.get("deep_link"),
            notification_id=clean.get("notification_id"))
    except Exception as e:  # noqa: BLE001 — a channel must not take the other down
        log.exception("webpush verso %s fallito", user_id)
        return {"ok": False, "error": type(e).__name__, "sent": 0}


async def _send_apns(user_id: str, clean: Dict[str, Any], app: str, category: str, source: str) -> Optional[Dict[str, Any]]:
    """APNs for the iOS apps (SPEC §460) next to the other push channels: None when it
    is off or the person has no iPhone registered. Generic payload unless the person
    opted in to previews (apns.py)."""
    try:
        return await apns.send_to_user(user_id, clean, category=category, source=source, app=app)
    except Exception as e:  # noqa: BLE001 — a channel must not take the others down
        log.exception("apns verso %s fallito", user_id)
        return {"ok": False, "error": type(e).__name__, "sent": 0}


async def _push_channel(user_id: str, clean: Dict[str, Any], app: str, category: str, source: str) -> Dict[str, Any]:
    """The `push` channel: UnifiedPush (Android), Web Push (browsers) and APNs (iOS apps), whichever
    the person has. One of them delivering is enough; the detail of each extra channel is in
    `out["webpush"]` / `out["apns"]`."""
    out, wp, ap = await asyncio.gather(_send_push(user_id, clean, app), _send_webpush(user_id, clean, category, source),
                                       _send_apns(user_id, clean, app, category, source))
    for name, extra in (("webpush", wp), ("apns", ap)):
        if extra is None:
            continue
        out[name] = extra
        if extra.get("ok") and not out.get("ok"):
            out["unifiedpush_error"] = out.pop("error", None)
            out["ok"] = True
            out["sent"] = extra.get("sent", 0)
    return out


async def _send_whatsapp(user_id: str, text: str) -> Dict[str, Any]:
    wa = _WA
    try:
        if not await wa.available(user_id):
            return {"ok": False, "error": "whatsapp not available"}
        r = await wa.send_text(user_id, text)
    except Exception as e:  # noqa: BLE001
        log.exception("whatsapp verso %s fallito", user_id)
        return {"ok": False, "error": type(e).__name__}
    r = dict(r or {})
    r["ok"] = bool(r.get("ok"))
    if not r["ok"] and not r.get("error"):
        r["error"] = "whatsapp send failed"
    return r


def _wa_text(payload: Dict[str, Any]) -> str:
    title = (payload.get("title") or "").strip()
    body = (payload.get("body") or "").strip()
    if title and body and title not in ("ERI",):
        return f"*{title}*\n{body}"
    return body or title


def _clean_payload(payload: Dict[str, Any], category: str) -> Dict[str, Any]:
    title = str(payload.get("title") or "ERI").strip()[:120] or "ERI"
    body = str(payload.get("body") or "").strip()
    if len(body) > 1000:
        body = body[:999] + "…"
    out = {"type": payload.get("type") or PUSH_TYPE.get(category, "system"),
           "title": title, "body": body, "deep_link": payload.get("deep_link")}
    if payload.get("turn_id"):
        out["turn_id"] = str(payload["turn_id"])[:64]
    # Urgenza per il telefono: `warning`/`critical` vanno sul canale Android
    # degli allarmi (heads-up). Un allarme senza indicazione e' `warning`.
    hint = str(payload.get("priority_hint") or payload.get("priority") or "").strip().lower()
    hint = _NTFY_PRIORITY.get(hint, hint)      # mittenti in stile ntfy (4/5, high/urgent)
    if hint not in PRIORITY_HINTS:
        hint = "warning" if category == "alert" else ""
    if hint:
        out["priority_hint"] = hint
    # Dati strutturati di una richiesta di approvazione (tasti della
    # notifica). Vanno SOLO nel push: `_wa_text` usa titolo e corpo, e
    # l'archivio registra titolo, corpo e link.
    if isinstance(payload.get("approval"), dict):
        out["approval"] = payload["approval"]
    return out


def _full_body(payload: Dict[str, Any]) -> str:
    """Il corpo INTERO per l'archivio (il push lo taglia a 1000 caratteri)."""
    return str(payload.get("body") or "").strip()


def with_space(link: Optional[str], space: Optional[Dict[str, Any]]) -> Optional[str]:
    """`brain://chat/<id>` -> `brain://chat/<id>?space=ws_…` (SPEC §54.6): the
    app switches to the space (after checking the membership) before opening."""
    sid = str((space or {}).get("id") or "")
    if not link or not sid or not link.startswith("brain://") or "space=" in link:
        return link
    return f"{link}{'&' if '?' in link else '?'}space={sid}"


async def notify(user_id: str, payload: Dict[str, Any], channel: Optional[str] = None,
                 *, category: Optional[str] = None, source: Optional[str] = None,
                 app: Optional[str] = None,
                 space: Optional[Dict[str, Any]] = None,
                 notification_id: Optional[str] = None) -> DeliveryResult:
    """Consegna `payload` (`{title, body, deep_link?, turn_id?, type?, category?}`)
    a `user_id`.

    `channel`: `push` | `whatsapp` | `both`; None = preferenza dell'utente per
    la categoria. Con un solo canale, se fallisce si prova l'altro (ripiego).
    `source`: chi la manda (`job:briefing`, `push:<rotta>`, `delegate_task`...),
    scritto nell'archivio delle notifiche.
    `app`: `brain` | `chat` | `notes` | `tasks`; None = dedotta dall'origine (`target_app`).
    `space` (SPEC §54.6): `{id, name}` of the WORK space the notification
    belongs to — archived with it, carried by the push and its deep link,
    and never sent on WhatsApp (work stays off the personal channels).
    `notification_id`: nuovo tentativo di una notifica gia' archiviata (il
    briefing ritentato): si aggiorna quella, niente copia nell'archivio.
    Non solleva: l'esito e' sempre nel `DeliveryResult`."""
    cat = category or payload.get("category") or "job"
    if cat not in CATEGORIES:
        cat = "job"
    uid = (user_id or "").strip().lower()
    want = channel if channel in CHANNELS else user_prefs(uid)["categories"][cat]
    if space and space.get("id"):
        want = "push"                    # never WhatsApp for a work space
    res = DeliveryResult(user_id=uid, category=cat, requested=want,
                         app=push.norm_app(app) if app else target_app(payload, source))
    if not uid:
        res.error = "missing user_id"
        _count(res)
        log.error("notify senza user_id (categoria %s)", cat)
        return res
    clean = _clean_payload(payload, cat)
    sp = {"id": str(space["id"]), "name": str(space.get("name") or space["id"])[:80]} \
        if space and space.get("id") else None
    if sp is not None:
        clean["deep_link"] = with_space(clean.get("deep_link"), sp)
        clean["space"] = sp
    if not clean["body"] and clean["title"] == "ERI":
        res.error = "empty message"
        _count(res)
        log.error("notify a %s con messaggio vuoto (categoria %s)", uid, cat)
        return res
    text = _wa_text(clean)
    # Archivio PRIMA dei canali: se tutto fallisce (o il processo muore a meta')
    # la notifica resta comunque nell'app. L'id viaggia nel push, cosi' l'app
    # la segna come letta quando la si tocca.
    src = source or payload.get("source") or "server"
    res.notification_id = inbox.reopen(notification_id, uid) or inbox.record(
        uid, cat, clean["title"], _full_body(payload) or clean["body"],
        clean.get("deep_link"), str(src), space_id=sp["id"] if sp else None)
    if res.notification_id:
        clean["notification_id"] = res.notification_id

    async def run(ch: str) -> Dict[str, Any]:
        return await (_push_channel(uid, clean, res.app, cat, str(src)) if ch == "push"
                      else _send_whatsapp(uid, text))

    if want == "both":
        outs = await asyncio.gather(run("push"), run("whatsapp"))
        res.channels = {"push": outs[0], "whatsapp": outs[1]}
    else:
        first = want
        other = "whatsapp" if first == "push" else "push"
        res.channels[first] = await run(first)
        if not res.channels[first].get("ok") and sp is None:
            res.channels[other] = await run(other)
            res.fallback_used = True
    res.delivered = any(c.get("ok") for c in res.channels.values())
    if not res.delivered:
        res.error = "; ".join(f"{k}: {v.get('error')}" for k, v in res.channels.items())[:300]
        log.error("NOTIFICA NON CONSEGNATA a %s (categoria %s): %s", uid, cat, res.error)
    elif res.fallback_used:
        log.warning("notifica a %s consegnata col ripiego (%s fallito: %s)", uid, want,
                    res.channels.get(want, {}).get("error"))
    inbox.set_delivery(res.notification_id, res.delivered, res.channels, res.error)
    _count(res)
    return res


# Errori dei canali -> cosa fare, in una riga per l'avviso di ntfy (il dettaglio
# tecnico resta nel log e nell'archivio).
_WHY = (("revoked token", "token del dispositivo revocato, riapri l'app per registrarla di nuovo"),
        ("no push registration", "nessun dispositivo registrato, apri l'app"),
        ("endpoint gone", "registrazione scaduta, riapri l'app"),
        ("ntfy rejected", "ntfy rifiuta le credenziali del server (NTFY_PUSH_TOKEN)"),
        ("whatsapp not available", "non collegato (wa-bridge o numero dell'utente)"),
        ("no whatsapp identity", "nessun numero per questo utente"))


def explain(res: DeliveryResult) -> str:
    """Perche' una notifica non e' arrivata, in breve: «push: token ...; whatsapp: ...»."""
    out = []
    for ch, r in res.channels.items():
        err = str(r.get("error") or "")
        why = next((w for k, w in _WHY if k in err), err[:80] or "non consegnato")
        out.append(f"{ch}: {why}")
    return "; ".join(out) or (res.error or "nessun canale")


# ── API dell'app ────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/app/notify")


class PrefsIn(BaseModel):
    categories: Optional[Dict[str, str]] = None
    briefing_time: Optional[str] = Field(None, max_length=5)
    briefing_enabled: Optional[bool] = None


async def _prefs_view(uid: str) -> Dict[str, Any]:
    p = user_prefs(uid)
    try:
        wa = await _WA.available(uid)
    except Exception:  # noqa: BLE001
        wa = False
    st = push.store()
    async with st.lock:
        mine = [r for r in st.load() if r.get("user_id") == uid]
    stale = sum(1 for r in mine if r.get("stale"))
    devices = len(mine) - stale
    web_devices = webpush.device_count(uid)
    ios_devices = apns.device_count(uid)
    per_app: Dict[str, int] = {}
    for r in mine:
        if not r.get("stale"):
            per_app[push.app_of(r)] = per_app.get(push.app_of(r), 0) + 1
    return {"user_id": uid, "categories": p["categories"], "defaults": DEFAULTS,
            "briefing_time": p["briefing_time"], "briefing_enabled": p["briefing_enabled"],
            "available": {"push": devices > 0 or web_devices > 0 or ios_devices > 0, "whatsapp": bool(wa)},
            "push_devices": devices, "webpush_devices": web_devices, "apns_devices": ios_devices, "push_stale_devices": stale, "push_apps": per_app,
            "channels": list(CHANNELS),
            "category_names": list(CATEGORIES)}


@router.get("/prefs")
async def get_prefs(p: Principal = Depends(require_principal)):
    return await _prefs_view(p.user_id)


@router.put("/prefs")
async def put_prefs(req: PrefsIn, p: Principal = Depends(require_principal)):
    await set_user_prefs(p.user_id, req.categories, req.briefing_time, req.briefing_enabled)
    return await _prefs_view(p.user_id)
