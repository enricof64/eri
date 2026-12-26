# SPDX-License-Identifier: MPL-2.0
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

The card (SPEC §863): the staged files are shown with a preview each and a tick box; the password is typed by the person
on a secret card (the model never sees it); the finished link and password are shown on a card, not told to the model.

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

from .. import attachment_gate, attachments, authz, brain, docstores, doc_files, idempotency, share_adapters, share_producers, share_card, share_eri, share_links, share_sources
from ..docstores import StoreError
from ..errors import ApiError
from ..untrusted import wrap_untrusted
from ..tool_core import ServerTool, ToolContext, clip, register, report
from . import files as ftools
from . import nextcloud as nct

log = logging.getLogger("brain-assist.share")

CREATE = "share_create"
_PL_ID = re.compile(r"^(?:paperless:)?(\d{1,12})$")
SRC_LABEL = {"nextcloud": "Nextcloud", "attachment": "attached to this chat", "paperless": "Paperless", "eri": "ERI Files",
             "artifact": "this chat (saved to ERI Files first)", "brain_document": "the Second Brain (saved to ERI Files first)",
             **share_producers.LABELS}


def _lab(s: str, n: int = 80) -> str:
    return attachment_gate._label(s, n)


def _owners() -> Tuple[str, ...]:
    return authz.owners("SHARE_OWNERS")


def _eri() -> bool:
    """`SHARE_PROVIDER=eri`: the links are made by ERI Share through the Files server (`share_eri.py`)."""
    return share_links.provider() == "eri"


def _offered(principal: Any) -> bool:
    uid = (getattr(principal, "user_id", "") or "").strip().lower()
    return share_links.available() and bool(uid) and uid in _owners() and not str(
        getattr(principal, "token_name", "")).startswith("channel:")


def _check(ctx: ToolContext) -> Optional[str]:
    if not share_links.available():
        return "Share links are not set up on this server."
    if not ftools.allowed(ctx) or ctx.principal.user_id not in _owners():
        return "Creating share links is not available from this profile."
    if ctx.session is None or not getattr(ctx.session, "id", ""):
        return "Share links need a conversation with the user."
    return None


def _cards(ctx: ToolContext) -> bool:
    """Can this client draw the secret card (the web chat, SECRET_CARD on, a signed-in person)? Then the password is
    typed there and the finished link is shown there; otherwise the old text behaviour (no typed password)."""
    from .. import ephemeral, secret_card
    if not secret_card.enabled() or "secret" not in (getattr(ctx.session, "cards", None) or ()):
        return False
    if ctx.conversation is None and not ephemeral.active(ctx.channel):
        return False
    pr = ctx.principal
    if getattr(pr, "identity_source", "") == "lan" or str(getattr(pr, "token_name", "")).startswith("lan:"):
        return False
    try:
        secret_card.require_person(pr)
    except ApiError:
        return False
    return True


def _has_share_card(ctx: ToolContext) -> bool:
    """Did the client declare it draws the share approval card (`cards: ["share"]`)? Only then may the text say there is a
    card with buttons; every other client is told to answer in words."""
    return "share" in (getattr(ctx.session, "cards", None) or ())


APPROVE_CARD = "A card with Approve/Cancel is shown. "
APPROVE_WORDS = ("No card can be drawn in this app: ask the user to reply «yes» (or «confermo») to approve, "
                 "and never mention a button or a card. ")


async def _card(ctx: ToolContext, kind: str, ref: str) -> Optional[Dict[str, Any]]:
    from .. import ephemeral, secret_card
    try:
        return await secret_card.create_share(ctx.principal.user_id, (ctx.conversation or {}).get("id", ""), kind, ref,
                                              volatile=ephemeral.active(ctx.channel))
    except secret_card.CardRefused:
        return None


