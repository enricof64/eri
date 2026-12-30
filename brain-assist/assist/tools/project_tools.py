# SPDX-License-Identifier: MPL-2.0
"""Project tools for the chat (SPEC 1008): list the person's projects, create one with faces, change its faces,
file THIS conversation in it, link a resource to it.

They live in the `projects` pack (SPEC §180), never in CANONICAL, and are offered only when spaces are on (`feature`).
Every call goes to eri-brain-api AS the person (`as_user`) or through the chat-history routes with the turn's own
principal, so membership and roles are decided there and nothing here grants anything: a guest or a member without
`projects.write` is refused by the server and the answer says so in a plain sentence.

Rules, enforced here and not left to the prompt:
- reading (`project_list`) is free; every write is a two-step draft (`confirm_id` after the person's yes in a LATER
  turn, the same flow as `wiki_update`): the first call changes nothing and returns what would happen;
- a project is looked up only among the projects the person can reach (their personal space and the work spaces they
  belong to; inside a work-space chat, that space only). There is no argument that names another person or space;
- a project is never deleted and a face is never "un-applied" by these tools: removing a face only changes the set;
- the conversation moved is always THIS one (the turn's own conversation id, never an argument). Moving a chat across
  spaces is refused by the history routes while a turn runs, so the move waits for the end of the current answer.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .. import brain, idempotency, mail_rules, spaces
from ..auth import Principal
from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.project_tools")

DRAFT_TTL_S = 600
LIST_MAX = 40
WAIT_TURN_S = 120.0
#: the vocabulary of `brain_core.scopes.project_templates.FACES` (a test compares them: the image has no brain_core)
FACES: Tuple[str, ...] = ("code", "product", "business_plan", "client", "research", "launch", "comms", "event")
#: the vocabulary of `brain_core.scopes.spaces.LINK_KINDS` (a test compares them)
LINK_KINDS: Tuple[str, ...] = ("repo", "code_path", "graph_repo", "chat_folder", "journal_slug", "siyuan_doc",
                               "nextcloud_folder", "calendar", "agent_scope", "tracker", "note_folder",
                               "finance_asset", "files_ref", "notes_ref", "wiki_ref")
NAMES = ("project_list", "project_create", "project_set_faces", "project_move_chat", "project_link", "project_link_folder")
OFF = "Projects are not turned on on this server."


@dataclass
class Draft:
    id: str
    user_id: str
    turn_id: str
    conversation_id: str
    tool: str
    fields: Dict[str, Any]
    text: str = ""
    created: float = field(default_factory=time.time)


DRAFTS: Dict[str, Draft] = {}


def available() -> bool:
    return spaces.enabled()


def _purge() -> None:
    now = time.time()
    for k in [k for k, d in DRAFTS.items() if now - d.created > DRAFT_TTL_S]:
        DRAFTS.pop(k, None)


def _cid(ctx: ToolContext) -> str:
    return str((ctx.conversation or {}).get("id") or getattr(ctx.session, "conversation_id", "") or "")


def _draft(ctx: ToolContext, tool: str, fields: Dict[str, Any], text: str) -> str:
    _purge()
    d = Draft(uuid.uuid4().hex[:8], ctx.principal.user_id, ctx.turn_id, _cid(ctx), tool, fields, text)
    DRAFTS[d.id] = d
    ctx.confirm = {"id": d.id, "tool": tool, "text": text[:600]}
    report(source="projects:draft", results=0)
    return (f"DRAFT, NOT DONE YET:\n{text}\nAsk the user to confirm. Only if their NEXT message is a yes, call "
            f"{tool} again with confirm_id=\"{d.id}\" (valid 10 minutes). If they ask for changes, prepare a new draft.")


def _take(ctx: ToolContext, tool: str, cid: str) -> Any:
    _purge()
    d = DRAFTS.get(str(cid).strip())
    if d is None or d.tool != tool or d.user_id != ctx.principal.user_id or d.conversation_id != _cid(ctx):
        return "Draft expired or unknown: prepare a new one."
    if d.turn_id and d.turn_id == ctx.turn_id:
        return "Do not confirm on your own: ask the user and wait for their answer."
    if not mail_rules.is_confirmation(ctx.user_text):
        return "Not done: the user's message is not an explicit confirmation (yes). Ask again or prepare a new draft."
    DRAFTS.pop(d.id, None)               # one draft, one write: even if it fails
    return d


def _plain(e: ApiError, what: str) -> str:
    """A refusal from the server as a sentence the model can read to the person."""
    code = getattr(e, "upstream_code", "") or e.code or ""
    s = e.status_code
    if code == "project.bad_face":
        return f"Not done: unknown face. Faces: {', '.join(FACES)}."
    if code == "project.slug_taken":
        return "Not done: a project with that name already exists in this space."
    if code == "project.faces_unavailable":
        return "Not done: project faces are not available on this server yet."
    if code == "project.archived":
        return "Not done: the project is archived."
    if code == "project.bad_link":
        return "Not done: that link is not valid for this kind (check the kind and the reference)."
    if code == "project.storage_ref_exists":
        return "Not done: the project already has a link of that kind; remove it first."
    if code == "history.turn_running":
        return "ERI is still answering in this chat."
    if s in (401, 403, 404):
        return f"Not done: you cannot {what} here (it does not exist, or you only have read access)."
    if s in (502, 504) or code.startswith("upstream"):
        return "Not done: the projects service did not answer. Try again in a moment."
    return f"Not done: {e.message or 'the server refused the request'}."


# ── which projects the person can reach ─────────────────────────────────────

def _person(ctx: ToolContext) -> str:
    return spaces.person(ctx.principal)


async def _reach(ctx: ToolContext) -> List[Dict[str, Any]]:
    """`[{id, name, kind}]` of the spaces this turn may touch: the turn's own space inside a work-space chat,
    otherwise the person's personal space and the active work spaces they belong to."""
    person = _person(ctx)
    sp = getattr(ctx.principal, "space", None)
    if sp is not None:
        return [{"id": sp.id, "name": getattr(sp, "name", "") or "", "kind": "work"}]
    out = [{"id": f"personal:{person}", "name": "", "kind": "personal"}]
    for s in await brain.person_spaces(person):
        if (s or {}).get("id") and (s.get("status") or "active") == "active" and s.get("kind") == "work":
            out.append({"id": s["id"], "name": s.get("name") or "", "kind": "work"})
    return out


