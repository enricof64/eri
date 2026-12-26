# SPDX-License-Identifier: MPL-2.0
"""«Nuovo progetto»: a real project in one go (SPEC §112).

    POST /v1/code/projects                {kind: scratch | fork | local, …}
    GET  /v1/code/projects/new/{key}      where a creation stands

One request does every step, each one recorded and skipped when already done,
so the same request sent again never duplicates anything:

1. the repository: `scratch` creates it on the connection's forge, `fork`
   forks someone else's (and waits until the fork exists), `local` has none;
2. the folder in the projects root (code-runner `/projects/prepare`: clone,
   `upstream` remote for a fork, or a plain folder with an optional `git init`);
3. the Brain project (the personal space or a work space of the person) linked
   to the repo (primary, `meta.upstream` for a fork), the folder (`code_path`)
   and the journal slug;
4. its chat folder (personal: a history folder linked to the project; work
   space: the managed folder of SPEC §98);
5. optionally the first ERI Code session (a worktree on the folder, with the
   task) — opened by the request itself, never by the approval executor.

A forge write (create a repo, create a fork) needs the owner's phone approval
(kind `code_project`): the answer is then `202 approval_pending` with the card
to show inline; on approval steps 1-4 run, and the client sends the same
request again to get the result (and the session). A fork that already exists
is reused without asking. Work spaces use the SPACE's connections only, never
a member's personal token: a personal connection the person linked to the
space (§54.7) is accepted by its personal id. Owner only, from the personal
context (like `/v1/code/projects/from-repo`); the Brain project's space is
`space_id`, by default the person's projects space (SPEC §126,
`GET /v1/code/projects/space`). The first session opens in that space too.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Literal, Optional, Tuple
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import approvals, brain, http, project_local, project_spaces
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import forge_view, forges, repo_inventory
from . import service as svc
from .texts import t

log = logging.getLogger("brain-assist.code.new_project")

router = APIRouter(prefix="/v1/code")

KIND = "code_project"
NAME_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
TEMPLATE_RX = r"^[A-Za-z0-9._+-]{1,60}$"
_SCHEMA = ("CREATE TABLE IF NOT EXISTS code_new_projects (key TEXT PRIMARY KEY, owner TEXT NOT NULL, "
           "request TEXT NOT NULL, state TEXT NOT NULL DEFAULT '{}', status TEXT NOT NULL, "
           "approval_id TEXT, error TEXT, created REAL, updated REAL)")


def fork_wait_s() -> float:
    try:
        return max(0.0, float(os.environ.get("CODE_FORK_WAIT_S", "60")))
    except ValueError:
        return 60.0


def fork_poll_s() -> float:
    try:
        return max(0.0, float(os.environ.get("CODE_FORK_POLL_S", "2")))
    except ValueError:
        return 2.0


class NewProjectIn(BaseModel):
    kind: Literal["scratch", "fork", "local"]
    # repository and folder name (fork: default the original's name)
    name: Optional[str] = Field(None, max_length=100)
    # the Brain project's space (default: the person's projects space, SPEC §126)
    space_id: Optional[str] = Field(None, max_length=80)
    description: str = Field("", max_length=350)
    # scratch / fork: the forge connection (personal, or the work space's)
    connection_id: Optional[str] = Field(None, max_length=64)
    # scratch: an organisation (default: the connection's own account)
    repo_owner: Optional[str] = Field(None, max_length=100)
    private: bool = True
    license: Optional[str] = Field(None, pattern=TEMPLATE_RX)
    gitignore: Optional[str] = Field(None, pattern=TEMPLATE_RX)
    # fork: the original repository
    source_url: Optional[str] = Field(None, max_length=500)
    # local: `git init` the folder; whether a Brain project is created
    git_init: bool = True
    brain_project: bool = True
    # the first ERI Code session (worktree on the folder)
    open_session: bool = False
    task: str = Field("", max_length=20000)
    model: Optional[str] = Field(None, max_length=120)


# ── state store (same SQLite file as the sessions) ──────────────────────────

def _q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = svc._db()
    try:
        c.execute(_SCHEMA)
        with c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def get_row(key: str) -> Optional[Dict[str, Any]]:
    r = _q("SELECT * FROM code_new_projects WHERE key=?", (key,))
    return r[0] if r else None


def _state(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    try:
        d = json.loads((row or {}).get("state") or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _save(key: str, owner: str, req: Dict[str, Any], status: str, state: Optional[Dict[str, Any]] = None,
          approval_id: Optional[str] = None, error: Optional[str] = None) -> None:
    now = time.time()
    if get_row(key) is None:
        _q("INSERT INTO code_new_projects (key, owner, request, state, status, approval_id, error, created, updated)"
           " VALUES (?,?,?,?,?,?,?,?,?)",
           (key, owner, json.dumps(req, sort_keys=True), json.dumps(state or {}), status, approval_id, error,
            now, now))
        return
    sets, args = ["status=?", "updated=?", "error=?"], [status, now, error]
    if state is not None:
        sets.append("state=?")
        args.append(json.dumps(state))
    if approval_id is not None:
        sets.append("approval_id=?")
        args.append(approval_id)
    _q(f"UPDATE code_new_projects SET {', '.join(sets)} WHERE key=?", (*args, key))


def request_key(owner: str, plan: Dict[str, Any]) -> str:
    """The same project asked twice is the same key (what makes a re-run safe)."""
    ident = [owner, plan["kind"], plan["space_id"], plan.get("connection_id") or "",
             (plan.get("target") or {}).get("full") or "", plan["folder"]]
    return "np_" + hashlib.sha256("\x00".join(ident).lower().encode()).hexdigest()[:24]


# ── forge API (the caller's connection, no redirects, the token never logged) ─

async def _api(conn: Dict[str, Any], method: str, path: str, body: Any = None) -> Tuple[int, Any]:
    await forges.ready(conn)
    token = forges.token_of(conn)
    try:
        r = await http.client().request(method, forge_view._api_base(conn) + path, json=body,
                                        headers=forge_view._headers(conn, token), timeout=30,
                                        follow_redirects=False)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "code.forge_unreachable", f"the forge is unreachable ({type(e).__name__})")
    try:
        data = r.json()
    except ValueError:
        data = None
    return r.status_code, data


def _msg(data: Any) -> str:
    if isinstance(data, dict):
        parts = [str(data.get("message") or "")]
        for e in data.get("errors") or []:
            parts.append(str(e.get("message") or e.get("code") or "") if isinstance(e, dict) else str(e))
        return " ".join(x for x in parts if x)[:300]
    return ""


def _denied(conn: Dict[str, Any], what: str) -> ApiError:
    need = ("GitHub: a token with Administration (write) on your repositories, or `repo` / `public_repo`"
            if conn["provider"] == "github" else "Forgejo: a token with the write:repository scope")
    return ApiError(403, "code.forge_scope", f"the connection's token cannot {what} ({need})")


def _repo_path(owner: str, name: str) -> str:
    return f"/repos/{quote(owner, safe='')}/{quote(name, safe='')}"


async def get_repo(conn: Dict[str, Any], owner: str, name: str) -> Optional[Dict[str, Any]]:
    st, data = await _api(conn, "GET", _repo_path(owner, name))
    if st == 404:
        return None
    if st in (401, 403):
        raise _denied(conn, "read repositories")
    if st >= 300 or not isinstance(data, dict):
        raise ApiError(502, "code.forge_error", f"{conn['provider']}: HTTP {st} {_msg(data)}".strip())
    return data


def _full(d: Optional[Dict[str, Any]]) -> str:
    return str((d or {}).get("full_name") or "")


def is_fork_of(d: Optional[Dict[str, Any]], source_full: str) -> bool:
    par = (d or {}).get("parent") or {}
    return bool((d or {}).get("fork")) and _full(par).lower() == source_full.lower()


async def create_repo(conn: Dict[str, Any], owner: str, name: str, private: bool, description: str,
                      license_: Optional[str], gitignore: Optional[str]) -> Dict[str, Any]:
    """Create `owner/name` with a first commit (a README, plus the optional
    license and .gitignore), so the clone has a `main` to work on."""
    login = str(conn.get("login") or "")
    path = "/user/repos" if not owner or owner.lower() == login.lower() else f"/orgs/{quote(owner, safe='')}/repos"
    body: Dict[str, Any] = {"name": name, "private": bool(private), "description": description[:350],
                            "auto_init": True}
    if conn["provider"] == "github":
        if license_:
            body["license_template"] = license_
        if gitignore:
            body["gitignore_template"] = gitignore
    else:
        body["default_branch"] = "main"
        body["readme"] = "Default"
        if license_:
            body["license"] = license_
        if gitignore:
            body["gitignores"] = gitignore
    st, data = await _api(conn, "POST", path, body)
    if st in (401, 403):
        raise _denied(conn, "create repositories")
    if st in (409, 422) and "exist" in (_msg(data) + json.dumps(data or {})).lower():
        mine = await get_repo(conn, owner or login, name)
        if mine is not None:
            return mine               # created by an earlier run of this same request
        raise ApiError(409, "code.name_taken", f"a repository named {owner or login}/{name} already exists")
    if st >= 300 or not isinstance(data, dict):
        raise ApiError(502, "code.forge_error", f"{conn['provider']} repository creation failed: HTTP {st} "
                                                f"{_msg(data)}".strip())
    return data


async def create_fork(conn: Dict[str, Any], src_owner: str, src_repo: str, name: str) -> Dict[str, Any]:
    """Fork `src_owner/src_repo` into the connection's account (named `name`),
    then wait until the fork answers. GitHub returns an existing fork of the
    same repository instead of a new one: that one is used."""
    source_full = f"{src_owner}/{src_repo}"
    st, data = await _api(conn, "POST", _repo_path(src_owner, src_repo) + "/forks", {"name": name})
    if st in (401, 403):
        raise _denied(conn, "create forks")
    if st == 404:
        raise ApiError(404, "code.source_not_found", f"{source_full} is not visible with this connection")
    if st in (409, 422):
        mine = await get_repo(conn, str(conn.get("login") or ""), name)
        if is_fork_of(mine, source_full):
            return mine
        raise ApiError(409, "code.name_taken", f"a repository named {conn.get('login')}/{name} already exists "
                                               f"({_msg(data) or 'not a fork of ' + source_full})")
    if st >= 300 or not isinstance(data, dict):
        raise ApiError(502, "code.forge_error", f"{conn['provider']} fork failed: HTTP {st} {_msg(data)}".strip())
    full = _full(data) or f"{conn.get('login')}/{name}"
    owner, _, repo = full.partition("/")
    deadline = time.monotonic() + fork_wait_s()
    while True:
        d = await get_repo(conn, owner, repo)
        if d is not None:
            return d
        if time.monotonic() >= deadline:
            raise ApiError(504, "code.fork_pending",
                           f"the fork {full} is not ready yet: send the same request again in a minute")
        await asyncio.sleep(fork_poll_s())


# ── the plan: what the request means, checked before anything is written ────

async def _space(uid: str, space_id: str) -> Dict[str, Any]:
    if space_id.startswith("personal:"):
        if space_id != f"personal:{uid}":
            raise ApiError(404, "space.not_found", "space not found")
        return {"id": space_id, "kind": "personal"}
    try:
        rows = await brain.person_spaces(uid)
    except ApiError:
        raise ApiError(502, "upstream.unreachable", "spaces unreachable")
    s = next((x for x in rows if (x or {}).get("id") == space_id), None)
    if s is None:
        raise ApiError(404, "space.not_found", "space not found")
    return s


def _conn(uid: str, space: Dict[str, Any], cid: str) -> Dict[str, Any]:
    """Personal space: the person's connection. Work space: the space's own
    (or linked) connection — never a member's personal token (§54.7)."""
    if not cid:
        raise ApiError(422, "code.connection_required", "choose a GitHub or Forgejo connection")
    if space.get("kind") == "personal":
        conn = forges.get(uid, cid)
    else:
        conn = forges.space_get(space["id"], cid) or forges.space_link_of(space["id"], uid, cid)
        if conn is None and forges.get(uid, cid) is not None:
            raise ApiError(422, "code.connection_not_linked",
                           f"this connection is not linked to the space «{space.get('name') or space['id']}»: "
                           "link it to the space first, or choose one of the space's connections")
    if conn is None:
        raise ApiError(404, "code.connection_not_found", "no such forge connection here")
    return conn


