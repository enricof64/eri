# SPDX-License-Identifier: MPL-2.0
"""Shared chat folders (SPEC §805): a chat folder shared with other users of
the same server, by invitation, with a role per member.

The ACL is the history store's: a folder is a `projects` row owned by its
owner, its chats are owned by the owner too (`visibility='folder'`,
`author` = who started them), and the members are rows of
`shared_folder_members` (migration 14). `history.service.Access` carries the
folders a person is an active member of, so `sees()`, the listings, search,
trash and export inherit the reach. A turn in such a chat runs as a SHARED
turn (`auth.shared_principal`, the mechanism of a shared account's chat) with a
closed tool list, whoever writes, the owner included.

`SHARED_FOLDERS` off (default): `reach()` is empty, no route answers, folders
behave as private; the tables stay and nothing needs reverting.
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from . import brain
from .auth import Principal, require_principal
from .errors import ApiError

log = logging.getLogger("brain-assist.shared_folders")

ROLES = ("viewer", "writer")
OPEN = ("invited", "active")
FOLDER = "folder"                       # conversations.visibility of a shared-folder chat

#: What a turn of a shared folder may EXECUTE (SPEC §805.5). Neutral tools and the
#: memory of the SHARED scope (the principal's scope is the shared group's).
#: Never: mail, home, camera, location, health, finance, contacts, tasks, calendar,
#: phone actions, ERI Code, browser, MCP/OpenAPI servers.
SHARED_FOLDER_TOOLS = frozenset({
    "ask_brain", "remember", "journal_note", "web_search", "read_url", "deep_research",
    "research_status", "artifact", "convert_file", "create_office_file", "python",
    "ask_user", "load_skill", "mostra_ui", "cerca_wiki", "leggi_wiki"})
MEMORY_TOOLS = frozenset({"ask_brain", "remember", "journal_note"})


def enabled() -> bool:
    return os.getenv("SHARED_FOLDERS", "").strip().lower() in ("1", "true", "on", "yes")


def _int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, "") or default))
    except ValueError:
        return default


def max_members() -> int:
    return _int("SHARED_FOLDERS_MAX_MEMBERS", 5)


def max_per_owner() -> int:
    return _int("SHARED_FOLDERS_MAX_PER_USER", 10)


def max_invitations() -> int:
    return _int("SHARED_FOLDERS_MAX_INVITATIONS", 20)


def _st():
    from .history import service as svc
    return svc.store()


def require_enabled() -> None:
    if not enabled():
        raise ApiError(404, "shared.disabled", "not found")


def tool_allowed(p: Any, name: str, *, device: bool = False, extra: bool = False) -> bool:
    """The closed list for a principal of a shared folder's turn."""
    if device or extra:
        return False
    if name not in SHARED_FOLDER_TOOLS:
        return False
    return bool(p.scopes) or name not in MEMORY_TOOLS


# ── reach and roles ─────────────────────────────────────────────────────────

def reach(user_id: str) -> Dict[str, str]:
    """{folder id: role} of the folders `user_id` is an ACTIVE member of."""
    if not enabled() or not user_id:
        return {}
    rows = _st().execute("SELECT folder_id, role FROM shared_folder_members "
                         "WHERE user_id=? AND status='active'", (user_id,))
    return {r["folder_id"]: r["role"] for r in rows}


def members(folder_id: str, statuses: Optional[tuple] = None) -> List[Dict[str, Any]]:
    rows = _st().execute("SELECT * FROM shared_folder_members WHERE folder_id=? "
                         "ORDER BY invited_at, user_id", (folder_id,))
    return [r for r in rows if statuses is None or r["status"] in statuses]


def is_shared(folder_id: Optional[str]) -> bool:
    if not folder_id or not enabled():
        return False
    return bool(_st().execute("SELECT 1 AS x FROM shared_folder_members WHERE folder_id=? "
                              "AND status IN ('invited','active') LIMIT 1", (folder_id,)))


def folder_scope(folder_id: str) -> Optional[str]:
    """The shared group the folder's turns run with: the one of its open rows,
    else the latest row (a folder everybody left keeps its chats on that scope)."""
    rows = _st().execute("SELECT scope FROM shared_folder_members WHERE folder_id=? "
                         "ORDER BY (status IN ('invited','active')) DESC, updated_at DESC LIMIT 1",
                         (folder_id,))
    return rows[0]["scope"] if rows else None


def role_of(project: Dict[str, Any], user_id: str) -> Optional[str]:
    """`owner`, `writer`, `viewer` or None (not an active member)."""
    if project["owner"] == user_id:
        return "owner"
    return reach(user_id).get(project["id"])


def folder_chat(conv: Optional[Dict[str, Any]]) -> bool:
    return bool(conv) and conv.get("visibility") == FOLDER


