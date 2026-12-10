# SPDX-License-Identifier: AGPL-3.0-only
"""External share links (SPEC §861): `share_stage`, `share_create`, `share_list`, `share_revoke`.

A link leaves the person's account and is public to whoever holds it, so it is built in two steps, and the person
sees WHAT will leave before anything does:

1. `share_stage` collects the files (the person's own Nextcloud files, the files attached to this conversation,
   Paperless documents the Brain lets them read) and changes nothing. It returns the preview and sets the `share`
   confirmation card (names, sizes, where each comes from, expiry, password, download limit). The draft holds
   references and sizes, never bytes.
2. `share_create` runs only with `confirm_id` in a LATER turn whose user text is a yes (`files._take_draft`: bound
   to person, token and session, 10 minutes, single use). Every file is fetched again, checked again (a `nobrain`
   tag, a size that changed since the preview), passed through the attachment gate (`channel="share"`: only a
   `delivered` verdict counts) and uploaded to the operator's Pingvin Share X. ONE file missing, changed or blocked
   aborts the whole share: a link that carries a silent subset of what was approved is worse than none.

`share_list` shows the caller's own live links, `share_revoke` deletes one (two-step). Pingvin has ONE service
account for everybody, so ownership is the ledger in `share_links.py`, never Pingvin's own list.

Who: only people allowed by `SHARE_OWNERS` (default: the installation's owner), in a private conversation of a
person profile (`files.allowed`: not the secretary, not a couple group, not a `family` token). Not configured
(`PINGVIN_URL`, `PINGVIN_USER`, `PINGVIN_PASSWORD_FILE`) or no gate = the tools are not even offered.
"""
from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from .. import attachment_gate, attachments, authz, brain, docstores, doc_files, idempotency, share_links
from ..docstores import StoreError
from ..errors import ApiError
from ..untrusted import wrap_untrusted
from . import ServerTool, ToolContext, clip, register, report
from . import files as ftools
from . import nextcloud as nct

log = logging.getLogger("brain-assist.share")

CREATE = "share_create"
_PL_ID = re.compile(r"^(?:paperless:)?(\d{1,12})$")
SRC_LABEL = {"nextcloud": "Nextcloud", "attachment": "attached to this chat", "paperless": "Paperless"}


def _lab(s: str, n: int = 80) -> str:
    return attachment_gate._label(s, n)


def _owners() -> Tuple[str, ...]:
    return authz.owners("SHARE_OWNERS")


def _offered(principal: Any) -> bool:
    uid = (getattr(principal, "user_id", "") or "").strip().lower()
    return share_links.configured() and bool(uid) and uid in _owners() and not str(
        getattr(principal, "token_name", "")).startswith("channel:")


def _check(ctx: ToolContext) -> Optional[str]:
    if not share_links.configured():
        return "Share links are not set up on this server."
    if not ftools.allowed(ctx) or ctx.principal.user_id not in _owners():
        return "Creating share links is not available from this profile."
    if ctx.session is None or not getattr(ctx.session, "id", ""):
        return "Share links need a conversation with the user."
    return None


def _as_list(v: Any) -> List[str]:
    if isinstance(v, str):
        v = [v] if v.strip() else []
    return [str(x).strip() for x in (v or []) if str(x).strip()]


def _days(args: Dict[str, Any]) -> Tuple[int, str]:
    raw = args.get("expires_days")
    if raw in (None, ""):
        return share_links.DEFAULT_DAYS, ""
    try:
        d = int(raw)
    except (TypeError, ValueError):
        return 0, "expires_days must be a whole number of days."
    if d < 1:
        return 0, "expires_days must be at least 1."
    if d > share_links.max_days():
        return 0, (f"A link can last at most {share_links.max_days()} days here; there are no permanent links. "
                   "Ask the user for a shorter time.")
    return d, ""


# ── resolving one source into (name, size) ──────────────────────────────────

class Item(dict):
    """{src, ref, name, size} — the whole of what a draft remembers about a file."""


async def _resolve_nextcloud(ctx: ToolContext, conf, path_raw: str) -> Tuple[Optional[Item], str]:
    from .. import project_folders
    path = nct.norm_path(path_raw)
    if path == "/":
        return None, "Give the file's path (nextcloud_list finds it)."
    e = await project_folders.stat(conf, path)
    if e is None:
        return None, f"{conf.display(path)} does not exist."
    if e.is_dir:
        return None, f"{conf.display(path)} is a folder: share its files one by one (nextcloud_list shows them)."
    if await nct.tagged_nobrain(conf, path):
        return None, (f"«{_lab(e.name)}» carries the «nobrain» tag in Nextcloud and is never shared by ERI. "
                      "Tell the user; do not try to get around it.")
    return Item(src="nextcloud", ref=path, name=attachments.safe_filename(e.name), size=int(e.size or 0)), ""