async def _projects(ctx: ToolContext) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    out: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
    for s in await _reach(ctx):
        try:
            rows = await brain.space_projects(s["id"], _person(ctx))
        except ApiError:
            continue                    # a space we cannot read now holds nothing we may show
        out += [(s, r) for r in rows if (r or {}).get("id") and (r.get("status") or "active") != "archived"]
    return out


def _space_label(s: Dict[str, Any]) -> str:
    return "personal" if s["kind"] == "personal" else (s.get("name") or "work space")


async def _find(ctx: ToolContext, ref: str) -> Any:
    """`(space, project)` for an id, slug or name among the reachable projects; else a sentence."""
    ref = str(ref or "").strip()
    if not ref:
        return "project (id or name) is required. Use project_list to see the projects."
    rows = await _projects(ctx)
    low = ref.lower()
    hits = [(s, p) for s, p in rows if p["id"] == ref]
    hits = hits or [(s, p) for s, p in rows if low in (str(p.get("slug") or "").lower(), str(p.get("name") or "").lower())]
    if not hits:
        hits = [(s, p) for s, p in rows if low in str(p.get("name") or "").lower()]
    if not hits:
        return f"No project «{ref[:80]}» among this person's projects. Use project_list."
    if len(hits) > 1:
        names = "; ".join(f"{p.get('name')} ({_space_label(s)}, id {p['id']})" for s, p in hits[:6])
        return f"Several projects match «{ref[:80]}»: {names}. Ask which one, then pass its id."
    return hits[0]


