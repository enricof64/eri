# SPDX-License-Identifier: MPL-2.0
"""Whose mailboxes a mail tool may touch (SPEC §32.4).

Every person links their own mailboxes in Settings → Connected modules →
E-mail (the multi-account `email` connector of eri-brain-api's registry). The mail
tools work on the CALLER's mailboxes only:

- `connector` mailboxes: the caller's own, read from
  `GET /v1/internal/connections/email` (service token, 60 s cache, the same
  path every per-user connector uses);
- `legacy` mailboxes: the deployment's himalaya config (`MAIL_HIMALAYA_CONFIG`,
  P9) belong to ONE person only, the legacy mail owner — `MAIL_LEGACY_OWNER`,
  else the first of `MAIL_OWNERS`, else the registry's primary user (else
  `MAIL_OWNERS`' historical default). Nobody
  else ever reaches them. A connector mailbox with the same name wins.

Where: private conversations only (app, API, the owner's own channel). Shared
conversations (a family chat, the couple's WhatsApp group) and the secretary
never see anybody's mail.

Connector mailboxes run through himalaya like the legacy ones, with a config
generated here: one TOML per person in a 0700 directory, WITHOUT secrets (the
password reaches the child process as an environment variable read by
`auth.cmd = "printenv …"`, and only for that call). The file name is a hash of
its content, so an unchanged configuration is reused and a changed one never
overwrites a file another call is still reading.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import tempfile
import time
from typing import Any, Dict, List, Set, Tuple

from . import himalaya

log = logging.getLogger("brain-assist.mail")

CONNECTOR = "email"
HAS_TTL_S = 60.0
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

_HAS: Dict[str, Any] = {"at": 0.0, "users": set(), "gusers": set(), "task": None}
GOOGLE_NAME_PREFIX = "gmail-"
G_TTL_S = 30.0
MICROSOFT_NAME_PREFIX = "outlook-"
_M: Dict[str, Any] = {"at": 0.0, "users": {}}
_G: Dict[str, Any] = {"at": 0.0, "users": {}}


def reset() -> None:
    _HAS.update({"at": 0.0, "users": set(), "gusers": set(), "task": None})
    _G.update(at=0.0, users={})


# ── who owns the deployment's (legacy) mailboxes ────────────────────────────

def legacy_owner() -> str:
    v = os.getenv("MAIL_LEGACY_OWNER", "").strip().lower()
    if v:
        return v
    from . import authz                      # MAIL_OWNERS, else the primary user
    owners = authz.owners("MAIL_OWNERS")
    return owners[0] if owners else ""


def private_context(ctx: Any) -> bool:
    """Mail lives only in a person's private conversation."""
    p = getattr(ctx, "principal", None)
    if p is None or getattr(p, "speaker", ""):
        return False
    role = (getattr(ctx, "channel", None) or {}).get("role")
    return role in (None, "", "owner")


# ── the caller's connector mailboxes ────────────────────────────────────────

async def _connector_rows(user: str) -> Dict[str, Dict[str, Any]]:
    """{instance id: resolved config} of `user` ({} if none or unavailable)."""
    from .mcp_client import userconn
    try:
        users = await userconn.connections(CONNECTOR)
    except userconn.Unavailable as e:
        log.warning("mail: connector registry unavailable (%s)", type(e).__name__)
        return {}
    _HAS.update({"at": time.time(), "users": {u for u, c in users.items() if c}})
    mine = users.get(user) or {}
    inst = mine.get("instances") if isinstance(mine, dict) else None
    return {k: v for k, v in (inst or {}).items() if _NAME.match(str(k)) and isinstance(v, dict)}


# ── the caller's Gmail (SPEC §824): the Google connection, READ ONLY ────────

