# SPDX-License-Identifier: MPL-2.0
"""Identity/roles model of the channels (P9, owner's decisions of 06/10).

| Who writes                 | Role           | Brain scope          | Tools                              |
|----------------------------|----------------|----------------------|------------------------------------|
| Alice (DM)                | `owner`        | alice + family      | all                              |
| Bob (DM)                | `partner`      | bob + family      | all of his (the scopes filter them); home within the partner perimeter, no camera_look (SPEC §31) |
| Alice + Bob group     | `couple_group` | family only          | home (+cameras), task, calendar, web, weather, location (with consent) |
| anyone else / groups    | `secretary`    | NONE              | leave_message (+ check_availability)|
| trusted contact (DM)       | `secretary`    | NONE              | as above: trust only raises the limits and gives the name |

Configuration: a JSON file on a volume (`CHANNELS_CONFIG`, default
`/data/channels.json`), NEVER secrets inside: the `sbmcp_*` tokens live in
environment variables and the file contains only their NAME (`token_env`).
Commented example in docs/brain-assist/SPEC.md §8.2.

Trusted contacts (2026-10-22): `secretary.trusted` in the file + the store that
the owner manages with the `whatsapp_trust` tool (`WA_TRUSTED_STORE`,
default `/data/wa-trusted.json`). They remain secretaries: same tools, zero
Brain; only the limits and the name change (the configured one, not the push_name
that anyone can choose). The blacklist wins over trust.

Defenses (fail-closed):
- every identity uses ITS token, verified by eri-brain-api like the app;
- the token must be consistent with the role (`check_role_scope`): a token of
  Bob that by mistake included `alice`, or a group token with a human
  user, is rejected and the message gets no reply;
- the secretary has no token: a synthetic Principal without scope, so
  any Brain tool would answer `scope.denied` even if
  it were offered by mistake (and it is not offered).
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from collections import OrderedDict, defaultdict, deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, List, Optional, Tuple

from .. import brain
from .. import owner as _owner
from ..auth import Principal, verify_token
from ..errors import ApiError
from ..lang import default_lang

log = logging.getLogger("brain-assist.channels")

ROLES = ("owner", "partner", "couple_group", "secretary")

# Tools per role. None = all canonical tools (like the app).
# The tuples are fixed: the prompt prefix (tools + system) stays
# identical per role and therefore cached.
COUPLE_TOOLS: Tuple[str, ...] = ("ask_brain", "remember", "task_list", "task_add", "calendar_list",
                                 "home_state", "home_control", "weather", "web_search", "read_url",
                                 "camera_look",
                                 # location: only with the consent of the person being looked for
                                 "location")
SECRETARY_TOOLS: Tuple[str, ...] = ("leave_message",)
SECRETARY_TOOLS_AVAIL: Tuple[str, ...] = ("leave_message", "check_availability")


@dataclass(frozen=True)
class Profile:
    role: str
    tools: Optional[Tuple[str, ...]]
    variant: str


def profile_for(role: str, share_availability: bool = False, personal: bool = False) -> Profile:
    if role in ("owner", "partner"):
        return Profile(role, None, "assistant")
    if role == "couple_group":
        return Profile(role, COUPLE_TOOLS, "couple_personal" if personal else "couple")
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
    # Brain user to deliver notifications to on this number
    # (notify(user_id, ..., "whatsapp")). Default: the owner for `owner`,
    # nobody for `partner` if not specified.
    user_id: str = ""


@dataclass
class GroupConf:
    jid: str
    role: str
    token_env: str
    reply: str = "mention"          # always | mention
    name: str = ""
    # Opt-in: owner/partner tagging the assistant here are answered from THEIR
    # OWN personal scope (+ family). Everyone in the group reads the answer.
    personal: bool = False


GROUP_KEYS = frozenset({"jid", "role", "token_env", "reply", "name", "personal"})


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
    # Trusted contacts from the file (those added by voice are in the store,
    # see `trusted_store_path`): higher limits, same role.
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
    stt_language: str = ""
    # Words that count as a mention in groups in `mention` mode
    # (besides the real @mention and the reply to an ERI message).
    # Empty by default: "eri" in Italian is also the verb ("tu eri").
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
    """Validates the configuration. An error here is fatal for the channel (not
    for brain-assist): better a switched-off channel and a log than a wrong role."""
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
        unknown = sorted(set(g) - GROUP_KEYS)
        if unknown:
            raise ValueError(f"gruppo {g.get('jid')!r}: chiavi sconosciute {unknown}")
        personal = g.get("personal", False)
        if not isinstance(personal, bool):
            raise ValueError(f"gruppo {g.get('jid')!r}: personal deve essere true|false")
        groups.append(GroupConf(jid=norm_id(g["jid"]), role="couple_group", token_env=g["token_env"],
                                reply=reply, name=g.get("name") or "", personal=personal))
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
        stt_language=wa.get("stt_language") or default_lang(),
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
    """Current configuration (file read once; `reset()` in tests)."""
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
    """Atomic write: temporary file in the same directory + rename."""
    path = trusted_store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def trusted_name(conf: WhatsAppConf, ids: List[str]) -> Optional[str]:
    """Name of the trusted contact (file ∪ store) that has one of these ids."""
    for t in conf.secretary.trusted:
        if any(x in t.ids for x in ids):
            return t.name
    for r in load_trusted_store():
        if r["id"] in ids:
            return str(r.get("name") or "").strip() or "contatto fidato"
    return None


# ── per-message decision ─────────────────────────────────────────────────

@dataclass
class Decision:
    action: str                      # reply | ignore
    reason: str = ""                 # perche' ignorato, o come e' stato riconosciuto
    role: str = ""
    name: str = ""                   # nome di chi scrive (configurato o dichiarato)
    token_env: str = ""
    session_key: str = ""
    sender_identity: Optional[Identity] = None
    trusted: bool = False            # secretary with the limits of trusted contacts
    personal: bool = False           # group turn answered from the writer's own scope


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
            if g.personal and who.role in ("owner", "partner"):
                # One session per speaker: histories of the two never mix.
                return Decision("reply", "couple_group_personal", "couple_group", name=who.name,
                                token_env=who.token_env, session_key=f"gp|{chat}|{who.role}|{who.name}",
                                sender_identity=who, personal=True)
            return Decision("reply", "couple_group", "couple_group", name=who.name,
                            token_env=g.token_env, session_key=f"g|{chat}", sender_identity=who)
        # The couple group grants its tools to WHO WRITES, not to the
        # group (harness review 2026-10-13 §4.3): someone added to the
        # group but not among the configured identities is a stranger, as in
        # an unconfigured group. Unconfigured group: even if the
        # owner writes, there are third parties here. Never his data in a group of
        # strangers: secretary.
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
    # In groups no trust: DM only (we already exited above).
    tname = trusted_name(w, sender_ids)
    if tname is not None:
        return Decision("reply", "secretary_trusted", "secretary", name=tname,
                        session_key=f"s|{chat}", trusted=True)
    return Decision("reply", "secretary", "secretary", name=msg.get("push_name") or "",
                    session_key=f"s|{chat}")


# ── principal per role ─────────────────────────────────────────────────────

async def check_role_scope(role: str, p: Principal, owner: str) -> None:
    """The token must match the role. Error = wrong configuration
    and the message gets NO reply (fail-closed)."""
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
    if dec.personal:
        # The writer's own token, checked against the writer's own role: the
        # owner's token never serves the partner and vice versa.
        who = dec.sender_identity
        if who is None:
            raise ApiError(403, "channel.role_mismatch", "gruppo personale senza identita'")
        tok = os.environ.get(who.token_env, "").strip()
        if not tok:
            raise ApiError(503, "channel.no_token", f"variabile {who.token_env} vuota")
        p = await verify_token(tok, throttle=False)
        await check_role_scope(who.role, p, conf.owner_user_id)
        return p
    tok = os.environ.get(dec.token_env, "").strip()
    if not tok:
        raise ApiError(503, "channel.no_token", f"variabile {dec.token_env} vuota")
    p = await verify_token(tok, throttle=False)      # a server-side env token, never an outsider's guess
    await check_role_scope(dec.role, p, conf.owner_user_id)
    return p


# ── per-sender limits ─────────────────────────────────────────────────────

class RateLimiter:
    """Sliding window per sender: `ok`, `limited_first` (the first
    message over the limit: one reply with a notice) or
    `limited` (silence)."""

    MAX_KEYS = 10000          # cap on tracked senders (a spammer with many JIDs)
    WARN_TTL = 3600.0

    def __init__(self, per_hour: int, per_day: int, max_keys: Optional[int] = None):
        self.per_hour, self.per_day = per_hour, per_day
        self.max_keys = max_keys or self.MAX_KEYS
        self.hits: "OrderedDict[str, Deque[float]]" = OrderedDict()
        self.warned: Dict[str, float] = {}

    def _prune(self, now: float) -> None:
        """Drop expired senders; if still over the cap, evict the least recently seen."""
        for k in [k for k, q in self.hits.items() if not q or now - q[-1] > 86400]:
            del self.hits[k]
        for k in [k for k, t in self.warned.items() if now - t > self.WARN_TTL]:
            del self.warned[k]
        while len(self.hits) > self.max_keys:
            k, _ = self.hits.popitem(last=False)
            self.warned.pop(k, None)
        while len(self.warned) > self.max_keys:
            self.warned.pop(next(iter(self.warned)))

    def check(self, key: str, now: Optional[float] = None) -> str:
        now = now or time.time()
        if len(self.hits) >= self.max_keys or len(self.warned) >= self.max_keys:
            self._prune(now)
        q = self.hits.get(key)
        if q is None:
            q = self.hits[key] = deque()
            while len(self.hits) > self.max_keys:       # hard cap, evict least recently seen
                old, _ = self.hits.popitem(last=False)
                self.warned.pop(old, None)
        else:
            self.hits.move_to_end(key)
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
