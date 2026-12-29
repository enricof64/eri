# SPDX-License-Identifier: MPL-2.0
"""The Projects space of ERI Files (SPEC 1011): one folder per project, links to folders that live elsewhere, and what the project
agent sees of them.

* **Provisioning.** `provision(...)` makes the folder of a project (idempotent, bound by the project id on the Files side), then the
  `files_ref` link, then the `knowledge_folders` entry `{provider: "files", path: "<space>:<uid>"}`. Each step skips what is already there.
* **Acting as the person.** Every read and every link the assistant makes goes to the Files server with the service credential PLUS
  `X-Eri-Act-As` and the person's own scopes: the server then judges the request as that person on a few routes (SPEC 1011.7). A link
  grants nothing and the agent sees a linked folder only where the server says the person may read it.
* **Migration.** `python -m assist.projects_space --person P --dry-run|--apply [--exclude-space NAME ...]`.

Off unless `PROJECT_FILES_SPACE=1` and a Files URL (`PROJECT_FILES_URL`, else the filing one) and token (`PROJECT_FILES_TOKEN`) are set.
Nothing here ever logs or returns the token.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx

from .errors import ApiError

PROVIDER = "files"
SPACE_KIND = "projects"
_TRUE = ("1", "true", "yes", "on")
REF = re.compile(r"^([a-z0-9][a-z0-9_-]{0,63}):([0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12})$")
LISTING_MAX = 30                  # entries listed per folder for the agent
LINKED_MAX = 12                   # linked folders expanded for the agent (depth 1, never transitive)


class FilesProblem(Exception):
    """The Files server refused or did not answer. `code` is stable, `status` is the HTTP status (0 = unreachable)."""

    def __init__(self, code: str, status: int = 0):
        super().__init__(code)
        self.code, self.status = code, status


def enabled(env: Optional[Dict[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return (str(e.get("PROJECT_FILES_SPACE", "")).strip().lower() in _TRUE and bool(files_url(e)) and bool(_token(e)))


def files_url(env: Optional[Dict[str, str]] = None) -> str:
    e = os.environ if env is None else env
    return (e.get("PROJECT_FILES_URL") or e.get("FILING_FILES_URL") or "").strip().rstrip("/")


def _token(env: Optional[Dict[str, str]] = None) -> str:
    e = os.environ if env is None else env
    return (e.get("PROJECT_FILES_TOKEN") or "").strip()


def excluded_spaces(extra: Iterable[str] = ()) -> List[str]:
    raw = os.environ.get("PROJECT_FILES_SPACE_EXCLUDE", "")
    return sorted({s.strip().lower() for s in list(raw.split(",")) + list(extra) if s and s.strip()})


def make_ref(space: str, uid: str) -> str:
    return f"{space}:{uid}"


def parse_ref(ref: str) -> Optional[Tuple[str, str]]:
    m = REF.match(str(ref or ""))
    return (m.group(1), m.group(2)) if m else None


@dataclass(frozen=True)
class Act:
    """Who the Files server must judge the request as."""
    person: str
    read: Tuple[str, ...]
    write: Tuple[str, ...]

    def headers(self) -> Dict[str, str]:
        return {"X-Eri-Act-As": self.person, "X-Eri-Act-Read": ",".join(self.read), "X-Eri-Act-Write": ",".join(self.write)}


def act_for(principal: Any) -> Optional[Act]:
    """The act-as of a turn's principal, or None when this turn is not a plain person's (a service credential, a work-space turn, a shared
    folder or a project-agent token: the same refusals as `files_session.mint`)."""
    if getattr(principal, "unrestricted", False) or getattr(principal, "space", None) is not None \
            or getattr(principal, "shared_folder", None) or getattr(principal, "project_agent", None) is not None:
        return None
    person = str(getattr(principal, "user_id", "") or "").strip().lower()
    read = sorted({str(s).lower() for s in (getattr(principal, "scopes", ()) or ()) if s})
    if not person or person == "all" or person not in read:
        return None
    try:
        write = sorted({str(s).lower() for s in principal.writable_scopes() if str(s).lower() in read})
    except Exception:  # noqa: BLE001 — a principal that cannot say what it may write writes nothing
        write = []
    return Act(person, tuple(read), tuple(write))


class FilesClient:
    def __init__(self, base: Optional[str] = None, token: Optional[str] = None,
                 transport: Optional[httpx.AsyncBaseTransport] = None, timeout: float = 20.0):
        self.base = (base if base is not None else files_url()).rstrip("/")
        if not re.match(r"^https?://", self.base):
            raise FilesProblem("files_url_invalid")
        self._tok, self._t, self._timeout = (token if token is not None else _token()), transport, timeout

    async def _req(self, method: str, path: str, act: Optional[Act] = None, **kw: Any) -> httpx.Response:
        h = {"Authorization": f"Bearer {self._tok}", **(act.headers() if act else {})}
        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._t, follow_redirects=False) as c:
                return await c.request(method, self.base + path, headers=h, **kw)
        except httpx.HTTPError:
            raise FilesProblem("files_unreachable") from None

    @staticmethod
    def _code(r: httpx.Response) -> str:
        try:
            return str((r.json().get("error") or {}).get("code") or "") or "error"
        except Exception:  # noqa: BLE001
            return "error"

    async def ensure(self, scope: str, project_id: str, name: str) -> Dict[str, Any]:
        r = await self._req("POST", "/v1/files/service/projects/ensure",
                            json={"scope": scope, "project_id": project_id, "name": name})
        if r.status_code != 200:
            raise FilesProblem(self._code(r), r.status_code)
        return r.json()

    async def spaces(self, act: Act) -> List[Dict[str, Any]]:
        r = await self._req("GET", "/v1/files/spaces", act)
        if r.status_code != 200:
            raise FilesProblem(self._code(r), r.status_code)
        return list(r.json().get("spaces") or [])

    async def tree(self, act: Act, space: str, parent: Optional[str]) -> List[Dict[str, Any]]:
        r = await self._req("GET", f"/v1/files/{space}/tree", act, params={"parent": parent} if parent else {})
        if r.status_code != 200:
            raise FilesProblem(self._code(r), r.status_code)
        j = r.json()
        return list(j.get("items") or j.get("children") or j.get("entries") or [])

    async def links(self, act: Act, space: str, folder: str) -> List[Dict[str, Any]]:
        r = await self._req("GET", f"/v1/files/{space}/items/{folder}/links", act)
        if r.status_code != 200:
            raise FilesProblem(self._code(r), r.status_code)
        return list(r.json().get("links") or [])

    async def add_link(self, act: Act, space: str, folder: str, target_space: str, target: str, label: str = "",
                       allow_shared: bool = False) -> Dict[str, Any]:
        body: Dict[str, Any] = {"target_space": target_space, "target": target, "allow_shared": allow_shared}
        if label:
            body["label"] = label
        r = await self._req("POST", f"/v1/files/{space}/items/{folder}/links", act, json=body)
        if r.status_code != 201:
            raise FilesProblem(self._code(r), r.status_code)
        return r.json()


# ── the agent's view ────────────────────────────────────────────────────────

def _entry(e: Dict[str, Any]) -> str:
    return f"{e.get('name', '?')}{'/' if e.get('is_dir') else ''}"


async def agent_view(client: FilesClient, act: Act, entries: List[Dict[str, str]]) -> str:
    """What the project agent may see through its `files` entries: the project folder's own listing, then the folders it links, one
    level deep, ONLY those the server resolves as readable for this person. A link that is not `ok` is not mentioned at all: the agent
    learns neither that it exists nor why. Links inside a linked folder are never followed."""
    out: List[str] = []
    for e in entries:
        ref = parse_ref(e.get("path", ""))
        if ref is None:
            continue
        space, uid = ref
        try:
            own = await client.tree(act, space, uid)
        except FilesProblem:
            out.append("The project's Files folder is not available to you.")
            continue
        out.append(f"Project folder ({len(own)} entries): " + (", ".join(_entry(x) for x in own[:LISTING_MAX]) or "empty"))
        try:
            links = [lk for lk in await client.links(act, space, uid) if lk.get("state") == "ok" and lk.get("target")]
        except FilesProblem:
            links = []
        for lk in links[:LINKED_MAX]:
            t = lk["target"]
            try:
                kids = await client.tree(act, str(t["space"]), str(t["id"]))
            except FilesProblem:
                continue                 # the server said ok a moment ago and now says no: say nothing
            out.append(f"Linked folder «{lk.get('label')}» ({len(kids)} entries): "
                       + (", ".join(_entry(x) for x in kids[:LISTING_MAX]) or "empty"))
    return "\n".join(out) or "No Files folder is linked to this project."


# ── provisioning and migration ──────────────────────────────────────────────

@dataclass
class Step:
    project: str
    name: str
    actions: List[str] = field(default_factory=list)
    skipped: str = ""
    ref: str = ""

    def line(self) -> str:
        return f"{self.name} ({self.project}): " + (f"skip: {self.skipped}" if self.skipped else "; ".join(self.actions) or "nothing to do")


def _files_ref(links: Iterable[Dict[str, Any]], space_name: str) -> Optional[str]:
    for lk in links or []:
        if lk.get("kind") == "files_ref" and str(lk.get("ref") or "").split(":")[0] == space_name:
            return str(lk["ref"])
    return None


def projects_space_name(scope: str) -> str:
    """Mirrors `eri_files_core::links::space_name_for`: `projects-<scope>`, characters outside `a-z0-9-_` become `-`."""
    t = re.sub(r"[^a-z0-9_-]", "-", str(scope).lower()).strip("-")
    return f"projects-{t}" if t else ""


async def provision(client: Optional[FilesClient], person: str, project: Dict[str, Any], history_store: Any,
                    brain_api: Any, *, apply: bool, exclude: Iterable[str] = (), cap: int = 5) -> Step:
    """One project of the person's own personal space. `apply=False` only describes."""
    pid, name = str(project.get("id") or ""), str(project.get("name") or "")
    st = Step(pid, name)
    sname = projects_space_name(person)
    if not sname:
        st.skipped = "no valid scope"
        return st
    if str(project.get("status") or "active") == "archived":
        st.skipped = "archived"
        return st
    if {str(project.get("space_id") or "").lower(), str(project.get("space") or "").lower(), str(project.get("slug") or "").lower()} & set(
            s.lower() for s in exclude):
        st.skipped = "excluded space"
        return st
    ref = _files_ref(project.get("links") or [], sname)
    st.ref = ref or ""
    hist = history_store.project_for_brain(person, pid) if history_store is not None else None
    have_kf = bool(hist) and any(
        isinstance(f, dict) and f.get("provider") == PROVIDER and str(f.get("path", "")).startswith(sname + ":")
        for f in (hist.get("knowledge_folders") or []))
    if ref and have_kf:
        st.skipped = "already provisioned"
        return st
    if not ref:
        st.actions.append("create folder and add files_ref")
    if not have_kf:
        if hist is None:
            st.actions.append("skip knowledge folder: no chat project yet")
        elif len([f for f in (hist.get("knowledge_folders") or []) if isinstance(f, dict)]) >= cap:
            st.actions.append(f"skip knowledge folder: at the cap of {cap} folders")
        else:
            st.actions.append("add knowledge folder")
    if not apply:
        return st
    if client is None:
        st.skipped = "Files is not configured"
        return st
    res = await client.ensure(person, pid, name)
    ref = make_ref(res["space"], res["id"])
    st.ref = ref
    if not _files_ref(project.get("links") or [], sname):
        try:
            await brain_api.set_project_link(project.get("space_id") or f"personal:{person}", pid, person, {"kind": "files_ref", "ref": ref})
        except ApiError as e:
            code = getattr(e, "upstream_code", "") or e.code or ""
            if code == "project.storage_refs_off":
                st.actions.append("files_ref not written: PROJECT_STORAGE_REFS is off")
            elif code != "project.storage_ref_exists":
                raise
    if hist is not None and not have_kf:
        kfs = [f for f in (hist.get("knowledge_folders") or []) if isinstance(f, dict)]
        if len(kfs) < cap:
            history_store.update_project(hist["id"], {"knowledge_folders": kfs + [{"provider": PROVIDER, "path": ref}]})
    return st