async def _google_rows(user: str) -> List[Dict[str, Any]]:
    """[{id, email, needs_reauth}] of `user`'s Google accounts with «Read my Gmail» on (no token: eri-brain-api
    keeps it and hands out an access token per call). [] if none or eri-brain-api does not answer."""
    from . import brain
    from .errors import ApiError
    if time.time() - float(_G["at"]) > G_TTL_S:
        try:
            d = await brain._req("GET", brain._m("/v1/internal/google/mail/accounts"), timeout=10)
        except ApiError as e:
            log.warning("mail: google mail registry unavailable (%s)", e.code)
            _G.update(at=time.time(), users={})          # one failed try per TTL, not one per tool call
            return []
        _G.update(at=time.time(), users={u: r for u, r in ((d or {}).get("users") or {}).items()
                                         if isinstance(r, list)})
        _HAS["gusers"] = {u for u, r in _G["users"].items() if r}
    users = _G["users"]
    return [r for r in users.get(user, []) if isinstance(r, dict) and r.get("id")]


async def _microsoft_rows(user: str) -> List[Dict[str, Any]]:
    """[{id, email, needs_reauth, can}] of `user`'s Microsoft mail accounts (no token: eri-brain-api keeps it). Empty while the
    feature is off, and [] if eri-brain-api does not answer. Only the ERI Mail client asks for these (`for_user(microsoft=True)`)."""
    from . import brain
    from .errors import ApiError
    if time.time() - float(_M["at"]) > G_TTL_S:
        try:
            d = await brain._req("GET", brain._m("/v1/internal/microsoft/mail/accounts"), timeout=10)
        except ApiError as e:
            log.warning("mail: microsoft mail registry unavailable (%s)", e.code)
            _M.update(at=time.time(), users={})
            return []
        _M.update(at=time.time(), users={u: r for u, r in ((d or {}).get("users") or {}).items() if isinstance(r, list)})
    return [r for r in _M["users"].get(user, []) if isinstance(r, dict) and r.get("id")]


def microsoft_can(user: str, account_id: str) -> List[str]:
    """What Microsoft's grant lets the mail client do on this account beyond reading (`["send"]`), from the registry the last
    `for_user(microsoft=True)` loaded; [] when unknown (the safe answer)."""
    for r in _M["users"].get(user, []):
        if isinstance(r, dict) and str(r.get("id")) == account_id:
            return [str(x) for x in (r.get("can") or [])]
    return []


def microsoft_name(account_id: str) -> str:
    return MICROSOFT_NAME_PREFIX + hashlib.sha256(account_id.encode()).hexdigest()[:6]


def google_name(account_id: str) -> str:
    """Stable, short and valid (`_NAME`): the same account is always the same mailbox name."""
    return GOOGLE_NAME_PREFIX + hashlib.sha256(account_id.encode()).hexdigest()[:6]


# The auth strategy (mirror of packages/brain_core/mail_auth.py: the brain-assist
# image carries no brain_core beyond instance.py, SPEC §85). ONE place decides how a
# stored mailbox authenticates; callers below never read `password` themselves.
PASSWORD_METHODS = ("app_password", "password")


def credential_for(c: Dict[str, Any]) -> str:
    """The secret to hand to himalaya for this mailbox, or "" when the mailbox
    cannot be used (oauth2 is declared but not built; incomplete rows)."""
    method = str(c.get("auth") or "app_password").strip().lower()
    if method not in PASSWORD_METHODS:
        log.info("mail: a mailbox uses auth method %r, not available yet", method)
        return ""
    return str(c.get("password") or "")


