# SPDX-License-Identifier: MPL-2.0
"""The native wiki's tools (SPEC §806.10): wiki_search, wiki_read, wiki_list, wiki_link_suggest, wiki_create, wiki_update.

They live in the `wiki` pack (SPEC §180), never in CANONICAL: plain chat pays nothing for them. All of them call
eri-brain-api's internal wiki routes AS the person (`as_user`), so the server's access rules decide what exists for
this person; nothing here grants anything.

Approval rules (SPEC §806.10), enforced here and not left to the prompt:
- reads need none;
- creating a page in the person's OWN wiki needs none (the answer says what was created);
- editing an existing page is a two-step draft that shows the change and asks (`confirm_id`, the same flow as
  `calendar_add`), except appending to the person's own daily page;
- any write to a shared (`shared:*`) or Work (`ws_*`) wiki always asks, even a new page;
- the assistant never deletes a page (a delete is a human act): there is no delete tool;
- an assistant write is always a new VERSION (`source=assistant`), so undo is one click (restore the previous version);
- text that looks like a secret is refused by the server (`wiki.secret`).
"""
from __future__ import annotations

import difflib
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .. import brain, http, idempotency, mail_rules
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report

DRAFT_TTL_S = 600
OFF = "The wiki is not turned on on this server."


@dataclass
class Draft:
    id: str
    user_id: str
    turn_id: str
    tool: str
    fields: Dict[str, Any]
    text: str = ""
    created: float = field(default_factory=time.time)


DRAFTS: Dict[str, Draft] = {}


def _purge() -> None:
    now = time.time()
    for k in [k for k, d in DRAFTS.items() if now - d.created > DRAFT_TTL_S]:
        DRAFTS.pop(k, None)


def _draft(ctx: ToolContext, tool: str, fields: Dict[str, Any], text: str) -> str:
    _purge()
    d = Draft(uuid.uuid4().hex[:8], ctx.principal.user_id, ctx.turn_id, tool, fields, text)
    DRAFTS[d.id] = d
    ctx.confirm = {"id": d.id, "tool": tool, "text": text[:600]}
    report(source="wiki:draft", results=0)
    return (f"DRAFT, NOT WRITTEN YET:\n{text}\nAsk the user to confirm. Only if their NEXT message is a yes, call "
            f"{tool} again with confirm_id=\"{d.id}\" (valid 10 minutes). If they ask for changes, prepare a new draft.")


def _take(ctx: ToolContext, tool: str, cid: str) -> Any:
    _purge()
    d = DRAFTS.get(cid.strip())
    if d is None or d.tool != tool or d.user_id != ctx.principal.user_id:
        return "Draft expired or unknown: prepare a new one."
    if d.turn_id and d.turn_id == ctx.turn_id:
        return "Do not confirm on your own: ask the user and wait for their answer."
    if not mail_rules.is_confirmation(ctx.user_text):
        return "Not written: the user's message is not an explicit confirmation (yes). Ask again or prepare a new draft."
    DRAFTS.pop(d.id, None)
    return d


async def call(method: str, path: str, user: str, *, params: Optional[dict] = None, json: Any = None) -> Tuple[int, Any]:
    """One call to eri-brain-api's internal wiki routes as `user`. Returns (status, json)."""
    try:
        r = await http.client().request(method, brain._m(f"/v1/internal/wiki{path}"), headers=brain._h(), json=json,
                                        params={**(params or {}), "as_user": user, "via": "eri"}, timeout=30.0)
    except httpx.HTTPError as e:
        raise ApiError(502, "wiki.unreachable", f"the wiki is unreachable ({type(e).__name__})")
    try:
        data = r.json()
    except ValueError:
        data = None
    return r.status_code, data


def _fail(status: int, data: Any) -> str:
    e = (data or {}).get("error") or {} if isinstance(data, dict) else {}
    code = e.get("code", "")
    if code == "wiki.disabled":
        return OFF
    if status == 404:
        return "Not found, or not shared with this person."
    if status == 403:
        return "This person can read that wiki but not change it."
    if code == "wiki.secret":
        return "Not written: the text looks like a secret or a password. Never put those in the wiki."
    return f"Wiki error ({code or status}): {e.get('message', '')}".strip()


