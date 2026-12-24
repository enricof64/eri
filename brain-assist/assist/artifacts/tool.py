# SPDX-License-Identifier: MPL-2.0
"""The `artifact` server tool (SPEC §18).

The model calls `artifact(action, id?, type, title, content, ...)`; the content
is stored as a new VERSION of an artifact of the current conversation, and the
client gets an `artifact` event so it can open the side panel while the model
is still writing its (short) answer.

Offered only to chat clients (`ARTIFACT_CLIENTS`, default `chat,app`): the
voice/overlay Assist, WhatsApp and the secretary have no panel to show it in.
The set is fixed per client, so the prompt prefix stays cacheable.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from ..tool_core import ServerTool, ToolContext, clip, register, report
from . import guard, spec
from .store import store
from .. import quality

log = logging.getLogger("brain-assist.artifacts")

NAME = "artifact"
READ_CHARS = 12000
HISTORY_CHARS = 8000          # see "the artifact calls in the conversation context"
PLACEHOLDER = re.compile(r"^\s*\[(\d+ characters, )?(stored|content)\b", re.I)

DESCRIPTION = (
    "Create or update an ARTIFACT: content shown to the user in a side panel next to the chat, "
    "versioned and downloadable. Use it for things to look at, reuse or download: web pages and "
    "small interactive apps (type html: ONE self-contained file, inline CSS/JS, no external "
    "resources — network is blocked), svg images, mermaid diagrams, charts from data (chart), "
    "documents (markdown), code files (code + language). Not for short answers or snippets. "
    "After creating it, answer in one or two sentences and do NOT repeat the content. "
    "To REVISE an existing one: if its current content is not in the conversation above, first "
    "call action=read (offset continues a long one); then action=update with its id and "
    "old_text + new_text: targeted "
    "edits of the parts that change (call it several times for several changes; everything else "
    "stays as it is). Send the full new content only when the user asks for a rewrite or the "
    "structure changes radically, and then keep every section, point and number of the previous "
    "version: never drop content silently. When the user asks to REMOVE sections or points, "
    "really remove them: use old_text with new_text empty (or full content plus "
    "allow_removals=true and removed_reason). NEVER add a section that restates what was removed "
    "(«Rimosso», «Removed», «Eliminato»…) or move it to the end: the old text stays only in the "
    "previous version, and the tool refuses such a section. Then tell the user plainly what you "
    "removed, that the previous version (vN, in the version menu) still has it, and that you can "
    "restore it (action=restore, version=N). Several updates in one turn are folded into ONE version. Never "
    "create a new artifact to get around a limit or an error of an existing one: keep updating "
    "the same one. action=list shows this conversation's artifacts. "
    "For a FILE THE USER ATTACHED use action=from_attachment with its attachment_id: the "
    "artifact is made from the file's original bytes (an HTML file becomes a live preview). "
    "Never retype an attached file into content. "
    'chart content is JSON: {"kind":"line|bar|area|pie|scatter","title":"","x_label":"",'
    '"y_label":"","unit":"","labels":["..."],"series":[{"name":"","values":[1,2]}]}.')

PARAMETERS: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {"type": "string",
                   "enum": ["create", "update", "list", "read", "restore", "from_attachment"]},
        "id": {"type": "string", "description": "artifact id (update/read)"},
        "attachment_id": {"type": "string",
                          "description": "from_attachment: id of a file the user attached"},
        "type": {"type": "string", "enum": list(spec.TYPES)},
        "title": {"type": "string"},
        "language": {"type": "string", "description": "for type code: python, kotlin, sql…"},
        "content": {"type": "string", "description": "the whole content"},
        "offset": {"type": "integer", "description": "read: start from this character"},
        "version": {"type": "integer",
                    "description": "restore: the version whose content becomes the new latest one"},
        "old_text": {"type": "string", "description": "update: exact text to replace"},
        "new_text": {"type": "string", "description": "update: replacement"},
        "allow_removals": {"type": "boolean",
                           "description": "update with full content: the user asked to remove "
                                          "parts of the previous version (really remove them; "
                                          "never list them in a «Rimosso» section)"},
        "removed_reason": {"type": "string",
                           "description": "with allow_removals: what the user asked to remove"},
    },
    "required": ["action"],
}


def clients() -> List[str]:
    raw = os.getenv("ARTIFACT_CLIENTS", "chat,app")
    return [c.strip().lower() for c in raw.split(",") if c.strip()]


def enabled_for(client: str) -> bool:
    return (client or "").lower() in clients()


CONVERT = "convert_file"
OFFICE = "create_office_file"
SEND = "send_file"                      # SPEC §867: hand the person an existing file


def offer(names: List[str], client: str) -> List[str]:
    """The tool list of a turn with `artifact` added (chat clients, at the end
    if the router did not include it) or removed (everyone else). SPEC §81:
    `convert_file` right after it, same clients, when a converter is configured."""
    from ..convert import engine
    names = [n for n in names if n not in (NAME, CONVERT, OFFICE, SEND)]
    if enabled_for(client):
        names.append(NAME)
        if engine.enabled():
            names.append(CONVERT)
        names.append(OFFICE)             # SPEC §435: Word/Excel/PowerPoint, built natively
        names.append(SEND)               # SPEC §867: an existing file as a card with Preview and Download
    return names


def max_tokens() -> int:
    """Generation budget of a step that may write an artifact (it is a tool
    argument, so the usual short-answer cap would truncate it)."""
    try:
        return max(512, int(os.getenv("ARTIFACT_MAX_TOKENS", "8000")))
    except ValueError:
        return 8000


def link(refs: List[Dict[str, Any]], message_id: Optional[str]) -> None:
    if not message_id:
        return
    try:
        store().link_message(refs, message_id)
    except Exception:  # noqa: BLE001 — never fail an answer already given
        log.exception("artifacts: versions not linked to message %s", message_id)


def ref(art: Dict[str, Any]) -> Dict[str, Any]:
    """What clients receive in events and in message metadata."""
    out = {"id": art["id"], "version": int(art["latest_version"]), "type": art["type"],
           "title": art["title"], "conversation_id": art["conversation_id"]}
    if art.get("language"):
        out["language"] = art["language"]
    return out


# ── the artifact calls in the conversation context ──────────────────────────
# Artifact calls stay in the context (session history, and the context rebuilt
# from the archive) WITH their real content up to HISTORY_CHARS: a genuine
# example the model can edit with old_text/new_text. Larger calls are left out
# entirely (call + result). A placeholder in their place was measured to be
# IMITATED: the model then "created" artifacts whose content was the
# placeholder. The list in the user message (`context_line`) still tells the
# model which artifacts exist and their ids.

def _call_size(call: Dict[str, Any]) -> int:
    fn = call.get("function") or {}
    if fn.get("name") != NAME:
        return 0
    try:
        args = json.loads(fn.get("arguments") or "{}")
    except ValueError:
        return 0
    if not isinstance(args, dict):
        return 0
    return max(len(str(args.get(k) or "")) for k in ("content", "new_text", "old_text"))


def compact_history(msgs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """A turn's messages as they stay in the session history: artifact calls
    larger than HISTORY_CHARS are removed together with their result."""
    drop: set = set()
    out: List[Dict[str, Any]] = []
    for m in msgs:
        calls = m.get("tool_calls")
        if m.get("role") == "assistant" and calls:
            big = {c.get("id") for c in calls if _call_size(c) > HISTORY_CHARS}
            if big:
                drop |= big
                keep = [c for c in calls if c.get("id") not in big]
                if not keep and not (m.get("content") or "").strip():
                    continue
                m = ({**m, "tool_calls": keep} if keep
                     else {k: v for k, v in m.items() if k != "tool_calls"})
        if m.get("role") == "tool" and m.get("tool_call_id") in drop:
            continue
        out.append(m)
    return out


def replay(refs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Tool call + result messages standing for the artifact calls of an
    archived turn (the context rebuilt from the archive is text only), with
    the REAL content of that version when it is small enough."""
    calls, results = [], []
    st = store()
    for r in refs:
        try:
            v = st.version(str(r.get("id") or ""), int(r.get("version") or 1))
        except (TypeError, ValueError):
            v = None
        if v is None or len(v["content"]) > HISTORY_CHARS:
            continue
        if spec.is_mail_view(v["content"]):
            continue                    # a mail shown to the person: never back into the model's context
        if v["type"] not in spec.TYPES or v.get("data") is not None:
            # SPEC §81: a converted file is not something the model wrote; a
            # replayed «create pdf» call would be imitated with a summary as content
            continue
        cid = "call_" + uuid.uuid4().hex[:12]
        first = int(v["version"]) == 1
        args: Dict[str, Any] = {"action": "create" if first else "update"}
        if not first:
            args["id"] = r["id"]
        args.update({"type": v["type"], "title": v["title"]})
        if v.get("language"):
            args["language"] = v["language"]
        args["content"] = v["content"]
        calls.append({"id": cid, "type": "function",
                      "function": {"name": NAME, "arguments": json.dumps(args, ensure_ascii=False)}})
        results.append({"role": "tool", "tool_call_id": cid,
                        "content": f"Artifact {r['id']} v{v['version']} saved."})
    if not calls:
        return []
    return [{"role": "assistant", "content": "", "tool_calls": calls}] + results


