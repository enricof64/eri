# SPDX-License-Identifier: MPL-2.0
"""Who an assistant's mailbox belongs to, and how far each sender is trusted (SPEC §941.5F, owner mail).

One person = one assistant = one mailbox (plus its aliases). The mapping is DATA, not code: adding a second person's assistant is one more
entry, never an edit of a module. It comes from `MAIL_ASSISTANTS` (JSON) or the file `MAIL_ASSISTANTS_FILE`; with neither, a single entry
is derived from the settings that already exist (`MAIL_AUTOREPLY_ACCOUNT`, `MAIL_AUTOREPLY_ALIASES`, `MAIL_OWNER_ADDRESSES`, the instance's
assistant name), so an installation that never heard of this file behaves as before.

    {"assistants": [{"person": "nova-owner", "name": "Nova", "account": "assistant", "aliases": ["nova@example.org"],
                     "owner_addresses": ["owner@example.net"],
                     "partners": [{"person": "luna", "addresses": ["luna@example.net"], "scopes": ["family"]}]}]}

Trust is decided HERE, by code, from this table and from the mail's authentication, never from anything the mail says:

| level      | who                                                         | what the assistant does                                     |
|------------|-------------------------------------------------------------|-------------------------------------------------------------|
| `owner`    | one of the person's own addresses, authenticated            | the full conversational assistant, the person's Brain; a    |
|            |                                                             | write that matters is only a PROPOSAL the phone approves    |
| `partner`  | a listed partner's address, authenticated                   | read-only questions over the scopes listed for them         |
|            |                                                             | (default: the shared `family` scope); never the owner's     |
|            |                                                             | private spaces, finances or other people's data; no writes  |
| `stranger` | everyone else, and ANY address whose authentication fails   | the secretary (`mail_autoreply`): reveals nothing, takes a  |
|            |                                                             | message, tells the owner                                    |

`POLICY` below is that table as data; the per-person rows (addresses, partner scopes) are in the JSON. Fail-closed: a malformed table, an
address listed for two roles or two people, or an address that is the assistant's own mailbox, disables the whole feature and says why.
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from . import himalaya, mail_rules
from . import instance as _inst

log = logging.getLogger("brain-assist.mail-assistants")

OWNER, PARTNER, STRANGER = "owner", "partner", "stranger"

#: The trust policy as a small data table. `tools`: the closed set of built-in tools the turn may use (the router still picks among
#: them); `servers`: whether the person's own tool servers may be offered (only the ones the operator names in
#: `MAIL_OWNER_REPLY_SERVERS`, e.g. `mcp:finance`; none by default), where every call that is not a read asks the PHONE for approval (a card); `writes`: what a write may be (`proposal` = only through that approval card, `none` = nothing);
#: `scopes`: whose Brain data is readable. Editing this table (or, later, an owner's settings screen over it) is the only thing that
#: changes what a level can do.
READ_TOOLS = ("ask_brain", "task_list", "calendar_list", "contact_info", "weather", "web_search", "elenca_documenti", "conta_documenti")
POLICY: Dict[str, Dict[str, Any]] = {
    OWNER: {"tools": READ_TOOLS + ("python",), "servers": True, "writes": "proposal", "scopes": "person+family"},
    # No calendar_list / task_list here: those read the CALLER's own connected accounts whatever the Brain scopes say, and the reply is kept
    # in the assistant's mailbox and ledger, which its owner reads. `ask_brain` is filtered by the scopes listed for the partner.
    PARTNER: {"tools": ("ask_brain", "weather", "web_search"), "servers": False, "writes": "none", "scopes": "listed"},
    STRANGER: {"tools": (), "servers": False, "writes": "none", "scopes": "none"},
}

_PERSON = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_SCOPE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")


@dataclass(frozen=True)
class Partner:
    person: str
    addresses: Tuple[str, ...]
    scopes: Tuple[str, ...] = ("family",)


@dataclass(frozen=True)
class Assistant:
    person: str
    name: str
    account: str
    aliases: Tuple[str, ...] = ()
    owner_addresses: Tuple[str, ...] = ()
    partners: Tuple[Partner, ...] = ()

    def addresses(self) -> Tuple[str, ...]:
        return self.aliases


@dataclass(frozen=True)
class Trust:
    level: str
    person: str = ""
    scopes: Tuple[str, ...] = ()
    reason: str = ""
    assistant: Optional[Assistant] = field(default=None, compare=False)


def _addr(a: Any) -> str:
    a = str(a or "").strip().lower()
    return a if himalaya.valid_address(a) else ""


def _parse(doc: Any) -> Tuple[List[Assistant], Optional[str]]:
    rows = doc.get("assistants") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        return [], "assistants must be a list"
    out: List[Assistant] = []
    claimed: Dict[str, str] = {}                       # address -> "who it was given to" (one address, one role)
    persons: set = set()
    for r in rows:
        if not isinstance(r, dict) or not _PERSON.match(str(r.get("person") or "")):
            return [], "bad person id"
        person = str(r["person"])
        if person in persons:
            return [], "a person has two assistants"
        persons.add(person)
        account = str(r.get("account") or "").strip().lower()
        if not account:
            return [], "an assistant without a mailbox"
        aliases = tuple(a for a in (_addr(x) for x in (r.get("aliases") or [])) if a)
        owners = tuple(a for a in (_addr(x) for x in (r.get("owner_addresses") or [])) if a)
        if len(owners) != len(r.get("owner_addresses") or []):
            return [], "bad owner address"
        partners: List[Partner] = []
        for pr in r.get("partners") or []:
            if not isinstance(pr, dict) or not _PERSON.match(str(pr.get("person") or "")):
                return [], "bad partner"
            pa = tuple(a for a in (_addr(x) for x in (pr.get("addresses") or [])) if a)
            if not pa or len(pa) != len(pr.get("addresses") or []):
                return [], "bad partner address"
            scopes = tuple(str(s).lower() for s in (pr.get("scopes") or ["family"]))
            if not scopes or not all(_SCOPE.match(s) for s in scopes) or "all" in scopes:
                return [], "bad partner scope"
            if str(pr["person"]) == person:
                return [], "a person is not their own partner"
            partners.append(Partner(str(pr["person"]), pa, scopes))
        for who, addrs in ((f"owner:{person}", owners), *[(f"partner:{p.person}", p.addresses) for p in partners]):
            for a in addrs:
                if claimed.get(a, who) != who:
                    return [], "an address is listed for two roles"
                claimed[a] = who
        name = re.sub(r"[^\w .'’-]", "", str(r.get("name") or "")).strip()[:24]
        out.append(Assistant(person, name, account, aliases, owners, tuple(partners)))
    for a in out:                                       # an assistant's own address never counts as a person's
        mine = set(a.aliases) | {x for x in [himalaya.account(a.account) and himalaya.account(a.account).email] if x}
        for addr in claimed:
            if addr in {m.lower() for m in mine if m}:
                return [], "a person's address is the assistant's own mailbox"
    return out, None


def _derived() -> List[Assistant]:
    """One entry from the settings that exist today: the single assistant of the install's owner."""
    from . import assistant_identity, mail_intake, owner
    account = himalaya.autoreply_account()
    if not account:
        return []
    person = (_inst.getenv("MAIL_AUTOREPLY_OWNER", "") or "").strip().lower() or owner.user_id()
    addrs, err = mail_intake.owner_addresses()
    mine = tuple(sorted(a for a, p in addrs.items() if p == person)) if not err else ()
    return [Assistant(person, assistant_identity.name_for(person), account, himalaya.autoreply_aliases(), mine, ())]