def _resolve_attachment(ctx: ToolContext, ref: str) -> Tuple[List[Item], str]:
    cur = attachments.current(ctx.session)
    if ref.lower() in ("all", "*"):
        sel = cur
    else:
        a = attachments.find(ctx.session, ref)
        sel = [a] if a is not None else []
    if not sel:
        return [], attachments_gone(ref)
    return [Item(src="attachment", ref=a.id, name=attachments.safe_filename(a.name), size=a.size) for a in sel], ""


def attachments_gone(ref: str) -> str:
    return (f"«{_lab(ref, 40)}» is not attached to this conversation (or it expired after 10 minutes): "
            "ask the user to share it again.")


async def _resolve_paperless(ctx: ToolContext, ref: str) -> Tuple[Optional[Item], str]:
    m = _PL_ID.match(ref.strip())
    if not m:
        return None, f"«{_lab(ref, 30)}» is not a Paperless document id (a number, or «paperless:123»)."
    n = m.group(1)
    try:
        doc = await brain.document(f"paperless:{n}", ctx.principal.user_id)     # the Brain's own access check
    except ApiError:
        return None, f"Paperless document {n} is not available to this user."
    if not isinstance(doc, dict) or str(doc.get("source") or "").lower() != "paperless":
        return None, f"Paperless document {n} is not available to this user."
    conf = await docstores.paperless_conf()
    if conf is None:
        return None, "Paperless is not configured on the server."
    try:
        r = await docstores._pl(conf, "GET", f"/api/documents/{n}/metadata/")
    except StoreError as e:
        return None, str(e)
    meta = r.json() if r.status_code == 200 else {}
    name = str(meta.get("original_filename") or doc.get("title") or f"document-{n}")
    return Item(src="paperless", ref=n, name=attachments.safe_filename(name),
                size=int(meta.get("original_size") or 0)), ""


# ── share_stage ─────────────────────────────────────────────────────────────

def _unique(items: List[Item]) -> None:
    seen: Dict[str, int] = {}
    for it in items:
        key = it["name"].casefold()
        if key in seen:
            seen[key] += 1
            it["name"] = docstores._variant(it["name"], seen[key])
        else:
            seen[key] = 1


def _pw_line(password: str) -> str:
    return "password: yes (generated, shown after approval)" if password else "password: none"


def _preview(items: List[Item], days: int, password: str, max_views: int) -> str:
    total = sum(i["size"] for i in items)
    rows = "\n".join(f"- {_lab(i['name'], 70)} — {attachments.human_size(i['size'])} — {SRC_LABEL[i['src']]}"
                     for i in items)
    return (f"Create a PUBLIC download link for {len(items)} file(s), {attachments.human_size(total)} in all?\n"
            f"{rows}\nExpires in {days} day(s); {_pw_line(password)}; "
            + (f"limited to {max_views} view(s)" if max_views else "no view limit")
            + ". Anyone with the link can download these files. Each file is scanned first.")