async def migrate(person: str, *, apply: bool, exclude: Iterable[str] = (), only: Optional[str] = None) -> List[Step]:
    from . import brain
    from .history import service as history
    client = FilesClient() if apply else None
    rows = await brain.space_projects(f"personal:{person}", person)
    out: List[Step] = []
    for p in rows:
        if only and only not in (p.get("id"), p.get("slug"), p.get("name")):
            continue
        out.append(await provision(client, person, p, history.store(), brain, apply=apply, exclude=exclude))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m assist.projects_space",
                                 description="Create the Projects folders of a person's projects in ERI Files (SPEC 1011).")
    ap.add_argument("--person", required=True, help="the person's user id (their own personal space is migrated)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true", help="print what would be done and change nothing")
    g.add_argument("--apply", action="store_true", help="do it (idempotent, safe to repeat)")
    ap.add_argument("--exclude-space", action="append", default=[], metavar="NAME",
                    help="never provision projects of this space (repeatable; also PROJECT_FILES_SPACE_EXCLUDE, comma list)")
    ap.add_argument("--project", help="only this project (id, slug or name)")
    a = ap.parse_args(argv)
    if a.apply and not enabled():
        print("PROJECT_FILES_SPACE is off or the Files URL / token are missing: nothing done.", file=sys.stderr)
        return 2
    steps = asyncio.run(migrate(a.person.strip().lower(), apply=a.apply, exclude=excluded_spaces(a.exclude_space), only=a.project))
    for s in steps:
        print(s.line())
    print(f"{len(steps)} project(s); {'applied' if a.apply else 'dry run, nothing changed'}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
