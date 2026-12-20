# SPDX-License-Identifier: MPL-2.0
"""Backups of a person's OWN agents (SPEC §186): a versioned bundle file to
export and import, and the automatic copy in the person's own Nextcloud.

Nothing here publishes anything. The bundle is a file the person downloads
(or that lands in their own Nextcloud); an import is always private. Hub
publishing is a separate, explicit action that this module never takes.

BUNDLE (`format: "eri.agents-bundle"`, `version: 1`):

    {"format": "eri.agents-bundle", "version": 1, "exported_at": "<ISO UTC>",
     "agents": [{"id": "<agent id>", "archived": false,
                 "preset": {<the §17.7 preset: name, emoji, …, lang, i18n>},
                 "origin": null | {"source_key", "hub_ref", "hub_version",
                                   "hub_sha256", "base": {<installed preset>}},
                 "relink": {"servers": ["<tool server slug>", …], "knowledge": <n>}}]}

No owner, no user ids, no dates of use, no consent records, never a secret:
an agent holds tool NAMES, never credentials. The tool servers it uses are
named by slug in `relink.servers` — the placeholders to re-link: the tool
patterns (`mcp__<slug>__*`) stay in the agent and work again as soon as a
server with that slug is connected on the importing install.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from hashlib import sha256
from typing import Any, Dict, List, Optional, Tuple

from ..errors import ApiError
from . import service as svc
from . import studio
from .store import TRASH_DAYS

log = logging.getLogger("brain-assist.agents.backup")

FORMAT = "eri.agents-bundle"
VERSION = 1
MAX_BUNDLE_BYTES = 2_000_000
MAX_BUNDLE_AGENTS = 200
MODES = ("copy", "overwrite", "skip")
BACKUP_FILE = "eri-agents.json"
DEFAULT_FOLDER = "ERI/Backup"


# ── export ──────────────────────────────────────────────────────────────────

def entry_of(a: Dict[str, Any]) -> Dict[str, Any]:
    preset = studio.to_preset(a)
    origin = None
    sk = a.get("source_key")
    if a.get("hub_ref") or sk:
        origin = {"source_key": sk, "hub_ref": a.get("hub_ref"), "hub_version": a.get("hub_version"),
                  "hub_sha256": a.get("hub_sha256"), "base": None}
        if a.get("hub_base"):
            v = svc.store().version(a["id"], int(a["hub_base"]))
            if v is not None:
                origin["base"] = v["snapshot"]
    return {"id": a["id"], "archived": bool(a.get("archived")), "preset": preset, "origin": origin,
            "relink": {"servers": studio.servers_needed(preset.get("tools")),
                       "knowledge": len(preset.get("knowledge") or [])}}


def bundle(agents: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {"format": FORMAT, "version": VERSION,
            "exported_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "agents": [entry_of(a) for a in agents]}


def content_sha(b: Dict[str, Any]) -> str:
    """The bundle's identity without its date: the automatic backup writes
    only when something changed."""
    return sha256(json.dumps(b.get("agents") or [], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def editable_agents(acc: Any, owner: str, ids: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """The agents of `owner` (archived too) the caller may edit, in its space."""
    rows = svc.store().list([owner], include_public=False, archived=None, space_id=acc.space_id)
    rows = [a for a in rows if svc.can_edit(a, acc)]
    if ids:
        want = set(ids)
        rows = [a for a in rows if a["id"] in want]
    return rows


def personal_agents(user_id: str) -> List[Dict[str, Any]]:
    """The person's own personal-space agents (the automatic backup)."""
    return svc.store().list([user_id], include_public=False, archived=None, space_id=None)


# ── import ──────────────────────────────────────────────────────────────────