async def _stage(ctx: ToolContext, args: Dict[str, Any]) -> str:
    err = _check(ctx)
    if err:
        return err
    if not attachment_gate.enabled():
        return "Share links are not available: the attachment gate is not configured (a file is never shared unscanned)."
    days, why = _days(args)
    if why:
        return why
    try:
        max_views = max(0, min(int(args.get("max_views") or 0), 10000))
    except (TypeError, ValueError):
        return "max_views must be a whole number."
    pw_arg = args.get("password")
    password = ""
    if isinstance(pw_arg, str) and pw_arg.strip() and pw_arg.strip().lower() not in ("true", "yes", "generate"):
        password = pw_arg.strip()
        if not 3 <= len(password) <= 30:
            return "A password must have 3 to 30 characters."
    elif pw_arg is True or (isinstance(pw_arg, str) and pw_arg.strip().lower() in ("true", "yes", "generate")):
        password = secrets.token_urlsafe(9)
    title = str(args.get("title") or "").strip()[:30]
    nc_paths, att_refs, pl_refs = (_as_list(args.get("nextcloud")), _as_list(args.get("attachments")),
                                   _as_list(args.get("paperless")))
    if not (nc_paths or att_refs or pl_refs):
        return "Nothing to share: give nextcloud paths, attachments or Paperless document ids."
    items: List[Item] = []
    problems: List[str] = []
    try:
        if nc_paths:
            conf = await docstores.nextcloud_conf(ctx.principal.user_id)
            if conf is None:
                problems.append(ftools.NC_NOT_LINKED)
            else:
                for p in nc_paths:
                    it, w = await _resolve_nextcloud(ctx, conf, p)
                    items.append(it) if it else problems.append(w)
        for r in att_refs:
            got, w = _resolve_attachment(ctx, r)
            items.extend(got)
            if w:
                problems.append(w)
        for r in pl_refs:
            it, w = await _resolve_paperless(ctx, r)
            items.append(it) if it else problems.append(w)
    except StoreError as e:
        report(source="nextcloud", err="nextcloud.error")
        return f"Could not read the files: {e}"
    if problems:
        return "Nothing staged. " + " ".join(problems[:6])
    seen_ids, uniq = set(), []
    for it in items:                       # the same file named twice is one file
        k = (it["src"], it["ref"])
        if k not in seen_ids:
            seen_ids.add(k)
            uniq.append(it)
    items = uniq
    if len(items) > share_links.max_files():
        return f"At most {share_links.max_files()} files per link."
    for it in items:
        if it["size"] <= 0:
            return f"«{_lab(it['name'])}» is empty or its size is unknown: it cannot be shared."
        if it["size"] > share_links.max_file_bytes():
            return (f"«{_lab(it['name'])}» is {attachments.human_size(it['size'])}; the limit is "
                    f"{attachments.human_size(share_links.max_file_bytes())} per file.")
    total = sum(i["size"] for i in items)
    if total > share_links.max_total_bytes():
        return f"{attachments.human_size(total)} in all; the limit is {attachments.human_size(share_links.max_total_bytes())} per link."
    _unique(items)
    # a new staging replaces the earlier one of this conversation: one open draft, one card
    for k in [k for k, d in ftools.DRAFTS.items() if d.tool == CREATE and d.user_id == ctx.principal.user_id
              and d.session_id == ctx.session.id]:
        ftools.DRAFTS.pop(k, None)
    d = ftools.Draft(id=uuid.uuid4().hex[:8], tool=CREATE, user_id=ctx.principal.user_id,
                     token_name=ctx.principal.token_name, session_id=ctx.session.id, turn_id=ctx.turn_id, files=[],
                     params={"items": list(items), "days": days, "password": password, "max_views": max_views,
                             "title": title})
    ftools.DRAFTS[d.id] = d
    summary = _preview(items, days, password, max_views)
    # the card names THIS tool: staging is not an effect (idempotency claim released, no undo row)
    ctx.confirm = {"id": d.id, "tool": "share_stage", "text": summary, "kind": "share",
                   "share": {"files": [{"name": _lab(i["name"], 120), "size": i["size"], "source": i["src"]} for i in items],
                             "total": total, "expires_days": days, "password": bool(password),
                             "max_views": max_views}}
    report(results=len(items), source="share:draft")
    table = "\n".join(f"{_lab(i['name'], 70)} | {attachments.human_size(i['size'])} | {SRC_LABEL[i['src']]}" for i in items)
    return (f"NOT DONE YET — needs the user's confirmation.\n" + wrap_untrusted("files to share", "name | size | from\n" + table)
            + f"\nExpires in {days} day(s); {_pw_line(password)}; "
            + (f"limited to {max_views} view(s)" if max_views else "no view limit") + ".\n"
            f"Read this to the user: anyone with the link can download these files. A card with Approve/Cancel is shown. "
            f"Only if their NEXT message is a yes, call {CREATE} with confirm_id=\"{d.id}\" (valid 10 minutes). "
            f"To change the expiry, password, limit or files, call share_stage again.")


# ── share_create ────────────────────────────────────────────────────────────