def parse_source(url: str) -> Optional[Tuple[str, str, str]]:
    """(host, owner, repo) of a pasted repository URL: the first two path
    segments of a web URL (so `…/acme/tool/tree/main` is acme/tool), or a git
    remote (https, ssh://, scp-like)."""
    if "://" in url and not url.startswith("ssh://"):
        try:
            sp = urlsplit(url)
        except ValueError:
            return None
        parts = [x for x in sp.path.split("/") if x]
        if len(parts) < 2 or not sp.hostname:
            return None
        owner, repo = parts[0], re.sub(r"\.git$", "", parts[1])
        if not (forges.NAME_RX.match(owner) and forges.NAME_RX.match(repo)):
            return None
        return sp.hostname.lower(), owner, repo
    return forges.parse_remote(url)


async def plan(uid: str, req: NewProjectIn) -> Dict[str, Any]:
    space_id = (req.space_id or "").strip() or (await project_spaces.default_space(uid))["id"]
    space = await _space(uid, space_id)
    out: Dict[str, Any] = {"kind": req.kind, "space_id": space_id, "space_kind": space.get("kind") or "work",
                           "space_name": space.get("name") or "",
                           "scope_id": space.get("scope_id") or "",
                           "whole_space": space.get("project_scope", "all") == "all",
                           "description": req.description.strip(), "private": bool(req.private),
                           "license": req.license, "gitignore": req.gitignore, "git_init": bool(req.git_init),
                           "brain_project": bool(req.brain_project) or req.kind != "local"}
    name = (req.name or "").strip()
    if req.kind == "fork":
        parsed = parse_source((req.source_url or "").strip())
        if not parsed:
            raise ApiError(422, "code.source_url", "paste the URL of the repository to fork")
        host, src_owner, src_repo = parsed
        conn = _conn(uid, space, req.connection_id or "")
        if forges.canon_host(host) not in forges._hosts(conn):
            raise ApiError(422, "code.fork_host", "the fork is created on the original's forge: "
                                                  "choose a connection of that forge")
        if src_owner.lower() == str(conn.get("login") or "").lower():
            raise ApiError(422, "code.fork_own", "this repository is already yours: open it instead of forking it")
        name = name or src_repo
        out.update(source={"owner": src_owner, "repo": src_repo, "full": f"{src_owner}/{src_repo}",
                           "url": f"{forges.web_url(conn)}/{src_owner}/{src_repo}"})
        out["target"] = {"owner": str(conn.get("login") or ""), "repo": name,
                         "full": f"{conn.get('login')}/{name}"}
    elif req.kind == "scratch":
        conn = _conn(uid, space, req.connection_id or "")
        if conn.get("kind") in forges.APP_KINDS:
            raise ApiError(422, "code.connection_app_publish",
                           "«Connetti GitHub» cannot create repositories: use a connection with a token")
        owner = (req.repo_owner or "").strip() or str(conn.get("login") or "")
        if not owner or not forges.NAME_RX.match(owner):
            raise ApiError(422, "code.repo_name", "invalid repository owner")
        out["target"] = {"owner": owner, "repo": name, "full": f"{owner}/{name}"}
    else:
        conn = None
        if req.connection_id:
            raise ApiError(422, "code.local_no_forge", "a local project has no forge connection")
    if not NAME_RX.match(name) or ".." in name or name.endswith((".git", ".")):
        raise ApiError(422, "code.repo_name", "invalid name: letters, digits, '.', '_' or '-' (max 100)")
    out["folder"] = name
    out["name"] = name
    if conn is not None:
        out["connection_id"] = conn["id"]
        out["provider"] = conn["provider"]
    if req.open_session and req.kind == "local" and not req.git_init:
        raise ApiError(422, "code.session_needs_git", "an ERI Code session needs a git folder (turn on git init)")
    return out


