# SPDX-License-Identifier: MPL-2.0
"""The Files custodian (SPEC §999.9b): the specialist agent that main ERI consults when something must be FILED, for example the
attachments of a mail. It knows every path of the person's allowed spaces, finds where a file went, and asks the filing engine where a
new file belongs. It never moves anything: it puts a decision CARD in front of the person (their phone, one tap) and says so.

Four tools, offered only to the agent whose preset lists them (they are not in the canonical set of main ERI):

  files_tree      every folder of the allowed spaces, as paths, with what each is for (read only)
  files_where     «where is it / where did you put it?»: the move log and the folder names together (read only)
  files_cards     the cards waiting for the person (read only)
  files_propose   one file (a mail attachment by reference, or a file already in Files) -> a decision card; nothing is moved

Behind flags, all off by default: `FILING_CUSTODIAN=1` registers the tools (`register_tools`, called by `main` at start), and the engine's
own `FILING_MODE` (off | propose | live) and the person's `enabled` switch still apply, as everywhere in the filer. The model supplies
names, a sender and a text excerpt: all of it is DATA for the decision and can at most move a score inside the candidates the policy
already allows (SPEC §999.7). The person-facing words of a card are composed by code, never by the model.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

from ..tool_core import ServerTool, ToolContext, register, report
from . import cards as C, decide as D, proposer as PR, routes as R, sources as SRC, store as S

log = logging.getLogger("brain-assist.filing")
NAMES = ("files_tree", "files_where", "files_cards", "files_propose")
MAX_LINES = 60
_REF = re.compile(r"^[A-Za-z0-9_.:~=-]{1,300}$")


def enabled() -> bool:
    return os.getenv("FILING_CUSTODIAN", "").strip().lower() in ("1", "true", "yes", "on")


async def _open(ctx: ToolContext, with_samples: bool = False) -> Tuple[Optional[str], Optional[PR.Context], Optional[Any], str]:
    """(person, context, port, "") or (None, None, None, why). The filer's own narrowed session, only when the person turned it on."""
    from ..tools import files as ftools
    from ..errors import ApiError
    if not ftools.allowed(ctx):
        return None, None, None, "Not available from this profile: filing is asked from a person's own session only."
    if S.mode() == "off":
        return None, None, None, "The filing assistant is not turned on on this server."
    who = ctx.principal.user_id
    try:
        st = S.settings_of(who)
        spaces = sorted(k for k, v in st["spaces"].items() if v.get("allow"))
        if not st["enabled"] or not spaces:
            return None, None, None, "The person has not turned the filing assistant on, or allowed no space. Tell them where: Settings > Files > Organisation."
        port = R._delegated_port(who, spaces)
        return who, await PR.load_context(port, who, with_samples=with_samples), port, ""
    except ApiError as e:
        return None, None, None, f"Not available: {str(e.message)[:160]}."


def _path(space: str, parts: Tuple[str, ...]) -> str:
    return f"{space} / " + " / ".join(parts)


