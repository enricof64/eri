# SPDX-License-Identifier: MPL-2.0
"""Who owns an ingested item: the labelling rules shared by eri-brain-ingest and eri-brain-api.

Every function here answers one question, "which brain user does this belong
to?", for one source. They live in brain_core and not twice in the services
because the two consumers must agree: eri-brain-ingest decides under which user a
chunk is indexed, eri-brain-api decides which live data (calendar collections,
SiYuan blocks, Wealthfolio instance) a caller may read. If the two disagree,
one user's data is shown to another with no error anywhere — the failure mode
the 2026-10-11 multi-user audit found in five places (findings 8, 9, 13, 15,
22).

The rule that runs through all of them: **shared only when explicitly shared**.
Anything a rule does not recognise belongs to the owner of the credential that
fetched it (the primary user for the legacy env credentials), or is held back
(quarantine). It is never silently attributed to a shared scope or to a third
person.

Pure functions, no I/O: tested in test_labels.py without network or database.
"""
from typing import Dict, Iterable, Mapping, Optional, Sequence, Tuple
from urllib.parse import unquote, urlsplit

#: Paperless routing outcome for a document that must not be indexed at all.
QUARANTINE = ""


def parse_list(spec: Optional[str]) -> frozenset:
    """'A, b;C' → {'a', 'b', 'c'}: comma- or semicolon-separated, lowercased."""
    out = set()
    for part in (spec or "").replace(";", ",").split(","):
        p = part.strip().lower()
        if p:
            out.add(p)
    return frozenset(out)


def parse_user_map(spec: Optional[str]) -> Dict[str, str]:
    """'alice=admin,alice;bob=bob' → {'admin': 'alice', 'alice': 'alice',
    'bob': 'bob'}: external account name → brain user.

    Same `user=value1,value2` shape as NC_USER_RULES / PAPERLESS_TAG_USERS, so
    there is one format to learn. A value claimed by two users is ambiguous and
    is dropped rather than resolved by order — routing a document by a
    tie-break is exactly the silent misattribution this module exists to stop.
    """
    seen: Dict[str, str] = {}
    clash = set()
    for part in (spec or "").split(";"):
        if "=" not in part:
            continue
        user, vals = part.split("=", 1)
        user = user.strip().lower()
        if not user:
            continue
        for v in vals.split(","):
            key = v.strip().lower()
            if not key:
                continue
            if key in seen and seen[key] != user:
                clash.add(key)
            seen[key] = user
    return {k: u for k, u in seen.items() if k not in clash}


# ── Calendar (CalDAV) ────────────────────────────────────────────────────────

def calendar_collection_key(href: str) -> str:
    """The stable name of a collection: last path segment of its href, decoded.

    The display name can be edited in any client; the href segment (the
    Nextcloud "URI" of the calendar) cannot. The allowlist accepts both, this
    is the second one.
    """
    path = (urlsplit(href or "").path or href or "").rstrip("/")
    seg = path.rsplit("/", 1)[-1]
    # Nextcloud double-encodes some names (see caldav.parse_collections):
    # decode until stable, so `Famiglia%2520Rossi` and `Famiglia Rossi` match.
    for _ in range(3):
        nxt = unquote(seg)
        if nxt == seg:
            break
        seg = nxt
    return seg.strip().lower()


def collection_is_shared(href: str, name: str, allowlist: Iterable[str]) -> bool:
    """True if the collection is on the explicit family allowlist, by display
    name or by href segment (case-insensitive). Empty allowlist → never."""
    allow = {a.strip().lower() for a in (allowlist or ()) if a and a.strip()}
    if not allow:
        return False
    return ((name or "").strip().lower() in allow) or (calendar_collection_key(href) in allow)


def calendar_label(owner: str, href: str, name: str, *, primary_owner: str,
                   shared_scope: str, allowlist: Iterable[str],
                   shared_has_own: bool = False) -> str:
    """Under which user one collection of `owner`'s calendar is indexed.

    Only the primary owner's account (CALDAV_OWNER, the legacy env credential)
    can contribute collections to the shared scope, and only those on the
    allowlist. Everything else stays with whoever's account it is. Before
    2026-10-11 CALDAV_OWNER itself defaulted to `family`, so every calendar of
    the admin account — 194 events — was served to every family member.

    `shared_has_own`: the shared scope has a CalDAV connection of its own. Then
    the allowlist is ignored: the two runs would each see the other's documents
    as stale and delete them every cycle.
    """
    o = (owner or "").strip().lower()
    if (not shared_has_own and o == (primary_owner or "").strip().lower()
            and collection_is_shared(href, name, allowlist)):
        return (shared_scope or "").strip().lower()
    return o