async def _account(ctx: ToolContext, mode: str):
    """(Account, "") for «as ERI» (the operator's service account) or «as me» (the person's own linked Pingvin account),
    else (None, why). The «me» credentials are read for THIS person only and never leave this function's caller."""
    if mode == "me":
        acct = share_links.person_account(ctx.principal.user_id, await docstores.pingvin_conf(ctx.principal.user_id))
        if acct is None:
            return None, ("The user has not linked their own Pingvin account. Tell them to add it in Settings → Connected "
                          "modules → Pingvin Share (you never see the password), or offer a link as ERI.")
        return acct, ""
    acct = share_links.eri_account()
    return (acct, "") if acct else (None, "Share links as ERI are not set up on this server.")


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
    top = share_eri.MAX_DAYS if _eri() else share_links.max_days()     # eri: the Files server enforces any lower setting
    if d > top:
        return 0, (f"A link can last at most {top} days here; there are no permanent links. "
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


def _acct_line(mode: str) -> str:
    return "account: the user's own Pingvin account" if mode == "me" else "account: ERI's shared account"


def _pw_line(password: str, typed: bool = False) -> str:
    if typed:
        return "password: yes (typed by the person on the card)"
    return "password: yes (generated, shown after approval)" if password else "password: none"


def _preview(items: List[Item], days: int, password: str, max_views: int, typed: bool = False) -> str:
    total = sum(i["size"] for i in items)
    rows = "\n".join(f"- {_lab(i['name'], 70)} — {attachments.human_size(i['size'])} — {SRC_LABEL[i['src']]}"
                     for i in items)
    return (f"Create a PUBLIC download link for {len(items)} file(s), {attachments.human_size(total)} in all?\n"
            f"{rows}\nExpires in {days} day(s); {_pw_line(password, typed)}; "
            + (f"limited to {max_views} view(s)" if max_views else "no view limit")
            + ". Anyone with the link can download these files. Each file is scanned first.")


def _confirm_card(d: ftools.Draft, items: List[Item]) -> Dict[str, Any]:
    """The `confirm` of the turn: the usual {id, tool, text} plus the structured card (SPEC §861/§863)."""
    p = d.params
    typed = bool(p.get("pw_typed"))
    sel = share_card.selected(d)
    return {"id": d.id, "tool": "share_stage", "text": _preview(sel, p["days"], p["password"], p["max_views"], typed),
            "kind": "share",
            "share": {"files": [{"i": i, "name": _lab(it["name"], 120), "size": it["size"], "source": it["src"],
                                 "kind": share_card.kind_of(it["name"]), "include": i not in share_card.off_of(d)}
                                for i, it in enumerate(items)],
                      "total": sum(i["size"] for i in sel), "expires_days": p["days"],
                      "password": bool(p["password"]), "password_typed": typed, "max_views": p["max_views"],
                      "account": p.get("acct", "eri")}}


def _reshow(ctx: ToolContext, cid: str, args: Dict[str, Any]) -> str:
    """`share_stage(confirm_id=…[, expires_days, max_views, title, password=true])`: change an OPEN draft in place (or just
    draw its approval card again after the password card), keeping the ticked files and the typed password. The draft id
    stays the same and the approval must still come in a LATER turn: ask the person ONCE, after the final preview."""
    d = share_card.draft_of(ctx.principal.user_id, cid)
    if d is None or d.session_id != ctx.session.id or d.token_name != ctx.principal.token_name:
        return "Unknown or expired request (10 minutes): stage the files again."
    if args.get("expires_days") not in (None, ""):
        days, why = _days(args)
        if why:
            return why
        d.params["days"] = days
    if args.get("max_views") not in (None, ""):
        try:
            d.params["max_views"] = max(0, min(int(args.get("max_views") or 0), 10000))
        except (TypeError, ValueError):
            return "max_views must be a whole number."
    if args.get("title"):
        d.params["title"] = str(args["title"]).strip()[:30]
    pw = args.get("password")
    if pw is True or (isinstance(pw, str) and pw.strip().lower() in ("true", "yes", "generate")):
        d.params["password"], d.params["pw_typed"] = secrets.token_urlsafe(9), False
    elif pw in (False, "none", "no"):
        if _eri():
            return "Every ERI Share link has a password: ask for one (password=\"ask\") or generate one (password=true)."
        d.params["password"], d.params["pw_typed"] = "", False
    elif isinstance(pw, str) and pw.strip() and pw.strip().lower() != "ask":
        return "Never put a password in the arguments: the person types it on the card (password=\"ask\")."
    d.turn_id = ctx.turn_id
    d.created = time.time()
    ctx.confirm = _confirm_card(d, d.params["items"])
    sel = share_card.selected(d)
    p = d.params
    return (f"NOT DONE YET — needs the user's confirmation. FINAL preview: {len(sel)} file(s); expires in {p['days']} day(s); "
            f"{_pw_line(p['password'], bool(p.get('pw_typed')))}; "
            + (f"limited to {p['max_views']} view(s)" if p["max_views"] else "no view limit") + ".\n"
            "Read these values to the user. "
            + (APPROVE_CARD if _has_share_card(ctx) else APPROVE_WORDS)
            + f"Only if their NEXT message is a yes, call {CREATE} with confirm_id=\"{d.id}\" (valid 10 minutes). "
            "The yes the user gave BEFORE this preview does not count: ask once, after this one.")


async def _stage(ctx: ToolContext, args: Dict[str, Any]) -> str:
    err = _check(ctx)
    if err:
        return err
    cid = str(args.get("confirm_id") or "").strip()
    if cid and not (args.get("nextcloud") or args.get("attachments") or args.get("paperless") or args.get("files")
                    or args.get("artifact_id") or args.get("document_id")):
        return _reshow(ctx, cid, args)
    if _eri():
        return await _stage_eri(ctx, args)
    if not attachment_gate.enabled():
        return "Share links are not available: the attachment gate is not configured (a file is never shared unscanned)."
    days, why = _days(args)
    if why:
        return why
    try:
        max_views = max(0, min(int(args.get("max_views") or 0), 10000))
    except (TypeError, ValueError):
        return "max_views must be a whole number."
    mode = "me" if str(args.get("account") or "").strip().lower() in ("me", "own", "mine") else "eri"
    acct, why = await _account(ctx, mode)
    if acct is None:
        return why
    pw_arg = args.get("password")
    password, ask_pw = "", False
    if isinstance(pw_arg, str) and pw_arg.strip().lower() == "ask":
        if not _cards(ctx):
            return ("This chat cannot draw the secure password card. Offer a generated password instead "
                    "(password=true): it is shown to the person after they approve.")
        ask_pw = True
    elif pw_arg is True or (isinstance(pw_arg, str) and pw_arg.strip().lower() in ("true", "yes", "generate")):
        password = secrets.token_urlsafe(9)
    elif isinstance(pw_arg, str) and pw_arg.strip():
        return ("Never put a password in the arguments: you must not see it. Use password=\"ask\" so the person types it "
                "on a secure card, or password=true to generate one.")
    title = str(args.get("title") or "").strip()[:30]
    nc_paths, att_refs, pl_refs = (_as_list(args.get("nextcloud")), _as_list(args.get("attachments")),
                                   _as_list(args.get("paperless")))
    if not (nc_paths or att_refs or pl_refs):
        return "Nothing to share: give nextcloud paths, attachments or Paperless document ids."
    items: List[Item] = []
    problems: List[str] = []
    try:
        if nc_paths:
            conf = await docstores.files_conf(ctx.principal.user_id)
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
                             "title": title, "off": [], "pw_typed": False, "acct": mode})
    ftools.DRAFTS[d.id] = d
    if ask_pw:
        card = await _card(ctx, "share_password", d.id)
        if card is not None:
            ctx.secret_card = card
            report(results=len(items), source="share:draft")
            return ("NOT DONE YET. A secure card asks the person for the link password: you cannot see it and must not ask "
                    "for it in the chat. Say in ONE line that they type it on the card, then stop: the outcome arrives as the "
                    f"next message, and then you call share_stage with confirm_id=\"{d.id}\" to show the approval card.")
        password = secrets.token_urlsafe(9)         # no card could be drawn: fall back to a generated one
        d.params["password"] = password
    # the card names THIS tool: staging is not an effect (idempotency claim released, no undo row)
    ctx.confirm = _confirm_card(d, items)
    report(results=len(items), source="share:draft")
    table = "\n".join(f"{_lab(i['name'], 70)} | {attachments.human_size(i['size'])} | {SRC_LABEL[i['src']]}" for i in items)
    return (f"NOT DONE YET — needs the user's confirmation.\n" + wrap_untrusted("files to share", "name | size | from\n" + table)
            + f"\nExpires in {days} day(s); {_pw_line(password)}; {_acct_line(mode)}; "
            + (f"limited to {max_views} view(s)" if max_views else "no view limit") + ".\n"
            f"Read this to the user: anyone with the link can download these files. "
            + (APPROVE_CARD if _has_share_card(ctx) else APPROVE_WORDS)
            + f"Only if their NEXT message is a yes, call {CREATE} with confirm_id=\"{d.id}\" (valid 10 minutes). "
            f"To change the expiry, password or limit call share_stage with ONLY confirm_id and the new value (the "
            f"draft is updated, the files stay), read the new FINAL values back, and ask for the yes once more. "
            f"A yes given before the final preview never counts.")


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
    if _eri():
        return await _create_eri(ctx, d)
    if not attachment_gate.enabled():
        return "Nothing shared: the attachment gate is not configured, and a file is never shared unscanned."
    p = d.params
    uid = ctx.principal.user_id
    items = share_card.selected(d)             # what the person left ticked on the card (all of it by default)
    if not items:
        return "Nothing shared: the person unticked every file. Stage the files again."
    conf = await docstores.files_conf(uid) if any(i["src"] == "nextcloud" for i in items) else None
    got: List[Tuple[str, bytes]] = []
    blocked: List[str] = []
    for it in items:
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
    mode = p.get("acct", "eri")
    acct, why = await _account(ctx, mode)            # again, at the moment of the action
    if acct is None:
        return "Nothing was shared: " + why
    try:
        made = await share_links.create_share(got, days=p["days"], password=p["password"], max_views=p["max_views"],
                                              title=p["title"], acct=acct)
    except share_links.PingvinError as e:
        report(source="pingvin", err="pingvin.error")
        return f"Nothing was shared: {e}"
    try:
        share_links.ledger_add(made.id, uid, made.expires, [n for n, _d in got], bool(p["password"]), mode)
    except Exception:  # noqa: BLE001 — a link nobody can list or revoke must not exist: take it back
        log.exception("share ledger write failed")
        try:
            await share_links.delete_share(made.id, acct)
        except share_links.PingvinError:
            pass
        return "Nothing was shared: the share could not be recorded."
    report(source="pingvin", results=len(got))
    log.info("SHARE_CREATE user=%s files=%d bytes=%d days=%d protected=%s", uid, len(got), sum(len(b) for _n, b in got),
             p["days"], bool(p["password"]))
    exp_txt = f"{len(got)} file(s), expires in {p['days']} day(s)" + (f", limited to {p['max_views']} view(s)" if p["max_views"] else "") + "."
    card = await _card(ctx, "share_result", "") if _cards(ctx) else None
    if card is not None:
        # SPEC §863: the link and the password go to the PERSON's card (a one-shot, in-memory reveal), not into this text
        share_card.put_reveal(card["id"], uid, made.link, p["password"], [n for n, _d in got], p["days"])
        ctx.secret_card = card
        return (f"Link created and shown to the person on a card, with the password if there is one: {exp_txt} "
                "Do NOT repeat the link or the password. Say in one line that it is ready, that anyone with the link "
                "can download, and (if protected) to send the password by another channel than the link. "
                "share_list shows their links later.")
    out = [f"Link created: {made.link}", exp_txt,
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
    if _eri():
        return await _list_eri(ctx)
    rows = share_links.ledger_active(ctx.principal.user_id)
    if not rows:
        return "No active share links."
    extra: Dict[str, Any] = {}
    accts: Dict[str, Any] = {}
    for mode in sorted({r["acct"] for r in rows}):
        a, _w = await _account(ctx, mode)
        accts[mode] = a
        if a is not None:
            extra.update(await share_links.views_of([r["id"] for r in rows if r["acct"] == mode], a))
    out = []
    for r in rows[:30]:
        left = max(0, int((r["expires"] - time.time()) // 3600))
        v = extra.get(r["id"]) or {}
        views = f", {v['views']} view(s)" if v.get("views") is not None else ""
        lim = f" of {v['max_views']}" if v.get("max_views") and views else ""
        out.append(f"{share_links.link_for(r['id'], accts.get(r['acct']))} — {len(r['files'])} file(s), expires in {left // 24}d {left % 24}h"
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
    if _eri():
        return await _revoke_eri(ctx, args, cid)
    if cid:
        d, w = ftools._take_draft(ctx, "share_revoke", cid)
        if d is None:
            return w
        sid = d.params["id"]
        row0 = share_links.ledger_get(sid, uid)        # again at the moment of the action
        if row0 is None:
            return "That link is not among your active links."
        a, why = await _account(ctx, row0["acct"])
        if a is None:
            return "Not revoked: " + why
        try:
            await share_links.delete_share(sid, a)
        except share_links.PingvinError as e:
            return f"Not revoked: {e}"
        share_links.ledger_revoked(sid, uid)
        report(source="pingvin", results=1)
        return "Link revoked: it no longer works and its files were deleted from the share service."
    sid = share_links.id_from(str(args.get("link") or args.get("id") or ""))
    row = share_links.ledger_get(sid, uid) if sid else None
    if row is None:
        return "That link is not among your active links (share_list shows them)."
    a0, _w = await _account(ctx, row["acct"])
    summary = (f"Revoke the link {share_links.link_for(sid, a0)} ({len(row['files'])} file(s))? It stops working at once "
               "and cannot be restored.")
    return ftools._new_draft(ctx, "share_revoke", [], {"id": sid}, summary)


# ── provider `eri`: ERI Share through the Files server ─────────────────────

async def _stage_eri(ctx: ToolContext, args: Dict[str, Any]) -> str:
    """Stage the files of ERI Files named in `files` (`<space>/<path>`). Changes nothing: no byte is read, no link made."""
    if not share_eri.configured():
        return "ERI Share links are not set up on this server."
    if args.get("nextcloud") or args.get("attachments") or args.get("paperless"):
        return ("With ERI Share only files that are already in ERI Files, a chat artifact (artifact_id) or a Second Brain document "
                "(document_id) can be shared: save the file to ERI Files first, then give files=[\"<space>/<path>\"].")
    if str(args.get("account") or "").strip().lower() in ("me", "own", "mine"):
        return "A link as the user's own external account is not available here: every link is made as the user, by ERI Share."
    days, why = _days(args)
    if why:
        return why
    try:
        max_views = max(0, min(int(args.get("max_views") or 0), share_eri.MAX_VIEWS))
    except (TypeError, ValueError):
        return "max_views must be a whole number."
    pw_arg = args.get("password")
    password, ask_pw = "", False
    if isinstance(pw_arg, str) and pw_arg.strip().lower() == "ask":
        if not _cards(ctx):
            return ("This chat cannot draw the secure password card. Offer a generated password instead "
                    "(password=true): it is shown to the person after they approve.")
        ask_pw = True
    elif isinstance(pw_arg, str) and pw_arg.strip().lower() not in ("true", "yes", "generate", "none", "no", ""):
        return ("Never put a password in the arguments: you must not see it. Use password=\"ask\" so the person types it "
                "on a secure card, or password=true to generate one.")
    elif pw_arg in (False,) or (isinstance(pw_arg, str) and pw_arg.strip().lower() in ("none", "no")):
        return "Every ERI Share link has a password: ask for one (password=\"ask\") or generate one (password=true)."
    if not ask_pw:
        password = secrets.token_urlsafe(12)              # 16 characters (the Files server asks for 12 at least)
    title = str(args.get("title") or "").strip()[:30]
    if args.get("artifact_id") or args.get("document_id") or args.get("source_kind"):
        return await _stage_source(ctx, args, days, max_views, password or secrets.token_urlsafe(12), title)
    refs = _as_list(args.get("files"))
    if not refs:
        return "Nothing to share: give files=[\"<space>/<path>\"], items that are already in ERI Files."
    if len(refs) > share_eri.MAX_ITEMS:
        return f"At most {share_eri.MAX_ITEMS} items per link."
    try:
        cl = share_eri.Client(ctx.principal)
        spaces = await cl.spaces()
        items: List[Item] = []
        problems: List[str] = []
        for r in refs:
            it, w = await cl.resolve(r, spaces)
            items.append(Item(it)) if it else problems.append(w)
    except share_eri.ShareError as e:
        report(source="eri-share", err="share.error")
        return f"Could not read ERI Files: {e}"
    if problems:
        return "Nothing staged. " + " ".join(problems[:6])
    if len({i["space"] for i in items}) > 1:
        return "One link can hold items of ONE space only: stage the other space's files as a separate link."
    seen, uniq = set(), []
    for it in items:
        if it["ref"] not in seen:
            seen.add(it["ref"])
            it["name"] = it["name"] + ("/" if it["is_dir"] and not it["name"].endswith("/") else "")
            uniq.append(it)
    items = uniq
    _unique(items)
    for k in [k for k, d in ftools.DRAFTS.items() if d.tool == CREATE and d.user_id == ctx.principal.user_id
              and d.session_id == ctx.session.id]:
        ftools.DRAFTS.pop(k, None)
    d = ftools.Draft(id=uuid.uuid4().hex[:8], tool=CREATE, user_id=ctx.principal.user_id,
                     token_name=ctx.principal.token_name, session_id=ctx.session.id, turn_id=ctx.turn_id, files=[],
                     params={"items": list(items), "days": days, "password": password, "max_views": max_views,
                             "title": title, "off": [], "pw_typed": False, "acct": "eri", "space": items[0]["space"]})
    ftools.DRAFTS[d.id] = d
    if ask_pw:
        card = await _card(ctx, "share_password", d.id)
        if card is not None:
            ctx.secret_card = card
            report(results=len(items), source="share:draft")
            return ("NOT DONE YET. A secure card asks the person for the link password: you cannot see it and must not ask "
                    "for it in the chat. Say in ONE line that they type it on the card, then stop: the outcome arrives as the "
                    f"next message, and then you call share_stage with confirm_id=\"{d.id}\" to show the approval card.")
        d.params["password"] = secrets.token_urlsafe(12)        # no card could be drawn: a generated one
        password = d.params["password"]
    ctx.confirm = _confirm_card(d, items)
    report(results=len(items), source="share:draft")
    table = "\n".join(f"{_lab(i['name'], 70)} | {SRC_LABEL[i['src']]}" for i in items)
    return (f"NOT DONE YET — needs the user's confirmation.\n" + wrap_untrusted("files to share", "name | from\n" + table)
            + f"\nExpires in {days} day(s); {_pw_line(password)}; "
            + (f"limited to {max_views} download(s)" if max_views else "no download limit") + ".\n"
            f"Read this to the user: anyone with the link and the password can download these files. "
            + (APPROVE_CARD if _has_share_card(ctx) else APPROVE_WORDS)
            + f"Only if their NEXT message is a yes, call {CREATE} with confirm_id=\"{d.id}\" (valid 10 minutes). "
            f"To change the expiry, password or limit call share_stage with ONLY confirm_id and the new value (the "
            f"draft is updated, the files stay), read the new FINAL values back, and ask for the yes once more. "
            f"A yes given before the final preview never counts. The server scans every file for viruses; if one cannot be scanned nothing is shared.")


async def _stage_source(ctx: ToolContext, args: Dict[str, Any], days: int, max_views: int, password: str, title: str) -> str:
    """An artifact of this chat, or a Second Brain document: it is saved into the person's ERI Files (folder
    `Condivisi dalla chat`) and shared from there. Stage reads it (access-checked) and writes nothing."""
    kind, ref = ("artifact", str(args["artifact_id"]).strip()) if args.get("artifact_id") else ("brain_document", str(args["document_id"]).strip())
    if args.get("source_kind"):
        kind, ref = str(args["source_kind"]).strip(), str(args.get("source_ref") or "").strip()
        if kind not in share_producers.enabled_kinds():
            return "That kind of item cannot be shared with a link on this server."
    opts: Dict[str, Any] = {"preview": True}
    if kind == "artifact" and args.get("version"):
        try:
            opts["version"] = int(args["version"])
        except (TypeError, ValueError):
            return "version must be a whole number."
    try:
        res = await share_sources.source(kind).resolve(ctx.principal, ref, opts)
    except ApiError as e:
        report(source="eri-share", err="share.error")
        return f"Nothing staged: {e.message}"
    names = [p.name for p in res.payloads] + ([res.payloads[0].name.rsplit(".", 1)[0] + ".pdf"] if "pdf" in res.extras else [])
    items = [Item({"src": kind, "ref": "", "name": n, "size": len(res.payloads[0].data) if i == 0 else 0, "space": "", "is_dir": False})
             for i, n in enumerate(names)]
    for k in [k for k, d in ftools.DRAFTS.items() if d.tool == CREATE and d.user_id == ctx.principal.user_id and d.session_id == ctx.session.id]:
        ftools.DRAFTS.pop(k, None)
    d = ftools.Draft(id=uuid.uuid4().hex[:8], tool=CREATE, user_id=ctx.principal.user_id, token_name=ctx.principal.token_name,
                     session_id=ctx.session.id, turn_id=ctx.turn_id, files=[],
                     params={"items": items, "days": days, "password": password, "max_views": max_views, "title": title or res.title[:30],
                             "off": [], "pw_typed": False, "acct": "eri", "space": "", "source": kind, "ref": ref if kind in share_producers.FLAGS else res.source_ref,
                             "opts": {k: v for k, v in opts.items() if k == "version"}})
    ftools.DRAFTS[d.id] = d
    ctx.confirm = _confirm_card(d, items)
    report(results=len(items), source="share:draft")
    folder = "/".join(share_sources.folder_segments())
    table = "\n".join(f"{_lab(i['name'], 70)} | {SRC_LABEL[i['src']]}" for i in items)
    return (f"NOT DONE YET — needs the user's confirmation.\n" + wrap_untrusted("files to share", "name | from\n" + table)
            + f"\nIt is first saved (never overwriting) in the user's ERI Files folder «{folder}», then shared from there. "
            f"Expires in {days} day(s); {_pw_line(password)}; "
            + (f"limited to {max_views} download(s)" if max_views else "no download limit") + ".\n"
            "Read this to the user: anyone with the link and the password can download it. "
            + (APPROVE_CARD if _has_share_card(ctx) else APPROVE_WORDS)
            + f"Only if their NEXT message is a yes, call {CREATE} with confirm_id=\"{d.id}\" (valid 10 minutes). "
            "To change the expiry, password or limit call share_stage with ONLY confirm_id and the new value.")


async def _create_source(ctx: ToolContext, d: Any) -> str:
    p, uid = d.params, ctx.principal.user_id
    if not share_card.selected(d):
        return "Nothing shared: the person unticked every file. Stage it again."
    try:
        out = await share_sources.materialize_and_share(ctx.principal, p["source"], p["ref"], days=p["days"], password=p["password"],
                                                        max_downloads=p["max_views"], options=dict(p.get("opts") or {}))
    except ApiError as e:
        report(source="eri-share", err="share.error")
        return f"Nothing was shared: {e.message}"
    link, names = out["share"]["url"], [s["name"] for s in out["saved"]]
    report(source="eri-share", results=len(names))
    log.info("SHARE_CREATE user=%s provider=eri source=%s items=%d days=%d", uid, p["source"], len(names), p["days"])
    exp_txt = f"{len(names)} file(s) saved in ERI Files, expires in {p['days']} day(s)" + (f", limited to {p['max_views']} download(s)" if p["max_views"] else "") + "."
    if out["share"].get("scan") != "clean":
        exp_txt += " NOT scanned for viruses (the server has the scan switched off): say so."
    card = await _card(ctx, "share_result", "") if _cards(ctx) else None
    if card is not None:
        share_card.put_reveal(card["id"], uid, link, p["password"], names, p["days"])
        ctx.secret_card = card
        return (f"Link created and shown to the person on a card, with the password: {exp_txt} Do NOT repeat the link or the password. "
                "Say in one line that it is ready and to send the password by another channel than the link.")
    return clip("\n".join([f"Link created: {link}", exp_txt, "Files: " + "; ".join(_lab(n, 60) for n in names),
                           f"Password: {p['password']} (shown once and not stored; send it by another channel than the link)."]), 1800)


async def _create_eri(ctx: ToolContext, d: Any) -> str:
    p, uid = d.params, ctx.principal.user_id
    if p.get("source"):
        return await _create_source(ctx, d)
    items = share_card.selected(d)             # what the person left ticked on the card (all of it by default)
    if not items:
        return "Nothing shared: the person unticked every file. Stage the files again."
    body: Dict[str, Any] = {"space": p["space"], "items": [i["ref"] for i in items], "days": p["days"],
                            "password": p["password"], "mode": "download"}
    if p["max_views"]:
        body["max_downloads"] = int(p["max_views"])
    if p["title"]:
        body["title"] = p["title"]
    try:
        made = await share_eri.Client(ctx.principal).create(body)
    except share_eri.ShareError as e:
        report(source="eri-share", err="share.error")
        return f"Nothing was shared: {e}"
    link = share_eri.link_of(made)
    names = [i["name"] for i in items]
    report(source="eri-share", results=len(items))
    log.info("SHARE_CREATE user=%s provider=eri items=%d days=%d", uid, len(items), p["days"])
    exp_txt = (f"{len(items)} item(s), expires in {p['days']} day(s)"
               + (f", limited to {p['max_views']} download(s)" if p["max_views"] else "") + ".")
    if made.get("scan") != "clean":
        exp_txt += " NOT scanned for viruses (the server has the scan switched off): say so."
    if not link.startswith(("http://", "https://")):
        exp_txt += (f" This server has no public address set for ERI Share: the link is the path {link} on the share host "
                    "(the administrator sets ERI_FILES_SHARE_PUBLIC_URL).")
    card = await _card(ctx, "share_result", "") if _cards(ctx) else None
    if card is not None:
        share_card.put_reveal(card["id"], uid, link, p["password"], names, p["days"])
        ctx.secret_card = card
        return (f"Link created and shown to the person on a card, with the password: {exp_txt} "
                "Do NOT repeat the link or the password. Say in one line that it is ready, that anyone with the link and "
                "the password can download, and to send the password by another channel than the link. "
                "share_list shows their links later.")
    out = [f"Link created: {link}", exp_txt, "Files: " + "; ".join(_lab(n, 60) for n in names[:15]),
           f"Password: {p['password']} (shown once and not stored; send it by another channel than the link).",
           "To cancel it early: share_revoke with this link. Share it only with the people it is meant for."]
    return clip("\n".join(out), 1800)


async def _list_eri(ctx: ToolContext) -> str:
    try:
        rows = await share_eri.Client(ctx.principal).mine_active()
    except share_eri.ShareError as e:
        return f"Could not read the links: {e}"
    if not rows:
        return "No active share links."
    out = []
    for r in rows[:30]:
        left = max(0, int((float(r.get("expires") or 0) - time.time()) // 3600))
        link = share_eri.link_of(r) or str(r.get("id") or "")
        lim = f", at most {r['max_downloads']} download(s)" if r.get("max_downloads") else ""
        out.append(f"{link} — {int(r.get('entries') or 0)} file(s), expires in {left // 24}d {left % 24}h{lim}: "
                   + _lab(str(r.get("title") or ""), 60))
    report(source="eri-share", results=len(rows))
    return clip(f"{len(rows)} active link(s):\n" + wrap_untrusted("share links", "\n".join(out)), 4000)


async def _revoke_eri(ctx: ToolContext, args: Dict[str, Any], cid: str) -> str:
    uid = ctx.principal.user_id
    if cid:
        d, w = ftools._take_draft(ctx, "share_revoke", cid)
        if d is None:
            return w
        sid = d.params["id"]
        try:
            cl = share_eri.Client(ctx.principal)
            if not any(r.get("id") == sid for r in await cl.mine_active()):      # again at the moment of the action
                return "That link is not among your active links."
            await cl.revoke(sid)
        except share_eri.ShareError as e:
            return f"Not revoked: {e}"
        report(source="eri-share", results=1)
        log.info("SHARE_REVOKE user=%s provider=eri", uid)
        return "Link revoked: it no longer works and its files were deleted from the share host."
    sid = share_links.id_from(str(args.get("link") or args.get("id") or ""))
    try:
        row = next((r for r in await share_eri.Client(ctx.principal).mine_active() if sid and r.get("id") == sid), None)
    except share_eri.ShareError as e:
        return f"Could not read the links: {e}"
    if row is None:
        return "That link is not among your active links (share_list shows them)."
    summary = (f"Revoke the link {share_eri.link_of(row) or sid} ({int(row.get('entries') or 0)} file(s))? It stops working at once "
               "and cannot be restored.")
    return ftools._new_draft(ctx, "share_revoke", [], {"id": sid}, summary)


# ── registry ────────────────────────────────────────────────────────────────

_TWO_STEP = ("Changes nothing on the first call; only if the user's NEXT message is a yes, call again with confirm_id.")
_STAGE_PROPS: Dict[str, Any] = {
    "nextcloud": {"type": "array", "items": {"type": "string"}, "description": "file paths in the user's Nextcloud"},
    "attachments": {"type": "array", "items": {"type": "string"}, "description": "ids or names of attached files, or «all»"},
    "paperless": {"type": "array", "items": {"type": "string"}, "description": "Paperless document ids"},
    "expires_days": {"type": "integer"},
    "password": {"description": "\"ask\" = the user types it on a secure card; true = generate one. Never the password text."},
    "confirm_id": {"type": "string", "description": "an open draft: with it alone the approval is shown again; with expires_days, max_views, title or password the draft is UPDATED in place (the files stay)"},
    "account": {"type": "string", "enum": ["eri", "me"], "description": "eri (default) = ERI's shared Pingvin account; me = the user's own linked Pingvin account"},
    "max_views": {"type": "integer"}, "title": {"type": "string", "description": "3-30 characters, optional"}}
_STAGE_DESC = ("FIRST step of creating a public download link (Pingvin). Collects the files and shows the user a preview "
               "card: nextcloud = paths in their Nextcloud, attachments = ids or names of the files attached to this "
               "chat («all» = every one), paperless = document ids. expires_days (default 7, no permanent links), "
               "password = true to generate one (or a text of 3-30 characters), max_views = optional limit. Nothing is "
               "created. Read the preview to the user; only if their NEXT message is a yes, call share_create with "
               "the confirm_id. Never offer a link for private files unless the user asked for one. Ask the user whether "
               "they want a password: if yes call with password=\"ask\" (they type it on a secure card, you never see it; "
               "then call again with only confirm_id to show the approval card); never take a password from the chat. "
               "The user can untick files on the card.")
if share_links.provider() == "eri":
    # ERI Share: only what is already in ERI Files, always a password, 1 to 90 days. The options that do not apply are not offered.
    _STAGE_PROPS = {k: v for k, v in _STAGE_PROPS.items() if k not in ("nextcloud", "attachments", "paperless", "account")}
    _STAGE_PROPS["files"] = {"type": "array", "items": {"type": "string"},
                             "description": "items already in ERI Files, as <space>/<path> (a file or a folder); one space per link"}
    _STAGE_PROPS["max_views"] = {"type": "integer", "description": "optional limit on downloads"}
    _STAGE_PROPS["artifact_id"] = {"type": "string", "description": "share an artifact of this chat instead of files: it is saved to the user's ERI Files first"}
    _STAGE_PROPS["version"] = {"type": "integer", "description": "with artifact_id: the version (default the latest)"}
    if share_producers.enabled_kinds():
        _STAGE_PROPS["source_kind"] = {"type": "string", "enum": share_producers.enabled_kinds(),
                                       "description": "share one of these instead of files (saved to ERI Files first): finance_report (ref: net-worth, allocation, overview, cashflow, goals), "
                                                      "brain_export (ref: document ids separated by commas), mail_attachment (ref: mailbox/message/attachment), "
                                                      "paperless (ref: document number), photo (ref: photo id)"}
        _STAGE_PROPS["source_ref"] = {"type": "string", "description": "with source_kind: what to share"}
    _STAGE_PROPS["document_id"] = {"type": "string", "description": "share a Second Brain document (its text as Markdown) instead of files"}
    _STAGE_DESC = ("FIRST step of creating a public download link (ERI Share). Collects the items and shows the user a preview "
                   "card: files = items that are ALREADY in ERI Files, as <space>/<path> (a file or a folder, one space per link), "
                   "OR artifact_id (+ optional version) for a document, code or page made in this chat, OR document_id for a Second Brain "
                   "document: those are saved to the user's ERI Files first (folder «Condivisi dalla chat», never overwriting) and shared from there. expires_days 1 to 90 (default 7, no permanent links), "
                   "max_views = optional limit on downloads. Every link has a password: ask the user whether they want to choose "
                   "it: if yes call with password=\"ask\" (they type it, 12 characters or more, on a secure card, you never see it; "
                   "then call again with only confirm_id to show the approval card), otherwise password=true generates one. "
                   "Nothing is created. Read the preview to the user; only if their NEXT message is a yes, call share_create with "
                   "the confirm_id. Never offer a link for private files unless the user asked for one; never take a password from "
                   "the chat. The server scans every file for viruses and creates nothing if one cannot be scanned. "
                   "The user can untick items on the card.")
TOOLS = [
    ServerTool("share_stage", _STAGE_DESC,
               {"type": "object", "properties": _STAGE_PROPS},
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


if share_links.available():        # like the mail tools: not even in the registry without a configuration
    register_all()
