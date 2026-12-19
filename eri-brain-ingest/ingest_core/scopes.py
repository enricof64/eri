# SPDX-License-Identifier: MPL-2.0
"""Owner routing and the per-user connection registry.

Which user a document belongs to, and where each connector's credentials come from.
"""

import logging
import os
import re

import httpx

from brain_core import netguard
from brain_core.connectors import registry as conn_catalog
from brain_core.scopes.labels import QUARANTINE, paperless_owner, parse_list, parse_user_map
from ingest_core import config
from ingest_core.config import (
    _REST_H,
    AFFINE_WS_OWNERS,
    INGEST_USER,
    ERI_BRAIN_API_URL,
    NC_USER_RULES,
    PAPERLESS_TAG_USERS,
    SHARED_SCOPE,
)

log = logging.getLogger("ingest")

# Registry unreachable: the primary user and the shared scope, never hard-coded names.
_ALL_USERS_FALLBACK = list(dict.fromkeys([INGEST_USER, SHARED_SCOPE]))

_users_cache = {"exp": 0.0, "users": _ALL_USERS_FALLBACK}

def all_users() -> list:
    """Active non-agent users from the registry (cached 10 min, env-free)."""
    import time as _t
    if _t.time() < _users_cache["exp"]:
        return _users_cache["users"]
    try:
        r = httpx.get(f"{ERI_BRAIN_API_URL}/v1/users/?active=true", headers=_REST_H, timeout=15)
        rows = r.json().get("results", [])
        users = [u["user_id"] for u in rows if u.get("kind") in ("human", "shared")]
        if users:
            _users_cache.update({"exp": _t.time() + 600, "users": users})
    except Exception as e:
        log.warning(f"user registry fetch failed, using fallback: {e}")
        _users_cache["exp"] = _t.time() + 60
    return _users_cache["users"]

# ── Connections: user registry in front, environment variables behind ───────
# eri-brain-api resolves the precedence and returns the credentials in clear on the
# internal route. A per-user connector runs once for every person who has
# configured it; if nobody has, eri-brain-api still exposes the old environment
# configuration attributed to the primary user, so an existing installation
# behaves exactly as before.
_conn_cache: dict = {}

CONN_CACHE_TTL = int(os.getenv("CONN_CACHE_TTL", "300"))

def _fetch_connections(service: str) -> dict:
    import time as _t
    hit = _conn_cache.get(service)
    if hit and _t.time() < hit[0]:
        return hit[1]
    try:
        r = httpx.get(f"{ERI_BRAIN_API_URL}/v1/internal/connections/{service}",
                      headers=_REST_H, timeout=15)
        r.raise_for_status()
        data = r.json()
    except Exception as e:
        log.warning(f"connections({service}) non disponibili: {e}")
        data = _conn_cache.get(service, (0, {}))[1]      # better the stale value than nothing
    _conn_cache[service] = (_t.time() + CONN_CACHE_TTL, data)
    return data

# The environment fallback must be done **here too**, not only in eri-brain-api: many
# credentials (Immich, Wearables, HiNotes, Paperless…) are defined only in the
# eri-brain-ingest compose, so eri-brain-api does not see them and on its own would return
# an empty configuration — silently switching off working connectors.
_ENV_OWNER = {"dawarich": "DAWARICH_OWNER", "immich": "IMMICH_OWNER",
              "wearables": "WEARABLES_OWNER", "hinotes": "HINOTES_OWNER",
              "monica": "MONICA_OWNER", "caldav": "CALDAV_OWNER"}

def _env_config(service: str) -> dict:
    env_map = (conn_catalog.CONNECTORS.get(service) or {}).get("env") or {}
    return {k: conn_catalog.getenv(var) for k, var in env_map.items() if conn_catalog.getenv(var)}

def _env_owner(service: str) -> str:
    return os.getenv(_ENV_OWNER.get(service, ""), "").strip().lower() or INGEST_USER