def shared_calendar_borrowed(user: str, *, shared_scope: str, allowlist: Iterable[str],
                             shared_has_own: bool) -> bool:
    """True when `user` is the shared scope reading the allowlisted collections
    of the primary owner's calendar (eri-brain-api side of `calendar_label`)."""
    return ((user or "").strip().lower() == (shared_scope or "").strip().lower()
            and not shared_has_own
            and any(a and a.strip() for a in (allowlist or ())))


# ── SiYuan ───────────────────────────────────────────────────────────────────

def notebook_owner(box: str, mapping: Mapping[str, str], default_owner: str) -> str:
    """Owner of a SiYuan notebook: the explicit map, else `default_owner`.

    `default_owner` is the primary user, not the shared scope: a new notebook
    created tomorrow is private until someone maps it to `family`. Before
    2026-10-11 unmapped notebooks were `family`, i.e. visible to everyone.
    """
    return ((mapping or {}).get(box or "") or default_owner or "").strip().lower()


def visible_notebook(box: str, readable: Sequence[str], mapping: Mapping[str, str],
                     default_owner: str) -> Optional[str]:
    """The owner label if a block in notebook `box` is readable by a caller
    whose readable scopes are `readable`, else None."""
    owner = notebook_owner(box, mapping, default_owner)
    return owner if owner and owner in {u.strip().lower() for u in readable} else None


# ── Paperless-ngx ────────────────────────────────────────────────────────────

def paperless_owner(tag_names: Iterable[str], owner_username: Optional[str], *,
                    tag_rules: Sequence[Tuple[str, Sequence[str]]],
                    user_map: Mapping[str, str], token_username: str,
                    token_user: str, unowned_user: str,
                    unmatched_user: str = QUARANTINE) -> Tuple[str, str]:
    """(brain user, reason) for one Paperless document; user == QUARANTINE
    means "do not index".

    Order, from the most explicit to the least:

    1. a routing tag (PAPERLESS_TAG_USERS) — the override someone set on
       purpose on that document;
    2. the document's Paperless `owner`, mapped through PAPERLESS_USER_MAP;
       the API token's own Paperless account maps implicitly to the user the
       env credential belongs to (`token_user`, the primary user — the same
       pattern every other connector follows);
    3. no owner at all (a document Paperless shows to everyone) → `unowned_user`;
    4. an owner we cannot map → `unmatched_user`, by default quarantine.

    Before 2026-10-11 only step 1 existed and every untagged document went to
    the primary user: Bob's untagged scans would have landed in Alice's
    scope.
    """
    names = {(t or "").strip().lower() for t in (tag_names or ()) if t}
    for user, tags in tag_rules or ():
        if names.intersection(tags):
            return user, "tag"
    ou = (owner_username or "").strip().lower()
    if not ou:
        return (unowned_user or QUARANTINE), "unowned"
    mapped = (user_map or {}).get(ou)
    if mapped:
        return mapped, "owner"
    if token_username and ou == token_username.strip().lower() and token_user:
        return token_user.strip().lower(), "token-owner"
    return (unmatched_user or QUARANTINE), "unmatched"


# ── Nextcloud ────────────────────────────────────────────────────────────────

def nc_folder_rules_apply(account_owner: str, shared_accounts: Iterable[str],
                          account_cfg: Optional[Mapping] = None) -> bool:
    """Folder rules (NC_USER_RULES) only on an account flagged as shared.

    On a personal account a folder called «Bob» is the account owner's
    folder about Bob, not Bob's data. Flag: the brain user is listed in
    NC_SHARED_ACCOUNTS, or the connection has `shared_account` set.
    """
    flag = str((account_cfg or {}).get("shared_account", "")).strip().lower()
    if flag in ("1", "true", "yes", "on", "si", "sì"):
        return True
    return (account_owner or "").strip().lower() in {
        a.strip().lower() for a in (shared_accounts or ()) if a}


# ── Wealthfolio ──────────────────────────────────────────────────────────────

def wealthfolio_target(user: str, cfg: Optional[Mapping], *, owner: str,
                       env_url: str, env_password: str) -> Tuple[str, str]:
    """(base URL, password) of `user`'s Wealthfolio instance.

    URL and password come from the user's own connection. The env values (one
    instance, one password) are a fallback for WEALTHFOLIO_OWNER only — the URL
    included: a second user who saved only a password must not be logged into
    the owner's instance with it, nor see the owner's instance at all.
    """
    u = (user or "").strip().lower()
    c = cfg or {}
    url = (c.get("url") or "").strip()
    pw = (c.get("password") or "").strip()
    if u == (owner or "").strip().lower():
        url = url or (env_url or "").strip()
        pw = pw or (env_password or "").strip()
    if not (url and pw):
        return "", ""
    return url.rstrip("/"), pw