async def _tree(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, pc, _port, why = await _open(ctx)
    if who is None or pc is None:
        return why
    want = str(a.get("space") or "").strip().casefold()
    lines: List[str] = []
    for sp in pc.spaces:
        if want and sp.name.casefold() != want:
            continue
        shared = f" (shared with {', '.join(sp.shared_with)})" if sp.shared_with else ""
        lines.append(f"[{sp.name}]{shared}")
        for f in D.folders_of(sp):
            if f.role == "archive":
                continue
            tag = [t for t in (f.role if f.role != "bucket" else "", f"sensitive:{f.sensitive}" if f.sensitive else "", "not read by the Brain" if f.nobrain else "",
                               "to be created" if f.planned else "") if t]
            about = f" — {f.about}" if f.about else ""
            lines.append("  " + "  " * (len(f.path) - 1) + f.path[-1] + (f" [{', '.join(tag)}]" if tag else "") + about)
        if len(lines) > MAX_LINES:
            lines = lines[:MAX_LINES] + ["…"]
            break
    if pc.skipped:
        lines.append("Not filed into (no valid policy or not reachable): " + ", ".join(sorted(x.split(':')[0] for x in pc.skipped)))
    return "\n".join(lines) or "No space is allowed for filing."


async def _where(ctx: ToolContext, a: Dict[str, Any]) -> str:
    q = str(a.get("query") or "").strip()[:120]
    if not q:
        return "Not done: say what to look for (a name or a few words of it)."
    who, pc, _port, why = await _open(ctx)
    if who is None or pc is None:
        return why
    paths: Dict[str, str] = {}
    for sp in pc.spaces:
        for f in D.folders_of(sp):
            if f.uid:
                paths[f.uid.lower()] = _path(sp.name, f.path)
    lg = C.FilingLog()
    out: List[str] = []
    for r in lg.find_name(who, q):
        dest = paths.get(str(r.get("parent_to_uid") or "").lower(), r["space_to"])
        out.append(f"ERI put «{r['name']}» in {dest} on {C.day_of(r['ts'])}.")
    words = [w for w in D.words(q)]
    for sp in pc.spaces:
        for f in D.folders_of(sp):
            hay = set(D.words(" ".join(f.path) + " " + f.about))
            if words and set(words) <= hay and f.uid:
                out.append(f"A folder that fits: {_path(sp.name, f.path)}")
    report(results=len(out))
    return "\n".join(out[:8]) or "Nothing in the filing log or the folder names matches. Search the documents with ask_brain instead."


async def _cards(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, _pc, _port, why = await _open(ctx)
    if who is None:
        return why
    st = C.CardStore(log=R._log())
    cards = st.list(who, ("open",), 10)
    if not cards:
        return "No card is waiting."
    return "\n".join(f"{i + 1}. «{c['payload']['name']}» -> {' / '.join(c['payload']['folder']['path'])} ({c['source']}, {int(c['confidence'] * 100)}%)"
                     for i, c in enumerate(cards))


async def _propose(ctx: ToolContext, a: Dict[str, Any]) -> str:
    who, pc, port, why = await _open(ctx, with_samples=True)
    if who is None or pc is None:
        return why
    name = str(a.get("name") or "").strip()[:200]
    if not name:
        return "Not done: the file's name is needed."
    mail = a.get("mail") if isinstance(a.get("mail"), dict) else None
    where = a.get("file") if isinstance(a.get("file"), dict) else None
    if mail:
        ids = [str(mail.get(k) or "") for k in ("mailbox", "message", "attachment")]
        if not all(_REF.match(x) for x in ids):
            return "Not done: mail needs {mailbox, message, attachment} exactly as the mail tools gave them."
        item = SRC.item_from_mail(name, str(a.get("sender") or "")[:200], text=str(a.get("text") or ""), doc_type=str(a.get("doc_type") or "")[:40],
                                  mime=str(a.get("mime") or "")[:80], ref="\0".join(ids))
    elif where:
        sp, uid = str(where.get("space") or ""), str(where.get("uid") or "")
        if not sp or not uid:
            return "Not done: file needs {space, uid}."
        from ..files_port import FilesError
        try:
            full = await port.item(sp, uid)
        except FilesError as e:
            return f"Not done: ERI Files answered {e.code}."
        if full is None or full.get("is_dir"):
            return "Not done: that file is not there (or it is a folder)."
        item = SRC.item_from_files(full, sp, full.get("doc") or {}, source="inbox", nobrain=full.get("nobrain") is True)
    else:
        return "Not done: say which file: a mail attachment {mail} or a file in Files {file}."
    store = C.CardStore(log=R._log())
    dec, card = await PR.propose(item, pc, store, locale=str(a.get("locale") or "en")[:2])
    if card is None:
        why = {"photo": "it is a picture, not a document: pictures stay in the photo service", "folder": "it is a folder",
               "system": "it is a system file", "media": "it is audio or video"}.get(dec.reason)
        return (f"No card: {why}." if why else "No card: nothing points clearly to one folder, so the file stays where it is. "
                "Ask the person where it belongs.")
    top = card["payload"]["folder"]
    warn = f" WARNING for the person: {card['payload']['warning']}" if card["payload"]["warning"] else ""
    report(results=1)
    return (f"A card now waits on the person's phone: «{name}» -> {_path(top['space'], tuple(top['path']))} ({int(card['confidence'] * 100)}%). "
            f"Nothing was moved or saved: it happens only if they say yes.{warn} Tell them in one short sentence.")


def register_tools() -> None:
    def tool(name: str, desc: str, props: Dict[str, Any], handler, req: Tuple[str, ...] = ()) -> None:
        register(ServerTool(name=name, description=desc, parameters={"type": "object", "properties": props, "required": list(req)}, handler=handler,
                            timeout_s=60, source="filing", idempotency="natural", ability=""))
    tool("files_tree", "Every folder of the spaces the person allowed for filing, as paths with what each folder is for. Read only.",
         {"space": {"type": "string"}}, _tree)
    tool("files_where", "Find where a file is or where ERI put it: searches the filing log and the folder names. Read only.",
         {"query": {"type": "string"}}, _where, ("query",))
    tool("files_cards", "The decision cards waiting for the person. Read only.", {}, _cards)
    tool("files_propose",
         "Ask where ONE file belongs and put a decision card in front of the person (one tap on their phone). Nothing is moved or saved until "
         "they say yes. A mail attachment: {name, sender, mail:{mailbox,message,attachment}} (+ text: an excerpt the mail tools gave you). "
         "A file already in Files: {name, file:{space,uid}}. Pictures that are not documents get no card.",
         {"name": {"type": "string"}, "sender": {"type": "string"}, "text": {"type": "string"}, "doc_type": {"type": "string"}, "mime": {"type": "string"},
          "mail": {"type": "object", "properties": {"mailbox": {"type": "string"}, "message": {"type": "string"}, "attachment": {"type": "string"}}},
          "file": {"type": "object", "properties": {"space": {"type": "string"}, "uid": {"type": "string"}}}},
         _propose, ("name",))