def _faces_arg(raw: Any) -> Any:
    """A list of known faces in canonical order, or a sentence."""
    if raw is None:
        return []
    items = raw if isinstance(raw, (list, tuple)) else [raw]
    seen = []
    for f in items:
        n = str(f or "").strip().lower().replace(" ", "_").replace("-", "_")
        if n not in FACES:
            return f"Unknown face «{str(f)[:30]}». Faces: {', '.join(FACES)}."
        if n not in seen:
            seen.append(n)
    return [f for f in FACES if f in seen]


def _fmt_faces(fs: List[str]) -> str:
    return ", ".join(fs) if fs else "none (a general project)"


# ── project_list ────────────────────────────────────────────────────────────

async def _list(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if not available():
        return OFF
    try:
        rows = await _projects(ctx)
    except ApiError as e:
        return _plain(e, "list projects")
    report(source="projects", results=len(rows))
    if not rows:
        return "This person has no projects yet."
    lines = []
    for s, p in rows[:LIST_MAX]:
        fs = ", ".join(p.get("faces") or []) or "no faces"
        lines.append(f"- {p.get('name')} · {_space_label(s)} · {fs} · id {p['id']}")
    more = f"\n(and {len(rows) - LIST_MAX} more)" if len(rows) > LIST_MAX else ""
    return f"{len(rows)} project(s):\n" + "\n".join(lines) + more


# ── the conversation ────────────────────────────────────────────────────────

async def _chat_folder(ctx: ToolContext, space_id: str, project: Dict[str, Any]) -> Tuple[Any, str]:
    """`(principal narrowed to the project's space, chat folder row)`; creates the folder when the project has none."""
    from .. import project_spaces, work_folders
    from ..history import routes as hr
    from ..history import service as hsvc
    p = ctx.principal
    if getattr(p, "space", None) is None:
        p = await project_spaces.narrow_for_project(p, project["id"], required=True)
    acc = await hsvc.access(p)
    await work_folders.sync_reach(acc)
    folder = hsvc.store().project_for_brain(acc.user_id, project["id"])
    if folder is None:
        try:
            made = await hr.create_project(hr.ProjectIn(name=str(project.get("name") or "Project")[:120],
                                                        brain_project_id=project["id"]), p)
            folder = made if isinstance(made, dict) else None
        except ApiError as e:
            if e.code != "history.project_exists":
                raise
            folder = hsvc.store().project_for_brain(acc.user_id, project["id"])
    if folder is None:
        raise ApiError(404, "history.project_not_found", "project not found")
    return p, folder["id"]


async def _patch(p: Any, cid: str, folder_id: str) -> None:
    from ..history import routes as hr
    await hr.patch_conversation(cid, hr.ConversationPatch(project_id=folder_id), p)


async def _move_when_idle(p: Any, cid: str, folder_id: str) -> None:
    """The move of a chat is refused while a turn runs in it: wait for this answer to end, then do it."""
    from .. import turns
    end = time.monotonic() + WAIT_TURN_S
    while turns.running(cid) is not None and time.monotonic() < end:
        await asyncio.sleep(0.5)
    try:
        await _patch(p, cid, folder_id)
    except Exception as e:  # noqa: BLE001 - nothing left to tell the model: the person can move the chat by hand
        log.warning("deferred chat move failed: %s", getattr(e, "code", type(e).__name__))


async def _file_chat(ctx: ToolContext, space_id: str, project: Dict[str, Any]) -> str:
    """Move THIS conversation into `project`; the sentence for the model."""
    cid = _cid(ctx)
    if not cid:
        return "This chat is not saved, so it cannot be moved into a project."
    p, folder_id = None, ""
    try:
        p, folder_id = await _chat_folder(ctx, space_id, project)
        await _patch(p, cid, folder_id)
        return f"This chat is now in the project «{project.get('name')}»."
    except ApiError as e:
        if e.code == "history.turn_running" and p is not None and folder_id:
            ctx.background.append(asyncio.create_task(_move_when_idle(p, cid, folder_id)))
            return (f"This chat will move into «{project.get('name')}» as soon as this answer ends "
                    "(it cannot move while ERI is writing).")
        return _plain(e, "move this chat into the project")


# ── project_create ──────────────────────────────────────────────────────────

async def _target_space(ctx: ToolContext) -> Dict[str, Any]:
    sp = getattr(ctx.principal, "space", None)
    if sp is not None:
        return {"id": sp.id, "name": getattr(sp, "name", "") or "", "kind": "work"}
    from .. import project_spaces
    d = await project_spaces.default_space(_person(ctx))
    return {"id": d["id"], "name": d.get("name") or "", "kind": d.get("kind") or "personal"}


async def _create(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if not available():
        return OFF
    if args.get("confirm_id"):
        d = _take(ctx, "project_create", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        f = d.fields
        try:
            body: Dict[str, Any] = {"name": f["name"], "faces": f["faces"]}
            if f.get("description"):
                body["description"] = f["description"]
            made = await brain.create_space_project(f["space_id"], _person(ctx), body)
        except ApiError as e:
            return _plain(e, "create a project")
        report(source="projects", results=1)
        out = [f"Created project «{made.get('name') or f['name']}» (id {made.get('id')}) with faces: "
               f"{_fmt_faces(list(made.get('faces') or f['faces']))}."]
        if f.get("move_chat") and made.get("id"):
            out.append(await _file_chat(ctx, f["space_id"], made))
        return " ".join(out)
    name = " ".join(str(args.get("name") or "").split())
    if not name:
        return "name is required."
    faces = _faces_arg(args.get("faces"))
    if isinstance(faces, str):
        return faces
    try:
        sp = await _target_space(ctx)
    except ApiError as e:
        return _plain(e, "create a project")
    move = bool(args.get("move_chat"))
    if move and not _cid(ctx):
        return "This chat is not saved, so it cannot be moved into a project: create the project without move_chat."
    text = (f"Create the project «{name[:120]}» in {_space_label(sp)} with faces: {_fmt_faces(faces)}"
            + ("; then move this chat into it" if move else "") + ".")
    return _draft(ctx, "project_create", {"name": name[:120], "faces": faces, "space_id": sp["id"],
                                          "description": str(args.get("description") or "")[:2000],
                                          "move_chat": move}, text)


# ── project_set_faces ───────────────────────────────────────────────────────

async def _set_faces(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if not available():
        return OFF
    person = _person(ctx)
    if args.get("confirm_id"):
        d = _take(ctx, "project_set_faces", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        try:
            out = await brain.set_project_faces(d.fields["space_id"], d.fields["project_id"], person, d.fields["faces"])
        except ApiError as e:
            return _plain(e, "change the faces of this project")
        report(source="projects", results=1)
        made = out.get("applied_now") or {}
        n_docs = sum(len(v.get("docs") or []) for v in made.values() if isinstance(v, dict))
        n_goals = sum(len(v.get("goals") or []) for v in made.values() if isinstance(v, dict))
        extra = f" Starter material added: {n_docs} document(s), {n_goals} goal(s)." if (n_docs or n_goals) else ""
        return f"Faces of «{d.fields['name']}» are now: {_fmt_faces(list(out.get('faces') or d.fields['faces']))}.{extra}"
    found = await _find(ctx, str(args.get("project") or ""))
    if isinstance(found, str):
        return found
    sp, proj = found
    add, rem = _faces_arg(args.get("add")), _faces_arg(args.get("remove"))
    full = _faces_arg(args.get("faces")) if args.get("faces") is not None else None
    for x in (add, rem, full):
        if isinstance(x, str):
            return x
    if full is None and not add and not rem:
        return "Say which faces: faces (the complete new set), or add / remove."
    try:
        cur = list((await brain.project_faces(sp["id"], proj["id"], _person(ctx))).get("faces") or [])
    except ApiError as e:
        return _plain(e, "read the faces of this project")
    new = full if full is not None else [f for f in FACES if (f in cur or f in add) and f not in rem]
    if list(new) == [f for f in FACES if f in cur]:
        return f"No change: «{proj.get('name')}» already has faces: {_fmt_faces(cur)}."
    text = f"Project «{proj.get('name')}»: faces {_fmt_faces(cur)} → {_fmt_faces(new)}."
    return _draft(ctx, "project_set_faces", {"space_id": sp["id"], "project_id": proj["id"],
                                             "name": str(proj.get("name") or ""), "faces": new}, text)


# ── project_move_chat ───────────────────────────────────────────────────────

async def _move_chat(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if not available():
        return OFF
    if args.get("confirm_id"):
        d = _take(ctx, "project_move_chat", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        found = await _find(ctx, d.fields["project_id"])
        if isinstance(found, str):
            return found
        return await _file_chat(ctx, found[0]["id"], found[1])
    if not _cid(ctx):
        return "This chat is not saved, so it cannot be moved into a project."
    found = await _find(ctx, str(args.get("project") or ""))
    if isinstance(found, str):
        return found
    sp, proj = found
    return _draft(ctx, "project_move_chat", {"project_id": proj["id"]},
                  f"Move this chat into the project «{proj.get('name')}» ({_space_label(sp)}).")


# ── project_link ────────────────────────────────────────────────────────────

async def _link(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if not available():
        return OFF
    if args.get("confirm_id"):
        d = _take(ctx, "project_link", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        f = d.fields
        body: Dict[str, Any] = {"kind": f["kind"], "ref": f["ref"]}
        if f.get("role"):
            body["role"] = f["role"]
        try:
            await brain.set_project_link(f["space_id"], f["project_id"], _person(ctx), body)
        except ApiError as e:
            return _plain(e, "link something to this project")
        report(source="projects", results=1)
        return f"Linked {f['kind']} «{f['ref']}» to «{f['name']}»."
    kind = str(args.get("kind") or "").strip().lower()
    ref = " ".join(str(args.get("ref") or "").split())
    if kind not in LINK_KINDS:
        return f"kind must be one of: {', '.join(LINK_KINDS)}."
    if not ref or len(ref) > 500:
        return "ref is required (1-500 characters): a URL, a folder path, a slug or an id, never a password or token."
    role = str(args.get("role") or "").strip().lower()
    if role and (kind != "repo" or role not in ("primary", "mirror")):
        return "role applies to repo links only: primary or mirror."
    found = await _find(ctx, str(args.get("project") or ""))
    if isinstance(found, str):
        return found
    sp, proj = found
    return _draft(ctx, "project_link", {"space_id": sp["id"], "project_id": proj["id"], "name": str(proj.get("name") or ""),
                                        "kind": kind, "ref": ref, "role": role},
                  f"Link {kind} «{ref[:200]}» to the project «{proj.get('name')}» ({_space_label(sp)}).")


# ── project_link_folder (SPEC 1012.7) ───────────────────────────────────────

FILES_OFF = "The Projects space of ERI Files is not turned on on this server."


async def _walk(files: Any, act: Any, space: str, path: str) -> Any:
    """`(uid, shown path)` of a folder reached by names from the root of one of the person's Files spaces, or a sentence."""
    from .. import projects_space as ps
    parent: Optional[str] = None
    shown = []
    for seg in [x for x in path.replace("\\", "/").split("/") if x.strip()]:
        try:
            kids = await files.tree(act, space, parent)
        except ps.FilesProblem:
            return "Not done: ERI Files did not answer, or you cannot open that folder."
        hit = [k for k in kids if k.get("is_dir") and str(k.get("name", "")).strip().lower() == seg.strip().lower()]
        if len(hit) != 1:
            return f"Not done: no single folder «{seg[:60]}» in «{'/'.join(shown) or space}»."
        parent, shown = str(hit[0]["id"]), shown + [str(hit[0]["name"])]
    if parent is None:
        return "Not done: name a folder inside the space, not the whole space."
    return parent, "/".join(shown)


KIND = "project_link_folder"          # the approval kind of the card (SPEC 1012.7)


async def _apply_link(files: Any, act: Any, f: Dict[str, Any]) -> Tuple[bool, str]:
    """The write itself, as the person: the project's own folder first (idempotent), then the link. `(done, a sentence)`."""
    from .. import projects_space as ps
    try:
        from .. import brain
        from ..history import service as history
        step = await ps.provision(files, act.person, f["project_row"], history.store(), brain, apply=True)
        ref = ps.parse_ref(step.ref) if step.ref else None
        if ref is None:
            return False, "Not done: the project has no folder in ERI Files yet and it could not be created."
        await files.add_link(act, ref[0], ref[1], f["space"], f["target"], f["label"], allow_shared=bool(f["shared"]))
    except ps.FilesProblem as e:
        if e.code in ("exists",):
            return False, "That folder is already linked to the project."
        if e.code in ("would_loop", "already_inside"):
            return False, "Not done: that folder contains, or is already inside, the project's folder."
        if e.code == "too_many_links":
            return False, "Not done: the project's folder already has the most links it can hold."
        return False, "Not done: ERI Files refused (the folder does not exist, or you cannot read it or write the project's folder)."
    except ApiError as e:
        return False, _plain(e, "link a folder to this project")
    report(source="projects", results=1)
    return True, f"Linked the folder «{f['shown']}» into the project «{f['name']}» (a link: nothing was moved or copied)."


def _card_text(s: Any, n: int = 120) -> str:
    from ..approvals_pkg.creation import clean_card_text
    return " ".join(clean_card_text(s).split())[:n]


async def _ask_card(ctx: ToolContext, fields: Dict[str, Any]) -> Optional[str]:
    """Put the confirmation in front of the person as an approval card (Approve / Deny, after the phone unlock) instead of a typed
    yes. None when approvals are not available here (the two-step draft is used then), else the sentence for the model."""
    from .. import approvals
    if not approvals.available() or KIND not in approvals.EXECUTORS:
        return None
    pr = fields["project_row"]
    # frozen now: approving cannot change it. Only what the write needs of the project row (its own Files folder, if any).
    row = {k: pr.get(k) for k in ("id", "name", "space_id", "status") if pr.get(k) is not None}
    row["links"] = [lk for lk in (pr.get("links") or []) if isinstance(lk, dict) and lk.get("kind") == "files_ref"][:3]
    payload = {"person": ctx.principal.user_id, "name": fields["name"], "space": fields["space"], "target": fields["target"],
               "shown": fields["shown"], "label": fields["label"], "shared": bool(fields["shared"]), "project_row": row,
               "conversation_id": _cid(ctx)}
    params = {"project": _card_text(fields["name"], 80), "folder": _card_text(fields["shown"], 120),
              "label": _card_text(fields["label"], 80), "shared with you": "yes" if fields["shared"] else ""}
    channel = {**(ctx.channel or {}), **approvals.origin(ctx), "channel": "projects"}
    res = await approvals.create_custom(
        ctx.principal, channel, getattr(ctx.session, "id", None), KIND, "link", f"{fields['name']}:{fields['shown']}"[:120],
        "Link a folder to a project", payload, f"Link the folder «{_card_text(fields['shown'], 80)}» to the project "
        f"«{_card_text(fields['name'], 80)}»",
        "A link: nothing is moved or copied, and it gives nobody access to that folder.", "projects", params=params)
    st = res.get("status")
    if st == "duplicate":
        return "The same request is already waiting for the person's approval. Nothing was done: do not repeat it."
    if st == "recently_refused":
        return "The person refused the same request a moment ago. Nothing was done: do not offer it again now."
    if st != "created":
        return "The approval could not be asked for. Nothing was done: say so."
    report(no_undo=True)
    where = "a card is shown in this conversation" if res.get("inline") else "the person was asked on their phone"
    return (f"Linking «{fields['shown']}» to «{fields['name']}» needs the person's approval: {where} (Approve / Deny). NOTHING has "
            "been done yet. A typed «yes» approves nothing, only the card does. Do not repeat the request and do not say it is done.")


async def execute_approved(row: Dict[str, Any]) -> Tuple[bool, str, str]:
    """Executor of the approval kind: the FROZEN link, as the person the card was made for, with the Files server judging
    the request as that person (so a permission that went away while the card waited makes it fail, not widen)."""
    from .. import projects_space as ps
    pl = json.loads(row.get("payload") or "{}")
    person = str(row.get("owner") or pl.get("person") or "")
    p = Principal(user_id=person, scopes=(person,), token_name=row.get("token_name") or "card", declared_scope=person,
                  display_name=person)
    act = ps.act_for(p)
    if act is None or not ps.enabled():
        return False, "Not linked", "Linking a folder is not possible here any more."
    ok, text = await _apply_link(ps.FilesClient(), act, pl)
    return ok, ("Folder linked" if ok else "Not linked"), text


async def _link_folder(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from .. import projects_space as ps
    if not available() or not ps.enabled():
        return FILES_OFF
    act = ps.act_for(ctx.principal)
    if act is None:
        return "Not done: linking a folder is only possible in the person's own chat, not in a work-space or shared one."
    files = ps.FilesClient()
    if args.get("confirm_id"):
        d = _take(ctx, "project_link_folder", str(args["confirm_id"]))
        if isinstance(d, str):
            return d
        return (await _apply_link(files, act, d.fields))[1]
    found = await _find(ctx, str(args.get("project") or ""))
    if isinstance(found, str):
        return found
    sp, proj = found
    if sp.get("kind") != "personal":
        return "Not done: the Projects space holds the projects of the person's own space only."
    space, folder = str(args.get("space") or "").strip().lower(), str(args.get("folder") or "").strip()
    try:
        mine = await files.spaces(act)
    except ps.FilesProblem:
        return "Not done: ERI Files did not answer."
    if not space and "/" in folder:
        head, _, rest = folder.partition("/")
        if head.strip().lower() in {str(x.get("name")) for x in mine}:
            space, folder = head.strip().lower(), rest
    row = next((x for x in mine if x.get("name") == space and x.get("kind") != "projects"), None)
    if row is None:
        names = ", ".join(str(x.get("name")) for x in mine if x.get("kind") != "projects")
        return f"Not done: say which Files space the folder is in. Yours: {names or 'none'}."
    got = await _walk(files, act, space, folder)
    if isinstance(got, str):
        return got
    uid, shown = got
    label = " ".join(str(args.get("label") or "").split())[:80] or shown.rsplit("/", 1)[-1]
    shared = not row.get("manage")
    text = (f"Add a LINK to the folder «{space}/{shown}» inside the project «{proj.get('name')}». Nothing is moved or copied, and "
            "the link gives nobody access to that folder."
            + (" This folder is shared with you, not yours." if shared else ""))
    fields = {"project_row": {**proj, "space_id": sp["id"]}, "name": str(proj.get("name") or ""),
              "space": space, "target": uid, "shown": f"{space}/{shown}", "label": label, "shared": shared}
    asked = await _ask_card(ctx, fields)
    return asked if asked is not None else _draft(ctx, "project_link_folder", fields, text)


try:
    from .. import approvals as _approvals
    _approvals.register_executor(KIND, execute_approved)
except Exception:  # noqa: BLE001 — a build without approvals keeps the typed two-step
    pass




# ── registration ────────────────────────────────────────────────────────────

_CID = {"type": "string", "description": "only after the user's yes to the summary of the first call"}
_TWO_STEP = ("Changes nothing on the first call: it returns a summary to read to the user; only if their NEXT "
             "message is a yes, call again with confirm_id.")
_PROJECT = {"type": "string", "description": "project id (from project_list) or its exact name"}
_FACES = {"type": "array", "items": {"type": "string", "enum": list(FACES)}}
_W = dict(source="projects", idempotency="key", idem_when=idempotency.unconfirmed, feature="projects")

TOOLS = [
    ServerTool("project_list",
               "List the person's projects (their own space and the work spaces they belong to): name, space, faces, id.",
               {"type": "object", "properties": {}},
               _list, timeout_s=30, source="projects", idempotency="natural", feature="projects",
               ability="creating projects with faces, filing this chat in a project and linking resources to it",
               read_only=True),
    ServerTool("project_create",
               "Create a project, optionally with faces (" + ", ".join(FACES) + "): each face brings a ready-made template "
               "(starter documents, goals). move_chat=true also files THIS chat in the new project. Never deletes anything. "
               + _TWO_STEP,
               {"type": "object", "properties": {
                   "name": {"type": "string"}, "faces": _FACES, "description": {"type": "string"},
                   "move_chat": {"type": "boolean", "description": "also move this conversation into the project"},
                   "confirm_id": _CID}, "required": ["name"]},
               _create, timeout_s=60, idem_fields=("name", "faces"), **_W),
    ServerTool("project_set_faces",
               "Change the faces of a project: faces = the complete new set, or add / remove lists. A face added for the "
               "first time brings its template. " + _TWO_STEP,
               {"type": "object", "properties": {
                   "project": _PROJECT, "faces": _FACES, "add": _FACES, "remove": _FACES, "confirm_id": _CID},
                "required": ["project"]},
               _set_faces, timeout_s=60, idem_fields=("project", "faces", "add", "remove"), **_W),
    ServerTool("project_move_chat",
               "Move THIS conversation into a project (it then appears in the project's chats). " + _TWO_STEP,
               {"type": "object", "properties": {"project": _PROJECT, "confirm_id": _CID}, "required": ["project"]},
               _move_chat, timeout_s=60, idem_fields=("project",), **_W),
    ServerTool("project_link",
               "Link a resource to a project. kind: " + ", ".join(LINK_KINDS) + ". ref: a repo URL, a cloud folder "
               "path (/A/B), a notes category, a wiki/files reference (<files-space> or <files-space>:<item id>), a slug "
               "or an id. role (repo only): primary or mirror. Never a password or token. " + _TWO_STEP,
               {"type": "object", "properties": {
                   "project": _PROJECT, "kind": {"type": "string", "enum": list(LINK_KINDS)}, "ref": {"type": "string"},
                   "role": {"type": "string", "enum": ["primary", "mirror"]}, "confirm_id": _CID},
                "required": ["project", "kind", "ref"]},
               _link, timeout_s=60, idem_fields=("project", "kind", "ref"), **_W),
    ServerTool("project_link_folder",
               "Link a folder of the person's ERI Files (any of their spaces) into a project's own Files folder, so it shows up "
               "there without being moved or copied. space: the Files space; folder: the path inside it (A/B). label is optional. "
               "A link never gives anybody access. The person confirms on an approval card (Approve / Deny) when approvals are on, "
               "else by a typed yes. " + _TWO_STEP,
               {"type": "object", "properties": {
                   "project": _PROJECT, "space": {"type": "string"}, "folder": {"type": "string"}, "label": {"type": "string"},
                   "confirm_id": _CID},
                "required": ["project", "folder"]},
               _link_folder, timeout_s=60, idem_fields=("project", "space", "folder"), **_W),
]

for _t in TOOLS:
    register(_t)
