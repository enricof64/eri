# SPDX-License-Identifier: AGPL-3.0-only
"""Updating an agent installed from the hub or a packaged preset (SPEC §186.4).

The installed agent is the person's LOCAL copy: they edit it freely. Its
`hub_ref` keeps the link to where it came from, `hub_sha256` what was
installed, `hub_base` the version holding that installed snapshot. When the
hub's item changes, the person picks one of:

- `merge` — «Aggiorna mantenendo le mie modifiche»: three-way merge
  (`merge.merge`), conflicts resolved as mine and listed;
- `replace` — «Sostituisci»: the hub's version (mine stays in the versions);
- `ignore` — «Ignora»: this hub version is not offered again (a newer one is).

Tools the new version ADDS are enabled only if ticked (`accept_tools`),
with the install's rules for unverified hubs. Visibility never changes.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from ..agents import service as svc
from ..agents import studio
from ..errors import ApiError
from . import catalog, merge, permissions

MODES = ("merge", "replace", "ignore")


def _locate(ref: str) -> Tuple[str, str, str]:
    """(hub id, item id, where) of a `hub_ref`."""
    if ref.startswith(catalog.BUNDLED + "/"):
        return catalog.BUNDLED, ref.split("/", 1)[1], catalog.BUNDLED
    path = ref.split("@", 1)[0]
    if "/" not in path:
        raise ApiError(404, "hub.not_found", "the hub this agent came from is not known")
    where, iid = path.rsplit("/", 1)
    for hid, url in catalog.hub_urls():
        try:
            w = catalog.where_for_url(url)
        except ApiError:
            continue
        if w.lower() == where.lower() or catalog.canonical_repo(where).lower() == w.lower():
            return hid, iid, w
    raise ApiError(404, "hub.not_found", "the hub this agent came from is no longer configured")


async def _latest(a: Dict[str, Any], p: Any, commit: str = "") -> Dict[str, Any]:
    ref = a.get("hub_ref")
    if not ref:
        raise ApiError(422, "agents.not_from_hub", "this agent was not installed from a hub")
    hub, iid, _where = _locate(ref)
    from . import routes as hub_routes   # the item's own reader (lazy: routes import the agents)
    lang = (a.get("meta") or {}).get("lang")
    res = await hub_routes._resolve(hub, "agent", iid, lang, commit, p)
    res["hub"], res["iid"] = hub, iid
    return res


def _snapshot(res: Dict[str, Any], a: Dict[str, Any], p: Any) -> Tuple[Dict[str, Any], Optional[str],
                                                                    Dict[str, Dict[str, Any]]]:
    """The hub's version as this caller would install it (same language,
    unknown literal tools dropped), in the preset format."""
    meta = a.get("meta") or {}
    loc, chosen, variants = studio.localize(res["preset"], meta.get("lang"))
    fields, _dropped = studio.portable(loc, p)
    snap = {**fields, "visibility": a.get("visibility") or "private"}
    if isinstance(loc.get("summary"), str) and loc["summary"].strip():
        snap["summary"] = loc["summary"]
    kw = svc.clean_keywords(loc.get("keywords"))
    if kw:
        snap["keywords"] = kw
    if chosen:
        snap["lang"] = chosen
    return snap, chosen, variants


def _base(a: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not a.get("hub_base"):
        return None
    v = svc.store().version(a["id"], int(a["hub_base"]))
    return v["snapshot"] if v else None


def _new_tool_rows(perms: Dict[str, Any], tools: List[str]) -> List[Dict[str, Any]]:
    by = {e["tool"]: e for e in perms.get("entries", [])}
    return [{"tool": t, "group": (by.get(t) or {}).get("group"), "available": (by.get(t) or {}).get("available"),
             "needs_approval": (by.get(t) or {}).get("needs_approval")} for t in tools]


async def preview(a: Dict[str, Any], p: Any) -> Dict[str, Any]:
    res = await _latest(a, p)
    new, _lang, _variants = _snapshot(res, a, p)
    base = _base(a)
    local = studio.to_preset(a)
    declined = ((a.get("meta") or {}).get("consent") or {}).get("declined") or []
    m = merge.merge(base or new, new, local, declined) if base else merge.replace(new, new, local, declined)
    latest_sha = res["sha256"]
    return {"available": bool(latest_sha) and latest_sha != a.get("hub_sha256"),
            "ignored": (a.get("meta") or {}).get("hub_ignored") == latest_sha,
            "can_merge": base is not None, "hub": res["hub"], "verified": permissions.verified(res["hub"]),
            "current": {"version": a.get("hub_version"), "sha256": a.get("hub_sha256")},
            "latest": {"version": res["version"], "sha256": latest_sha, "commit": res["commit"]},
            "changes": m["changes"], "conflicts": m["conflicts"],
            "new_tools": _new_tool_rows(res["perms"], [t for t in m["new_tools"] if t != "*"]),
            "wants_all_tools": "*" in m["new_tools"], "removed_tools": m["removed_tools"]}


async def apply(a: Dict[str, Any], p: Any, mode: str, sha: str, commit: str = "",
                accept_tools: Optional[List[str]] = None, confirm_unverified: bool = False) -> Dict[str, Any]:
    if mode not in MODES:
        raise ApiError(422, "agents.update_mode", "mode: merge, replace or ignore")
    res = await _latest(a, p, commit)
    latest_sha = res["sha256"] or ""
    if (sha or "").strip().lower() != latest_sha:
        raise ApiError(409, "agents.hub_changed", "the agent changed in the hub since the review: look again")
    st = svc.store()
    meta = dict(a.get("meta") or {})
    if mode == "ignore":
        meta["hub_ignored"] = latest_sha
        st.update(a["id"], {"meta": meta})
        return {"agent": st.get(a["id"]), "mode": mode, "conflicts": [], "enabled_tools": [], "removed_tools": []}
    if latest_sha == a.get("hub_sha256"):
        raise ApiError(409, "agents.up_to_date", "this agent is already at the hub's version")
    new, chosen, variants = _snapshot(res, a, p)
    base = _base(a)
    if mode == "merge" and base is None:
        raise ApiError(409, "agents.hub_no_base", "the installed version is not kept: replace or ignore")
    local = studio.to_preset(a)
    consent = dict(meta.get("consent") or {})
    declined = list(consent.get("declined") or [])
    accepted = [str(t) for t in (accept_tools or [])]
    fn = merge.merge if mode == "merge" else merge.replace
    m = fn(base or new, new, local, declined, accepted)
    offered = [t for t in m["new_tools"] if t != "*"]
    unknown = [t for t in accepted if t not in offered]
    if unknown:
        raise ApiError(422, "hub.consent_unknown", f"not added by this update: {', '.join(unknown[:5])}")
    if accepted and not permissions.verified(res["hub"]):     # new tools of an unverified item
        permissions.gate(res["hub"], res["perms"], accepted, confirm_unverified)
    f = m["fields"]
    fields, dropped = studio.portable({**f, "visibility": a.get("visibility") or "private"}, p,
                                      keep_visibility=True)
    meta = svc.with_summary(meta, f.get("summary"))
    meta = svc.with_keywords(meta, f.get("keywords"))
    if chosen:
        meta["lang"], meta["i18n"] = chosen, variants
    if dropped:
        meta["unmapped_tools"] = dropped
    meta.pop("hub_ignored", None)
    consent.update({"tools": fields.get("tools"), "declined": declined + [t for t in offered if t not in accepted],
                    "version": res["version"], "at": time.time(), "by": p.user_id})
    meta["consent"] = consent
    fields["meta"] = meta
    studio.ensure_baseline(a)
    base_n = st.add_version(a["id"], new, p.user_id, f"hub {res['version'] or latest_sha[:8]}")
    st.update(a["id"], fields)
    b = st.get(a["id"])
    studio.record_version(b, p.user_id, f"hub update ({mode})")  # type: ignore[arg-type]
    ref = f"{res['where']}/{res['iid']}" + (f"@{res['commit']}" if res["commit"] else "")
    st.set_hub(a["id"], ref, res["version"], latest_sha, base_n)
    return {"agent": st.get(a["id"]), "mode": mode, "conflicts": m["conflicts"],
            "enabled_tools": [t for t in accepted if t in (fields.get("tools") or [])],
            "removed_tools": m["removed_tools"]}


async def restore_original(a: Dict[str, Any], p: Any) -> Dict[str, Any]:
    """Back to the item as it was installed, whatever was edited since (SPEC §814.6): the hub's or the packaged
    preset's current version, in the same language, with the tools the person consented to at install (never a tool
    they did not accept). The edited state stays in the versions. Without a source the first version is used."""
    st = svc.store()
    meta = dict(a.get("meta") or {})
    if a.get("hub_ref"):
        res = await _latest(a, p)
        new, chosen, variants = _snapshot(res, a, p)
        consented = (meta.get("consent") or {}).get("tools")
        if isinstance(consented, list) and isinstance(new.get("tools"), list):
            new = {**new, "tools": [t for t in new["tools"] if t in consented]}
        note = "restore original"
    else:
        versions = st.versions(a["id"])
        if not versions:
            raise ApiError(409, "agents.no_original", "this agent has no earlier version to go back to")
        new, chosen, variants, note = versions[-1]["snapshot"], None, {}, "restore first version"
        res = None
    f = {k: v for k, v in new.items()}
    fields, dropped = studio.portable({**f, "visibility": a.get("visibility") or "private"}, p, keep_visibility=True)
    meta = svc.with_summary(meta, f.get("summary"))
    meta = svc.with_keywords(meta, f.get("keywords"))
    if chosen:
        meta["lang"], meta["i18n"] = chosen, variants
    if dropped:
        meta["unmapped_tools"] = dropped
    else:
        meta.pop("unmapped_tools", None)
    fields["meta"] = meta
    studio.ensure_baseline(a)
    st.update(a["id"], fields)
    b = st.get(a["id"])
    studio.record_version(b, p.user_id, note)  # type: ignore[arg-type]
    if res is not None:
        st.set_hub(a["id"], a.get("hub_ref"), res["version"], res["sha256"] or None, a.get("hub_base"))
    return st.get(a["id"])  # type: ignore[return-value]