def context_line(cid: Optional[str]) -> str:
    """User-message line listing the conversation's artifacts (ids for updates)."""
    if not cid:
        return ""
    try:
        arts = store().by_conversation(cid)
    except Exception:  # noqa: BLE001
        return ""
    if not arts:
        return ""
    items = "; ".join(f"{a['id']} v{a['latest_version']} {a['type']} «{_listed_title(a)}»"
                      + _outline(a) for a in arts[-10:])
    return ("(Artifacts of this conversation — to change one, call artifact with action=update, "
            "its id and old_text + new_text for each change; if you do not see its content "
            f"above, action=read first; never drop parts the user did not ask to remove: {items})")


def _listed_title(a: Dict[str, Any]) -> str:
    """The title as the model may see it: a mail shown to the person carries the sender's subject, and the
    model is not told it (the subject is outside text, and this list is not wrapped as such)."""
    if a.get("type") == "file":
        # SPEC §867: a file's name comes from the person's storage (anyone may have named it): one clean line
        from ..attachment_gate import name_label
        return name_label(a.get("title"), 80)
    if str(a.get("title") or "").startswith(spec.MAIL_VIEW_TITLE):
        try:
            if spec.is_mail_view((store().version(a["id"]) or {}).get("content")):
                return "e-mail shown to the person"
        except Exception:  # noqa: BLE001
            return "e-mail shown to the person"
    return str(a.get("title") or "")