def _toml(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return json.dumps(str(v))            # a JSON string is a valid TOML basic string


def render(boxes: List[Tuple[str, Dict[str, Any], str]]) -> str:
    """himalaya 1.x TOML for (name, resolved config, password env var) triples.
    No secret in it: passwords are read with `printenv <var>`."""
    out = []
    for name, c, var in boxes:
        enc = {"tls": "tls", "starttls": "start-tls"}
        lines = [
            f"[accounts.{name}]",
            f"email = {_toml(c.get('address'))}",
        ]
        if c.get("display_name"):
            lines.append(f"display-name = {_toml(c['display_name'])}")
        lines += [
            'folder.aliases.inbox = "INBOX"',
            f"folder.aliases.sent = {_toml(c.get('sent_folder') or 'Sent')}",
            f"folder.aliases.drafts = {_toml(c.get('drafts_folder') or 'Drafts')}",
            'backend.type = "imap"',
            f"backend.host = {_toml(c.get('imap_host'))}",
            f"backend.port = {int(c.get('imap_port') or 993)}",
            f"backend.login = {_toml(c.get('login') or c.get('address'))}",
            f"backend.encryption.type = {_toml(enc.get(c.get('imap_security'), 'tls'))}",
            'backend.auth.type = "password"',
            f"backend.auth.cmd = {_toml('printenv ' + var)}",
            'message.send.backend.type = "smtp"',
            f"message.send.backend.host = {_toml(c.get('smtp_host'))}",
            f"message.send.backend.port = {int(c.get('smtp_port') or 465)}",
            f"message.send.backend.login = {_toml(c.get('login') or c.get('address'))}",
            f"message.send.backend.encryption.type = {_toml(enc.get(c.get('smtp_security'), 'tls'))}",
            'message.send.backend.auth.type = "password"',
            f"message.send.backend.auth.cmd = {_toml('printenv ' + var)}",
        ]
        out.append("\n".join(lines))
    return "\n\n".join(out) + "\n"


def _runtime_dir() -> str:
    d = os.getenv("MAIL_RUNTIME_DIR", "").strip() or os.path.join(tempfile.gettempdir(),
                                                                  "brain-assist-mail")
    os.makedirs(d, mode=0o700, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _write_config(user: str, text: str) -> str:
    digest = hashlib.sha256(f"{user}\n{text}".encode()).hexdigest()[:24]
    path = os.path.join(_runtime_dir(), f"{digest}.toml")
    if not os.path.isfile(path):
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    return path


GMAIL_DOMAINS = ("gmail.com", "googlemail.com")


def address_key(email: str) -> str:
    """The identity of a mailbox address: lower case, and for Gmail the spellings Google treats as one address
    (dots in the name and a `+tag` do not matter, and googlemail.com is gmail.com)."""
    e = (email or "").strip().lower()
    local, _, dom = e.rpartition("@")
    if not local or not dom:
        return e
    if dom in GMAIL_DOMAINS:
        return local.split("+", 1)[0].replace(".", "") + "@" + GMAIL_DOMAINS[0]
    return e


def merge_same_address(boxes: List[himalaya.Account]) -> List[himalaya.Account]:
    """ONE mailbox is never offered twice (a Gmail linked through «Connect Google» AND with an app password).
    The Google one wins: it is read through the API (search, read, attachments). The IMAP account of the same
    address is kept as its `twin` (it still sends, and `for_user(..., twins=True)` still lists it for the jobs
    that poll or send through himalaya). The assistant's own auto-reply mailbox is never merged away."""
    google = {address_key(b.email): b for b in boxes if b.source == "google" and b.email}
    if not google:
        return boxes
    out: List[himalaya.Account] = []
    for b in boxes:
        g = google.get(address_key(b.email)) if b.source != "google" and b.email else None
        if g is None or himalaya.is_autoreply(b) or g.twin is not None:
            out.append(b)
            continue
        g.twin = b
        g.default = g.default or b.default
    return out


async def _host_refused(c: Dict[str, Any]) -> bool:
    """The saved IMAP/SMTP host is re-checked every time the accounts are built (= when a mailbox connects), with the
    policy of the «Test» button: a name that now resolves to a private/loopback/metadata address is dropped, so
    nothing connects to it and no per-port answer can be read. See `mailclient/hostpolicy.py`."""
    from .mailclient import hostpolicy
    for host, port in ((c.get("imap_host"), c.get("imap_port") or 993), (c.get("smtp_host"), c.get("smtp_port") or 465)):
        try:
            p = int(port)
        except (TypeError, ValueError):
            p = 993
        if host and await asyncio.to_thread(hostpolicy.refused, str(host), p):
            return True
    return False


async def for_user(user: str, *, twins: bool = False, microsoft: bool = False) -> List[himalaya.Account]:
    """The mailboxes `user` may use: their connector ones, plus the legacy
    ones when they are the legacy owner. Default first. A mailbox that is linked twice (Google and IMAP, same
    address) is listed ONCE, as the Google one; `twins=True` is the view of the jobs that poll or send through
    himalaya and still need the IMAP account (they are the ONLY callers that ask for it)."""
    user = (user or "").strip().lower()
    if not user:
        return []
    rows = await _connector_rows(user)
    boxes: List[himalaya.Account] = []
    triples = []
    for i, (iid, c) in enumerate(sorted(rows.items())):
        secret = credential_for(c)
        if not (c.get("address") and secret and c.get("imap_host") and c.get("smtp_host")):
            continue                         # incomplete or not usable: the settings page says why
        if await _host_refused(c):
            continue                         # a host that leads to the install's own network: never contacted (same as unreachable)
        var = f"SB_MAIL_PW_{i}"
        triples.append((iid, c, var))
        boxes.append(himalaya.Account(name=iid, email=str(c.get("address") or ""),
                                      default=bool(c.get("default")), source="connector",
                                      label=str(c.get("label") or ""), owner=user,
                                      env={var: secret}, audience=c.get("audience")))
    if triples:
        path = _write_config(user, render(triples))
        for b in boxes:
            b.config = path
    taken = {b.name.lower() for b in boxes}
    for g in await _google_rows(user):
        name = google_name(str(g["id"]))
        if name in taken:                    # an IMAP instance with that very id wins
            continue
        boxes.append(himalaya.Account(name=name, email=str(g.get("email") or ""), default=False,
                                      source="google", label=str(g.get("email") or "Gmail"), owner=user,
                                      ref=str(g["id"]), audience=g.get("audience")))
    if microsoft:                            # only the ERI Mail client: every other caller assumes a himalaya or Google mailbox
        for m in await _microsoft_rows(user):
            name = microsoft_name(str(m["id"]))
            if name not in {b.name.lower() for b in boxes}:
                boxes.append(himalaya.Account(name=name, email=str(m.get("email") or ""), default=False, source="microsoft",
                                              label=str(m.get("email") or "Outlook"), owner=user, ref=str(m["id"]),
                                              audience=m.get("audience")))
    if user == legacy_owner() and himalaya.configured():
        taken = {b.name.lower() for b in boxes}
        for a in himalaya.accounts():
            if a.name.lower() not in taken:
                a.owner = user
                boxes.append(a)
    if not twins:
        boxes = merge_same_address(boxes)
    boxes.sort(key=lambda b: (not b.default, b.source != "connector", b.name))
    return boxes


async def for_ctx(ctx: Any) -> List[himalaya.Account]:
    """What the AGENT's tools may touch: the caller's mailboxes whose audience lets this principal in (SPEC §941.5D;
    a mailbox with no audience key reads as `chat: read`, so today's behaviour is unchanged). The web client and the
    person's own jobs use `for_user`, which is not filtered."""
    if not private_context(ctx):
        return []
    from .mailclient import audience
    return [b for b in await for_user(ctx.principal.user_id) if audience.allows_read(b.audience, ctx.principal)]


# ── which profiles are offered the mail tools (sync, prompt-cache friendly) ──

def _refresh_soon() -> None:
    t = _HAS.get("task")
    if t is not None and not t.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def _go():
        try:
            await _connector_rows("")
            await _google_rows("")
        except Exception as e:  # noqa: BLE001
            log.warning("mail: refresh of linked mailboxes failed (%s)", type(e).__name__)
    _HAS["task"] = loop.create_task(_go())


def known_users() -> Set[str]:
    if time.time() - float(_HAS["at"] or 0) > HAS_TTL_S:
        _refresh_soon()
    return set(_HAS["users"]) | set(_HAS["gusers"])


def offered_to(principal: Any) -> bool:
    """Offer the mail tools to the legacy owner (when the deployment config
    exists) and to whoever has linked at least one mailbox."""
    uid = (getattr(principal, "user_id", "") or "").strip().lower()
    if not uid:
        return False
    if uid == legacy_owner() and himalaya.configured():
        return True
    return uid in known_users()