def narrowed(conv: Optional[Dict[str, Any]]) -> Optional[str]:
    """The shared folder a turn in `conv` runs as, or None (a normal chat)."""
    if not enabled() or not conv or not conv.get("project_id"):
        return None
    if folder_chat(conv) or is_shared(conv["project_id"]):
        return conv["project_id"]
    return None


def audit(folder_id: str, actor: str, action: str, target: str = "", **detail: Any) -> None:
    try:
        _st().execute("INSERT INTO shared_folder_audit (folder_id, at, actor, action, target, detail) "
                      "VALUES (?,?,?,?,?,?)",
                      (folder_id, time.time(), actor, action, target, json.dumps(detail)))
    except Exception:  # noqa: BLE001 - an audit row never breaks the action
        log.exception("shared folder audit failed")


# ── users and scope ─────────────────────────────────────────────────────────

def _users(reg: Dict[str, Any]) -> Dict[str, Any]:
    return (reg or {}).get("users") or {}


def _groups(user: Dict[str, Any], users: Dict[str, Any]) -> List[str]:
    return [g for g in (str(x or "").strip().lower() for x in user.get("memberships") or [])
            if (users.get(g) or {}).get("kind") == "shared"]


def human(uid: str, reg: Dict[str, Any]) -> bool:
    u = _users(reg).get(uid)
    return bool(u) and u.get("active") is not False and (u.get("kind") or "human") == "human"


def common_scope(owner: str, other: str, reg: Dict[str, Any], want: Optional[str] = None) -> str:
    """The shared group both people are members of (`SHARED_FOLDERS_SCOPE`
    preferred, default `family`; else the first common one). 422 when none:
    nothing is guessed."""
    users = _users(reg)
    common = sorted(set(_groups(users.get(owner) or {}, users)) & set(_groups(users.get(other) or {}, users)))
    if want:
        if want in common:
            return want
        raise ApiError(422, "shared.no_common_scope",
                       "both people must be members of the folder's shared group")
    pref = (os.getenv("SHARED_FOLDERS_SCOPE", "") or "family").strip().lower()
    if pref in common:
        return pref
    if common:
        return common[0]
    raise ApiError(422, "shared.no_common_scope",
                   "sharing needs a shared group (e.g. a family account) that both people belong to")


def display(uid: str, reg: Dict[str, Any]) -> str:
    return (_users(reg).get(uid) or {}).get("display_name") or uid.capitalize()


# ── the folder rules ────────────────────────────────────────────────────────

def _folder(pid: str) -> Dict[str, Any]:
    pr = _st().get_project(pid)
    if pr is None:
        raise ApiError(404, "history.project_not_found", "project not found")
    return pr


def _owner_folder(pid: str, me: str) -> Dict[str, Any]:
    pr = _folder(pid)
    if pr["owner"] != me:
        # a member learns the folder is not theirs to manage; a stranger sees nothing
        if me in {r["user_id"] for r in members(pid, ("active",))}:
            raise ApiError(403, "shared.owner_only", "only the owner of the folder can do this")
        raise ApiError(404, "history.project_not_found", "project not found")
    return pr


def check_shareable(pr: Dict[str, Any]) -> None:
    if (pr.get("kind") or "user") != "user" or pr.get("space_id") or pr.get("brain_project_id"):
        raise ApiError(409, "shared.folder_not_shareable",
                       "only your own chat folders can be shared (not work or system folders)")
    if pr.get("knowledge_folders") or pr.get("default_agent_id"):
        raise ApiError(409, "shared.folder_has_sources",
                       "unlink the document folders and the default agent before sharing: "
                       "they read your own connectors")


def refuse_on_shared(pr: Dict[str, Any], fields: Dict[str, Any]) -> None:
    """Settings that would reach the owner's own connectors for every member."""
    if enabled() and is_shared(pr["id"]) and (fields.get("knowledge_folders")
                                              or fields.get("default_agent_id")):
        raise ApiError(409, "shared.folder_has_sources",
                       "a shared folder cannot link document folders or a default agent")


def ensure_write(pr_or_conv: Dict[str, Any], user_id: str) -> None:
    """403 for a viewer. Callers have already passed `sees()`."""
    from .history import service as svc
    pid = pr_or_conv.get("project_id") if "project_id" in pr_or_conv else pr_or_conv.get("id")
    if not pid or not enabled():
        return
    pr = svc.store().get_project(pid)
    if pr is None or pr["owner"] == user_id:
        return
    if reach(user_id).get(pid) == "viewer":
        raise ApiError(403, "shared.read_only_role", "you can read this folder but not write in it")


def may_manage_chat(conv: Dict[str, Any], user_id: str) -> bool:
    """Rename / refile / delete a folder chat: the owner, or a writer for the
    chats they authored."""
    pr = _st().get_project(conv.get("project_id") or "")
    if pr is None or pr["owner"] == user_id:
        return True
    return reach(user_id).get(pr["id"]) == "writer" and conv.get("author") == user_id