def _outline(a: Dict[str, Any]) -> str:
    """SPEC §113: the sections of a long markdown artifact, whose content is not
    in the context (over HISTORY_CHARS), so the model knows what is there."""
    if a.get("type") != "markdown":
        return ""
    try:
        v = store().version(a["id"]) or {}
    except Exception:  # noqa: BLE001
        return ""
    text = v.get("content") or ""
    if len(text) <= HISTORY_CHARS:
        return ""
    o = guard.outline(text)
    return f" [{len(text)} characters, sections: {o}]" if o else f" [{len(text)} characters]"


def _real(content: str) -> str:
    if len(content) < 200 and PLACEHOLDER.match(content):
        raise spec.ArtifactInvalid("content is a placeholder: write the complete content itself")
    return content


def _resolve(cid: str, args: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The artifact an update/read refers to: by id; else by exact title; else
    the only artifact of the conversation (the model often forgets the id once
    the conversation is reloaded from the archive)."""
    st = store()
    aid = str(args.get("id") or "").strip()
    if aid:
        art = st.get(aid)
        return art if art and art["conversation_id"] == cid else None
    arts = st.by_conversation(cid)
    title = spec.clean_title(args.get("title")).lower()
    if title:
        same = [a for a in arts if a["title"].lower() == title]
        if len(same) == 1:
            return same[0]
    return arts[0] if len(arts) == 1 else None


async def _emit(ctx: ToolContext, r: Dict[str, Any]) -> None:
    # SPEC §116: an amended version replaces its earlier ref (one card per version)
    same = [i for i, x in enumerate(ctx.artifacts)
            if x.get("id") == r["id"] and x.get("version") == r["version"]]
    if same:
        ctx.artifacts[same[0]] = r
    else:
        ctx.artifacts.append(r)
    if ctx.emit is not None:
        try:
            await ctx.emit({"type": "artifact", "turn_id": ctx.turn_id, "artifact": r})
        except Exception:  # noqa: BLE001 — a closed socket must not fail the tool
            log.debug("artifact event not delivered", exc_info=True)


async def handle(ctx: ToolContext, args: Dict[str, Any]) -> str:
    conv = ctx.conversation or {}
    cid, owner = conv.get("id"), conv.get("owner")
    if not cid or not owner:
        report(source="artifacts", err="no_conversation")
        return "Artifacts are not available here (no conversation to attach them to)."
    action = str(args.get("action") or "create").strip().lower()
    st = store()
    try:
        if action == "list":
            arts = st.by_conversation(cid)
            report(source="artifacts", results=len(arts))
            if not arts:
                return "No artifacts in this conversation."
            return "\n".join(f"- {a['id']} v{a['latest_version']} {a['type']}"
                             f"{'/' + a['language'] if a.get('language') else ''}: {_listed_title(a)}"
                             for a in arts)
        if action == "read":
            art = _resolve(cid, args)
            if art is None:
                return "Artifact not found in this conversation: use action=list."
            text = (st.version(art["id"]) or {}).get("content", "")
            if spec.is_mail_view(text):
                report(source="artifacts", err="mail_view")
                return ("This artifact is an e-mail shown to the person: its text is not available to you. "
                        "If they want you to read or summarise that message, use mail_read on it.")
            try:
                off = max(0, int(args.get("offset") or 0))
            except (TypeError, ValueError):
                off = 0
            part = text[off:off + READ_CHARS]
            more = len(text) > off + READ_CHARS
            report(source="artifacts", results=1)
            head = (f"{art['id']} v{art['latest_version']} {art['type']} «{art['title']}» "
                    f"({len(text)} characters" + (f", from {off}" if off else "") + "):\n")
            return head + part + (f"\n[continues: call read again with offset={off + READ_CHARS}]"
                                  if more else "")
        if action == "create":
            return await _create(ctx, cid, owner, args)
        if action == "update":
            return await _update(ctx, cid, args)
        if action == "restore":
            return await _restore(ctx, cid, args)
        if action in ("from_attachment", "attachment"):
            return await _from_attachment(ctx, cid, owner, args)
        raise spec.ArtifactInvalid("action must be create, update, list, read, restore or from_attachment")
    except spec.ArtifactInvalid as e:
        report(source="artifacts", err="invalid")
        return f"Artifact NOT saved: {e}. Fix it and call the tool again."


async def _create(ctx: ToolContext, cid: str, owner: str, args: Dict[str, Any]) -> str:
    st = store()
    lim = spec.limits()
    if st.count_conversation(cid) >= lim["max_per_conversation"]:
        raise spec.ArtifactInvalid(f"this conversation already has {lim['max_per_conversation']} "
                                   "artifacts: update an existing one")
    type_ = spec.normalise_type(args.get("type"))
    language = spec.clean_language(args.get("language")) if type_ == "code" else None
    content = _real(spec.validate(type_, args.get("content"), language))
    title = spec.clean_title(args.get("title")) or type_.capitalize()
    content, review = await _quality(ctx, type_, content)
    return await _store_new(ctx, cid, owner, type_, title, content, language, review=review)


def _made_this_turn(ctx: ToolContext) -> Dict[str, str]:
    """digest of (type, title, content) -> artifact id, for this turn."""
    d = getattr(ctx, "_artifact_digests", None)
    if d is None:
        d = {}
        setattr(ctx, "_artifact_digests", d)
    return d


def _quality_kind(ctx: ToolContext, type_: str, content: str) -> Optional[str]:
    """SPEC §111: which deliverables get the ledger + review (None = none)."""
    if type_ != "markdown" or not quality.flags()["loop"]:
        return None
    ch = ctx.channel or {}
    if ch.get("long_job"):              # a long job: only its synthesis, with the job's ledger
        return "risultato di un lavoro lungo" if ch.get("ledger") else None
    return "documento o piano" if len(content) >= quality.flags()["min_chars"] else None


async def _quality(ctx: ToolContext, type_: str, content: str,
                   extra: Optional[List[Dict[str, str]]] = None
                   ) -> Tuple[str, Optional[Dict[str, Any]]]:
    """`extra`: requirements added to the user's (SPEC §113: the items of the
    previous version an update lost), so the review checks them too."""
    kind = _quality_kind(ctx, type_, content)
    if kind is None:
        return content, None
    cache = getattr(ctx, "_quality_done", None)
    if cache is None:
        cache = {}
        setattr(ctx, "_quality_done", cache)
    key = hashlib.sha256((content + json.dumps(extra or [])).encode()).hexdigest()
    if key in cache:                    # the same draft again in this turn: no second review
        return cache[key]
    if ctx.emit is not None:
        try:
            await ctx.emit({"type": "status", "turn_id": ctx.turn_id,
                            "text": "Ricontrollo che copra tutte le tue richieste…"})
        except Exception:  # noqa: BLE001 - a status line is optional
            pass
    out: Tuple[str, Optional[Dict[str, Any]]] = (content, None)
    try:
        async def go():
            ledger = (ctx.channel or {}).get("ledger") or await quality.extract_ledger(
                quality.user_texts(getattr(ctx.session, "history", None) or [], ctx.user_text))
            return await quality.improve(content, list(ledger) + list(extra or []), kind)
        text, record = await asyncio.wait_for(go(), timeout=quality.budget_s())
        try:
            text = _real(spec.validate(type_, text, None))
        except spec.ArtifactInvalid:
            text = content
        out = (text, record)
    except Exception:  # noqa: BLE001 - the draft is still delivered
        log.warning("artifact quality pass failed", exc_info=True)
    cache[key] = out
    return out


async def _store_new(ctx: ToolContext, cid: str, owner: str, type_: str, title: str,
                     content: str, language: Optional[str], data: Optional[bytes] = None,
                     note: str = "", review: Optional[Dict[str, Any]] = None,
                     file_meta: Optional[Dict[str, Any]] = None) -> str:
    """Create the artifact, or — for the SAME content created earlier in this
    turn — answer with that one instead of a duplicate (SPEC §81: a model in
    a loop made the same artifact over and over)."""
    st = store()
    h = hashlib.sha256()
    for part in (type_, title, language or "", content, str((file_meta or {}).get("filename") or "")):
        h.update(part.encode() + b"\x00")
    if data is not None:
        h.update(data)
    key = h.hexdigest()
    seen = _made_this_turn(ctx)
    if key in seen and st.get(seen[key]) is not None:
        report(source="artifacts", results=0, err="duplicate")
        return (f"Artifact {seen[key]} with exactly this content was ALREADY created in this turn: "
                "nothing new was saved. Do not call artifact again for it; tell the user it is "
                "in the side panel.")
    from .. import spaces
    fm = file_meta or {}
    art = st.create(cid, owner, type_, title, content, language=language, turn_id=ctx.turn_id,
                    space_id=spaces.space_id(ctx.principal), data=data, filename=fm.get("filename"),
                    mime=fm.get("mime"), preview=fm.get("preview"), preview_mime=fm.get("preview_mime"))
    if review is not None:
        st.save_review(art["id"], 1, review)
    seen[key] = art["id"]
    r = ref(art)
    if fm.get("filename"):
        # SPEC §867: the card needs the real name and size without a round trip
        r.update({"filename": fm["filename"], "size": len(data or b""), "mime": spec.served_mime(fm.get("mime")),
                  "preview": bool(fm.get("preview"))})
    await _emit(ctx, r)
    report(source="artifacts", results=1)
    note_suffix = note
    if review is not None and (review.get("coverage") or review.get("review")):
        note_suffix = (note + " — reviewed against the user's requests (a «Richieste coperte» "
                       "table is at the end")
        if review.get("revised"):
            note_suffix += ", revised once"
        note_suffix += ")"
    return (f"Artifact {art['id']} v1 created ({type_}, «{title}»){note_suffix}. The user sees it in the "
            "side panel: do not repeat its content, say in one or two sentences what it is.")


# Attachment extension -> code language (from_attachment of a source/data file)
_LANG_OF_EXT = {"py": "python", "js": "javascript", "ts": "typescript", "kt": "kotlin",
                "java": "java", "go": "go", "rs": "rust", "c": "c", "cpp": "cpp", "cs": "csharp",
                "rb": "ruby", "php": "php", "swift": "swift", "sh": "bash", "sql": "sql",
                "json": "json", "yaml": "yaml", "yml": "yaml", "toml": "toml", "xml": "xml",
                "css": "css", "csv": "csv", "ini": "ini", "lua": "lua", "dart": "dart",
                "ics": "text", "vcf": "text", "log": "text", "txt": "text", "tsv": "text"}


def attachment_kind(name: str, mime: str) -> Optional[Tuple[str, Optional[str]]]:
    """(artifact type, language) an attached file becomes, None = not showable."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if mime == "application/pdf":
        return "pdf", None
    if ext == "svg":
        return "svg", None
    if mime == "text/html" or ext in ("html", "htm"):
        return "html", None
    if mime == "text/markdown" or ext in ("md", "markdown"):
        return "markdown", None
    if ext == "mmd":
        return "mermaid", None
    if mime.startswith("text/") or mime in ("application/json", "application/xml",
                                            "application/yaml"):
        return "code", _LANG_OF_EXT.get(ext, "text")
    return None