async def _fetch(ctx: ToolContext, conf, it: Item) -> Tuple[Optional[bytes], str]:
    """The bytes of one staged file, re-checked. (None, reason) when it cannot be shared any more."""
    name = _lab(it["name"], 60)
    try:
        if it["src"] == "attachment":
            a = attachments.find(ctx.session, it["ref"])
            if a is None:
                return None, "no longer attached to the conversation"
            data = a.data
        elif it["src"] == "nextcloud":
            if conf is None:
                return None, "Nextcloud is not linked"
            from .. import project_folders
            if await nct.tagged_nobrain(conf, it["ref"]):
                return None, "now carries the «nobrain» tag"
            _e, data = await project_folders.download(conf, it["ref"], share_links.max_file_bytes())
        else:
            doc = await brain.document(f"paperless:{it['ref']}", ctx.principal.user_id)   # access, again
            if not isinstance(doc, dict) or str(doc.get("source") or "").lower() != "paperless":
                return None, "not available to this user any more"
            pconf = await docstores.paperless_conf()
            if pconf is None:
                return None, "Paperless is not configured"
            data = await doc_files._get(f"{pconf.url}/api/documents/{it['ref']}/download/", cap=share_links.max_file_bytes(),
                                        params={"original": "true"}, headers={"Authorization": f"Token {pconf.token}"})
    except (StoreError, ApiError) as e:
        return None, str(e)[:80]
    if len(data) != it["size"]:
        return None, "changed since the preview"
    return data, ""


async def _create(ctx: ToolContext, args: Dict[str, Any]) -> str:
    err = _check(ctx)
    if err:
        return err
    cid = str(args.get("confirm_id") or "").strip()
    if not cid:
        return "Use share_stage first: it shows the user what will be shared, and returns the confirm_id."
    d, w = ftools._take_draft(ctx, CREATE, cid)
    if d is None:
        return w
    if not attachment_gate.enabled():
        return "Nothing shared: the attachment gate is not configured, and a file is never shared unscanned."
    p = d.params
    uid = ctx.principal.user_id
    conf = await docstores.nextcloud_conf(uid) if any(i["src"] == "nextcloud" for i in p["items"]) else None
    got: List[Tuple[str, bytes]] = []
    blocked: List[str] = []
    for it in p["items"]:
        data, why = await _fetch(ctx, conf, it)
        if data is None:
            blocked.append(f"«{_lab(it['name'], 50)}» ({why})")
            continue
        v = await asyncio.to_thread(attachment_gate.scan, uid, it["name"], data, sender="", channel="share")
        if v.verdict != "delivered":
            blocked.append(f"«{_lab(it['name'], 50)}» — {v.verdict}: {_lab(v.reason or 'not accepted', 40)}")
            continue
        got.append((it["name"], data))
    if blocked:
        report(source="pingvin", err="share.aborted")
        return clip("NOTHING WAS SHARED: the link would not have held everything the user approved. Not shareable now: "
                    + "; ".join(blocked[:10]) + ". Tell the user, and offer to stage the rest again.", 1500)
    try:
        made = await share_links.create_share(got, days=p["days"], password=p["password"], max_views=p["max_views"],
                                              title=p["title"])
    except share_links.PingvinError as e:
        report(source="pingvin", err="pingvin.error")
        return f"Nothing was shared: {e}"
    try:
        share_links.ledger_add(made.id, uid, made.expires, [n for n, _d in got], bool(p["password"]))
    except Exception:  # noqa: BLE001 — a link nobody can list or revoke must not exist: take it back
        log.exception("share ledger write failed")
        try:
            await share_links.delete_share(made.id)
        except share_links.PingvinError:
            pass
        return "Nothing was shared: the share could not be recorded."
    report(source="pingvin", results=len(got))
    log.info("SHARE_CREATE user=%s files=%d bytes=%d days=%d protected=%s", uid, len(got), sum(len(b) for _n, b in got),
             p["days"], bool(p["password"]))
    out = [f"Link created: {made.link}",
           f"{len(got)} file(s), expires in {p['days']} day(s)" + (f", limited to {p['max_views']} view(s)" if p["max_views"] else "") + ".",
           "Files: " + "; ".join(_lab(n, 60) for n, _d in got[:15])]
    if p["password"]:
        out.append(f"Password: {p['password']} (shown once and not stored; send it by another channel than the link).")
    out.append(f"To cancel it early: share_revoke with this link. Share it only with the people it is meant for.")
    return clip("\n".join(out), 1800)


# ── share_list / share_revoke ───────────────────────────────────────────────

