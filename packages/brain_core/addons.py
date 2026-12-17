# SPDX-License-Identifier: MPL-2.0
"""Add-on manifest (`/.well-known/eri-addon.json`): what an add-on says about itself, and the reader.

An add-on is a separate service (finance, health, chef, ...) that serves one small JSON
document at `/.well-known/eri-addon.json`. The core API, brain-assist and the dashboard read it
instead of each carrying a hand-written list of «what a finance agent is». The contract is in
the SPEC (section «Add-on manifest»); this module validates a document, parses the install's
registry from the environment and fetches manifests with a short cache. Standard library only.

Registry (written by `./install.sh --add <name>`, or by hand):

    ERI_ADDONS=finance,health
    ERI_ADDON_FINANCE_URL=http://finance-agent:8000
    ERI_ADDON_FINANCE_TOKEN_FILE=/run/secrets/finance_key      (or ERI_ADDON_FINANCE_TOKEN)

The manifest is NOT secret (names, versions, tool names); the token, when present, is still sent
so a reverse proxy in front of the add-on can require it. An add-on that does not answer is
reported as such and contributes nothing: it never hides or breaks the rest.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

WELL_KNOWN = "/.well-known/eri-addon.json"
SCHEMA = 1
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_NAME = re.compile(r"^[a-z][a-z0-9_]{0,31}$")          # a module / capability name
_PAGE_ID = re.compile(r"^[a-z][a-z0-9-]{0,31}$")        # a dashboard tab id
_PATH = re.compile(r"^/[A-Za-z0-9._~!$&'()*+,;=:@/%-]{0,200}$")
MAX_TOOLS = 400
MAX_DOC_BYTES = 256 * 1024
CACHE_S = 60.0
TIMEOUT_S = 3.0


class ManifestError(ValueError):
    """A manifest that does not meet the contract; the message says which field."""


@dataclass(frozen=True)
class Manifest:
    id: str
    name: str
    version: str
    kind: str = "agent"
    transport: Dict[str, str] = field(default_factory=dict)
    tools: List[Dict[str, str]] = field(default_factory=list)
    capabilities: List[str] = field(default_factory=list)
    needs: List[str] = field(default_factory=list)
    pages: List[Dict[str, str]] = field(default_factory=list)
    hooks: Dict[str, str] = field(default_factory=dict)

    def public(self) -> Dict[str, Any]:
        """What `GET /v1/capabilities` lists: no tool descriptions, just names and counts."""
        return {"id": self.id, "name": self.name, "version": self.version, "kind": self.kind,
                "capabilities": list(self.capabilities), "needs": list(self.needs),
                "pages": [dict(p) for p in self.pages], "tools": len(self.tools)}


def _str(d: Mapping[str, Any], key: str, *, req: bool = True, maxlen: int = 120) -> str:
    v = d.get(key)
    if v is None and not req:
        return ""
    if not isinstance(v, str) or not v.strip() or len(v) > maxlen:
        raise ManifestError(f"{key}: a non-empty string of at most {maxlen} characters")
    return v.strip()


def _names(d: Mapping[str, Any], key: str) -> List[str]:
    raw = d.get(key, [])
    if not isinstance(raw, list) or len(raw) > 64:
        raise ManifestError(f"{key}: a list of at most 64 module names")
    out: List[str] = []
    for x in raw:
        if not isinstance(x, str) or not _NAME.match(x):
            raise ManifestError(f"{key}: {x!r} is not a module name (lowercase letters, digits, underscore)")
        if x not in out:
            out.append(x)
    return out


def validate(doc: Any) -> Manifest:
    """A `Manifest` from a decoded JSON document, or `ManifestError`."""
    if not isinstance(doc, dict):
        raise ManifestError("the manifest must be a JSON object")
    if doc.get("schema") != SCHEMA:
        raise ManifestError(f"schema: must be {SCHEMA}")
    mid = _str(doc, "id", maxlen=32)
    if not _ID.match(mid):
        raise ManifestError("id: lowercase letters, digits and dashes, at most 32 characters")
    kind = doc.get("kind", "agent")
    if kind not in ("agent", "infra"):
        raise ManifestError("kind: agent or infra")
    transport: Dict[str, str] = {}
    t = doc.get("transport")
    if t is not None:
        if not isinstance(t, dict) or t.get("type") not in ("openapi", "mcp") or not _PATH.match(str(t.get("path", ""))):
            raise ManifestError("transport: {type: openapi|mcp, path: '/...'}")
        transport = {"type": t["type"], "path": t["path"]}
    tools: List[Dict[str, str]] = []
    raw_tools = doc.get("tools", [])
    if not isinstance(raw_tools, list) or len(raw_tools) > MAX_TOOLS:
        raise ManifestError(f"tools: a list of at most {MAX_TOOLS} entries")
    for x in raw_tools:
        if not isinstance(x, dict) or not isinstance(x.get("name"), str) or not re.match(r"^[A-Za-z0-9_.:-]{1,80}$", x["name"]):
            raise ManifestError("tools: each entry is {name, description?}")
        tools.append({"name": x["name"], "description": str(x.get("description") or "")[:200]})
    pages: List[Dict[str, str]] = []
    raw_pages = doc.get("pages", [])
    if not isinstance(raw_pages, list) or len(raw_pages) > 32:
        raise ManifestError("pages: a list of at most 32 entries")
    for x in raw_pages:
        if not isinstance(x, dict) or not _PAGE_ID.match(str(x.get("id", ""))) or not _NAME.match(str(x.get("module", ""))):
            raise ManifestError("pages: each entry is {id: a dashboard tab id, module: a module name}")
        pages.append({"id": x["id"], "module": x["module"]})
    hooks: Dict[str, str] = {}
    raw_hooks = doc.get("hooks", {})
    if not isinstance(raw_hooks, dict):
        raise ManifestError("hooks: an object of name -> path")
    for k, v in raw_hooks.items():
        if k not in ("health", "erase", "export") or not isinstance(v, str) or not _PATH.match(v):
            raise ManifestError("hooks: health, erase and export, each a path starting with '/'")
        hooks[k] = v
    return Manifest(id=mid, name=_str(doc, "name"), version=_str(doc, "version", maxlen=40), kind=kind,
                    transport=transport, tools=tools, capabilities=_names(doc, "capabilities"),
                    needs=_names(doc, "needs"), pages=pages, hooks=hooks)


# ── registry (environment) ──────────────────────────────────────────────────

@dataclass(frozen=True)
class Registered:
    id: str
    url: str
    token: str = ""


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def registry(env: Optional[Mapping[str, str]] = None) -> List[Registered]:
    """The add-ons this install knows: ids from `ERI_ADDONS`, each with its URL (and token)."""
    e = os.environ if env is None else env
    out: List[Registered] = []
    for part in (e.get("ERI_ADDONS") or "").replace(";", ",").split(","):
        mid = part.strip().lower()
        if not mid or not _ID.match(mid) or any(r.id == mid for r in out):
            continue
        key = "ERI_ADDON_" + mid.upper().replace("-", "_")
        url = (e.get(key + "_URL") or "").strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            continue
        tok = (e.get(key + "_TOKEN") or "").strip() or _read((e.get(key + "_TOKEN_FILE") or "").strip())
        out.append(Registered(mid, url, tok))
    return out


# ── reader ──────────────────────────────────────────────────────────────────

_CACHE: Dict[str, Any] = {}


def fetch(reg: Registered, *, opener=None, now=time.monotonic) -> Dict[str, Any]:
    """`{"id", "url", "ok": bool, "manifest": Manifest|None, "error": str}`; cached for `CACHE_S`.
    Failures are cached too (shorter) so a dead add-on costs one timeout a minute, not one per request."""
    hit = _CACHE.get(reg.url)
    if hit and hit[0] > now():
        return hit[1]
    res: Dict[str, Any] = {"id": reg.id, "url": reg.url, "ok": False, "manifest": None, "error": ""}
    try:
        req = urllib.request.Request(reg.url + WELL_KNOWN, headers={"Accept": "application/json"})
        if reg.token:
            req.add_header("Authorization", "Bearer " + reg.token)
        with (opener or urllib.request.urlopen)(req, timeout=TIMEOUT_S) as r:
            raw = r.read(MAX_DOC_BYTES + 1)
        if len(raw) > MAX_DOC_BYTES:
            raise ManifestError("the manifest is larger than 256 KiB")
        m = validate(json.loads(raw.decode("utf-8")))
        if m.id != reg.id:
            raise ManifestError(f"the manifest says id {m.id!r}, the registry says {reg.id!r}")
        res.update(ok=True, manifest=m)
    except (urllib.error.URLError, OSError, ValueError, ManifestError) as e:    # json errors are ValueError
        res["error"] = type(e).__name__ + (": " + str(e)[:160] if isinstance(e, ManifestError) else "")
    _CACHE[reg.url] = (now() + (CACHE_S if res["ok"] else 15.0), res)
    return res


def fetch_all(env: Optional[Mapping[str, str]] = None, *, opener=None) -> List[Dict[str, Any]]:
    return [fetch(r, opener=opener) for r in registry(env)]


def capabilities_of(results: List[Dict[str, Any]]) -> List[str]:
    """The module names the reachable add-ons declare (what makes a tab appear)."""
    caps: List[str] = []
    for r in results:
        m = r.get("manifest")
        if r.get("ok") and m:
            for c in m.capabilities:
                if c not in caps:
                    caps.append(c)
    return caps


def reset_cache() -> None:
    _CACHE.clear()