def stamp_new_chat(conv: Dict[str, Any], author: str) -> Dict[str, Any]:
    """A chat created in a shared folder: `visibility='folder'`, `author`."""
    _st().changed("UPDATE conversations SET visibility=?, author=? WHERE id=?",
                  (FOLDER, author, conv["id"]))
    return _st().get_conversation(conv["id"]) or conv


# ── lifecycle ───────────────────────────────────────────────────────────────

def _row(pid: str, uid: str) -> Optional[Dict[str, Any]]:
    r = _st().execute("SELECT * FROM shared_folder_members WHERE folder_id=? AND user_id=?", (pid, uid))
    return r[0] if r else None


def _public(r: Dict[str, Any], reg: Dict[str, Any]) -> Dict[str, Any]:
    return {"user_id": r["user_id"], "name": display(r["user_id"], reg), "role": r["role"],
            "status": r["status"], "invited_by": r["invited_by"], "invited_at": r["invited_at"],
            "answered_at": r["answered_at"]}


async def invite(pid: str, owner: str, user_id: str, role: str) -> Dict[str, Any]:
    require_enabled()
    reg = await brain.registry()
    pr = _owner_folder(pid, owner)
    user_id = (user_id or "").strip().lower()
    if role not in ROLES:
        raise ApiError(422, "shared.invalid_role", "role must be viewer or writer")
    if user_id == owner or not human(user_id, reg):
        raise ApiError(422, "shared.invalid_user", "choose another active user of this server")
    check_shareable(pr)
    st = _st()
    row = _row(pid, user_id)
    if row and row["status"] in OPEN:
        raise ApiError(409, "shared.already", "this person is already invited or a member")
    open_rows = members(pid, OPEN)
    if len(open_rows) + 1 >= max_members():
        raise ApiError(409, "shared.limit", "this folder has reached its member limit")
    if not open_rows:
        n = st.execute("SELECT COUNT(DISTINCT m.folder_id) AS n FROM shared_folder_members m "
                       "JOIN projects p ON p.id=m.folder_id WHERE p.owner=? "
                       "AND m.status IN ('invited','active')", (owner,))[0]["n"]
        if n >= max_per_owner():
            raise ApiError(409, "shared.limit", "you have reached the limit of shared folders")
    pending = st.execute("SELECT COUNT(*) AS n FROM shared_folder_members WHERE user_id=? "
                         "AND status='invited'", (user_id,))[0]["n"]
    if pending >= max_invitations():
        raise ApiError(409, "shared.limit", "that person has too many open invitations")
    scope = common_scope(owner, user_id, reg, want=folder_scope(pid) if open_rows else None)
    now = time.time()
    st.execute("INSERT INTO shared_folder_members (folder_id, user_id, role, status, scope, invited_by, "
               "invited_at, answered_at, updated_at) VALUES (?,?,?,?,?,?,?,NULL,?) "
               "ON CONFLICT(folder_id, user_id) DO UPDATE SET role=excluded.role, status='invited', "
               "scope=excluded.scope, invited_by=excluded.invited_by, invited_at=excluded.invited_at, "
               "answered_at=NULL, updated_at=excluded.updated_at",
               (pid, user_id, role, "invited", scope, owner, now, now))
    audit(pid, owner, "invite", user_id, role=role)
    await _notify(user_id, "shared_folder:invite", pid, pr["name"],
                  f"{display(owner, reg)} invited you to a shared folder", key=f"sf-inv:{pid}:{int(now)}")
    return _public(_row(pid, user_id), reg)  # type: ignore[arg-type]


async def answer(pid: str, user_id: str, accept: bool) -> Dict[str, Any]:
    require_enabled()
    wr = _winv(pid, user_id)
    if wr is not None and wr["status"] == "invited":
        pr = _st().get_project(pid)
        if is_work_folder(pr):
            return await work_answer(pr, wr, user_id, accept)  # type: ignore[arg-type]
    reg = await brain.registry()
    row = _row(pid, user_id)
    if row is None or row["status"] != "invited":
        raise ApiError(404, "shared.no_invitation", "no open invitation")
    pr = _folder(pid)
    st = _st()
    now = time.time()
    if accept:
        users = _users(reg)
        if row["scope"] not in _groups(users.get(user_id) or {}, users) or not human(pr["owner"], reg):
            raise ApiError(422, "shared.no_common_scope", "the shared group is no longer common")
    st.execute("UPDATE shared_folder_members SET status=?, answered_at=?, updated_at=? "
               "WHERE folder_id=? AND user_id=?",
               ("active" if accept else "declined", now, now, pid, user_id))
    audit(pid, user_id, "accept" if accept else "decline", user_id)
    who = display(user_id, reg)
    await _notify(pr["owner"], "shared_folder:answer", pid, pr["name"],
                  f"{who} {'joined' if accept else 'declined'}", key=f"sf-ans:{pid}:{user_id}:{int(now)}")
    return _public(_row(pid, user_id), reg)  # type: ignore[arg-type]