async def _list(ctx: ToolContext, args: Dict[str, Any]) -> str:
    err = _check(ctx)
    if err:
        return err
    rows = share_links.ledger_active(ctx.principal.user_id)
    if not rows:
        return "No active share links."
    extra = await share_links.views_of([r["id"] for r in rows])
    out = []
    for r in rows[:30]:
        left = max(0, int((r["expires"] - time.time()) // 3600))
        v = extra.get(r["id"]) or {}
        views = f", {v['views']} view(s)" if v.get("views") is not None else ""
        lim = f" of {v['max_views']}" if v.get("max_views") and views else ""
        out.append(f"{share_links.link_for(r['id'])} — {len(r['files'])} file(s), expires in {left // 24}d {left % 24}h"
                   f"{views}{lim}{', password' if r['protected'] else ''}: "
                   + ", ".join(_lab(n, 40) for n in r["files"][:5]))
    report(source="pingvin", results=len(rows))
    return clip(f"{len(rows)} active link(s):\n" + wrap_untrusted("share links", "\n".join(out)), 4000)


async def _revoke(ctx: ToolContext, args: Dict[str, Any]) -> str:
    err = _check(ctx)
    if err:
        return err
    uid = ctx.principal.user_id
    cid = str(args.get("confirm_id") or "").strip()
    if cid:
        d, w = ftools._take_draft(ctx, "share_revoke", cid)
        if d is None:
            return w
        sid = d.params["id"]
        if share_links.ledger_get(sid, uid) is None:        # again at the moment of the action
            return "That link is not among your active links."
        try:
            await share_links.delete_share(sid)
        except share_links.PingvinError as e:
            return f"Not revoked: {e}"
        share_links.ledger_revoked(sid, uid)
        report(source="pingvin", results=1)
        return "Link revoked: it no longer works and its files were deleted from the share service."
    sid = share_links.id_from(str(args.get("link") or args.get("id") or ""))
    row = share_links.ledger_get(sid, uid) if sid else None
    if row is None:
        return "That link is not among your active links (share_list shows them)."
    summary = (f"Revoke the link {share_links.link_for(sid)} ({len(row['files'])} file(s))? It stops working at once "
               "and cannot be restored.")
    return ftools._new_draft(ctx, "share_revoke", [], {"id": sid}, summary)


# ── registry ────────────────────────────────────────────────────────────────

_TWO_STEP = ("Changes nothing on the first call; only if the user's NEXT message is a yes, call again with confirm_id.")
TOOLS = [
    ServerTool("share_stage",
               "FIRST step of creating a public download link (Pingvin). Collects the files and shows the user a preview "
               "card: nextcloud = paths in their Nextcloud, attachments = ids or names of the files attached to this "
               "chat («all» = every one), paperless = document ids. expires_days (default 7, no permanent links), "
               "password = true to generate one (or a text of 3-30 characters), max_views = optional limit. Nothing is "
               "created. Read the preview to the user; only if their NEXT message is a yes, call share_create with "
               "the confirm_id. Never offer a link for private files unless the user asked for one.",
               {"type": "object", "properties": {
                   "nextcloud": {"type": "array", "items": {"type": "string"}, "description": "file paths in the user's Nextcloud"},
                   "attachments": {"type": "array", "items": {"type": "string"}, "description": "ids or names of attached files, or «all»"},
                   "paperless": {"type": "array", "items": {"type": "string"}, "description": "Paperless document ids"},
                   "expires_days": {"type": "integer"}, "password": {"description": "true = generate one; or the password text"},
                   "max_views": {"type": "integer"}, "title": {"type": "string", "description": "3-30 characters, optional"}}},
               _stage, timeout_s=120, source="pingvin", allow=_offered, idempotency="natural",
               ability="create public download links for files, after showing a preview"),
    ServerTool(CREATE,
               "SECOND step: create the link after the user approved the preview of share_stage. Needs confirm_id from "
               "share_stage and works only if the user's NEXT message is a yes. Scans every file; if any file is "
               "missing, changed or blocked nothing is shared. Returns the link (and the password, if any): give both "
               "to the user.",
               {"type": "object", "properties": {"confirm_id": {"type": "string"}}, "required": ["confirm_id"]},
               _create, timeout_s=600, source="pingvin", allow=_offered, idempotency="key", idem_fields=("confirm_id",),
               idem_when=idempotency.unconfirmed),
    ServerTool("share_list",
               "List the user's own active share links (link, files, time left, views).",
               {"type": "object", "properties": {}},
               _list, timeout_s=40, source="pingvin", allow=_offered, idempotency="natural"),
    ServerTool("share_revoke",
               "Revoke (delete) one of the user's own share links, by link or id. " + _TWO_STEP,
               {"type": "object", "properties": {"link": {"type": "string", "description": "the link or its id"},
                                                 "confirm_id": {"type": "string"}}},
               _revoke, timeout_s=60, source="pingvin", allow=_offered, idempotency="key", idem_fields=("link", "id"),
               idem_when=idempotency.unconfirmed),
]
SHARE_TOOL_NAMES = [t.name for t in TOOLS]


def register_all() -> None:
    for t in TOOLS:
        register(t)


if share_links.configured():       # like the mail tools: not even in the registry without a configuration
    register_all()