async def _wikis(user: str) -> Any:
    st, d = await call("GET", "/wikis", user)
    return d["wikis"] if st == 200 else _fail(st, d)


def _pick_wiki(wikis: List[dict], want: str, *, writable: bool = False) -> Optional[dict]:
    w = (want or "").strip().lower()
    pool = [x for x in wikis if (x["writable"] or not writable)]
    if w:
        for x in pool:
            if w in (x["slug"].lower(), x["title"].lower()):
                return x
        return None
    own = [x for x in pool if x["space"].startswith("personal:")]
    return (own or pool or [None])[0]


def _is_own(space: str, user: str) -> bool:
    return space == f"personal:{user}"


async def _page_by_ref(user: str, ref: str) -> Any:
    """A page by id, or by title/alias among the pages the person can see."""
    ref = (ref or "").strip()
    if not ref:
        return "page (id or title) is required."
    if len(ref) == 26 and ref.isalnum():
        st, d = await call("GET", f"/page/{ref}", user)
        if st == 200:
            return d
    st, d = await call("GET", "/search", user, params={"q": f'"{ref}"', "limit": 5})
    if st != 200:
        return _fail(st, d)
    hits = d["hits"]
    exact = [h for h in hits if h["title"].lower() == ref.lower()] or hits
    if not exact:
        return f"No page matches «{ref}»."
    if len(exact) > 1 and exact[0]["title"].lower() != ref.lower():
        return "Several pages match: " + "; ".join(f"{h['title']} ({h['id']})" for h in exact[:5]) + ". Say which."
    st, p = await call("GET", f"/page/{exact[0]['id']}", user)
    return p if st == 200 else _fail(st, p)


# ── reads ────────────────────────────────────────────────────────────────────

async def _search(ctx: ToolContext, args: Dict[str, Any]) -> str:
    q = str(args.get("query") or "").strip()
    if not q:
        return "query is required (operators: tag: path: type: status: prop:k=v, quotes, -word)."
    params = {"q": q, "limit": 8}
    if args.get("wiki"):
        wk = _pick_wiki(await _wikis(ctx.principal.user_id) or [], str(args["wiki"]))
        if wk:
            params.update(space=wk["space"], wiki=wk["slug"])
    st, d = await call("GET", "/search", ctx.principal.user_id, params=params)
    report(source="wiki", results=len(d["hits"]) if st == 200 else 0)
    if st != 200:
        return _fail(st, d)
    if not d["hits"]:
        return "No wiki page matches."
    return "\n".join(f"- {h['title']} [{h['wiki']}] id={h['id']}: {h['snippet'][:140]}" for h in d["hits"])


async def _read(ctx: ToolContext, args: Dict[str, Any]) -> str:
    p = await _page_by_ref(ctx.principal.user_id, str(args.get("page") or ""))
    if isinstance(p, str):
        return p
    st, back = await call("GET", f"/page/{p['id']}/backlinks", ctx.principal.user_id)
    report(source="wiki", results=1)
    tail = ""
    if st == 200 and back["backlinks"]:
        tail = "\nLinked from: " + ", ".join(b["title"] for b in back["backlinks"][:8])
    return (f"# {p['title']}  (id={p['id']}, rev {p['rev']}, wiki {p['wiki']}"
            f"{', tags ' + ', '.join(p['tags']) if p['tags'] else ''})\n{p['body']}{tail}")


async def _list(ctx: ToolContext, args: Dict[str, Any]) -> str:
    user = ctx.principal.user_id
    wikis = await _wikis(user)
    if isinstance(wikis, str):
        return wikis
    if not args.get("wiki"):
        return "\n".join(f"- {w['title']} (slug {w['slug']}, {w['kind']}, {w['pages']} pages"
                         f"{'' if w['writable'] else ', read-only'})" for w in wikis) or "No wiki yet."
    w = _pick_wiki(wikis, str(args["wiki"]))
    if not w:
        return "No such wiki."
    st, d = await call("GET", "/pages", user, params={"space": w["space"], "wiki": w["slug"]})
    if st != 200:
        return _fail(st, d)
    return "\n".join(f"- {p['title']} id={p['id']} ({p['path']})" for p in d["pages"][:60]) or "No pages yet."


