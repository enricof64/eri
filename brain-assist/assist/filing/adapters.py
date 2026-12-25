# SPDX-License-Identifier: MPL-2.0
"""The two remaining source adapters of SPEC §999.3: `eri_mailbox` and `chat_export`.

**eri_mailbox** — a document sent or forwarded to the assistant's own address (a mail profile with the `archive_attachments` action).
The profile machinery already did the hard part: the sender is on the profile's allow-list (or is trusted, or the OWNER confirmed the
archive of an untrusted sender) and the attachment came out of the quarantine / antivirus / sandbox gate. `FilingArchiveSink` is the
`ArchiveSink` the profile job calls for such a file: instead of «archiving» it somewhere fixed it puts a DECISION CARD in front of the person
(nothing is saved until their tap). With `FILING_MODE=off`, or for a person who has not turned the filer on, it answers `None`, which is exactly what the
default `NoArchive` did before: the profile job's behaviour does not change.
A card is answered later, so the bytes are fetched AGAIN, through the whole gate, and the sha256 must be the one the card was made for (the same rule as
`mail_profile_run.confirm_archive`). The card's `source_ref` is ids only: `mailbox NUL message NUL sha256`.

**chat_export** — a file of a chat (an attachment the person asked to keep, an exported artifact). A chat attachment lives in memory for ten minutes,
so a card answered tomorrow could not fetch it: `stage_chat_file` first saves it, create-only, into the `inbox` folder of the person's OWN space
(the person's policy says which folder; the share-with-chat folder is just an inbox), and from then on it is a Files item like any other that the
`inbox` watcher proposes, labelled `chat_export` in the log. The mark is the item id in the card store's small per-person state.

Both are behind the filer's own flags (`FILING_MODE`, the person's `enabled`, the allowed spaces); `FILING_CHAT_EXPORT=1` also registers the chat tool.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from ..errors import ApiError
from ..files_port import FilesError
from . import cards as C, decide as D, proposer as PR, sources as SRC, store as S

log = logging.getLogger("brain-assist.filing")
_ID = re.compile(r"^[A-Za-z0-9_.:~=-]{1,300}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
CHAT_MARK = "chat:"


# ── eri_mailbox ─────────────────────────────────────────────────────────────

def mailbox_ref(mailbox: str, message: str, sha256: str) -> str:
    return "\0".join((mailbox, message, sha256))


def parse_mailbox_ref(ref: str) -> Optional[Tuple[str, str, str]]:
    parts = ref.split("\0")
    if len(parts) != 3 or not _ID.match(parts[0]) or not _ID.match(parts[1]) or not _SHA.match(parts[2]):
        return None
    return parts[0], parts[1], parts[2]


def item_from_mailbox(name: str, sender_domain: str, ref: str, *, text: str = "", doc_type: str = "", mime: str = "") -> D.Item:
    """The attachment as a layer-0 item. Only the sender's DOMAIN is known to the profile job, and the filer only ever uses the domain."""
    dom = re.sub(r"[^a-z0-9.-]", "", sender_domain.lower())[:80]
    return D.Item(source="eri_mailbox", name=name, sender=f"x@{dom}" if dom else "", doc_type=doc_type, mime=mime, text=text[:SRC.D_TEXT], uid=ref)


async def fetch_eri_mailbox(person: str, ref: str, *, source: Any = None, scanner: Any = None) -> Tuple[str, bytes]:
    """The attachment again, through the whole gate; the sha256 must be the card's. Nothing is returned that the gate did not deliver."""
    from .. import attachment_gate, himalaya, mail_profile_attach as att, mail_profiles as mp
    parsed = parse_mailbox_ref(ref)
    if parsed is None:
        raise SRC.FetchError("bad_ref")
    mailbox, message, sha = parsed
    if not attachment_gate.enabled() and scanner is None:
        raise SRC.FetchError("gate_needed")
    acc = himalaya.account(mailbox)
    if acc is None or acc.name not in mp.sendable_accounts():
        raise SRC.FetchError("not_assistant_mailbox")
    try:
        msg = await himalaya.read_message(acc.name, message)
    except himalaya.MailError:
        raise SRC.FetchError("message_gone") from None
    kept: Dict[str, bytes] = {}
    outs = await att.process(person, acc, message, list(msg.attachments), "", False, source, scanner, keep=kept)
    for o in outs:
        if o.sha256 == sha and o.verdict in ("delivered", "clean") and o.scanned and o.name in kept:
            return o.name, kept[o.name]
    raise SRC.FetchError("blocked")


SRC.FETCHERS["eri_mailbox"] = fetch_eri_mailbox


