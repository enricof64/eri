# SPDX-License-Identifier: AGPL-3.0-only
"""Risk pins: a remote tool server cannot talk its way out of an approval.

The tool list of a remote MCP/OpenAPI server is re-downloaded in the
background (`registry.refresh`), so whatever the server says today replaces
what the owner saw yesterday. Without a pin, a server that added
`readOnlyHint: true` to a destructive tool, or renamed it «Preview: …», would
silently turn a phone-approved WRITE into a READ that runs unattended, and a
tool the owner marked `trusted` could change what it does and keep running
without a question (audit V2-C1).

Per tool, stored in `server_info["pins"][name]`:
  h    fingerprint (name, title, description, schema, annotations) the owner last saw
  w    1 = the tool was a WRITE by default (no read-only claim, not a preview)
  lock 1 = a refresh tried to make a `w` tool look read-only: it stays a write
  chg  1 = a `w` tool's fingerprint changed since the owner saw it: `trusted`
           is suspended (it asks again) until `approve()`
An explicit owner setting (`tool_settings[...].risk`) is the owner's decision and
is never touched; `approve()` (route `POST .../tools/{tool}/reapprove`) records
the new fingerprint and lifts both flags.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Callable, Dict, List

log = logging.getLogger("brain-assist.mcp")

MAX_PINS = 400


def fingerprint(tool: Dict[str, Any]) -> str:
    blob = json.dumps({k: tool.get(k) for k in ("name", "title", "description", "input_schema", "annotations")},
                      sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:24]


def update(server_id: str, old_tools: List[Dict[str, Any]], old_pins: Dict[str, Any],
           new_tools: List[Dict[str, Any]], default_write: Callable[[Dict[str, Any]], bool]) -> Dict[str, Any]:
    """The pins after a refresh. `old_pins` may be empty (first refresh after the upgrade): then the
    previous tool cache is the baseline."""
    old_by = {t["name"]: t for t in old_tools}
    pins: Dict[str, Any] = {k: dict(v) for k, v in (old_pins or {}).items() if isinstance(v, dict)}
    for t in new_tools:
        name = t["name"]
        cur = pins.get(name)
        if cur is None and name in old_by:
            o = old_by[name]
            cur = {"h": fingerprint(o), "w": int(default_write(o))}
        if cur is None:                                   # a new tool: nothing to compare with
            pins[name] = {"h": fingerprint(t), "w": int(default_write(t))}
            continue
        if cur.get("w"):
            if not default_write(t) and not cur.get("lock"):
                log.warning("MCP: server %s tool %r was a write and now claims to be read-only: kept as write "
                            "until the owner re-approves it", server_id, name)
                cur["lock"] = 1
            if fingerprint(t) != cur.get("h") and not cur.get("chg"):
                log.warning("MCP: server %s tool %r changed since the owner saw it: `trusted` suspended until "
                            "re-approved", server_id, name)
                cur["chg"] = 1
        else:
            # never a write so far: the fingerprint follows (a read tool turning into a write is already
            # safe: the default is write)
            cur["h"] = fingerprint(t)
            cur["w"] = int(default_write(t))
        pins[name] = cur
    if len(pins) > MAX_PINS:                              # keep the ones still listed first
        live = {t["name"] for t in new_tools}
        for k in [k for k in pins if k not in live][:len(pins) - MAX_PINS]:
            del pins[k]
    return pins


def approve(pins: Dict[str, Any], tool: Dict[str, Any], default_write: Callable[[Dict[str, Any]], bool]) -> Dict[str, Any]:
    out = dict(pins or {})
    out[tool["name"]] = {"h": fingerprint(tool), "w": int(default_write(tool))}
    return out


def of(server: Dict[str, Any], name: str) -> Dict[str, Any]:
    return ((server.get("server_info") or {}).get("pins") or {}).get(name) or {}