async def _from_attachment(ctx: ToolContext, cid: str, owner: str, args: Dict[str, Any]) -> str:
    """SPEC §81: an artifact made from the ORIGINAL bytes of an attached file
    (never retyped by the model, so never truncated or invented)."""
    from .. import attachments
    st = store()
    lim = spec.limits()
    if st.count_conversation(cid) >= lim["max_per_conversation"]:
        raise spec.ArtifactInvalid(f"this conversation already has {lim['max_per_conversation']} "
                                   "artifacts: update an existing one")
    want = str(args.get("attachment_id") or args.get("id") or "").strip()
    att = attachments.find(ctx.session, want)
    if att is None:
        held = attachments.current(ctx.session) if ctx.session is not None else []
        report(source="artifacts", err="no_attachment")
        if not held:
            return ("Artifact NOT saved: no attached file is available any more (files are kept "
                    "10 minutes after upload). Ask the user to attach the file again. Do NOT "
                    "rewrite it from memory.")
        ids = ", ".join(f"{a.id} «{a.name}»" for a in held)
        return f"Artifact NOT saved: attachment '{want}' not found. Attached files: {ids}."
    kind = attachment_kind(att.name, att.mime)
    if kind is None:
        report(source="artifacts", err="unsupported")
        return (f"Artifact NOT saved: «{att.name}» ({att.mime}) cannot be shown as an artifact. "
                "To get a PDF of it use convert_file with this attachment_id.")
    type_, language = kind
    title = spec.clean_title(args.get("title")) or att.name
    if type_ == "pdf":
        if att.size > lim["max_file_bytes"]:
            raise spec.ArtifactInvalid(f"the PDF is too large for an artifact ({att.size} bytes, "
                                       f"limit {lim['max_file_bytes']})")
        from .. import user_texts
        summary = user_texts.t("file_summary", kind="PDF", name=att.name,
                               size=attachments.human_size(att.size))
        return await _store_new(ctx, cid, owner, "pdf", title, summary, None, data=att.data,
                                note=f" from the attached file «{att.name}», bytes unchanged")
    text = attachments._decode_text(att.data)
    if len(text.encode()) > lim["max_bytes"]:
        raise spec.ArtifactInvalid(
            f"«{att.name}» is {len(text.encode())} bytes, over the artifact limit "
            f"({lim['max_bytes']}): use convert_file for a PDF of it instead")
    content = spec.validate(type_, text, language)
    return await _store_new(ctx, cid, owner, type_, title, content, language,
                            note=f" from the attached file «{att.name}», content unchanged")