async def set_role(pid: str, owner: str, user_id: str, role: str) -> Dict[str, Any]:
    require_enabled()
    reg = await brain.registry()
    _owner_folder(pid, owner)
    if role not in ROLES:
        raise ApiError(422, "shared.invalid_role", "role must be viewer or writer")
    row = _row(pid, user_id)
    if row is None or row["status"] not in OPEN:
        raise ApiError(404, "shared.no_member", "not a member of this folder")
    _st().execute("UPDATE shared_folder_members SET role=?, updated_at=? WHERE folder_id=? AND user_id=?",
                  (role, time.time(), pid, user_id))
    audit(pid, owner, "role", user_id, role=role)
    return _public(_row(pid, user_id), reg)  # type: ignore[arg-type]


async def close(pid: str, actor: str, user_id: str) -> Dict[str, Any]:
    """Revoke (the owner, anyone, any time, also a pending invitation) or leave
    (the member themselves). Chats the member authored are COPIED to them."""
    require_enabled()
    reg = await brain.registry()
    pr = _folder(pid)
    user_id = (user_id or "").strip().lower()
    leaving = actor == user_id
    if not leaving and pr["owner"] != actor:
        if actor in {r["user_id"] for r in members(pid, ("active",))}:
            raise ApiError(403, "shared.owner_only", "only the owner can remove a member")
        raise ApiError(404, "history.project_not_found", "project not found")
    row = _row(pid, user_id)
    if row is None or row["status"] not in OPEN:
        raise ApiError(404, "shared.no_member", "not a member of this folder")
    was_active = row["status"] == "active"
    status = "left" if leaving else "revoked"
    _st().execute("UPDATE shared_folder_members SET status=?, answered_at=?, updated_at=? "
                  "WHERE folder_id=? AND user_id=?", (status, time.time(), time.time(), pid, user_id))
    copied = copy_authored(pid, user_id, pr["name"]) if was_active else 0
    audit(pid, actor, "leave" if leaving else "revoke", user_id, copied=copied)
    if leaving:
        await _notify(pr["owner"], "shared_folder:answer", pid, pr["name"],
                      f"{display(user_id, reg)} left", key=f"sf-left:{pid}:{user_id}:{int(time.time())}")
    return {**_public(_row(pid, user_id), reg), "copied_chats": copied}  # type: ignore[arg-type]


def copy_authored(pid: str, member: str, folder_name: str) -> int:
    """Nothing is deleted when somebody stops sharing: the chats a member wrote
    are copied to their own account (unfiled); the originals stay in the folder."""
    from .history import service as svc
    st = svc.store()
    ids = [r["id"] for r in st.execute(
        "SELECT id FROM conversations WHERE project_id=? AND author=? AND visibility='folder' "
        "AND deleted_at IS NULL", (pid, member))]
    n = 0
    for cid in ids:
        conv = st.get_conversation(cid)
        if conv is None:
            continue
        try:
            doc = svc.export_conversation(conv, None)
            doc["project"] = None
            doc["conversation"]["project_id"] = None
            svc.import_document(member, doc)
            n += 1
        except Exception:  # noqa: BLE001 - one chat that cannot be copied does not stop the rest
            log.exception("shared folder: copy of %s failed", cid)
    return n


def on_folder_delete(pr: Dict[str, Any], actor: str) -> None:
    """The owner deletes a shared folder: every active member keeps a copy of
    the chats they wrote, the membership rows go with the folder."""
    if not enabled():
        return
    for r in members(pr["id"], ("active",)):
        copy_authored(pr["id"], r["user_id"], pr["name"])
    audit(pr["id"], actor, "folder_deleted", "", members=len(members(pr["id"], OPEN)))
    _st().execute("DELETE FROM shared_folder_members WHERE folder_id=?", (pr["id"],))


# ── notifications (SPEC §805.6) ─────────────────────────────────────────────

# SPEC §832: where a tap on each notification lands. ERI Chat owns the Projects area, so every
# shared-folder notification is addressed to it (a person with only ERI Brain gets it there, by the app fallback).
def deep_link(source: str, pid: str) -> str:
    """The `brain://` link of a shared-folder / project notification.

    `shared_folder:invite` -> the Invitations of the Projects area (the invitee cannot open the folder yet:
    the invitation is still pending); `shared_folder:answer` -> that project; `shared_folder:message` keeps
    the original `brain://chat/folder/<id>` (a member opens the folder's chats)."""
    from urllib.parse import quote
    q = quote(pid, safe="")
    if source == "shared_folder:invite":
        return f"brain://projects/invites?folder={q}"
    if source == "shared_folder:answer":
        return f"brain://projects?folder={q}"
    return f"brain://chat/folder/{q}"