def parse(raw: Any) -> List[Dict[str, Any]]:
    """Bundle, single preset or list of presets/entries → entries."""
    if isinstance(raw, (str, bytes)):
        if len(raw) > MAX_BUNDLE_BYTES:
            raise ApiError(413, "agents.bundle_too_big", "the file is too large")
        try:
            raw = json.loads(raw)
        except ValueError:
            raise ApiError(422, "agents.bundle_invalid", "the file is not valid JSON")
    if len(json.dumps(raw, ensure_ascii=False)) > MAX_BUNDLE_BYTES:
        raise ApiError(413, "agents.bundle_too_big", "the file is too large")
    if isinstance(raw, dict) and "format" in raw:
        if raw.get("format") != FORMAT:
            raise ApiError(422, "agents.bundle_invalid", f"format must be {FORMAT}")
        v = raw.get("version")
        if not isinstance(v, int) or v < 1:
            raise ApiError(422, "agents.bundle_invalid", "version must be a positive integer")
        if v > VERSION:
            raise ApiError(422, "agents.bundle_version", "this file was made by a newer ERI: update first")
        items = raw.get("agents")
        if not isinstance(items, list):
            raise ApiError(422, "agents.bundle_invalid", "agents must be a list")
    elif isinstance(raw, dict):
        items = [raw]
    elif isinstance(raw, list):
        items = raw
    else:
        raise ApiError(422, "agents.bundle_invalid", "not an agents bundle nor a preset")
    if not items:
        raise ApiError(422, "agents.bundle_empty", "the file holds no agent")
    if len(items) > MAX_BUNDLE_AGENTS:
        raise ApiError(413, "agents.bundle_too_big", f"at most {MAX_BUNDLE_AGENTS} agents per file")
    out = []
    for it in items:
        if isinstance(it, dict) and isinstance(it.get("preset"), dict):
            out.append({"id": it.get("id") if isinstance(it.get("id"), str) else None,
                        "archived": bool(it.get("archived")), "preset": it["preset"],
                        "origin": it.get("origin") if isinstance(it.get("origin"), dict) else None})
        elif isinstance(it, dict):
            out.append({"id": None, "archived": False, "preset": it, "origin": None})
        else:
            out.append({"id": None, "archived": False, "preset": None, "origin": None})
    return out