def _conn_of(uid: str, pl: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    cid = pl.get("connection_id")
    if not cid:
        return None
    conn = forges.get(uid, cid) if pl["space_kind"] == "personal" else forges.space_get(pl["space_id"], cid)
    if conn is None:
        raise ApiError(404, "code.connection_not_found", "the forge connection was removed")
    return conn


# ── the steps (each skipped when already recorded) ──────────────────────────

async def _step_repo(uid: str, pl: Dict[str, Any], st: Dict[str, Any]) -> None:
    if st.get("repo") or pl["kind"] == "local":
        return
    conn = _conn_of(uid, pl)
    tg = pl["target"]
    if pl["kind"] == "fork":
        src = pl["source"]
        d = await create_fork(conn, src["owner"], src["repo"], tg["repo"])
    else:
        d = await create_repo(conn, tg["owner"], tg["repo"], pl["private"], pl["description"],
                              pl.get("license"), pl.get("gitignore"))
    full = _full(d) or tg["full"]
    st["repo"] = {"full": full, "url": str(d.get("html_url") or f"{forges.web_url(conn)}/{full}"),
                  "default_branch": str(d.get("default_branch") or "main"),
                  "private": bool(d.get("private", pl["private"]))}


async def _step_folder(uid: str, pl: Dict[str, Any], st: Dict[str, Any]) -> None:
    if st.get("folder"):
        return
    body: Dict[str, Any] = {"name": pl["folder"]}
    if pl["kind"] == "local":
        body.update(kind="init", git_init=pl["git_init"])
    else:
        conn = _conn_of(uid, pl)
        owner, _, repo = st["repo"]["full"].partition("/")
        await forges.ready(conn)
        body.update(kind="clone", forge=forges.forge_for(conn, owner, repo, st["repo"]["private"]))
        if pl["kind"] == "fork":
            body["upstream_url"] = pl["source"]["url"]
    try:
        out = await svc.runner("POST", "/projects/prepare", body, timeout=600)
    except ApiError as e:
        if e.code == "workspace.exists":
            raise ApiError(409, "code.folder_taken", f"the folder «{pl['folder']}» already exists in the "
                                                     "projects root: choose another name")
        raise
    st["folder"] = str((out or {}).get("path") or pl["folder"])


async def _step_project(uid: str, pl: Dict[str, Any], st: Dict[str, Any]) -> None:
    if st.get("project_id") or not pl["brain_project"]:
        return
    url = (st.get("repo") or {}).get("url")
    for pr in await brain.space_projects(pl["space_id"], uid):
        links = pr.get("links") or []
        if any(lk.get("kind") == "code_path" and lk.get("ref") == st["folder"] for lk in links) or (
                url and any(lk.get("kind") == "repo" and lk.get("role") == "primary"
                            and repo_inventory.repo_key(str(lk.get("ref") or "")) == repo_inventory.repo_key(url)
                            for lk in links)):
            st["project_id"] = pr["id"]          # an earlier run created it
            return
    slug = re.sub(r"[^a-z0-9._-]+", "-", pl["name"].lower()).strip("-.")[:60] or "project"
    links: List[Dict[str, Any]] = []
    if url:
        meta: Dict[str, Any] = {"provider": pl.get("provider")}
        if pl["kind"] == "fork":
            meta["upstream"] = pl["source"]["url"]
        links.append({"kind": "repo", "ref": url, "role": "primary", "mirror_of": None, "meta": meta})
    links.append({"kind": "code_path", "ref": st["folder"], "role": None, "mirror_of": None, "meta": {}})
    links.append({"kind": "journal_slug", "ref": slug, "role": None, "mirror_of": None, "meta": {}})
    last: Optional[ApiError] = None
    for i in range(1, 10):
        s = slug if i == 1 else f"{slug}-{i}"
        links[-1]["ref"] = s
        try:
            d = await brain.create_space_project(pl["space_id"], uid, {
                "name": pl["name"][:120], "slug": s, "description": pl["description"][:4000] or None,
                "links": links})
        except ApiError as e:
            if e.status_code == 409:          # slug taken
                last = e
                continue
            raise
        st["project_id"] = str(d["id"])
        return
    raise last or ApiError(409, "project.slug_taken", "no free slug for this project")


async def _step_chat_folder(uid: str, pl: Dict[str, Any], st: Dict[str, Any]) -> None:
    if st.get("chat_folder_id") or not st.get("project_id"):
        return
    from .. import work_folders
    from ..history import service as hsvc
    store = hsvc.store()
    if pl["space_kind"] == "personal":
        owner = uid
    else:
        owner = pl["scope_id"]
        work_folders.forget(pl["space_id"])
        await work_folders.sync_space(pl["space_id"], owner, uid, pl["whole_space"], force=True)
    rows = store.execute("SELECT id FROM projects WHERE owner=? AND brain_project_id=?",
                         (owner, st["project_id"]))
    if rows:
        st["chat_folder_id"] = rows[0]["id"]
    elif pl["space_kind"] == "personal":
        st["chat_folder_id"] = store.create_project(uid, pl["name"][:120], brain_project_id=st["project_id"])["id"]


async def run_steps(key: str) -> Dict[str, Any]:
    """Steps 1-4 of a recorded request; the state is saved after each one, so
    a failure resumes there on the next run."""
    row = get_row(key)
    if row is None:
        raise ApiError(404, "code.new_project_not_found", "no such project creation")
    uid, pl = row["owner"], json.loads(row["request"])
    st = _state(row)
    _save(key, uid, pl, "running", st)
    try:
        for step in (_step_repo, _step_folder, _step_project, _step_chat_folder):
            await step(uid, pl, st)
            _save(key, uid, pl, "running", st)
    except ApiError as e:
        _save(key, uid, pl, "error", st, error=f"{e.code}: {e.message}"[:500])
        log.info("new project %s: %s failed (%s)", key, step.__name__, e.code)
        raise
    _save(key, uid, pl, "done", st)
    log.info("new project %s: done kind=%s space=%s", key, pl["kind"], pl["space_id"])
    return st


def _result(key: str, row: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    row = row or get_row(key) or {}
    st = _state(row)
    pl = json.loads(row.get("request") or "{}")
    sid, pid, folder = pl.get("space_id"), st.get("project_id"), st.get("folder")
    out = {"key": key, "status": row.get("status"), "kind": pl.get("kind"), "space_id": sid,
           "space": {"id": sid, "kind": pl.get("space_kind"), "name": pl.get("space_name") or ""} if sid else None,
           "name": pl.get("name"), "repo": st.get("repo"), "upstream": (pl.get("source") or {}).get("url"),
           "folder": folder, "folder_path": project_local.code_path_folder(folder) if folder else None,
           "project_id": pid,
           # ERI Work's page of the project (a dashboard path; personal projects have none yet)
           "project_url": f"/?space={quote(sid, safe='')}&project={quote(pid, safe='')}"
           if pid and sid and pl.get("space_kind") == "work" else None,
           "chat_folder_id": st.get("chat_folder_id"), "session_id": st.get("session_id"),
           "approval_id": row.get("approval_id")}
    if row.get("error"):
        out["error"] = row["error"]
    return out


# ── approvals of kind `code_project` ────────────────────────────────────────

async def execute_approved(ar: Dict[str, Any]) -> Tuple[bool, str, str]:
    key = str(json.loads(ar.get("payload") or "{}").get("key") or "")
    try:
        st = await run_steps(key)
    except ApiError as e:
        return False, t("new_project_failed"), e.message
    return True, t("new_project_done", name=(st.get("repo") or {}).get("full") or st.get("folder") or ""), \
        (st.get("repo") or {}).get("url") or ""


async def on_denied(ar: Dict[str, Any]) -> None:
    key = str(json.loads(ar.get("payload") or "{}").get("key") or "")
    row = get_row(key)
    if row is not None and row["status"] == "approval_pending":
        _save(key, row["owner"], json.loads(row["request"]), "denied")


approvals.register_executor(KIND, execute_approved)
approvals.register_deny_handler(KIND, on_denied)


async def _ask(p: Principal, key: str, pl: Dict[str, Any]) -> Dict[str, Any]:
    tg = pl["target"]
    where = f"{pl['provider']} {tg['full']}"
    if pl["kind"] == "fork":
        verb, title = "fork", t("approval_fork_title", assistant=svc.assistant(p.user_id), source=pl["source"]["full"])
        body = t("approval_fork_body", source=pl["source"]["full"], repo=where)
    else:
        verb, title = "create_repo", t("approval_publish_title", assistant=svc.assistant(p.user_id), provider=pl["provider"])
        body = t("approval_new_repo_body", repo=where, visibility=t("private" if pl["private"] else "public"))
    res = await approvals.create_custom(
        p, {"channel": "code"}, None, KIND, verb, where, t("label_new_project", repo=where), {"key": key},
        title, body, "eri-code", params={"repo": tg["full"], "folder": pl["folder"],
                                          "space": pl["space_id"]})
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    row = res["row"]
    _save(key, p.user_id, pl, "approval_pending", approval_id=row["id"])
    return {**_result(key), "status": "approval_pending", "approval_id": row["id"],
            "approval": approvals.card(row, p)}


async def _needs_approval(uid: str, pl: Dict[str, Any], st: Dict[str, Any]) -> bool:
    """A forge write is still to do. A fork that already exists (an earlier
    run, or made by hand) is reused without asking; a taken name is refused
    before anyone is asked."""
    if pl["kind"] == "local" or st.get("repo"):
        return False
    conn = _conn_of(uid, pl)
    tg = pl["target"]
    existing = await get_repo(conn, tg["owner"], tg["repo"])
    if pl["kind"] == "fork":
        src = pl["source"]
        if await get_repo(conn, src["owner"], src["repo"]) is None:
            raise ApiError(404, "code.source_not_found", f"{src['full']} is not visible with this connection")
        if is_fork_of(existing, src["full"]):
            st["repo"] = {"full": _full(existing), "url": str(existing.get("html_url") or ""),
                          "default_branch": str(existing.get("default_branch") or "main"),
                          "private": bool(existing.get("private")), "reused": True}
            return False
        if existing is not None:
            raise ApiError(409, "code.name_taken", f"{tg['full']} already exists and is not a fork of "
                                                   f"{src['full']}: choose another name")
        return True
    if existing is not None:
        raise ApiError(409, "code.name_taken", f"{tg['full']} already exists: choose another name")
    return True


async def _session(p: Principal, key: str, req: NewProjectIn, st: Dict[str, Any]) -> None:
    if not req.open_session or st.get("session_id"):
        return
    pl = json.loads((get_row(key) or {}).get("request") or "{}")
    from .. import spaces
    from .routes import CreateIn, create
    title = (req.task.strip().splitlines() or [pl.get("name") or ""])[0][:80] or None
    if pl.get("space_kind") == "personal":
        ci, sp = CreateIn(mode="worktree", path=st["folder"], task=req.task, model=req.model, title=title), p
    elif st.get("project_id"):
        # a work project: the session opens in its space, as the person (eri-brain-api
        # checks the membership), on the project just created (SPEC §126)
        sp = await spaces.apply(p, pl["space_id"])
        ci = CreateIn(mode="worktree", path=st["folder"], task=req.task, model=req.model, title=title,
                      project_id=st["project_id"])
    else:
        return
    out = await create(ci, sp)
    st["session_id"] = out.get("id")
    _save(key, p.user_id, pl, "done", st)


@router.post("/projects")
async def new_project(req: NewProjectIn, p: Principal = Depends(require_principal)):
    """«Nuovo progetto» (SPEC §112): see the module docstring."""
    svc.personal_only(p)
    svc.require_owner(p)
    uid = p.user_id
    pl = await plan(uid, req)
    key = request_key(uid, pl)
    row = get_row(key)
    st = _state(row)
    if row is not None and row["status"] == "approval_pending":
        ar = approvals.get(row.get("approval_id") or "")
        if ar is not None and ar.get("status") == "pending":
            return JSONResponse({**_result(key), "approval": approvals.card(ar, p)}, status_code=202)
    if row is not None and row["status"] == "running":
        return JSONResponse(_result(key), status_code=202)
    if row is None:
        _save(key, uid, pl, "new")
    if await _needs_approval(uid, pl, st):
        return JSONResponse(await _ask(p, key, pl), status_code=202)
    _save(key, uid, pl, "running", st)
    await run_steps(key)
    st = _state(get_row(key))
    await _session(p, key, req, st)
    return JSONResponse(_result(key), status_code=201 if row is None else 200)


@router.get("/projects/space")
async def projects_space(p: Principal = Depends(require_principal)):
    """Where «Nuovo progetto» creates a project when no `space_id` is sent
    (SPEC §126): `{space: {id, kind, name, source}}`."""
    svc.personal_only(p)
    return {"space": await project_spaces.default_space(p.user_id)}


@router.get("/projects/new/{key}")
async def new_project_status(key: str, p: Principal = Depends(require_principal)):
    svc.personal_only(p)
    svc.require_owner(p)
    row = get_row(key)
    if row is None or row["owner"] != p.user_id:
        raise ApiError(404, "code.new_project_not_found", "no such project creation")
    out = _result(key, row)
    ar = approvals.get(row.get("approval_id") or "") if row.get("approval_id") else None
    if ar is not None:
        out["approval_status"] = ar.get("status")
    return out
