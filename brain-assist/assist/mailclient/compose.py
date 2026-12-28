# SPDX-License-Identifier: MPL-2.0
"""Compose, reply, reply-all and forward from the client (SPEC §941.7): the SERVER pre-fills a card in the existing card store
(`mail_card`, §263) and returns `{card_id, nonce}`; the card's own routes do the rest (check, «Help me write», send with its undo
window, save to drafts). Nothing is sent from here. Every rule of §263 applies unchanged: the person's own session, `space:false`,
caps, rate limits, no auto-send. The quoted original is the cleaned text (§940), capped; it is DATA the person reads and edits.

A Gmail-API mailbox composes only when it may SEND (operator released + the person's own «send» switch for the mailbox, M5): otherwise
`409 mail.reply_not_enabled`, never a silent fallback to another mailbox. A reply carries the provider's conversation id, so
a Gmail reply stays in its thread.
"""
from __future__ import annotations

import re
from email.utils import getaddresses
from typing import Tuple, Any, Dict, List, Optional

from .. import mail_card, mail_text
from . import backend as B
from . import safe
from . import service as V
from . import recipient as RC
from . import settings as cfg
from .send import factory as send_factory

QUOTE_CAP = 3000
MODES = ("new", "reply", "reply_all", "forward")


class ComposeError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


def _addr(v: str) -> str:
    return (getaddresses([v])[0][1] or "").strip().lower() if v else ""


def _prefix(subject: str, tag: str) -> str:
    s = " ".join((subject or "").split())
    return s if re.match(rf"^\s*{tag}\s*:", s, re.I) else f"{'Re' if tag == 're' else 'Fwd'}: {s}".strip()


def _quote(text: str, who: str, when: str, forward: bool) -> str:
    body = (text or "").strip()[:QUOTE_CAP]
    head = f"---------- Forwarded message ----------\nFrom: {who}\nDate: {when}\n" if forward else f"On {when[:10]}, {who} wrote:"
    quoted = "\n".join(("" if forward else "> ") + ln for ln in body.splitlines())
    return "\n\n" + head + "\n" + quoted


def _can_send_from(person: str, b: V.Box) -> bool:
    return bool(b.supported and not b.is_agent and not b.is_file and send_factory.may_send_from(person, b.acc))


async def _addressed_identity(person: str, box: V.Box, e: Any, m: Any) -> Tuple[V.Box, str, str]:
    """(mailbox to send from, From address or '' for its own, why). The cascade of `recipient.py`: To, Cc, then the delivery headers. A
    message addressed to an alias of THIS mailbox is answered from that alias; one addressed to another of the person's mailboxes (a
    work alias forwarded here) is answered from that mailbox when it may send; anything else, or an identity that cannot send, keeps the
    mailbox that holds the message."""
    boxes = [b for b in await V.boxes_of(person)]
    ids = RC.identity_map(boxes, lambda b: cfg.get(person, b.id)["aliases"])
    hit = RC.match_recipient(RC.headers_of(e.to, e.cc, getattr(m, "headers", None) or {}), ids)
    if hit is None:
        return box, "", "mailbox"
    acc_id, addr = hit
    target = box if acc_id == box.id else next((b for b in boxes if b.id == acc_id), None)
    if target is None or not _can_send_from(person, target):
        return box, "", "mailbox"
    own = {_addr(target.address)} | ({_addr(target.acc.twin.email)} if target.acc.twin is not None else set())
    alias = addr if addr not in own and addr in cfg.get(person, target.id)["aliases"] else ""
    return target, alias, "addressed_to" if (target is not box or alias) else "mailbox"


async def carry_attachments(person: str, box: V.Box, card_id: str, message_id: str) -> Dict[str, Any]:
    """`{card, attachments_skipped}`: the original's files onto the person's forward card (the person tapped «add them»)."""
    row = mail_card._get_row(card_id, person)
    if row["account"] != box.acc.name:
        raise ComposeError(409, "mail.mailbox", "this card belongs to another mailbox")
    try:
        m = await V._message(box, message_id)
    except B.MailError as e:
        raise ComposeError(404, e.code, "message not found") from None
    shown, skipped = await _carry_attachments(person, box, message_id, m, card_id)
    return {"card": shown, "attachments_skipped": skipped}