async def _update(ctx: ToolContext, cid: str, args: Dict[str, Any]) -> str:
    st = store()
    lim = spec.limits()
    art = _resolve(cid, args)
    if art is None:
        raise spec.ArtifactInvalid("artifact not found in this conversation (use action=list, "
                                   "or action=create for a new one)")
    if spec.is_mail_view((st.version(art["id"]) or {}).get("content")):
        raise spec.ArtifactInvalid(f"{art['id']} is an e-mail shown to the person: it cannot be edited")
    if spec.is_binary(art["type"]):
        raise spec.ArtifactInvalid(f"{art['id']} is a converted file ({art['type']}): it cannot "
                                   "be edited; change its source and call convert_file / create_office_file again")
    if art["type"] in spec.MAP_TYPES:
        raise spec.ArtifactInvalid(f"{art['id']} is a map: call percorso/isocrona again with "
                                   "mappa=true for a new one")
    if art["type"] not in spec.TYPES:
        raise spec.ArtifactInvalid(f"{art['id']} is a {art['type']} card: call mostra_ui again "
                                   "for a new one")
    # SPEC §116: one version per turn. A further update in the turn that made
    # the latest version amends it; the guard compares with the content at the
    # START of the turn (the version before), so several in-turn rewrites cannot
    # drop items one step at a time. No version cap error: past
    # ARTIFACT_MAX_VERSIONS the oldest versions are pruned (a cap error once led
    # the model to make a duplicate artifact from memory).
    latest = st.version(art["id"]) or {}
    start = ((st.previous(art["id"], int(latest["version"])) or latest)
             if _of_this_turn(ctx, latest) else latest)
    type_ = spec.normalise_type(args.get("type")) if args.get("type") else art["type"]
    language = (spec.clean_language(args.get("language")) or art.get("language")) \
        if type_ == "code" else None
    title = spec.clean_title(args.get("title")) or art["title"]
    full = args.get("content") is not None
    if full:
        content = args["content"]
    elif args.get("old_text"):
        cur = latest.get("content", "")
        old, new = str(args["old_text"]), str(args.get("new_text") or "")
        n = cur.count(old)
        if n != 1:
            raise spec.ArtifactInvalid("old_text " + ("was not found" if n == 0 else
                                                      f"occurs {n} times") +
                                       ": pass a unique exact excerpt, or the full content")
        content = cur.replace(old, new, 1)
    else:
        raise spec.ArtifactInvalid("update needs content, or old_text and new_text")
    content = _real(spec.validate(type_, content, language))
    heads = guard.graveyard(type_, latest.get("content", ""), content)
    if heads:
        report(source="artifacts", err="graveyard")
        raise spec.ArtifactInvalid(
            f"the new content adds a section «{heads[0]}» that restates removed content, so the "
            "content is still in the document, only moved. A removal must really remove: delete "
            "the text (old_text with empty new_text, or full content without it). The previous "
            "version keeps the old text; tell the user which version, and offer action=restore")
    review: Optional[Dict[str, Any]] = None
    regression: Optional[Dict[str, Any]] = None
    if full:
        regression = _regression(art, type_, content, args, start, latest)
        if regression is not None and regression.get("rejected"):
            report(source="artifacts", err="regression")
            return regression["message"]
        if type_ == "markdown" and quality.flags()["on_update"]:
            # SPEC §113: a full rewrite of a long document is reviewed again, the
            # lost items of the previous version included in the requirements
            draft = quality.strip_table(content)
            if _quality_kind(ctx, type_, draft) is not None:
                content, review = await _quality(ctx, type_, draft,
                                                 extra=_lost_requirements(regression))
    if regression is not None:
        review = {**(review or {}), "regression": {k: v for k, v in regression.items()
                                                   if k != "message"}}
    # decided again on the latest version NOW: a call running next to this one
    # (parallel tool calls, the review above) may have made this turn's version
    fresh = st.version(art["id"]) or {}
    if _of_this_turn(ctx, fresh):
        art = st.amend_version(art["id"], int(fresh["version"]), type_, title, content,
                               language=language)
        v = int(art["latest_version"])
        _merge_review(st, art["id"], v, review, full)
        edits = int((st.version(art["id"], v) or {}).get("edits") or 2)
        head = (f"Artifact {art['id']} v{v} updated (edit {edits} in this turn, folded into the "
                f"same version; «{title}», {len(content)} characters).")
    else:
        art = st.add_version(art["id"], type_, title, content, language=language,
                             turn_id=ctx.turn_id, max_versions=lim["max_versions"])
        if review is not None:
            st.save_review(art["id"], int(art["latest_version"]), review)
        head = f"Artifact {art['id']} updated to v{art['latest_version']} («{title}»)."
    r = ref(art)
    await _emit(ctx, r)
    report(source="artifacts", results=1)
    out = head + " Do not repeat its content: say briefly what changed."
    if review is not None and (review.get("coverage") or review.get("review")):
        out += " It was reviewed against the user's requests (the «Richieste coperte» table is updated)."
    if regression is not None and regression.get("accepted"):
        out += (f"\nRemoved on the user's request ({regression['reason']}): "
                f"v{regression['base_version']} still has the old text (version menu). Tell the "
                "user exactly what was removed and that you can restore it "
                f"(action=restore, version={regression['base_version']}).")
    if regression is not None and not regression.get("accepted"):
        out += (f"\nWARNING — the new version {_what_lost(regression)} of the previous one "
                "(recorded)" + (":\n" + guard.listing(regression["dropped"])
                               if regression["dropped"] else ".")
                + "\nTell the user plainly what is missing and offer to restore it with "
                "old_text/new_text edits.")
    return out


