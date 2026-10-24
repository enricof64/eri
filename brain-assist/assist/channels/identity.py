"""Modello identita'/ruoli dei canali (P9, decisioni del proprietario del 06/10).

| Chi scrive                 | Ruolo          | Scope Brain          | Strumenti                          |
|----------------------------|----------------|----------------------|------------------------------------|
| Alice (DM)                | `owner`        | alice + family      | tutti                              |
| Bob (DM)                | `partner`      | bob + family      | tutti i suoi (gli scope li filtrano); casa nel perimetro partner, niente camera_look (SPEC §31) |
| gruppo Alice + Bob     | `couple_group` | solo family          | casa (+telecamere), task, calendario, web, meteo, posizione (col consenso) |
| chiunque altro / gruppi    | `secretary`    | NESSUNO              | leave_message (+ check_availability)|
| contatto fidato (DM)       | `secretary`    | NESSUNO              | come sopra: la fiducia alza solo i limiti e da' il nome |

Configurazione: un file JSON su volume (`CHANNELS_CONFIG`, default
`/data/channels.json`), MAI segreti dentro: i token `sbmcp_*` stanno in
variabili d'ambiente e il file ne contiene solo il NOME (`token_env`).
Esempio commentato in docs/brain-assist/SPEC.md §8.2.

Contatti fidati (2026-10-22): `secretary.trusted` nel file + l'archivio che
il proprietario gestisce con lo strumento `whatsapp_trust` (`WA_TRUSTED_STORE`,
default `/data/wa-trusted.json`). Restano segretari: stessi strumenti, zero
Brain; cambiano solo i limiti e il nome (quello configurato, non il push_name
che chiunque puo' scegliere). La lista nera vince sulla fiducia.

Difese (fail-closed):
- ogni identita' usa il SUO token, verificato da mem0-api come l'app;
- il token deve essere coerente col ruolo (`check_role_scope`): un token di
  Bob che per errore includesse `alice`, o un token del gruppo con un
  utente umano, viene rifiutato e il messaggio non riceve risposta;
- il segretario non ha token: un Principal sintetico senza scope, quindi
  qualunque strumento del Brain gli risponderebbe `scope.denied` anche se
  per sbaglio gli venisse offerto (e non gli viene offerto).
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Tuple

from .. import brain
from .. import owner as _owner
from ..auth import Principal, verify_token
from ..errors import ApiError

log = logging.getLogger("brain-assist.channels")

ROLES = ("owner", "partner", "couple_group", "secretary")

# Strumenti per ruolo. None = tutti gli strumenti canonici (come l'app).
# Le tuple sono fisse: il prefisso del prompt (strumenti + sistema) resta
# identico per ruolo e quindi in cache.
COUPLE_TOOLS: Tuple[str, ...] = ("ask_brain", "remember", "task_list", "task_add", "calendar_list",
                                 "home_state", "home_control", "weather", "web_search", "read_url",
                                 "camera_look",
                                 # posizione: solo con il consenso della persona cercata
                                 "location")
SECRETARY_TOOLS: Tuple[str, ...] = ("leave_message",)
SECRETARY_TOOLS_AVAIL: Tuple[str, ...] = ("leave_message", "check_availability")


@dataclass(frozen=True)
class Profile:
    role: str
    tools: Optional[Tuple[str, ...]]
    variant: str


def profile_for(role: str, share_availability: bool = False) -> Profile:
    if role in ("owner", "partner"):
        return Profile(role, None, "assistant")
    if role == "couple_group":
        return Profile(role, COUPLE_TOOLS, "couple")
    if role == "secretary":
        if share_availability:
            return Profile(role, SECRETARY_TOOLS_AVAIL, "secretary+availability")
        return Profile(role, SECRETARY_TOOLS, "secretary")
    raise ValueError(f"ruolo sconosciuto: {role}")


# ── configurazione ──────────────────────────────────────────────────────────

def norm_id(x: str) -> str:
    """'+33 6 00 00 00 01' -> '33600000001@s.whatsapp.net'; '123:4@lid' -> '123@lid'."""
    x = (x or "").strip().lower()
    if not x:
        return ""
    if "@" not in x:
        digits = re.sub(r"\D", "", x)
        return f"{digits}@s.whatsapp.net" if digits else ""
    user, server = x.split("@", 1)
    user = user.split(":", 1)[0]
    if server == "c.us":
        server = "s.whatsapp.net"
    return f"{user}@{server}"


@dataclass
class Identity:
    name: str
    role: str
    ids: List[str]
    token_env: str
    # Utente del Brain a cui consegnare le notifiche su questo numero
    # (notify(user_id, ..., "whatsapp")). Default: l'owner per `owner`,
    # nessuno per `partner` se non indicato.
    user_id: str = ""


@dataclass
class GroupConf:
    jid: str
    role: str
    token_env: str
    reply: str = "mention"          # always | mention
    name: str = ""


@dataclass
class TrustedContact:
    name: str
    ids: List[str]


@dataclass
class SecretaryConf:
    enabled: bool = True
    share_availability: bool = False
    rate_per_hour: int = 20
    rate_per_day: int = 60
    blocklist: List[str] = field(default_factory=list)
    groups: str = "mention"          # mention | ignore
    # Contatti fidati dal file (quelli aggiunti a voce stanno nell'archivio,
    # vedi `trusted_store_path`): limiti piu' alti, stesso ruolo.
    trusted: List[TrustedContact] = field(default_factory=list)
    trusted_rate_per_hour: int = 60
    trusted_rate_per_day: int = 200


@dataclass
class WhatsAppConf:
    enabled: bool = False
    bridge_url: str = "http://wa-bridge:3000"
    bridge_token_env: str = "WA_BRIDGE_TOKEN"
    session_ttl_s: float = 6 * 3600
    voice_reply: bool = True
    stt_language: str = "it"
    # Parole che valgono come menzione nei gruppi in modalita' `mention`
    # (oltre alla @menzione vera e alla risposta a un messaggio di ERI).
    # Vuoto per default: "eri" in italiano e' anche il verbo ("tu eri").
    mention_names: List[str] = field(default_factory=list)
    identities: List[Identity] = field(default_factory=list)
    groups: List[GroupConf] = field(default_factory=list)
    secretary: SecretaryConf = field(default_factory=SecretaryConf)
    health_interval_s: float = 60.0


@dataclass
class ChannelsConf:
    owner_user_id: str = field(default_factory=lambda: _owner.user_id())
    owner_name: str = field(default_factory=lambda: _owner.name())
    whatsapp: WhatsAppConf = field(default_factory=WhatsAppConf)


def parse(raw: Dict[str, Any]) -> ChannelsConf:
    """Valida la configurazione. Un errore qui e' fatale per il canale (non
    per brain-assist): meglio un canale spento e un log che un ruolo sbagliato."""
    wa = dict(raw.get("whatsapp") or {})
    ids = []
    for i in wa.get("identities") or []:
        role = i.get("role")
        if role not in ("owner", "partner"):
            raise ValueError(f"identita' {i.get('name')!r}: ruolo {role!r} non ammesso (owner|partner)")
        if not i.get("token_env"):
            raise ValueError(f"identita' {i.get('name')!r}: manca token_env")
        ids.append(Identity(name=i.get("name") or role, role=role, token_env=i["token_env"],
                            ids=[n for n in (norm_id(x) for x in i.get("ids") or []) if n],
                            user_id=str(i.get("user_id") or "").strip().lower()))
    groups = []
    for g in wa.get("groups") or []:
        if g.get("role") != "couple_group":
            raise ValueError(f"gruppo {g.get('jid')!r}: ruolo {g.get('role')!r} non ammesso (couple_group)")
        reply = g.get("reply", "mention")
        if reply not in ("always", "mention"):
            raise ValueError(f"gruppo {g.get('jid')!r}: reply deve essere always|mention")
        if not g.get("token_env") or not g.get("jid"):
            raise ValueError("gruppo: servono jid e token_env")
        groups.append(GroupConf(jid=norm_id(g["jid"]), role="couple_group", token_env=g["token_env"],
                                reply=reply, name=g.get("name") or ""))
    sec = dict(wa.get("secretary") or {})
    trusted = []
    for t in sec.get("trusted") or []:
        if not isinstance(t, dict) or not str(t.get("name") or "").strip():
            raise ValueError("secretary.trusted: ogni contatto vuole name e ids")
        tids = [n for n in (norm_id(str(x)) for x in t.get("ids") or []) if n]
        if not tids:
            raise ValueError(f"contatto fidato {t.get('name')!r}: nessun id valido")
        trusted.append(TrustedContact(name=str(t["name"]).strip()[:60], ids=tids))
    sconf = SecretaryConf(
        enabled=bool(sec.get("enabled", True)),
        share_availability=bool(sec.get("share_availability", False)),
        rate_per_hour=int(sec.get("rate_per_hour", 20)), rate_per_day=int(sec.get("rate_per_day", 60)),
        blocklist=[n for n in (norm_id(x) for x in sec.get("blocklist") or []) if n],
        groups=sec.get("groups", "mention"), trusted=trusted,
        trusted_rate_per_hour=int(sec.get("trusted_rate_per_hour", 60)),
        trusted_rate_per_day=int(sec.get("trusted_rate_per_day", 200)))
    if sconf.groups not in ("mention", "ignore"):
        raise ValueError("secretary.groups deve essere mention|ignore")
    w = WhatsAppConf(
        enabled=bool(wa.get("enabled", False)),
        bridge_url=(wa.get("bridge_url") or "http://wa-bridge:3000").rstrip("/"),
        bridge_token_env=wa.get("bridge_token_env") or "WA_BRIDGE_TOKEN",
        session_ttl_s=float(wa.get("session_ttl_s", 6 * 3600)),
        voice_reply=bool(wa.get("voice_reply", True)),
        stt_language=wa.get("stt_language") or "it",
        mention_names=[str(x).lower() for x in wa.get("mention_names") or [] if str(x).strip()],
        identities=ids, groups=groups, secretary=sconf,
        health_interval_s=float(wa.get("health_interval_s", 60)))
    seen: Dict[str, str] = {}
    for i in ids:
        for n in i.ids:
            if n in seen:
                raise ValueError(f"id {n} assegnato due volte ({seen[n]}, {i.name})")
            seen[n] = i.name
    for t in trusted:
        for n in t.ids:
            if n in seen:
                raise ValueError(f"id {n} sia identita' ({seen[n]}) sia contatto fidato ({t.name})")
    owner = (raw.get("owner_user_id") or _owner.user_id()).lower()
    for i in ids:
        if i.role == "owner" and not i.user_id:
            i.user_id = owner
    return ChannelsConf(owner_user_id=owner,
                        owner_name=raw.get("owner_name") or _owner.name(), whatsapp=w)


_conf: Optional[ChannelsConf] = None


def config() -> ChannelsConf:
    """Configurazione corrente (file letto una volta; `reset()` nei test)."""
    global _conf
    if _conf is None:
        path = os.environ.get("CHANNELS_CONFIG", "/data/channels.json")
        try:
            with open(path, encoding="utf-8") as f:
                _conf = parse(json.load(f))
        except FileNotFoundError:
            log.info("canali: %s assente, WhatsApp spento", path)
            _conf = ChannelsConf()
        except (ValueError, TypeError) as e:
            log.error("canali: configurazione %s non valida, WhatsApp spento: %s", path, e)
            _conf = ChannelsConf()
    return _conf


def set_config(c: Optional[ChannelsConf]) -> None:
    global _conf
    _conf = c


# ── contatti fidati aggiunti dal proprietario (archivio) ────────────────────

def trusted_store_path() -> str:
    return os.environ.get("WA_TRUSTED_STORE", "/data/wa-trusted.json")


def load_trusted_store() -> List[Dict[str, Any]]:
    """`[{name, id, added_at}]`; file assente o rovinato = nessuno (e un log)."""
    try:
        with open(trusted_store_path(), encoding="utf-8") as f:
            rows = json.load(f)
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as e:
        log.error("canali: archivio dei contatti fidati illeggibile: %s", type(e).__name__)
        return []
    return [r for r in rows if isinstance(r, dict) and r.get("id")] if isinstance(rows, list) else []


def save_trusted_store(rows: List[Dict[str, Any]]) -> None:
    """Scrittura atomica: file temporaneo nella stessa directory + rename."""
    path = trusted_store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def trusted_name(conf: WhatsAppConf, ids: List[str]) -> Optional[str]:
    """Nome del contatto fidato (file ∪ archivio) che ha uno di questi id."""
    for t in conf.secretary.trusted:
        if any(x in t.ids for x in ids):
            return t.name
    for r in load_trusted_store():
        if r["id"] in ids:
            return str(r.get("name") or "").strip() or "contatto fidato"
    return None


# ── decisione per messaggio ─────────────────────────────────────────────────

@dataclass
class Decision:
    action: str                      # reply | ignore
    reason: str = ""                 # perche' ignorato, o come e' stato riconosciuto
    role: str = ""
    name: str = ""                   # nome di chi scrive (configurato o dichiarato)
    token_env: str = ""
    session_key: str = ""
    sender_identity: Optional[Identity] = None
    trusted: bool = False            # segretario con i limiti dei contatti fidati


def _match_identity(conf: WhatsAppConf, ids: List[str]) -> Optional[Identity]:
    for i in conf.identities:
        if any(x in i.ids for x in ids):
            return i
    return None


def mentions(conf: WhatsAppConf, msg: Dict[str, Any]) -> bool:
    if msg.get("mentions_me") or msg.get("reply_to_me"):
        return True
    text = (msg.get("text") or "").lower()
    return any(re.search(r"(?<![\w@])@?" + re.escape(n) + r"(?!\w)", text) for n in conf.mention_names)


def resolve(conf: ChannelsConf, msg: Dict[str, Any]) -> Decision:
    w = conf.whatsapp
    chat = norm_id(msg.get("chat", ""))
    sender_ids = [n for n in (norm_id(msg.get("sender", "")), norm_id(msg.get("sender_alt", ""))) if n]
    if any(x in w.secretary.blocklist for x in sender_ids + [chat]):
        return Decision("ignore", "blocked")
    who = _match_identity(w, sender_ids)
    if msg.get("is_group"):
        g = next((g for g in w.groups if g.jid == chat), None)
        if g is not None and who is not None:
            if g.reply == "mention" and not mentions(w, msg):
                return Decision("ignore", "group_not_mentioned")
            return Decision("reply", "couple_group", "couple_group", name=who.name,
                            token_env=g.token_env, session_key=f"g|{chat}", sender_identity=who)
        # Il gruppo di coppia concede i suoi strumenti a CHI SCRIVE, non al
        # gruppo (harness review 2026-10-13 §4.3): chi e' stato aggiunto al
        # gruppo ma non e' fra le identita' configurate e' un estraneo, come in
        # un gruppo non configurato. Gruppo non configurato: anche se scrive
        # il proprietario, qui ci sono terzi. Mai i suoi dati in un gruppo di
        # estranei: segretario.
        if not w.secretary.enabled or w.secretary.groups == "ignore":
            return Decision("ignore", "group_member_unknown" if g is not None else "group_unknown")
        if not mentions(w, msg):
            return Decision("ignore", "group_not_mentioned")
        return Decision("reply", "group_secretary", "secretary", name=msg.get("push_name") or "",
                        session_key=f"gs|{chat}|{sender_ids[0] if sender_ids else ''}")
    if who is not None:
        return Decision("reply", "identity", who.role, name=who.name, token_env=who.token_env,
                        session_key=f"dm|{who.role}|{chat}", sender_identity=who)
    if not w.secretary.enabled:
        return Decision("ignore", "unknown_sender")
    # Nei gruppi niente fiducia: solo DM (sopra si e' gia' usciti).
    tname = trusted_name(w, sender_ids)
    if tname is not None:
        return Decision("reply", "secretary_trusted", "secretary", name=tname,
                        session_key=f"s|{chat}", trusted=True)
    return Decision("reply", "secretary", "secretary", name=msg.get("push_name") or "",
                    session_key=f"s|{chat}")


# ── principal per ruolo ─────────────────────────────────────────────────────

async def check_role_scope(role: str, p: Principal, owner: str) -> None:
    """Il token deve corrispondere al ruolo. Errore = configurazione sbagliata
    e il messaggio NON riceve risposta (fail-closed)."""
    if role == "owner":
        if p.user_id != owner:
            raise ApiError(403, "channel.role_mismatch", f"token per owner con utente {p.user_id}")
        return
    if p.unrestricted:
        raise ApiError(403, "channel.role_mismatch", f"token senza restrizioni per il ruolo {role}")
    if role == "partner":
        if owner in p.scopes:
            raise ApiError(403, "channel.role_mismatch", "il token del partner include l'owner")
        return
    if role == "couple_group":
        reg = await brain.registry()
        kinds = {u: d.get("kind", "human") for u, d in reg.get("users", {}).items()}
        humans = [u for u in p.scopes if kinds.get(u, "human") == "human"]
        if humans:
            raise ApiError(403, "channel.role_mismatch",
                           f"il token del gruppo include utenti personali: {', '.join(humans)}")
        return
    raise ApiError(403, "channel.role_mismatch", f"ruolo {role} senza token")


def secretary_principal(conf: ChannelsConf) -> Principal:
    # Nessuno scope: ensure() nega qualunque user_id.
    return Principal(user_id="secretary", scopes=(), token_name="channel:secretary",
                     declared_scope="", unrestricted=False, display_name=conf.owner_name)


async def principal_for(conf: ChannelsConf, dec: Decision) -> Principal:
    if dec.role == "secretary":
        return secretary_principal(conf)
    tok = os.environ.get(dec.token_env, "").strip()
    if not tok:
        raise ApiError(503, "channel.no_token", f"variabile {dec.token_env} vuota")
    p = await verify_token(tok)
    await check_role_scope(dec.role, p, conf.owner_user_id)
    return p


# ── limiti per mittente ─────────────────────────────────────────────────────

class RateLimiter:
    """Finestra scorrevole per mittente: `ok`, `limited_first` (il primo
    messaggio oltre il limite: si risponde una volta con un avviso) o
    `limited` (silenzio)."""

    def __init__(self, per_hour: int, per_day: int):
        self.per_hour, self.per_day = per_hour, per_day
        self.hits: Dict[str, Deque[float]] = defaultdict(deque)
        self.warned: Dict[str, float] = {}

    def check(self, key: str, now: Optional[float] = None) -> str:
        now = now or time.time()
        q = self.hits[key]
        while q and now - q[0] > 86400:
            q.popleft()
        last_hour = sum(1 for t in q if now - t <= 3600)
        if last_hour >= self.per_hour or len(q) >= self.per_day:
            if now - self.warned.get(key, 0) > 3600:
                self.warned[key] = now
                return "limited_first"
            return "limited"
        q.append(now)
        return "ok"
