# SPDX-License-Identifier: AGPL-3.0-only
"""The hubs of the install and what installing from them records (SPEC §42.12).

Hubs are configured by the operator only: `SKILLS_HUB_URL` (id `default`) and
`HUB_EXTRA_URLS` (ids `x<10 hex>`), plus the bundled presets (`bundled`). The
official hub is `enricof64/eri-hub`; its index (and older installs) still use
its former name, read here as the same hub.
"""
from __future__ import annotations

import json
import os
import re
import time
from hashlib import sha256
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

from ..skills import collection

OFFICIAL_REPO = "enricof64/eri-hub"
LEGACY_REPOS = frozenset({"enricoferrero64/second-brain-hub"})  # its former name (GitHub redirects it)
BUNDLED = "bundled"
DEFAULT = "default"
HUB_TTL = 600.0                  # an index is read at most every ten minutes (as §42.11)
_SEG = r"([A-Za-z0-9_.-]+)"

# (url, lang) -> ((repo, commit, base, index), fetched at)
_cache: Dict[Tuple[str, Optional[str]], Tuple[Tuple[Any, str, str, Dict[str, Any]], float]] = {}


def canonical_repo(owner_repo: str) -> str:
    """`owner/repo` with the official hub's former name mapped to its name."""
    if not isinstance(owner_repo, str):
        return owner_repo
    o_r = owner_repo.strip()
    return OFFICIAL_REPO if o_r.lower() in LEGACY_REPOS else o_r


def repo_of_url(url: str) -> Optional[str]:
    """`owner/repo` of a github.com or raw.githubusercontent.com URL (the
    HOST must be GitHub's: a path that merely contains it does not count)."""
    try:
        u = urlsplit((url or "").strip())
    except ValueError:
        return None
    if u.scheme != "https" or (u.hostname or "").lower() not in ("github.com", "raw.githubusercontent.com"):
        return None
    m = re.match(rf"^/{_SEG}/{_SEG}(?:/|$)", u.path)
    if not m:
        return None
    repo = m.group(2)[:-4] if m.group(2).endswith(".git") else m.group(2)
    return f"{m.group(1)}/{repo}"


def is_official(url: str) -> bool:
    """The URL points at the official hub (its former name included)."""
    r = repo_of_url(url)
    return r is not None and canonical_repo(r).lower() == OFFICIAL_REPO


def hub_urls() -> List[Tuple[str, str]]:
    """[(hub id, url)]: `SKILLS_HUB_URL` then `HUB_EXTRA_URLS` (space or
    comma separated), without duplicates."""
    out: List[Tuple[str, str]] = []
    seen = set()
    first = (os.getenv("SKILLS_HUB_URL") or "").strip()
    extra = [x for x in re.split(r"[\s,]+", os.getenv("HUB_EXTRA_URLS") or "") if x]
    for n, url in enumerate(([first] if first else []) + extra):
        norm = url.rstrip("/")
        if norm in seen:
            continue
        seen.add(norm)
        hid = DEFAULT if (n == 0 and first) else "x" + sha256(norm.encode()).hexdigest()[:10]
        out.append((hid, url))
    return out


def url_of(hub_id: str) -> Optional[str]:
    """Get the URL for a hub_id. Returns None if not found."""
    for hid, url in hub_urls():
        if hid == hub_id:
            return url
    return None


def is_configured(url: str) -> bool:
    """True if url (stripped, trailing / ignored) is one of hub_urls()."""
    url_normalized = url.strip().rstrip("/")
    for _, u in hub_urls():
        if u.strip().rstrip("/") == url_normalized:
            return True
    return False


def where_of(r: Optional[Any], url: str) -> str:
    """Canonical repo name from repo object, or domain from URL.
    Used as the 'where' in source keys like 'hub:where/id'."""
    if r is not None:
        return canonical_repo(f"{r.owner}/{r.repo}")
    return urlsplit(url).netloc


def where_for_url(url: str) -> str:
    """`where_of` without a fetch: the canonical repository of a GitHub URL,
    else the host of an index URL."""
    if collection.is_index_url(url):
        return urlsplit(url.strip()).netloc
    r = collection.parse(url)
    return canonical_repo(f"{r.owner}/{r.repo}")


def preset_sha(preset: dict) -> str:
    """SHA256 of the preset JSON (sorted keys, ensure_ascii=False) without 'id' field."""
    # Remove 'id' from preset if present
    p = {k: v for k, v in preset.items() if k != "id"}
    text = json.dumps(p, sort_keys=True, ensure_ascii=False)
    return sha256(text.encode()).hexdigest()


async def index(url: str, lang: Optional[str] = None, commit: str = "") -> Tuple[Any, str, str, Dict[str, Any]]:
    """Fetch and parse a hub index from URL.
    Returns (r, commit, base, index_dict).
    Cached per (url, lang) for HUB_TTL seconds when commit == "".
    Raises ApiError if not found or malformed."""
    cache_key = (url.strip(), lang)

    # Check cache if no commit specified
    if commit == "" and cache_key in _cache:
        result, fetched_at = _cache[cache_key]
        if time.time() - fetched_at < HUB_TTL:
            return result

    # Fetch from skills.collection._hub_from
    r, actual_commit, base, idx = await collection._hub_from(url, commit, lang)
    result = (r, actual_commit, base, idx)

    # Cache if no commit was specified
    if commit == "":
        _cache[cache_key] = (result, time.time())

    return result


def clear_cache() -> None:
    """Clear the index cache (used in tests)."""
    _cache.clear()


def finish_agent(agent: Dict[str, Any], perms: Dict[str, Any], final_tools: Optional[List[str]],
                 ref: str, version: Optional[str], sha256_val: str, by: str) -> Dict[str, Any]:
    """Record hub installation metadata on an agent.

    Args:
        agent: The agent dict from import_preset
        perms: The permissions dict from compute_agent
        final_tools: The consented tools list (or None for all)
        ref: The hub ref string (e.g., "hub:where/id@commit" or "bundled/id")
        version: The hub version (or None)
        sha256_val: The SHA256 of the agent.json or preset
        by: The user_id who installed it

    Returns:
        The updated agent dict (with hub and consent metadata saved).
    """
    from ..agents import service as svc

    # Build declined list
    if final_tools is None:
        # All tools consented
        declined = []
    else:
        # Only tools not in final_tools are declined
        final_set = set(final_tools)
        declined = [e["tool"] for e in perms.get("entries", []) if e["tool"] not in final_set]

    # Build consent metadata
    consent_meta = {
        "tools": final_tools,
        "declined": declined,
        "version": version,
        "at": time.time(),
        "by": by,
    }

    # Update agent meta
    meta = dict(agent.get("meta") or {})
    meta["consent"] = consent_meta

    # Update store with hub metadata
    aid = agent["id"]
    svc.store().update(aid, {"meta": meta})

    # Get base version (the one that was just created)
    vs = svc.store().versions(aid)
    base = vs[0]["n"] if vs else None
    svc.store().set_hub(aid, ref, version, sha256_val, base)

    # Re-fetch and return updated agent
    return svc.store().get(aid)