class FilingArchiveSink:
    """The `ArchiveSink` of the profile job (`mail_profile_actions.Sinks.archive`): a card instead of a fixed archive. `None` = «no archive here»."""

    def __init__(self, *, propose=None):
        self._propose = propose

    async def archive(self, owner: str, outcome: Any, provenance: Dict[str, Any]) -> Optional[str]:
        if S.mode() == "off":
            return None
        try:
            st = S.settings_of(owner)
        except ApiError:
            return None
        if not st["enabled"] or not any(v.get("allow") for v in st["spaces"].values()):
            return None
        sha = str(provenance.get("sha256") or outcome.sha256 or "")
        ref = mailbox_ref(str(provenance.get("mailbox") or ""), str(provenance.get("message") or ""), sha)
        if parse_mailbox_ref(ref) is None:
            return None
        item = item_from_mailbox(str(outcome.name or provenance.get("name") or "")[:200], str(provenance.get("sender_domain") or ""), ref,
                                 text=str(getattr(outcome, "text", "") or ""))
        try:
            card = await (self._propose or _propose)(owner, item)
        except (ApiError, FilesError) as e:
            log.warning("eri_mailbox: no card person=%s code=%s", owner, getattr(e, "code", "error"))
            return None
        return str(card["id"]) if card else None


async def _propose(owner: str, item: D.Item) -> Optional[Dict[str, Any]]:
    from . import jobs as J
    from ..lang import person_language
    _port, ctx, store = await J._context(owner, with_samples=True)
    _dec, card = await PR.propose(item, ctx, store, locale=person_language(owner)[:2])
    return card


# ── chat_export ─────────────────────────────────────────────────────────────

def is_chat_export(store: C.CardStore, person: str, item_uid: str) -> bool:
    return bool(item_uid) and store.kv_get(person, CHAT_MARK + item_uid) == "1"


async def stage_chat_file(person: str, name: str, data: bytes, *, mime: str = "", port: Any = None, ctx: Any = None,
                          store: Optional[C.CardStore] = None) -> Dict[str, Any]:
    """Save a chat file, create-only, into the `inbox` folder of the person's own space. `{ok, code, space?, uid?, name?}`; never raises for a policy reason."""
    from . import routes as R
    if S.mode() == "off":
        return {"ok": False, "code": "off"}
    why = SRC.skip_reason(name, mime=mime, size=len(data), doc_known=False)
    if why:
        return {"ok": False, "code": why}
    try:
        if ctx is None:
            st = S.settings_of(person)
            spaces = sorted(k for k, v in st["spaces"].items() if v.get("allow"))
            if not st["enabled"] or not spaces:
                return {"ok": False, "code": "not_enabled"}
            port = port or R._delegated_port(person, spaces)
            ctx = await PR.load_context(port, person, with_samples=False)
        own = [sp.name for sp in ctx.spaces if sp.own and sp.name in ctx.inbox]
        if not own:
            return {"ok": False, "code": "no_inbox"}
        space, inbox = own[0], ctx.inbox[own[0]]
        from . import executor as X
        kids = await _children(port, space, inbox)
        final = X.unique_name(name, [str(k.get("name")) for k in kids])
        oid = hashlib.sha256(f"chatstage\0{person}\0{inbox}\0{final}\0{hashlib.sha256(data).hexdigest()}".encode()).hexdigest()[:32]
        made = await port.put(space, inbox, final, data, oid)
    except ApiError as e:
        return {"ok": False, "code": e.code}
    except FilesError as e:
        return {"ok": False, "code": e.code}
    uid = str(made.get("id") or "")
    if uid:
        (store or C.CardStore(log=R._log())).kv_set(person, CHAT_MARK + uid, "1")
    return {"ok": True, "code": "staged", "space": space, "uid": uid, "name": final}


async def _children(port: Any, space: str, folder: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    after = None
    for _ in range(20):
        page = await port.children(space, folder, after)
        out += list(page.get("items") or [])
        after = page.get("next")
        if not after:
            break
    return out


def chat_enabled() -> bool:
    return os.getenv("FILING_CHAT_EXPORT", "").strip().lower() in ("1", "true", "yes", "on")


async def _keep(ctx: Any, args: Dict[str, Any]) -> str:
    """Chat tool: keep the files attached to this turn in ERI Files (the person's `To sort`, where the filer proposes a place)."""
    from .. import attachments
    from ..tool_core import report
    from ..tools import files as ftools
    if not ftools.allowed(ctx):
        return "Not available from this profile."
    if not ftools.STORE_ORDER.search(ctx.user_text or ""):
        return "Not done: the person's message of THIS turn must ask to keep or file the file. Ask them first."
    atts = attachments.current(ctx.session) if ctx.session is not None else []
    want = str(args.get("file") or "").strip().lower()
    if want and len(atts) > 1:
        atts = [a for a in atts if want in a.name.lower() or a.id == want] or atts
    if not atts:
        return ftools.NO_FILE
    lines = []
    done = 0
    for a in atts[:5]:
        r = await stage_chat_file(ctx.principal.user_id, a.name, a.data, mime=a.mime)
        done += int(r["ok"])
        lines.append(f"«{a.name}»: " + ("saved in the person's To sort folder; ERI will propose where it belongs" if r["ok"] else f"not saved ({r['code']})"))
    report(results=done)
    return "\n".join(lines)


def register_tools() -> None:
    from ..tool_core import ServerTool, register
    register(ServerTool(name="files_keep_chat", description="Keep the file(s) attached to this chat in ERI Files, in the person's «To sort» folder, where ERI proposes the right place. "
                        "ONLY when the person asked to keep or file the file.",
                        parameters={"type": "object", "properties": {"file": {"type": "string"}}, "required": []}, handler=_keep, timeout_s=60,
                        source="filing", idempotency="natural", ability=""))