async def _restore(ctx: ToolContext, cid: str, args: Dict[str, Any]) -> str:
    """The content of an older version becomes a new latest version (history is
    never rewritten: the version being left stays in the menu)."""
    st = store()
    art = _resolve(cid, args)
    if art is None:
        raise spec.ArtifactInvalid("artifact not found in this conversation (use action=list)")
    try:
        n = int(args.get("version"))
    except (TypeError, ValueError):
        raise spec.ArtifactInvalid("restore needs version: the number of the version to bring back")
    old = st.version(art["id"], n)
    if old is None:
        raise spec.ArtifactInvalid(f"{art['id']} has no v{n}")
    if spec.is_binary(old["type"]) or spec.is_mail_view(old.get("content")):
        raise spec.ArtifactInvalid(f"{art['id']} v{n} cannot be restored")
    cur = st.version(art["id"]) or {}
    if cur.get("content") == old["content"] and cur.get("title") == old["title"]:
        return f"{art['id']} v{cur['version']} already has the content of v{n}: nothing to restore."
    lim = spec.limits()
    art = st.add_version(art["id"], old["type"], old["title"], old["content"],
                         language=old.get("language"), turn_id=ctx.turn_id,
                         max_versions=lim["max_versions"])
    await _emit(ctx, ref(art))
    report(source="artifacts", results=1)
    return (f"Artifact {art['id']} restored: v{art['latest_version']} now has the content of v{n}. "
            "Do not repeat its content: say briefly what came back.")