def connections(service: str) -> list:
    """[(user_id, config)] for a per-user connector, sorted by user.

    The registry wins field by field; whatever is missing comes from the
    environment. If nobody has configured anything from the UI, the historical
    behaviour is preserved exactly: a single round, for the user named by
    <SERVICE>_OWNER."""
    data = _fetch_connections(service)
    users = dict(data.get("users") or {})
    env = _env_config(service)
    if env:
        owner = _env_owner(service)
        merged = {**env, **{k: v for k, v in (users.get(owner) or {}).items() if v not in ("", None)}}
        users[owner] = merged
    admins = {str(a).strip().lower() for a in (data.get("admins") or [])}
    return sorted((u, c) for u, c in users.items() if _url_allowed(service, u, c, env, admins))

def _url_allowed(service: str, owner: str, cfg: dict, env: dict, admins: set) -> bool:
    """The periodic ingest connects to what a person typed, from a container that sees the Docker
    network and every member's decrypted credentials: the same SSRF rules as the "Prova" button of
    eri-brain-api apply (`brain_core.netguard`, kind `connector`). Not vetted: an administrator's
    URL (the operator of the server) and one that comes from the environment."""
    url = (cfg.get("url") or "").strip() if isinstance(cfg, dict) else ""
    if not url or owner in admins or (env.get("url") and url == env["url"].strip()):
        return True
    try:
        netguard.guard_sync(url, "connector")
        return True
    except netguard.BlockedURL as e:
        # never the URL itself (path or token), only who and why
        log.warning(f"{service}[{owner}]: address refused by the outbound guard ({e}), connector skipped")
        return False

def shared_config(service: str) -> dict:
    """Configuration of a single-instance connector: registry first, then environment."""
    cfg = _fetch_connections(service).get("config") or {}
    return {**_env_config(service), **{k: v for k, v in cfg.items() if v not in ("", None)}}

def cfg_int(cfg: dict, key: str, default: int) -> int:
    try:
        return int(str(cfg.get(key, "")).strip() or default)
    except (TypeError, ValueError):
        return default

def _parse_rules(spec: str) -> list:
    """'user=A,B;user2=C' → [(user, [a, b]), (user2, [c])] (lowercased keys)."""
    rules = []
    for part in spec.split(";"):
        if "=" not in part:
            continue
        user, vals = part.split("=", 1)
        keys = [v.strip().lower() for v in vals.split(",") if v.strip()]
        if user.strip() and keys:
            rules.append((user.strip().lower(), keys))
    return rules

NC_RULES        = _parse_rules(NC_USER_RULES)

PAPERLESS_RULES = _parse_rules(PAPERLESS_TAG_USERS)

AFFINE_OWNERS   = {k: u for u, ks in _parse_rules(AFFINE_WS_OWNERS) for k in ks}

# Folder rules only on Nextcloud accounts flagged as shared (audit 2026-10-11,
# finding 15): brain users listed here, or connections with `shared_account`.
NC_SHARED_ACCOUNTS = parse_list(os.getenv("NC_SHARED_ACCOUNTS", ""))

# Paperless routes by the document's OWNER field (finding 15), tags override.
# PAPERLESS_USER_MAP: brain_user=paperless_username[,...]; the API token's own
# Paperless account is implicitly the primary user (INGEST_USER).
# PAPERLESS_UNOWNED_USER: documents with no owner (visible to everyone in
# Paperless) — default the primary user, as before.
# PAPERLESS_UNMATCHED: an owner we cannot map — "quarantine" (default: not
# indexed, any previous copy removed) or a brain user.
PAPERLESS_USER_MAP = parse_user_map(os.getenv("PAPERLESS_USER_MAP", ""))

PAPERLESS_UNOWNED_USER = (os.getenv("PAPERLESS_UNOWNED_USER") or INGEST_USER).strip().lower()