async def _carry_attachments(person: str, box: V.Box, message_id: str, m: Any, card_id: str) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """A forward the person chose to send WITH the original's files: each one is fetched from the message, scanned by the attachment gate
    and stored on the card like a file the person picked (so it can be removed, and is checked again at dispatch). A file that does not fit
    (count, total size) or is refused is left out and named; the rest still comes. Returns (the card as the client sees it, the skipped)."""
    from .. import mail_attachments as MA
    lim = MA.limits()
    skipped: List[Dict[str, str]] = []
    for a in list(m.attachments)[:60]:
        name = str(a.name or "file")[:120]
        row = mail_card._get_row(card_id, person)
        have = MA.load(row["attach_json"])
        left = lim["total_bytes"] - sum(int(i["size"]) for i in MA.included(have))
        if len(MA.included(have)) >= lim["files"] or left <= 0 or (a.size and a.size > left):
            skipped.append({"name": name, "why": "limit"})
            continue
        try:
            _att, data = await V.attachment_bytes(box, message_id, a.id, left)
            await mail_card.add_upload(person, card_id, name, data)
        except B.MailError:
            skipped.append({"name": name, "why": "unreadable"})
        except mail_card.ApiError as e:
            skipped.append({"name": name, "why": "blocked" if e.code == "mail.attach_blocked" else "limit" if e.code in ("mail.attach_size", "mail.attach_count") else "unavailable"})
    return await mail_card.view(card_id, person), skipped


async def build(person: str, box: V.Box, mode: str, message_id: Optional[str], *, prefill_body: str = "", prefill_subject: str = "") -> Dict[str, Any]:
    if mode not in MODES:
        raise ComposeError(422, "mail.bad_mode", "mode is new, reply, reply_all or forward")
    if box.acc.source == "microsoft" and not send_factory.microsoft_send_allowed(person, box.acc):
        raise ComposeError(409, "mail.reply_not_enabled", "sending from this Microsoft mailbox is not enabled")
    if box.acc.source == "google" and not send_factory.gmail_send_allowed(person, box.acc):
        raise ComposeError(409, "mail.reply_not_enabled", "replying from a Gmail connected with the API is not enabled for this mailbox")
    if not box.supported or box.is_agent:
        raise ComposeError(409, "mail.unsupported", "this mailbox cannot send from the client")
    to: List[str] = []
    cc: List[str] = []
    subject, body, irt, refs, thread = "", "", "", "", ""
    from_addr, via = "", "mailbox"
    if mode != "new":
        if not message_id:
            raise ComposeError(422, "mail.bad_ids", "name the message to answer")
        try:
            m = await V._message(box, message_id)
        except B.MailError as e:
            raise ComposeError(404, e.code, "message not found") from None
        e = m.envelope
        own = {_addr(box.address)} | ({_addr(box.acc.twin.email)} if box.acc.twin is not None else set())
        text, _n = V.body_of(m, collapse=True)
        who = e.sender() or e.from_addr
        irt = (e.message_id or "")[:300]
        thread = str(getattr(m, "thread_id", "") or getattr(e, "thread_id", "") or "")[:64]
        refs = " ".join(x for x in (m.headers.get("references", ""), e.message_id) if x)[-600:]
        if mode in ("reply", "reply_all"):
            held_by = box
            box, from_addr, via = await _addressed_identity(person, box, e, m)       # the identity the message was addressed to
            if box is not held_by:
                thread = ""                                    # a provider thread id means nothing to another mailbox: the headers thread it
            own = {_addr(box.address)} | ({_addr(box.acc.twin.email)} if box.acc.twin is not None else set())
            to = [m.headers.get("reply-to") or e.from_addr]
            to = [_addr(x) for x in to if _addr(x)]
            if mode == "reply_all":
                everyone = [_addr(x) for x in list(e.to) + list(e.cc)]
                cc = [x for x in dict.fromkeys(everyone) if x and x not in own and x not in to]
            subject, body = _prefix(e.subject, "re"), _quote(text, who, e.date, False)
        else:
            subject, body = _prefix(e.subject, "fwd"), _quote(text, who, e.date, True)
    text = " ".join(str(prefill_subject or "").split())[:200]
    mine = str(prefill_body or "").replace("\x00", "").strip()[:4000]               # a proposal of the assistant the person chose: theirs to edit
    if text:
        subject = text
    sig = cfg.get(person, box.id)["signature"]
    if mine or sig:
        # the signature is part of the text the person reads and edits, above the quote: never added behind their back at send time
        body = (mine + ("\n\n-- \n" + sig if sig else "")) + body
    card = mail_card.create(person, "", box.acc, to, subject, body[:mail_card.MAX_BODY], in_reply_to=irt, refs=refs, cc=cc, thread_id=thread, from_addr=from_addr)
    out = {"card_id": card.get("id"), "nonce": card.get("nonce"), "card": {k: v for k, v in card.items() if k != "nonce"},
           "from_identity": {"mailbox": box.id, "address": from_addr or box.acc.email, "via": via}}
    if mode == "forward" and m.attachments:            # the client offers «add the original's files»: it names them, nothing is fetched yet
        out["original_attachments"] = [{"name": safe.neutralise(a.name or "file", keep_newlines=False)[:120], "size": int(a.size or 0)} for a in m.attachments[:60]]
    return out