def load() -> Tuple[List[Assistant], Optional[str]]:
    """(assistants, error). An error means NO assistant is trusted for anything beyond the secretary."""
    raw = os.environ.get("MAIL_ASSISTANTS", "").strip()
    path = os.environ.get("MAIL_ASSISTANTS_FILE", "").strip()
    if not raw and path:
        try:
            with open(path, encoding="utf-8") as f:
                raw = f.read()
        except OSError:
            return [], "MAIL_ASSISTANTS_FILE unreadable"
    if not raw:
        return _derived(), None
    try:
        return _parse(json.loads(raw))
    except ValueError:
        return [], "MAIL_ASSISTANTS is not valid JSON"


def for_account(account: str) -> Optional[Assistant]:
    rows, err = load()
    if err:
        return None
    return next((a for a in rows if a.account == (account or "").strip().lower()), None)


def for_person(person: str) -> Optional[Assistant]:
    rows, err = load()
    return None if err else next((a for a in rows if a.person == (person or "").strip().lower()), None)


def name_of(a: Assistant) -> str:
    from . import assistant_identity
    return assistant_identity.clean(a.name) or assistant_identity.name_for(a.person)


def trust_of(a: Assistant, headers: Dict[str, str], env_from: str, *, authserv: str, require_auth: bool = True) -> Trust:
    """The level of the sender of one mail. From header only (Reply-To and Sender never count), exact address, the envelope's address
    must agree, and the mail must carry a positive, aligned SPF/DKIM stamped by OUR MX. Anything short of that is a `stranger`:
    the privileged paths are never reached by an address alone."""
    addr = mail_rules.addr_of(headers.get("from") or env_from)
    if not addr or (env_from and addr != env_from.strip().lower()):
        return Trust(STRANGER, reason="sender unclear")
    level, person, scopes = STRANGER, "", ()
    if addr in a.owner_addresses:
        level, person, scopes = OWNER, a.person, (a.person, "family")
    else:
        for p in a.partners:
            if addr in p.addresses:
                level, person, scopes = PARTNER, p.person, p.scopes
                break
    if level == STRANGER:
        return Trust(STRANGER, reason="not a listed address")
    if not authserv or not require_auth:                        # privileged levels need the pinned authserv-id AND the check on: never optional
        return Trust(STRANGER, reason="authentication is not enforced on this install")
    if not mail_rules.mx_hosts():                              # the hop check cannot run: a configuration gap, not a verdict on the mail
        return Trust(STRANGER, reason="authentication is not enforced on this install (MAIL_AUTOREPLY_MX_HOSTS unset)")
    why = mail_rules.auth_reason(headers, True, authserv, strict_hop=True)
    if why:
        return Trust(STRANGER, reason=f"listed address, {why}")
    return Trust(level, person, tuple(scopes), assistant=a)