def _of_this_turn(ctx: ToolContext, v: Dict[str, Any]) -> bool:
    """SPEC §116: `v` (the latest version) was made by this turn, so an update amends it."""
    return spec.version_per_turn() and bool(ctx.turn_id) and v.get("turn_id") == ctx.turn_id


def _merge_review(st: Any, aid: str, version: int, review: Optional[Dict[str, Any]],
                  full: bool) -> None:
    """The review record of an amended version: what this update found is
    merged into what the earlier updates of the turn recorded. A full rewrite
    replaces the regression entry (it was measured against the start of the
    turn again), a targeted edit leaves it."""
    old = st.get_review(aid, version) or {}
    rec = {k: v for k, v in old.items() if not (full and k == "regression")}
    rec.update(review or {})
    if rec == old:
        return
    if rec:
        st.save_review(aid, version, rec)
    else:
        st.delete_review(aid, version)


def _truthy(v: Any) -> bool:
    return v is True or str(v).strip().lower() in ("1", "true", "yes", "si", "sì")


def _regression(art: Dict[str, Any], type_: str, content: str, args: Dict[str, Any],
                start: Dict[str, Any], current: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """SPEC §113: the items a full-content update drops from the previous
    version. None = nothing dropped (or no check); `rejected` = do not save.
    SPEC §116: `start` is the version at the start of the turn (the baseline),
    `current` the latest one (it differs when this turn already amended it):
    the reject-once mark is keyed by both, so each new in-turn state gets its
    own first rejection, while the identical re-submit is saved."""
    m = guard.mode()
    if m == "off" or not guard.checked(type_) or type_ != art["type"]:
        return None
    base = int(start.get("version") or art["latest_version"])
    prev = start.get("content", "")
    state = hashlib.sha256(str(current.get("content", "")).encode()).hexdigest()[:16]
    drops = guard.dropped(type_, prev, content)
    shrink = guard.shrunk(type_, prev, content)
    if not drops and shrink is None:
        return None
    rec: Dict[str, Any] = {"base_version": base, "count": len(drops),
                           "dropped": drops[:guard.max_listed()], "mode": m}
    if shrink is not None:
        rec["shrink"] = shrink
    if _truthy(args.get("allow_removals")):
        reason = " ".join(str(args.get("removed_reason") or "").split())[:300]
        if not reason:
            raise spec.ArtifactInvalid("allow_removals needs removed_reason: what the user asked "
                                       "to remove")
        return {**rec, "accepted": True, "reason": reason}
    if m == "on" and not guard.already_rejected(art["id"], base, state):
        guard.mark_rejected(art["id"], base, state)
        rec["rejected"] = True
        rec["message"] = (
            f"Artifact NOT saved: the new content of {art['id']} {_what_lost(rec)} of v{base}, "
            "which the user did not ask to remove"
            + (f":\n{guard.listing(drops)}\n" if drops else ".\n") +
            "Do not rewrite the whole document: apply only the requested changes with "
            "action=update + old_text/new_text (one call per change). If you really send the full "
            "content, keep these items. If the user asked for these removals, remove them for real "
            "(old_text with empty new_text, or allow_removals=true with removed_reason): never "
            "move them to a «Rimosso» section.")
        return rec
    return {**rec, "accepted": False}


def _what_lost(rec: Dict[str, Any]) -> str:
    parts = []
    if rec.get("count"):
        parts.append(f"drops {rec['count']} item(s)")
    if rec.get("shrink") is not None:
        parts.append(f"is only {int(rec['shrink'] * 100)}% as long as the text")
    return " and ".join(parts)


LOST_MAX = 8


def _lost_requirements(regression: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    if not regression or regression.get("accepted"):
        return []
    return [{"req": "Mantenere dalla versione precedente: " + d[:160], "weight": "high",
             "quote": ""} for d in regression["dropped"][:LOST_MAX]]


TOOL = register(ServerTool(name=NAME, description=DESCRIPTION, parameters=PARAMETERS,
                           handler=handle, source="artifacts",
                           timeout_s=10 + quality.budget_s(), idempotency="natural"))  # SPEC §111: the review may take minutes