_pl_unmatched = (os.getenv("PAPERLESS_UNMATCHED") or "quarantine").strip().lower()

PAPERLESS_UNMATCHED = QUARANTINE if _pl_unmatched == "quarantine" else _pl_unmatched

# Bumped whenever the routing rules change meaning: the next Paperless run is a
# full scan, so documents that did not change in Paperless are re-routed too.
PAPERLESS_ROUTING_VERSION = "owner-v1"

def user_for_nc(href: str, default: str = "", apply_rules: bool = True) -> str:
    """Owner from the file's top-level folder under the WebDAV root.

    With one account per person the owner is simply whoever owns the account;
    the folder rules apply ONLY on a shared family account (`apply_rules`, see
    `nc_folder_rules_apply`), where each person has their own folder. On a
    personal account a folder «Bob» belongs to the account holder, not to Bob."""
    if apply_rules:
        m = re.search(r'/files/[^/]+/(.*)$', href)
        rel = (m.group(1) if m else href).lstrip('/')
        top = rel.split('/')[0].lower() if '/' in rel else ""
        for user, folders in NC_RULES:
            if top in folders:
                return user
    return default or INGEST_USER

def paperless_route(tag_names: list, owner_username: str = "",
                    token_username: str = "") -> tuple:
    """(brain user | QUARANTINE, reason). See brain_core.scopes.labels.paperless_owner."""
    return paperless_owner(tag_names, owner_username, tag_rules=PAPERLESS_RULES,
                           user_map=PAPERLESS_USER_MAP, token_username=token_username,
                           token_user=INGEST_USER, unowned_user=PAPERLESS_UNOWNED_USER,
                           unmatched_user=PAPERLESS_UNMATCHED)

def user_for_paperless(tag_names: list, owner_username: str = "",
                       token_username: str = "") -> str:
    """Brain user for a Paperless document; QUARANTINE ("") = do not index."""
    return paperless_route(tag_names, owner_username, token_username)[0]

def user_for_affine(ws_id: str) -> str:
    return AFFINE_OWNERS.get(ws_id, INGEST_USER)

def refresh_shared_config():
    """Re-read the single-instance connectors from the registry, once per cycle.

    Their credentials are used in dozens of places as module constants
    (NC_URL, PAPERLESS_TOKEN…). Reassigning them here, instead of rewriting every
    call, keeps the diff minimal and the behaviour identical when the registry
    is empty: shared_config() still falls back to the environment, i.e. to the
    values these constants were already initialised with.
    """
    try:
        # Nextcloud became per-account. `ingest_calendar` has been per-user since
        # 2026-09-03 and reads the `nextcloud` connection of its own owner
        # (see `caldav_creds`); these constants remain the THIRD step, the one for
        # CALDAV_OWNER, and are kept aligned with the first account.
        nc = connections("nextcloud")
        if nc:
            c = nc[0][1]
            config.NC_URL, config.NC_USER = c.get("url", config.NC_URL), c.get("user", config.NC_USER)
            config.NC_PASS, config.NC_PATH = c.get("password", config.NC_PASS), c.get("path", config.NC_PATH)
        c = shared_config("paperless")
        config.PAPERLESS_URL, config.PAPERLESS_TOKEN = c.get("url", config.PAPERLESS_URL), c.get("token", config.PAPERLESS_TOKEN)
        c = shared_config("siyuan")
        config.SIYUAN_URL, config.SIYUAN_TOKEN = c.get("url", config.SIYUAN_URL), c.get("token", config.SIYUAN_TOKEN)
        c = shared_config("affine")
        config.AFFINE_URL, config.AFFINE_TOKEN = c.get("url", config.AFFINE_URL), c.get("token", config.AFFINE_TOKEN)
        config.AFFINE_WS = c.get("workspace_id", config.AFFINE_WS)
    except Exception as e:
        log.warning(f"config condivisa non aggiornabile, resto sui valori correnti: {e}")
