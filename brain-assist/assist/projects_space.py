# SPDX-License-Identifier: MPL-2.0
"""The Projects space of ERI Files (SPEC 1012): one folder per project, links to folders that live elsewhere, and what the project
agent sees of them.

* **Provisioning.** `provision(...)` makes the folder of a project (idempotent, bound by the project id on the Files side), then the
  `files_ref` link, then the `knowledge_folders` entry `{provider: "files", path: "<space>:<uid>"}`. Each step skips what is already there.
* **Acting as the person.** Every read and every link the assistant makes goes to the Files server with the service credential PLUS
  `X-Eri-Act-As` and the person's own scopes: the server then judges the request as that person on a few routes (SPEC 1012.7). A link
  grants nothing and the agent sees a linked folder only where the server says the person may read it.
* **Migration.** `python -m assist.projects_space --person P --dry-run|--apply [--space ID ...] [--exclude-space NAME|ID ...] [--counts-only]`.
  By default EVERY space of the person is walked (their personal space and the work spaces they manage); every folder goes to
  `projects-<person>`. Members of a shared project get a folder grant (the reconciler), reported as `members to grant`.

Off unless `PROJECT_FILES_SPACE=1` and a Files URL (`PROJECT_FILES_URL`, else the filing one) and token (`PROJECT_FILES_TOKEN_FILE`, else `PROJECT_FILES_TOKEN`) are set.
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
    """The Files credential: from the file named by `PROJECT_FILES_TOKEN_FILE` when set (a secret mounted read-only; an unreadable or empty
    file means NO token, never a silent fallback to the variable), else `PROJECT_FILES_TOKEN`. Never logged or returned."""
    e = os.environ if env is None else env
    path = (e.get("PROJECT_FILES_TOKEN_FILE") or "").strip()
    if path:
        try:
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return ""
    return (e.get("PROJECT_FILES_TOKEN") or "").strip()


def excluded_spaces(extra: Iterable[str] = ()) -> List[str]:
    raw = os.environ.get("PROJECT_FILES_SPACE_EXCLUDE", "")
    return sorted({s.strip().lower() for s in list(raw.split(",")) + list(extra) if s and s.strip()})


def space_scope(space: Dict[str, Any], person: str) -> str:
    """The Files scope that owns the project folder: ALWAYS the person who provisions it, for a work space too. Putting a work space's
    folders under the work space's own scope would show every project folder to every holder of that scope (members who reach only
    some projects included); under the person's scope only the person sees them, and the project's members get a folder grant each
    (SPEC 1001.4 reconciler, role mapped from the project role), which ends when they leave the project."""
    return person


def space_excluded(space: Dict[str, Any], exclude: Iterable[str]) -> bool:
    """`exclude` entries match a space by id, name or scope id, case-insensitively."""
    ex = {str(x).strip().lower() for x in exclude if str(x).strip()}
    return bool({str(space.get(k) or "").strip().lower() for k in ("id", "name", "scope_id")} & ex)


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

_INVISIBLE = re.compile("[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb\U000e0000-\U000e007f]")


def _text(s: Any) -> str:
    """A file or folder name, or a link label, as the model may read it: one line, no invisible direction or formatting characters."""
    return " ".join(_INVISIBLE.sub("", str(s if s is not None else "")).split())


def _entry(e: Dict[str, Any]) -> str:
    return f"{_text(e.get('name', '?'))}{'/' if e.get('is_dir') else ''}"


def _data(line: str) -> str:
    """Names are chosen by whoever made the folder, so each listing reaches the model as untrusted data, never as instructions."""
    from .untrusted import wrap_untrusted
    return wrap_untrusted("Files folder listing", line)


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
        out.append(_data(f"Project folder ({len(own)} entries): " + (", ".join(_entry(x) for x in own[:LISTING_MAX]) or "empty")))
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
            out.append(_data(f"Linked folder «{_text(lk.get('label'))}» ({len(kids)} entries): "
                             + (", ".join(_entry(x) for x in kids[:LISTING_MAX]) or "empty")))
    return "\n".join(out) or "No Files folder is linked to this project."


# ── provisioning and migration ──────────────────────────────────────────────

@dataclass
class Step:
    project: str
    name: str
    actions: List[str] = field(default_factory=list)
    skipped: str = ""
    ref: str = ""
    space: str = ""
    grants: int = 0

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


async def _grants(st: Step, brain_api: Any, space: Dict[str, Any], person: str, pid: str, *, apply: bool, new_ref: bool,
                  have_ref: bool) -> None:
    """How many members OTHER than the person get (or would get) a grant on the project folder, from the Brain's reconciler. Counts only.
    A project with no folder yet is estimated from its roster; one just linked was already reconciled by the link hook, so its roster
    count is the number done. A Brain without the route, or with the storage flag off, reports 0 grants."""
    fn = getattr(brain_api, "project_storage_sync", None)
    if fn is None:
        return
    try:
        r = await fn(space.get("id") or f"personal:{person}", pid, person, dry_run=not apply)
    except ApiError:
        return
    if not isinstance(r, dict):
        return
    n = int(r.get("added") or 0) + int(r.get("changed") or 0)
    if (not have_ref and not apply) or (apply and new_ref and r.get("enabled")):
        n = int(r.get("eligible") or 0)
    if not r.get("enabled") and apply:
        n = 0
    if n > 0:
        st.grants = n
        st.actions.append("grant project members")


async def provision(client: Optional[FilesClient], person: str, project: Dict[str, Any], history_store: Any,
                    brain_api: Any, *, apply: bool, exclude: Iterable[str] = (), cap: int = 5,
                    space: Optional[Dict[str, Any]] = None) -> Step:
    """One project of one of the person's spaces (`space`: `{id, kind, name, scope_id}`; default their personal space). `apply=False`
    only describes."""
    space = space or {"id": f"personal:{person}", "kind": "personal"}
    pid, name = str(project.get("id") or ""), str(project.get("name") or "")
    st = Step(pid, name, space=str(space.get("id") or ""))
    scope = space_scope(space, person)
    sname = projects_space_name(scope)
    if not sname:
        st.skipped = "no valid scope"
        return st
    if str(project.get("status") or "active") == "archived":
        st.skipped = "archived"
        return st
    if space_excluded(space, exclude):
        st.skipped = "excluded space"
        return st
    if {str(project.get("space_id") or "").lower(), str(project.get("space") or "").lower(), str(project.get("slug") or "").lower()} & set(
            s.lower() for s in exclude):
        st.skipped = "excluded space"
        return st
    if str(space.get("kind") or "personal") != "personal" and (str(space.get("role") or "") or "owner").lower() not in ("owner", "admin"):
        st.skipped = "not a manager of the space"
        return st
    ref = _files_ref(project.get("links") or [], sname)
    st.ref = ref or ""
    hist = history_store.project_for_brain(person, pid) if history_store is not None else None
    have_kf = bool(hist) and any(
        isinstance(f, dict) and f.get("provider") == PROVIDER and str(f.get("path", "")).startswith(sname + ":")
        for f in (hist.get("knowledge_folders") or []))
    if ref and have_kf:
        await _grants(st, brain_api, space, person, pid, apply=apply, new_ref=False, have_ref=True)
        if not st.grants:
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
        await _grants(st, brain_api, space, person, pid, apply=False, new_ref=not ref, have_ref=bool(ref))
        return st
    if client is None:
        st.skipped = "Files is not configured"
        return st
    new_ref = not ref
    res = await client.ensure(scope, pid, name)
    ref = make_ref(res["space"], res["id"])
    st.ref = ref
    if not _files_ref(project.get("links") or [], sname):
        try:
            await brain_api.set_project_link(project.get("space_id") or space.get("id") or f"personal:{person}", pid, person, {"kind": "files_ref", "ref": ref})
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
    await _grants(st, brain_api, space, person, pid, apply=True, new_ref=new_ref, have_ref=True)
    return st


async def person_space_list(person: str, only: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """The spaces to walk: the personal one first, then the active work spaces the person belongs to. `only` (ids) narrows it; an id the
    person does not reach raises ValueError (nothing is invented)."""
    from . import brain
    rows = [{"id": f"personal:{person}", "kind": "personal", "name": "personal"}]
    for s in await brain.person_spaces(person):
        if (s or {}).get("id") and s["id"] != rows[0]["id"] and str(s.get("status") or "active") == "active":
            rows.append({"id": str(s["id"]), "kind": str(s.get("kind") or "work"), "name": str(s.get("name") or ""),
                         "scope_id": str(s.get("scope_id") or ""), "role": str(s.get("role") or "")})
    want = [str(x).strip() for x in only if str(x).strip()]
    if want:
        known = {r["id"].lower(): r for r in rows}
        missing = [w for w in want if w.lower() not in known]
        if missing:
            raise ValueError(f"{len(missing)} space id(s) not among the person's spaces")
        rows = [known[w.lower()] for w in dict.fromkeys(w.lower() for w in want)]
    return rows


async def migrate(person: str, *, apply: bool, exclude: Iterable[str] = (), only: Optional[str] = None,
                  spaces: Iterable[str] = ()) -> List[Step]:
    from . import brain
    from .history import service as history
    client = FilesClient() if apply else None
    out: List[Step] = []
    for sp in await person_space_list(person, spaces):
        if space_excluded(sp, exclude):
            continue                                   # an excluded space is not even read
        for p in await brain.space_projects(sp["id"], person):
            if only and only not in (p.get("id"), p.get("slug"), p.get("name")):
                continue
            out.append(await provision(client, person, p, history.store(), brain, apply=apply, exclude=exclude, space=sp))
    return out


def counts(steps: Iterable[Step]) -> Dict[str, int]:
    """Number of projects per action or skip reason: no project name, id or space name."""
    c: Dict[str, int] = {}
    for s in steps:
        for k in ([f"skip: {s.skipped}"] if s.skipped else s.actions or ["nothing to do"]):
            c[k] = c.get(k, 0) + 1
        if s.grants:
            c["members to grant (total)"] = c.get("members to grant (total)", 0) + s.grants
    return dict(sorted(c.items()))


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m assist.projects_space",
                                 description="Create the Projects folders of a person's projects in ERI Files (SPEC 1012).")
    ap.add_argument("--person", required=True, help="the person's user id (all their spaces are migrated unless --space narrows it)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true", help="print what would be done and change nothing")
    g.add_argument("--apply", action="store_true", help="do it (idempotent, safe to repeat)")
    ap.add_argument("--space", action="append", default=[], metavar="ID",
                    help="only this space id (repeatable; `personal:<person>` or a work space id). Default: every space of the person")
    ap.add_argument("--exclude-space", action="append", default=[], metavar="NAME|ID",
                    help="never provision projects of this space, matched by name, id or scope id, case-insensitive "
                         "(repeatable; also PROJECT_FILES_SPACE_EXCLUDE, comma list)")
    ap.add_argument("--counts-only", action="store_true",
                    help="print only the number of projects per action (no project or space names): the safe output to paste or log")
    ap.add_argument("--project", help="only this project (id, slug or name)")
    a = ap.parse_args(argv)
    if a.apply and not enabled():
        print("PROJECT_FILES_SPACE is off or the Files URL / token are missing: nothing done.", file=sys.stderr)
        return 2
    try:
        steps = asyncio.run(migrate(a.person.strip().lower(), apply=a.apply, exclude=excluded_spaces(a.exclude_space), only=a.project,
                                    spaces=a.space))
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    if a.counts_only:
        for k, n in counts(steps).items():
            print(f"{n:5d}  {k}")
    else:
        for s in steps:
            print(s.line())
    print(f"{len(steps)} project(s); {'applied' if a.apply else 'dry run, nothing changed'}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