async def _link_suggest(ctx: ToolContext, args: Dict[str, Any]) -> str:
    p = await _page_by_ref(ctx.principal.user_id, str(args.get("page") or ""))
    if isinstance(p, str):
        return p
    st, d = await call("GET", f"/page/{p['id']}/mentions", ctx.principal.user_id)
    if st != 200:
        return _fail(st, d)
    out = [f"- {m['title']} mentions «{m['text']}»: {m['snippet'][:100]}" for m in d["mentions"][:10]]
    return ("Pages that mention this one without linking:\n" + "\n".join(out)) if out else "No unlinked mentions."


# ── writes ───────────────────────────────────────────────────────────────────

async def _create(ctx: ToolContext, args: Dict[str, Any]) -> str:
    user = ctx.principal.user_id
    if args.get("confirm_id"):
        d = _take(ctx, "wiki_create", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        return await _do_create(user, d.fields)
    title = str(args.get("title") or "").strip()
    if not title:
        return "title is required."
    wikis = await _wikis(user)
    if isinstance(wikis, str):
        return wikis
    w = _pick_wiki(wikis, str(args.get("wiki") or ""), writable=True)
    if not w:
        return "No writable wiki: create one first (the person does that in the Wiki section)."
    fields = {"space": w["space"], "wiki": w["slug"], "title": title[:200], "body": str(args.get("body") or ""),
              "source": "assistant"}
    for k in ("template", "parent"):
        if args.get(k):
            fields[k] = str(args[k])
    if args.get("tags"):
        fields["tags"] = args["tags"]
    if not _is_own(w["space"], user):          # shared and Work wikis always ask
        return _draft(ctx, "wiki_create", fields, f"New page «{title}» in the shared wiki «{w['title']}»:\n{fields['body'][:600]}")
    return await _do_create(user, fields)


async def _do_create(user: str, fields: Dict[str, Any]) -> str:
    st, d = await call("POST", "/pages", user, json=fields)
    if st != 201:
        return _fail(st, d)
    report(source="wiki", results=1)
    slots = f" Fill these slots: {'; '.join(d['slots'])}." if d.get("slots") else ""
    return f"Created page «{d['title']}» (id={d['id']}) in wiki {d['wiki']}.{slots}"


def _preview(page: dict, op: Dict[str, Any]) -> str:
    old = page["body"]
    if op["op"] == "append":
        return "Append to the end:\n+ " + op["text"][:700].replace("\n", "\n+ ")
    new_section = op["text"]
    sec = ""
    lines = old.split("\n")
    for i, ln in enumerate(lines):
        if ln.lstrip("#").strip().lower() == op["heading"].lower() and ln.startswith("#"):
            sec = "\n".join(lines[i + 1:i + 40])
            break
    diff = list(difflib.unified_diff(sec.splitlines(), new_section.splitlines(), lineterm="", n=0))
    return f"Replace the section «{op['heading']}»:\n" + "\n".join(diff[2:][:30] or [new_section[:500]])


async def _update(ctx: ToolContext, args: Dict[str, Any]) -> str:
    user = ctx.principal.user_id
    if args.get("confirm_id"):
        d = _take(ctx, "wiki_update", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        return await _do_edit(user, d.fields["id"], d.fields["op"])
    p = await _page_by_ref(user, str(args.get("page") or ""))
    if isinstance(p, str):
        return p
    kind = str(args.get("op") or "append")
    text = str(args.get("text") or "")
    if kind not in ("append", "replace_section") or not text.strip():
        return "op: append | replace_section (with heading); text is required."
    op: Dict[str, Any] = {"op": kind, "text": text}
    if kind == "replace_section":
        if not args.get("heading"):
            return "heading is required for replace_section."
        op["heading"] = str(args["heading"])
    st, wk = await call("GET", f"/wikis/{p['space']}/{p['wiki']}", user)
    if st != 200:
        return _fail(st, wk)
    daily_own = p.get("type") == "daily" and _is_own(p["space"], user) and kind == "append"
    if daily_own:                              # the one write that needs no question
        return await _do_edit(user, p["id"], op)
    return _draft(ctx, "wiki_update", {"id": p["id"], "op": op}, f"Page «{p['title']}» ({p['wiki']}):\n{_preview(p, op)}")


async def _do_edit(user: str, pid: str, op: Dict[str, Any]) -> str:
    st, d = await call("POST", f"/page/{pid}/edit", user, json=op)
    if st != 200:
        return _fail(st, d)
    report(source="wiki", results=1)
    return f"Updated «{d['title']}» (now rev {d['rev']}; the previous text is kept as a version, one click restores it)."


def _unconfirmed(a: Dict[str, Any]) -> bool:
    return idempotency.unconfirmed(a)


_P = {"type": "object", "properties": {}}
register(ServerTool(
    "wiki_search",
    "Search the person's wiki pages (their own, family and work wikis they belong to). query supports tag:x path:x "
    "type:x status:x prop:key=value, \"quoted phrases\" and -excluded. Returns titles with page ids.",
    {"type": "object", "properties": {"query": {"type": "string"}, "wiki": {"type": "string", "description": "wiki slug or title"}},
     "required": ["query"]},
    _search, source="wiki", ability="searching the wiki", idempotency="natural", feature="wiki"))
register(ServerTool(
    "wiki_read",
    "Read one wiki page by id or exact title: text, tags, revision and the pages that link to it.",
    {"type": "object", "properties": {"page": {"type": "string", "description": "page id or title"}}, "required": ["page"]},
    _read, source="wiki", untrusted="wiki page", idempotency="natural", feature="wiki"))
register(ServerTool(
    "wiki_list",
    "List the person's wikis; with `wiki` (slug or title) list that wiki's pages.",
    {"type": "object", "properties": {"wiki": {"type": "string"}}},
    _list, source="wiki", idempotency="natural", feature="wiki"))
register(ServerTool(
    "wiki_link_suggest",
    "Pages that mention this page's title or aliases without linking to it (candidates for a [[link]]).",
    {"type": "object", "properties": {"page": {"type": "string"}}, "required": ["page"]},
    _link_suggest, source="wiki", idempotency="natural", feature="wiki"))
register(ServerTool(
    "wiki_create",
    "Create a wiki page. In the person's own wiki it is written at once; in a family or work wiki it is a draft "
    "that needs the person's yes (confirm_id). Optional: wiki (slug/title), template (note, runbook, meeting, decision), "
    "parent (page id), tags. Never put secrets or passwords in a page.",
    {"type": "object", "properties": {
        "title": {"type": "string"}, "body": {"type": "string"}, "wiki": {"type": "string"},
        "template": {"type": "string"}, "parent": {"type": "string"}, "tags": {"type": "array", "items": {"type": "string"}},
        "confirm_id": {"type": "string"}}},
    _create, source="wiki", ability="writing wiki pages (editing asks first)", idempotency="key",
    idem_fields=("title", "wiki"), idem_when=idempotency.unconfirmed, feature="wiki"))
register(ServerTool(
    "wiki_update",
    "Edit an existing wiki page: op=append adds text at the end, op=replace_section replaces the text under `heading`. "
    "Two steps like calendar_add: a draft showing the change, then confirm_id after the person says yes (appending to "
    "their own daily page is the only direct write). The old text is kept as a version; pages are never deleted by ERI.",
    {"type": "object", "properties": {
        "page": {"type": "string"}, "op": {"type": "string", "enum": ["append", "replace_section"]},
        "text": {"type": "string"}, "heading": {"type": "string"}, "confirm_id": {"type": "string"}}},
    _update, source="wiki", idempotency="key", idem_fields=("page", "op", "text"), idem_when=idempotency.unconfirmed,
    feature="wiki"))