async def _notify(user_id: str, source: str, pid: str, title: str, body: str, key: str) -> None:
    try:
        from . import notify
        # An invitation must not be lost: unlike a message it may fall back to the other channel (WhatsApp)
        # when no push device took it. (The app fallback to ERI Brain is always on, see push.send_push.)
        await notify.notify(user_id, {"title": title or "Shared folder", "body": body,
                                      "deep_link": deep_link(source, pid)},
                            category="message", source=source, app="chat",
                            fallback=source == "shared_folder:invite", dedupe_key=key)
    except Exception:  # noqa: BLE001 - a push never fails the action
        log.exception("shared folder notification failed")


async def on_message(conv: Dict[str, Any], author: str) -> None:
    """A message was recorded in a shared-folder chat: tell the OTHER active
    members (and the owner), one push per chat per 5 minutes, no text in it."""
    if not enabled() or not conv.get("project_id"):
        return
    pr = _st().get_project(conv["project_id"])
    if pr is None or not (is_shared(pr["id"]) or folder_chat(conv)):
        return
    reg = await brain.registry()
    who = {pr["owner"], *(r["user_id"] for r in members(pr["id"], ("active",)))} - {author}
    bucket = int(time.time() // 300)
    for uid in sorted(who):
        await _notify(uid, "shared_folder:message", pr["id"], pr["name"],
                      f"New message from {display(author, reg)}", key=f"sf:{conv['id']}:{uid}:{bucket}")


# ── API ──────────────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/history")


class InviteIn(BaseModel):
    user_id: str = Field(..., min_length=1, max_length=64)
    role: str = Field("writer", max_length=16)


class RoleIn(BaseModel):
    role: str = Field(..., max_length=16)


def _person(p: Principal) -> str:
    if getattr(p, "speaker", "") or getattr(p, "space", None) is not None:
        raise ApiError(403, "shared.person_only", "sharing is done by a person, not a shared account")
    return p.user_id


# ── work projects: ONE source of truth, eri-brain-api's project members ──────────
# A project of a work space (a folder with `space_id` + `brain_project_id`) is
# shared through `brain_project_members` (the ERI Work «Membri» model): the
# person joins the space as a PROJECT-SCOPED member (`project_scope=selected`)
# of this project only, so they see its folder and chats and nothing else of the
# space (`history.service.folder_visible`/`sees`). Roles: viewer = `guest_readonly`,
# writer = `member`. Same semantics as a shared folder: an invitation is PENDING
# (`work_project_invites`) until the person accepts; only then they join the project
# members, so the project appears for them after accept and not before. The
# manager sees the person as «invited»; revoking works on a pending invitation.
# Who may invite is whoever eri-brain-api says `can_manage` (no names here).

WORK_ROLE = {"viewer": "guest_readonly", "writer": "member"}
FROM_WORK_ROLE = {"guest_readonly": "viewer", "guest": "viewer", "member": "writer", "admin": "writer"}


def work_folder(pid: str) -> Optional[Dict[str, Any]]:
    """The chat folder of a work project, by folder id OR by Brain project id (`pr_…`: ERI Work knows
    projects, not chat folders). None when `pid` is neither."""
    pr = _st().get_project(pid)
    if pr is None and pid.startswith("pr_"):
        rows = _st().execute("SELECT id FROM projects WHERE brain_project_id=? AND space_id IS NOT NULL "
                             "ORDER BY created_at LIMIT 1", (pid,))
        pr = _st().get_project(rows[0]["id"]) if rows else None
    return pr if is_work_folder(pr) else None


def is_work_folder(pr: Optional[Dict[str, Any]]) -> bool:
    return bool(pr and pr.get("space_id") and pr.get("brain_project_id"))


def _upstream(e: ApiError) -> ApiError:
    """The folder is not the person's to see (or the person cannot be shared with)."""
    if e.status_code == 404:
        return ApiError(404, "history.project_not_found", "project not found")
    return e


async def _work_view(pr: Dict[str, Any], me: str, reg: Dict[str, Any]) -> Dict[str, Any]:
    try:
        d = await brain.project_members(pr["space_id"], pr["brain_project_id"], me)
    except ApiError as e:
        raise _upstream(e)
    manage = bool(d.get("can_manage"))
    rows = d.get("members") or []
    mine = next((r for r in rows if r["user_id"] == me), None)
    whole = [r for r in rows if r.get("via") == "space"]
    owner_row = next((r for r in whole if r["user_id"] == me), None) or (whole[0] if whole else None)
    owner_id = (owner_row or {"user_id": me})["user_id"]
    proj = [r for r in rows if r.get("via") == "project"]
    if manage:
        role = "owner"
    elif mine and mine.get("via") == "space":
        role = "writer"                       # a whole-space member who is not a manager
    else:
        role = FROM_WORK_ROLE.get((mine or {}).get("project_role") or "", "viewer")
    people = [{"user_id": r["user_id"], "name": display(r["user_id"], reg),
               "role": FROM_WORK_ROLE.get(r.get("project_role") or "", "viewer"),
               "status": "active", "invited_by": "", "invited_at": 0.0, "answered_at": None}
              for r in proj]
    if manage:                                # only a manager sees who was invited and has not answered
        have = {r["user_id"] for r in rows}
        people += [{"user_id": i["user_id"], "name": display(i["user_id"], reg), "role": i["role"],
                    "status": "invited", "invited_by": i["invited_by"], "invited_at": i["invited_at"],
                    "answered_at": None} for i in work_invites(pr["id"]) if i["user_id"] not in have]
    return {"owner": {"user_id": owner_id, "name": display(owner_id, reg)},
            "role": role,
            "members": people,
            "limits": {"max_members": max(max_members(), len(people) + 2)}}


def _winv(pid: str, uid: str) -> Optional[Dict[str, Any]]:
    r = _st().execute("SELECT * FROM work_project_invites WHERE folder_id=? AND user_id=?", (pid, uid))
    return r[0] if r else None


def work_invites(pid: str) -> List[Dict[str, Any]]:
    """The PENDING invitations of one work project, oldest first."""
    return _st().execute("SELECT * FROM work_project_invites WHERE folder_id=? AND status='invited' "
                         "ORDER BY invited_at, user_id", (pid,))


def _forget_reach() -> None:
    """Membership changed: drop the 60 s cache of `spaces.apply` so a revoke is immediate."""
    from . import spaces
    spaces.reset_cache()


async def _manager_view(pr: Dict[str, Any], me: str) -> Dict[str, Any]:
    """eri-brain-api's answer for `me` on this project; 404 when `me` cannot see it, 403 when they cannot manage."""
    try:
        d = await brain.project_members(pr["space_id"], pr["brain_project_id"], me)
    except ApiError as e:
        raise _upstream(e)
    if not d.get("can_manage"):
        raise ApiError(403, "shared.owner_only", "only whoever manages the project can share it")
    return d


def _pending_count(user_id: str) -> int:
    st = _st()
    n = st.execute("SELECT COUNT(*) AS n FROM shared_folder_members WHERE user_id=? AND status='invited'",
                   (user_id,))[0]["n"]
    return n + st.execute("SELECT COUNT(*) AS n FROM work_project_invites WHERE user_id=? AND status='invited'",
                          (user_id,))[0]["n"]


async def work_invite(pr: Dict[str, Any], me: str, user_id: str, role: str) -> Dict[str, Any]:
    """Invite a person to ONE work project: PENDING until they accept (nothing is written to the project's
    members yet). A person who is already a member of the project just gets the new role."""
    reg = await brain.registry()
    user_id = (user_id or "").strip().lower()
    if role not in ROLES:
        raise ApiError(422, "shared.invalid_role", "role must be viewer or writer")
    if user_id == me or not human(user_id, reg):
        raise ApiError(422, "shared.invalid_user", "choose another active user of this server")
    d = await _manager_view(pr, me)
    row = next((r for r in d.get("members") or [] if r["user_id"] == user_id), None)
    if row is not None:
        if row.get("via") != "project":
            raise ApiError(409, "shared.already", "this person already has access to the whole space")
        return await work_set_role(pr, me, user_id, role)
    now = time.time()
    old = _winv(pr["id"], user_id)
    if not (old and old["status"] == "invited") and _pending_count(user_id) >= max_invitations():
        raise ApiError(409, "shared.limit", "that person has too many open invitations")
    _st().execute("INSERT INTO work_project_invites (folder_id, user_id, role, status, invited_by, invited_at, "
                  "answered_at, updated_at) VALUES (?,?,?,?,?,?,NULL,?) "
                  "ON CONFLICT(folder_id, user_id) DO UPDATE SET role=excluded.role, status='invited', "
                  "invited_by=excluded.invited_by, invited_at=excluded.invited_at, answered_at=NULL, "
                  "updated_at=excluded.updated_at", (pr["id"], user_id, role, "invited", me, now, now))
    audit(pr["id"], me, "invite", user_id, role=role, work=True)
    await _notify(user_id, "shared_folder:invite", pr["id"], pr["name"],
                  f"{display(me, reg)} invited you to a project",
                  key=f"wp-inv:{pr['id']}:{user_id}:{int(now)}")
    return {"user_id": user_id, "name": display(user_id, reg), "role": role, "status": "invited",
            "invited_by": me, "invited_at": now, "answered_at": None}


async def work_set_role(pr: Dict[str, Any], me: str, user_id: str, role: str) -> Dict[str, Any]:
    """A new role for a project member, or for a pending invitation (no notification)."""
    reg = await brain.registry()
    user_id = (user_id or "").strip().lower()
    if role not in ROLES:
        raise ApiError(422, "shared.invalid_role", "role must be viewer or writer")
    d = await _manager_view(pr, me)
    row = next((r for r in d.get("members") or [] if r["user_id"] == user_id), None)
    inv = _winv(pr["id"], user_id)
    if row is None and inv and inv["status"] == "invited":
        _st().execute("UPDATE work_project_invites SET role=?, updated_at=? WHERE folder_id=? AND user_id=?",
                      (role, time.time(), pr["id"], user_id))
        return {"user_id": user_id, "name": display(user_id, reg), "role": role, "status": "invited",
                "invited_by": inv["invited_by"], "invited_at": inv["invited_at"], "answered_at": None}
    if row is None:
        raise ApiError(404, "shared.no_member", "not a member of this project")
    try:
        await brain.set_project_member(pr["space_id"], pr["brain_project_id"], me, user_id, WORK_ROLE[role])
    except ApiError as e:
        if e.status_code == 422:
            raise ApiError(409, "shared.already", "this person already has access to the whole space")
        raise _upstream(e)
    _forget_reach()
    return {"user_id": user_id, "name": display(user_id, reg), "role": role, "status": "active",
            "invited_by": me, "invited_at": time.time(), "answered_at": None}


def _person_row(uid: str, reg: Dict[str, Any]) -> Dict[str, str]:
    """The ONLY fields a picker may see about somebody: user name and display name (no mail, groups, tokens)."""
    return {"user_id": uid, "name": display(uid, reg)}


async def candidates(pid: str, me: str) -> Dict[str, Any]:
    """People `me` can invite to this folder (the invitee picker): registered, active, human users, minus the
    owner and whoever is already a member or invited. A personal folder also needs a shared group in common
    (the invite would answer 422 otherwise). Only the owner / a manager of a work project may ask."""
    require_enabled()
    reg = await brain.registry()
    taken = {me}
    pr = work_folder(pid)
    if pr is not None:
        try:
            d = await brain.project_members(pr["space_id"], pr["brain_project_id"], me)
        except ApiError as e:
            raise _upstream(e)
        if not d.get("can_manage"):
            raise ApiError(403, "shared.owner_only", "only the owner of the folder can do this")
        taken |= {r["user_id"] for r in d.get("members") or []}
        taken |= {r["user_id"] for r in work_invites(pr["id"])}   # a pending invitation (§812.5) is not a member yet
        need_scope = False
    else:
        _owner_folder(pid, me)
        taken |= {r["user_id"] for r in members(pid, OPEN)}
        need_scope = True
    out = []
    for uid in sorted(_users(reg)):
        if uid in taken or not human(uid, reg):
            continue
        if need_scope:
            try:
                common_scope(me, uid, reg)
            except ApiError:
                continue
        out.append(_person_row(uid, reg))
    out.sort(key=lambda r: (r["name"].lower(), r["user_id"]))
    return {"people": out}


@router.get("/projects/{pid}/share-candidates")
async def get_share_candidates(pid: str, p: Principal = Depends(require_principal)):
    return await candidates(pid, _person(p))


async def work_answer(pr: Dict[str, Any], inv: Dict[str, Any], user_id: str, accept: bool) -> Dict[str, Any]:
    """The invitee answers. Accepting joins the project members (as the inviter, who must still manage it)."""
    reg = await brain.registry()
    now = time.time()
    if accept:
        try:
            await brain.set_project_member(pr["space_id"], pr["brain_project_id"], inv["invited_by"], user_id,
                                           WORK_ROLE[inv["role"]])
        except ApiError as e:
            if e.status_code in (403, 404):
                _st().execute("UPDATE work_project_invites SET status='revoked', updated_at=? "
                              "WHERE folder_id=? AND user_id=?", (now, pr["id"], user_id))
                raise ApiError(404, "shared.no_invitation", "no open invitation")
            if e.status_code == 422:
                raise ApiError(409, "shared.already", "you already have access to the whole space")
            raise
        _forget_reach()
    _st().execute("UPDATE work_project_invites SET status=?, answered_at=?, updated_at=? "
                  "WHERE folder_id=? AND user_id=?",
                  ("accepted" if accept else "declined", now, now, pr["id"], user_id))
    audit(pr["id"], user_id, "accept" if accept else "decline", user_id, work=True)
    await _notify(inv["invited_by"], "shared_folder:answer", pr["id"], pr["name"],
                  f"{display(user_id, reg)} {'joined' if accept else 'declined'}",
                  key=f"wp-ans:{pr['id']}:{user_id}:{int(now)}")
    return {"user_id": user_id, "name": display(user_id, reg), "role": inv["role"],
            "status": "active" if accept else "declined", "invited_by": inv["invited_by"],
            "invited_at": inv["invited_at"], "answered_at": now}


@router.post("/projects/{pid}/shares", status_code=201)
async def post_share(pid: str, req: InviteIn, p: Principal = Depends(require_principal)):
    require_enabled()
    pr = work_folder(pid)
    if pr is not None:
        return await work_invite(pr, _person(p), req.user_id, req.role)
    return await invite(pid, _person(p), req.user_id, req.role)


@router.get("/projects/{pid}/shares")
async def get_shares(pid: str, p: Principal = Depends(require_principal)):
    require_enabled()
    me = _person(p)
    reg = await brain.registry()
    pr = work_folder(pid)
    if pr is not None:
        return await _work_view(pr, me, reg)
    pr = _folder(pid)
    owner = pr["owner"] == me
    if not owner and me not in {r["user_id"] for r in members(pid, ("active",))}:
        raise ApiError(404, "history.project_not_found", "project not found")
    rows = members(pid) if owner else members(pid, ("active",))
    return {"owner": {"user_id": pr["owner"], "name": display(pr["owner"], reg)},
            "role": "owner" if owner else role_of(pr, me),
            "members": [_public(r, reg) for r in rows],
            "limits": {"max_members": max_members()}}


@router.patch("/projects/{pid}/shares/{uid}")
async def patch_share(pid: str, uid: str, req: RoleIn, p: Principal = Depends(require_principal)):
    pr = work_folder(pid)
    if pr is not None:
        return await work_set_role(pr, _person(p), uid, req.role)
    return await set_role(pid, _person(p), uid.strip().lower(), req.role)


@router.delete("/projects/{pid}/shares/{uid}")
async def delete_share(pid: str, uid: str, p: Principal = Depends(require_principal)):
    pr = work_folder(pid)
    if pr is not None:
        me, uid = _person(p), uid.strip().lower()
        inv = _winv(pr["id"], uid)
        if inv and inv["status"] == "invited":
            # a pending invitation: the manager revokes it, the invitee may withdraw (= decline)
            if uid != me:
                await _manager_view(pr, me)
            _st().execute("UPDATE work_project_invites SET status=?, answered_at=?, updated_at=? "
                          "WHERE folder_id=? AND user_id=?",
                          ("declined" if uid == me else "revoked", time.time(), time.time(), pr["id"], uid))
            audit(pr["id"], me, "revoke", uid, work=True)
            return {"user_id": uid, "role": inv["role"], "status": "removed", "copied_chats": 0}
        try:
            await brain.remove_project_member(pr["space_id"], pr["brain_project_id"], me, uid)
        except ApiError as e:
            raise _upstream(e)
        _forget_reach()
        return {"user_id": uid, "role": "viewer", "status": "removed", "copied_chats": 0}
    return await close(pid, _person(p), uid)


@router.get("/shared-invitations")
async def get_invitations(p: Principal = Depends(require_principal)):
    require_enabled()
    me = _person(p)
    reg = await brain.registry()
    rows = _st().execute("SELECT m.*, p.name AS folder_name, p.owner AS folder_owner "
                         "FROM shared_folder_members m JOIN projects p ON p.id=m.folder_id "
                         "WHERE m.user_id=? AND m.status='invited' ORDER BY m.invited_at DESC", (me,))
    return {"results": [{"folder_id": r["folder_id"], "folder_name": r["folder_name"],
                         "invited_by": r["invited_by"], "invited_by_name": display(r["invited_by"], reg),
                         "role": r["role"], "invited_at": r["invited_at"]} for r in rows] + [
        {"folder_id": r["folder_id"], "folder_name": r["folder_name"],
         "invited_by": r["invited_by"], "invited_by_name": display(r["invited_by"], reg),
         "role": r["role"], "invited_at": r["invited_at"]}
        for r in _st().execute("SELECT m.*, p.name AS folder_name FROM work_project_invites m "
                               "JOIN projects p ON p.id=m.folder_id WHERE m.user_id=? AND m.status='invited' "
                               "ORDER BY m.invited_at DESC", (me,))]}


@router.post("/shared-invitations/{pid}/accept")
async def accept_invitation(pid: str, p: Principal = Depends(require_principal)):
    return await answer(pid, _person(p), True)


@router.post("/shared-invitations/{pid}/decline")
async def decline_invitation(pid: str, p: Principal = Depends(require_principal)):
    return await answer(pid, _person(p), False)