def _conflict(e: Dict[str, Any], mine: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The owner's agent this entry would replace: same id, else same origin
    (installed from the same preset/hub item), else the same name."""
    if e.get("id"):
        hit = next((a for a in mine if a["id"] == e["id"]), None)
        if hit:
            return hit
    sk = (e.get("origin") or {}).get("source_key")
    if sk:
        hit = next((a for a in mine if a.get("source_key") == sk), None)
        if hit:
            return hit
    name = str((e.get("preset") or {}).get("name") or "").strip().casefold()
    return next((a for a in mine if str(a.get("name") or "").strip().casefold() == name), None) if name else None


def _free_name(name: str, taken: set) -> str:
    if name.casefold() not in taken:
        return name
    for n in range(2, 100):
        cand = f"{name[:svc.NAME_CHARS - 6]} ({n})"
        if cand.casefold() not in taken:
            return cand
    return name


def _meta_of(preset: Dict[str, Any], base: Optional[Dict[str, Any]], dropped: List[str]) -> Dict[str, Any]:
    meta = svc.with_summary(dict(base or {}), preset.get("summary"))
    meta = svc.with_keywords(meta, preset.get("keywords"))
    meta = svc.with_runs_on(meta, preset.get("runs_on"))
    lang = studio.norm_lang(preset.get("lang"))
    variants = studio.languages(preset)
    if lang and lang in variants:
        meta["lang"] = lang
        meta["i18n"] = variants
    if dropped:
        meta["unmapped_tools"] = dropped
    else:
        meta.pop("unmapped_tools", None)
    return meta


def run_import(entries: List[Dict[str, Any]], p: Any, acc: Any, owner: str, on_conflict: str = "copy",
               decisions: Optional[Dict[str, str]] = None, dry_run: bool = False) -> Dict[str, Any]:
    """Plans (dry run) or applies an import. One entry's error never stops
    the others. Every created or overwritten agent is private for a new one,
    keeps its visibility when overwritten, and gets a version."""
    if on_conflict not in MODES:
        raise ApiError(422, "agents.bundle_mode", "on_conflict: copy, overwrite or skip")
    decisions = {str(k): v for k, v in (decisions or {}).items()}
    for v in decisions.values():
        if v not in MODES:
            raise ApiError(422, "agents.bundle_mode", "decisions: copy, overwrite or skip")
    st = svc.store()
    known = svc.known_tools(p)
    have = _servers(p)
    mine = editable_agents(acc, owner)
    taken = {str(a.get("name") or "").casefold() for a in mine}
    results: List[Dict[str, Any]] = []
    counts = {"create": 0, "copy": 0, "overwrite": 0, "skip": 0, "error": 0}
    for i, e in enumerate(entries):
        r: Dict[str, Any] = {"index": i, "name": None, "action": None, "target": None, "agent_id": None,
                             "unmapped_tools": [], "missing_servers": [], "knowledge": 0, "error": None}
        results.append(r)
        pr = e.get("preset")
        try:
            if not isinstance(pr, dict):
                raise ApiError(422, "agents.preset_invalid", "a preset is a JSON object")
            fields, dropped = studio.portable(pr, p, known=known)
        except ApiError as err:
            r["action"], r["error"] = "error", err.code
            r["name"] = str((pr or {}).get("name") or "")[:80] if isinstance(pr, dict) else None
            counts["error"] += 1
            continue
        r["name"] = fields["name"]
        r["unmapped_tools"] = dropped
        r["missing_servers"] = [s for s in studio.servers_needed(fields.get("tools")) if s not in have]
        r["knowledge"] = len(fields.get("knowledge") or [])
        target = _conflict(e, mine)
        action = "create" if target is None else decisions.get(str(i), on_conflict)
        if target is not None:
            r["target"] = {"id": target["id"], "name": target["name"]}
        r["action"] = action
        counts[action] += 1
        if dry_run or action == "skip":
            continue
        if action == "overwrite":
            studio.ensure_baseline(target)
            fields["visibility"] = target.get("visibility") or "private"   # never published by an import
            fields["meta"] = _meta_of(pr, target.get("meta"), dropped)
            fields["archived"] = bool(e.get("archived"))
            st.update(target["id"], fields)
            a = st.get(target["id"])
            studio.record_version(a, p.user_id, "import (overwrite)")  # type: ignore[arg-type]
            r["agent_id"] = target["id"]
            continue
        # create / copy: a new private agent
        fields["name"] = _free_name(fields["name"], taken)
        taken.add(fields["name"].casefold())
        r["name"] = fields["name"]
        fields["visibility"] = "private"
        fields["archived"] = bool(e.get("archived"))
        meta = _meta_of(pr, {"source": "import"}, dropped)
        origin = e.get("origin") or {}
        sk = origin.get("source_key") if isinstance(origin.get("source_key"), str) else None
        if sk and (len(sk) > 300 or st.by_source(owner, sk) is not None):
            sk = None
        fields["meta"] = meta
        a = st.create(owner, fields, source_key=sk, **svc.space_fields(p))
        base_n = None
        ref = origin.get("hub_ref") if isinstance(origin.get("hub_ref"), str) else None
        if ref and isinstance(origin.get("base"), dict):
            base_n = st.add_version(a["id"], origin["base"], p.user_id, "hub base")
        studio.record_version(a, p.user_id, "import")
        if ref:
            st.set_hub(a["id"], ref[:300], _s(origin.get("hub_version")), _s(origin.get("hub_sha256")), base_n)
        r["agent_id"] = a["id"]
        mine.append(st.get(a["id"]))  # type: ignore[arg-type]
    return {"dry_run": dry_run, "results": results, "counts": counts}


def _s(v: Any) -> Optional[str]:
    return str(v)[:120] if isinstance(v, (str, int)) and str(v) else None


def _servers(p: Any) -> set:
    try:
        from ..mcp_client import registry as mcp
        from ..mcp_client import store as mcp_store
        return {s["slug"] for s in mcp_store.for_owners(mcp.owners_for(p))}
    except Exception:  # noqa: BLE001 - the Studio works without MCP
        return set()


# ── trash ───────────────────────────────────────────────────────────────────

def trash_view(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": row["id"], "owner": row["owner"], "name": row.get("name") or "",
            "emoji": row.get("emoji"), "color": row.get("color"),
            "description": row.get("description") or "", "deleted_at": row.get("deleted_at"),
            "deleted_by": row.get("deleted_by"),
            "purge_at": (row.get("deleted_at") or 0) + TRASH_DAYS * 86400}


# ── automatic copy in the person's Nextcloud ────────────────────────────────

def clean_folder(raw: Any) -> str:
    segs = [s.strip() for s in str(raw or "").replace("\\", "/").split("/") if s.strip()]
    for s in segs:
        if s in (".", "..") or len(s) > 120 or any(ord(ch) < 32 for ch in s):
            raise ApiError(422, "agents.backup_folder", "folder: plain folder names separated by /")
    return "/".join(segs)[:300]


async def backup_now(user_id: str, force: bool = False) -> Dict[str, Any]:
    """Writes the person's bundle to `<folder>/eri-agents.json` in their own
    Nextcloud when it changed (Nextcloud keeps the earlier copies in its file
    versions). Statuses: ok, unchanged, no_nextcloud, error."""
    from .. import docstores
    st = svc.store()
    prefs = st.backup_prefs(user_id)
    b = bundle(personal_agents(user_id))
    sha = content_sha(b)
    if sha == prefs.get("last_sha") and prefs.get("last_status") == "ok" and not force:
        return {"user_id": user_id, "status": "unchanged", "agents": len(b["agents"]), "path": prefs["last_path"]}
    status, path = "ok", None
    try:
        conf = await docstores.files_conf(user_id, writable=True)
        if conf is None:
            status = "no_nextcloud"
        else:
            folder = clean_folder(prefs.get("folder") or DEFAULT_FOLDER)
            fm = await docstores.resolve_folder(conf, folder)
            if fm.missing:
                await docstores.make_folders(conf, fm.path, fm.missing)
            data = (json.dumps(b, ensure_ascii=False, indent=2) + "\n").encode()
            await docstores.put_replace(conf, fm.path, BACKUP_FILE, data, "application/json")
            path = conf.display(f"{fm.path}/{BACKUP_FILE}")
    except docstores.StoreError as e:
        log.warning("agents backup of %s: %s", user_id, e)
        status = "error"
    st.set_backup_prefs(user_id, last_at=time.time(), last_status=status,
                        last_sha=sha if status == "ok" else prefs.get("last_sha"),
                        last_path=path or prefs.get("last_path"))
    return {"user_id": user_id, "status": status, "agents": len(b["agents"]), "path": path}


async def job(params: Dict[str, Any]) -> Dict[str, Any]:
    """`POST /v1/internal/jobs/agents-backup` (host cron, e.g. nightly): the
    copy of every person who turned it on, and the trash's expiry."""
    users = params.get("users") if isinstance(params.get("users"), list) else svc.store().backup_users()
    out: List[Tuple[str, str]] = []
    for uid in users:
        if params.get("dry_run"):
            out.append((uid, "dry_run"))
            continue
        r = await backup_now(str(uid), force=bool(params.get("force")))
        out.append((uid, r["status"]))
    expired = 0 if params.get("dry_run") else svc.store().expire_trash()
    bad = [u for u, s in out if s == "error"]
    return {"status": "error" if bad else "ok", "delivered": len([1 for _, s in out if s == "ok"]),
            "results": dict(out), "trash_expired": expired,
            "detail": f"errors: {', '.join(bad)}" if bad else None}
