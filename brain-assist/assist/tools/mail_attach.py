# SPDX-License-Identifier: MPL-2.0
"""`mail_save_attachments`: attachments of the person's OWN mail, through the attachment gate, into their Nextcloud
(SPEC §859).

What it does, in two steps like every file write (`tools/files.py`):

1. **Plan (dry run).** Picks the messages (one `id`, a list of `ids`, or a search: `query`/`since`/`folder`/`page`),
   downloads their attachments to learn the real names and sizes, and returns a table: date, sender, file, size, and
   whether the file is already in the destination. NOTHING is written and nothing is scanned yet; the draft keeps only
   message ids and file names, never the bytes.
2. **Run.** Only with `confirm_id` in a LATER turn whose user text is a yes: each file is downloaded again and goes
   through `attachment_gate.scan` (quarantine, antivirus, sandbox) — EVERY file, whoever sent it. Only a file the
   gate accepted is uploaded; an infected, rejected or unscanned one is reported and never saved. A gate that is not
   configured or not reachable saves nothing.

Idempotent: a file whose name and size are already in the folder is skipped (so the same call can be repeated after
a timeout); a name taken by a different file becomes «name (2).ext»; nothing is ever overwritten.

Who: only the caller's own mailboxes (`mailboxes.for_ctx`, never one named by an argument that is not theirs) and
their own Nextcloud, in a private conversation of a person profile (`files.allowed`). A Gmail mailbox connected
through «Connect Google» works the same way: its attachments come from the Gmail API (`attachments.get`, scope
`gmail.readonly`) instead of himalaya, and then take exactly the same gate, confirmation and idempotency path
(SPEC §860).
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import attachment_gate, attachments, docstores, gmail_api, gmail_errors, himalaya, idempotency, mail_profile_attach, mailboxes
from ..docstores import StoreError
from ..untrusted import wrap_untrusted
from ..tool_core import ServerTool, ToolContext, clip, register, report
from . import files as ftools
from . import mail as mt

log = logging.getLogger("brain-assist.mail-save")

MAX_MESSAGES = 40              # messages inspected per call; more = the next page of the same search
PLAN_BUDGET_S = 200.0
RUN_BUDGET_S = 420.0
_ID = re.compile(r"[A-Za-z0-9._:-]{1,64}")
TOOL = "mail_save_attachments"
READ_TOOL = "mail_read_attachment"
READ_MAX_FILES = 3         # files opened per call


def _lab(s: str, n: int = 60) -> str:
    return attachment_gate._label(s, n)


def _claim(have: Dict[str, int], want: str, size: int) -> Tuple[bool, str]:
    """(already there, the name to use). `have` is {folded name: size} of the folder, updated as names are taken.
    A file already saved under «name (2).ext» by an earlier run counts as there: a repeat never adds a third copy."""
    for n in range(1, 30):
        cand = want if n == 1 else docstores._variant(want, n)
        k = docstores._fold(cand)
        if k not in have:
            have[k] = size
            return False, cand
        if have[k] == size:
            return True, cand
    return True, want


def _wanted(name: str, flt: str) -> bool:
    parts = [p.strip().casefold() for p in re.split(r"[,;]", flt or "") if p.strip()]
    return not parts or any(p in name.casefold() for p in parts)


async def _messages(ctx: ToolContext, acc: himalaya.Account, args: Dict[str, Any]
                    ) -> Tuple[List[Tuple[str, str, str]], str, str]:
    """[(id, date, sender)] to inspect, an error text, and a note when there may be more messages."""
    folder = mt._folder(args)
    ids = [x for x in re.split(r"[,;\s]+", str(args.get("ids") or "") + " " + str(args.get("id") or "")) if x]
    ids = [i.lstrip("#") for i in ids]
    if ids:
        out = []
        for mid in ids[:MAX_MESSAGES]:
            if not _ID.fullmatch(mid):
                return [], f"Invalid message id: {mid[:30]}", 0
            try:
                if acc.source == "google":
                    m = await gmail_api.backend_for(acc).peek(mid)
                else:
                    m = await himalaya.read_message(acc, mid, folder=folder, headers=["From", "Date"])
            except (himalaya.MailError, gmail_errors.GmailError) as e:
                return [], f"Message {mid} is not readable: {e}", 0
            out.append((mid, str(m.headers.get("date") or "")[:16], _lab(m.headers.get("from", ""), 70)))
        return out, "", (f"Only the first {MAX_MESSAGES} ids were inspected; send the rest in another call."
                         if len(ids) > MAX_MESSAGES else "")
    try:
        page = max(1, min(int(args.get("page") or 1), 50))
    except (TypeError, ValueError):
        page = 1
    since = mt._since(args, 365)
    text = str(args.get("query") or "").strip()
    if acc.source == "google":       # Gmail filters by attachment itself (`has:attachment`), same paging as mail_search
        try:
            rows = await gmail_api.backend_for(acc).envelopes(
                folder=folder, q=gmail_api.search_query(since, text, has_attachment=True), limit=MAX_MESSAGES * page)
        except gmail_errors.GmailError as e:
            return [], str(e), ""
        envs = withatt = rows[(page - 1) * MAX_MESSAGES:]
    else:
        envs = await mt._list(acc, folder, since, text, MAX_MESSAGES, page)
        withatt = [e for e in envs if e.has_attachment]
    note = (f"This search may hold more messages: after this batch is done, repeat with page={page + 1} "
            "(files already saved are skipped)." if len(envs) >= MAX_MESSAGES else "")
    return [(e.id, (e.date or "")[:16], _lab(e.sender(), 70)) for e in withatt], "", note


async def _destination(conf, folder_in: str):
    m = await docstores.resolve_folder(conf, folder_in)
    path = "/" + m.path if m.path else ""
    return m, path


async def _existing(conf, path: str, missing: List[str]) -> Dict[str, int]:
    """{folded name: size} of what is already in the destination (nothing if it is yet to be created)."""
    if missing or not path:
        return {}
    from .. import project_folders
    kids = await project_folders.children(conf, path) or []
    return {docstores._fold(e.name): e.size for e in kids if not e.is_dir}


async def _fetch(acc, mid: str, folder: str):
    """({name: bytes}, [skipped names]) of one message, or (None, why): Gmail through its API, the rest through himalaya."""
    try:
        if acc.source == "google":
            return await gmail_api.backend_for(acc).attachments(mid, max_files=mt.ATTACH_LISTED)
        return await himalaya.fetch_attachments(acc, mid, folder=folder, max_files=mt.ATTACH_LISTED)
    except (himalaya.MailError, gmail_errors.GmailError) as e:
        return None, str(e)


async def _plan(ctx: ToolContext, acc, conf, args: Dict[str, Any]) -> str:
    folder_in = str(args.get("nextcloud_folder") or "").strip().strip("/")
    if not folder_in:
        return "Which Nextcloud folder should the attachments go to? Ask the user (it is created if it is missing)."
    msgs, err, more = await _messages(ctx, acc, args)
    if err:
        return err
    if not msgs:
        return "No messages with attachments for this request."
    m, path = await _destination(conf, folder_in)
    have = await _existing(conf, path, m.missing)
    flt = str(args.get("name") or "")
    t0 = time.monotonic()
    sem = asyncio.Semaphore(3)

    async def one(mid: str):
        if time.monotonic() - t0 > PLAN_BUDGET_S:
            return mid, None, "not inspected (time budget)"
        async with sem:
            got, skipped = await _fetch(acc, mid, mt._folder(args))
        if got is None:
            return mid, None, skipped
        return mid, (got, skipped), ""

    res = await asyncio.gather(*(one(mid) for mid, _d, _s in msgs))
    rows, items, seen, notes = [], [], dict(have), []
    for (mid, date, sender), (_m, fetched, why) in zip(msgs, res):
        if fetched is None:
            notes.append(f"#{mid}: {why}")
            continue
        got, skipped = fetched
        for name, data in got.items():
            if not _wanted(name, flt):
                continue
            size = len(data)
            dup, _final = _claim(seen, attachments.safe_filename(name), size)
            rows.append(f"{date} | {sender} | {_lab(name, 70)} | {attachments.human_size(size)} | "
                        + ("already there, skipped" if dup else "new"))
            if not dup:
                items.append({"mid": mid, "name": name, "size": size, "sender": sender})
        for name in skipped:
            notes.append(f"#{mid}: «{_lab(name, 50)}» skipped (too big or too many files)")
    if not items:
        extra = f" Notes: {'; '.join(notes[:5])}" if notes else ""
        body = ("Nothing to save: " + ("every matching file is already in the folder." if rows
                                         else "no attachment matches.") + extra)
        return body + ("\n" + wrap_untrusted("mail attachments", "\n".join(rows[:60])) if rows else "")
    total = sum(i["size"] for i in items)
    params = {"account": acc.name, "mail_folder": mt._folder(args), "folder": path or folder_in, "missing": m.missing,
              "items": items}
    where = conf.display(path or folder_in)
    summary = (f"Save {len(items)} attachment(s) ({attachments.human_size(total)}) from {len(set(i['mid'] for i in items))} "
               f"message(s) of {acc.name} to Nextcloud {where}" + (" (the folder will be created)" if m.missing else "")
               + "? Each file is scanned first; an infected or unreadable one is not saved.")
    table = clip("date | sender | file | size | status\n" + "\n".join(rows[:80])
                 + (f"\n… {len(rows) - 80} more rows" if len(rows) > 80 else ""), 5500)
    tail = ""
    if notes:
        tail += "\nNot inspected: " + "; ".join(notes[:6])
    if more:
        tail += "\n" + more
    return wrap_untrusted("mail attachments (dry run)", table) + tail + "\n" + ftools._new_draft(ctx, TOOL, [], params, summary)


async def _run(ctx: ToolContext, acc, conf, d) -> str:
    p = d.params
    if not attachment_gate.enabled():
        return "Nothing saved: the attachment gate is not configured, and a file is never saved without a scan."
    folder = p["folder"].strip("/")
    created = ""
    try:
        if p.get("missing"):
            await docstores.make_folders(conf, p["folder"], p["missing"])
            created = f"Created folder {conf.display(folder)}. "
            have: Dict[str, int] = {}
        else:
            have = await _existing(conf, "/" + folder, [])
    except StoreError as e:
        report(source="nextcloud", err="nextcloud.error")
        return f"Nextcloud: {e}"
    by_msg: Dict[str, List[dict]] = {}
    for it in p["items"]:
        by_msg.setdefault(it["mid"], []).append(it)
    scanner = mail_profile_attach.default_scanner()
    saved, skipped, blocked, failed = [], [], [], []
    t0 = time.monotonic()
    pending = list(by_msg)
    for mid in list(by_msg):
        if time.monotonic() - t0 > RUN_BUDGET_S:
            break
        pending.remove(mid)
        got, why = await _fetch(acc, mid, p["mail_folder"])
        if got is None:
            failed += [f"«{_lab(i['name'], 50)}» (#{mid}: {why})" for i in by_msg[mid]]
            continue
        for it in by_msg[mid]:
            name, data = it["name"], got.get(it["name"])
            if data is None:
                failed.append(f"«{_lab(name, 50)}» (#{mid}: no longer in the message)")
                continue
            # the gate sees EVERY file, whoever sent it (owner's own mail included); the owner is the caller
            o = await asyncio.to_thread(scanner.scan, ctx.principal.user_id, name, data, it.get("sender", ""), True)
            if not (o.verdict in ("delivered", "clean") and o.scanned):
                blocked.append(f"«{_lab(name, 50)}» — {o.verdict}: {_lab(o.reason or 'not accepted', 40)}")
                continue
            want = attachments.safe_filename(name)
            dup, final = _claim(have, want, len(data))
            if dup:
                skipped.append(want)
                continue
            try:
                final = await docstores.put_new(conf, folder, final, data, "")
            except StoreError as e:
                failed.append(f"«{_lab(name, 50)}» ({e})")
                continue
            saved.append(final if final == want else f"{final} (was {want})")
    report(source="nextcloud", results=len(saved))
    log.info("MAIL_SAVE user=%s saved=%d skipped=%d blocked=%d failed=%d", ctx.principal.user_id, len(saved),
             len(skipped), len(blocked), len(failed))
    out = [created + f"Saved {len(saved)} file(s) to Nextcloud {conf.display(folder)} (nothing overwritten)."]
    if saved:
        out.append("Saved: " + "; ".join(attachment_gate.name_label(s, 120) for s in saved[:30]) + (f" … +{len(saved) - 30}" if len(saved) > 30 else ""))
    if skipped:
        out.append(f"Already there (skipped): {len(skipped)}")
    if blocked:
        out.append("NOT SAVED by the scan (say so to the user): " + "; ".join(blocked[:15]))
    if failed:
        out.append("Failed: " + "; ".join(failed[:10]))
    if pending:
        out.append(f"Time ran out with {len(pending)} message(s) not processed: call again (saved files are skipped).")
    return clip("\n".join(out), 3800)


async def _handler(ctx: ToolContext, args: Dict[str, Any]) -> str:
    err = ftools._common_checks(ctx)
    if err:
        return "Saving attachments is not available from this profile." if err == ftools.DENIED else err
    accs, why = await mt._accounts_for(ctx, str(args.get("account") or ""))
    if why:
        return why
    if len(accs) != 1 or not str(args.get("account") or "").strip():
        return "Give the mailbox (account); see mail_accounts."
    acc = accs[0]
    if not attachment_gate.enabled():
        return "Attachments cannot be saved: the attachment gate is not configured (a file is never saved unscanned)."
    cid = str(args.get("confirm_id") or "").strip()
    conf = await docstores.files_conf(ctx.principal.user_id, writable=True)
    if conf is None:
        report(source="nextcloud", err="nextcloud.not_configured")
        return ftools.NC_NOT_LINKED
    if cid:
        d, w = ftools._take_draft(ctx, TOOL, cid)
        if d is None:
            return w
        if d.params.get("account") != acc.name:
            return "That request was prepared for another mailbox: prepare a new one."
        return await _run(ctx, acc, conf, d)
    try:
        return await _plan(ctx, acc, conf, args)
    except StoreError as e:
        report(source="nextcloud", err="nextcloud.error")
        return f"Nextcloud: {e}"


async def _read_handler(ctx: ToolContext, args: Dict[str, Any]) -> str:
    """Read the text of one message's attachments WITHOUT saving anything: each file goes through the gate first,
    then the same extractor as an uploaded file (PDF text layer / OCR, Office, text). Read-only, no confirmation."""
    err = ftools._common_checks(ctx)
    if err:
        return "Reading attachments is not available from this profile." if err == ftools.DENIED else err
    accs, why = await mt._accounts_for(ctx, str(args.get("account") or ""))
    if why:
        return why
    if len(accs) != 1 or not str(args.get("account") or "").strip():
        return "Give the mailbox (account); see mail_accounts."
    acc = accs[0]
    mid = str(args.get("id") or "").strip()
    if not _ID.fullmatch(mid):
        return "Give the message id (from mail_search / mail_read)."
    if not attachment_gate.enabled():
        return "Attachments cannot be read: the attachment gate is not configured (a file is never opened unscanned)."
    got, why = await _fetch(acc, mid, mt._folder(args))
    if got is None:
        return f"Could not download the attachments: {why}"
    flt = str(args.get("name") or "")
    names = [n for n in got if _wanted(n, flt)]
    if not names:
        return "No attachment matches" + (f" «{_lab(flt, 40)}»." if flt else " in that message.")
    scanner = mail_profile_attach.default_scanner()
    out, rest = [], names[READ_MAX_FILES:]
    for name in names[:READ_MAX_FILES]:
        data = got[name]
        o = await asyncio.to_thread(scanner.scan, ctx.principal.user_id, name, data, "", True)
        if not (o.verdict in ("delivered", "clean") and o.scanned):
            out.append(f"«{_lab(name, 50)}» NOT READ by the scan — {o.verdict}: {_lab(o.reason or 'not accepted', 40)}")
            continue
        try:
            att = await asyncio.to_thread(attachments.from_bytes, data, name, None)
        except Exception as e:      # ApiError: empty or too large
            out.append(f"«{_lab(name, 50)}» cannot be read: {_lab(str(e), 80)}")
            continue
        out.append(attachments.turn_block([att]))
    if rest:
        out.append("Not read (limit per call): " + "; ".join(f"«{_lab(n, 40)}»" for n in rest[:10]) + " — call again with name.")
    report(source="mail_read_attachment", results=len(out))
    return wrap_untrusted("mail attachment content", clip("\n\n".join(out), 12000))


TOOLS = [
    ServerTool(TOOL,
               "Save the attachments of the user's mail to their Nextcloud: one message (id), several (ids) or a "
               "search (query, since, folder, page; up to 40 messages per call). First call = dry run: a table of "
               "date, sender, file, size, nothing written. Read it to the user; only if their NEXT message is a yes, "
               "call again with confirm_id. Every file is scanned by the attachment gate and an infected or "
               "rejected one is never saved. Needs account and nextcloud_folder (created if missing). name = optional "
               "file-name filter (words, comma separated, e.g. «invoice,receipt»). Safe to repeat: files already "
               "there are skipped.",
               {"type": "object", "properties": {
                   "account": mt._ACC, "id": {"type": "string"}, "ids": {"type": "string", "description": "message ids, comma separated"},
                   "query": {"type": "string"}, "since": {"type": "string"}, "folder": {"type": "string", "description": "mail folder (default INBOX)"},
                   "page": {"type": "integer"}, "name": {"type": "string"},
                   "nextcloud_folder": {"type": "string", "description": "destination, e.g. «Documenti/Fatture»"},
                   "confirm_id": {"type": "string"}},
                "required": ["account", "nextcloud_folder"]},
               _handler, timeout_s=540, source="nextcloud", allow=mailboxes.offered_to,
               ability="save mail attachments to Nextcloud after scanning them",
               idempotency="key", idem_fields=("account", "id", "ids", "query", "since", "folder", "page", "name",
                                                "nextcloud_folder"),
               idem_when=idempotency.unconfirmed),
    ServerTool(READ_TOOL,
               "Read the CONTENT of a mail's attachments (PDF, Office, text, images via OCR) without saving them "
               "anywhere: use it when the user wants to know what a file says. Needs account and id (message id); "
               "name = optional file-name filter. Every file is scanned by the attachment gate first. Read-only: "
               "no confirmation needed. Saving to Nextcloud is a different step (mail_save_attachments).",
               {"type": "object", "properties": {
                   "account": mt._ACC, "id": {"type": "string"}, "folder": {"type": "string", "description": "mail folder (default INBOX)"},
                   "name": {"type": "string"}},
                "required": ["account", "id"]},
               _read_handler, timeout_s=300, source="mail_read_attachment", allow=mailboxes.offered_to,
               ability="read mail attachments", idempotency="natural"),
]
MAIL_ATTACH_TOOL_NAMES = [t.name for t in TOOLS]


def register_all() -> None:
    for t in TOOLS:
        register(t)


if himalaya.available():
    register_all()