async def invite_answer(person: str, box: V.Box, message_id: str, response: str, *, organizer_confirmed: bool = False) -> Dict[str, Any]:
    """A DRAFT card that answers the calendar invitation of one message (M9 1b): accept, decline or tentative. Nothing leaves here:
    the person reads the card (to the organiser, a one-line text, the calendar answer riding on it) and sends it with the same click
    as any message, `/v1/mail/cards/<id>/send`. The answer is built from the message's own calendar part; the free text of the event
    and the other guests never go into it."""
    from . import invite as I
    if not V.invite_answers_enabled():
        raise ComposeError(404, "mail.invites_disabled", "answering calendar invitations is not enabled on this server")
    if not _can_send_from(person, box) or box.is_file:
        raise ComposeError(409, "mail.reply_not_enabled", "this mailbox cannot send an answer from here")
    try:
        m, parts = await V._invite_parts(box, message_id)
    except B.MailError as e:
        raise ComposeError(404, e.code, "message not found") from None
    mine = [a for a in {_addr(box.address)} | ({_addr(box.acc.twin.email)} if box.acc.twin is not None else set()) if a]
    last: Optional[I.ReplyRefused] = None
    for data in parts:
        try:
            ans = I.reply(data, response, mine, organizer_confirmed=organizer_confirmed, senders=[_addr(m.envelope.from_addr)])   # From only: Reply-To and Sender are as free to forge as the calendar part
        except I.ReplyRefused as e:
            last = e
            continue
        e = m.envelope
        irt = (e.message_id or "")[:300]
        refs = " ".join(x for x in (m.headers.get("references", ""), e.message_id) if x)[-600:]
        thread = str(getattr(m, "thread_id", "") or getattr(e, "thread_id", "") or "")[:64]
        card = mail_card.create(person, "", box.acc, [ans["to"]], ans["subject"], ans["body"], in_reply_to=irt, refs=refs, thread_id=thread,
                                ical=ans["ical"])
        return {"card_id": card.get("id"), "nonce": card.get("nonce"), "card": {k: v for k, v in card.items() if k != "nonce"},
                "answer": {"response": response, "to": ans["to"], "title": ans["title"]}}
    raise ComposeError(409 if last else 404, last.code if last else "mail.invite_none", str(last) if last else "this message has no invitation")


async def unsubscribe_card(person: str, box: V.Box, message_id: str, to: str, subject: str) -> Dict[str, Any]:
    """A DRAFT card to a list's own unsubscribe address (M9 4): the person reads it and sends it like any message. Nothing leaves here."""
    if not _can_send_from(person, box) or box.is_file:
        raise ComposeError(409, "mail.reply_not_enabled", "this mailbox cannot send from here")
    card = mail_card.create(person, "", box.acc, [to], subject or "unsubscribe", "Please unsubscribe this address from your mailing list.\n")
    return {"card_id": card.get("id"), "nonce": card.get("nonce"), "card": {k: v for k, v in card.items() if k != "nonce"}}
