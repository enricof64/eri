# SPDX-License-Identifier: AGPL-3.0-only
"""Repository inventory: which repo of a project is the PRIMARY and which a MIRROR
(spaces design §2.4, migration step M3b, Phase 1 PR 5, SPEC §52).

Read-only until the owner confirms, row by row:

  GET  /v1/code/repo-inventory[?space_id=]          the proposal report
  POST /v1/code/repo-inventory/confirm               apply the rows the owner picked
       {"space_id"?: "...", "rows": ["<row id>", ...], "dry_run"?: false}

How a proposal is made, from the person's own forge connections (§25.13; the
tokens are read here, used only for GETs, never returned or logged):

  1. a Forgejo repo with ``mirror: true`` is a PULL MIRROR of its
     ``original_url`` (credentials stripped) → that URL is the primary;
  2. a Forgejo repo with push mirrors is the PRIMARY of the targets it pushes to;
  3. the same name on GitHub and Forgejo with no mirror relation → GitHub is
     proposed primary (owner decision 8). Same head commit of the default
     branch → «probably the same codebase»; different → the Forgejo copy is
     stale: still proposed as mirror, with the note «convert it into a pull
     mirror of the GitHub repo» (owner decision 10);
  4. a repo only on Forgejo, or only on GitHub, is primary.

Each row is about one codebase of one project and carries the exact link
changes it would make (``actions``): set a role on an existing repo link, or
add the missing primary (typically the GitHub repo a registry entry only knew
by its Forgejo mirror). A row id is a hash of that content: confirming a row
whose situation changed in the meantime is refused as ``stale``. Applying
goes through mem0-api (``/v1/internal/spaces/…/links``, as the person), so the
same membership rules and the legacy dual write apply.

Owner only (CODE_OWNERS, the owner's own clients), like the rest of ERI Code.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from .. import brain, http
from ..auth import Principal, require_principal
from ..errors import ApiError
from . import forges
from . import service as svc

log = logging.getLogger("brain-assist.code.inventory")

MAX_PAGES = 10
_USERINFO_RX = re.compile(r"^([a-z][a-z0-9+.-]*://)[^/@]*@", re.I)


# ── URLs ────────────────────────────────────────────────────────────────────

def strip_credentials(url: str) -> str:
    return _USERINFO_RX.sub(r"\1", (url or "").strip())


def repo_key(url: str) -> str:
    """`host/owner/name`, lowercase: the identity of a repo whatever the URL
    form (https / ssh scp-like, with or without `.git`, with credentials)."""
    u = strip_credentials(url)
    parsed = forges.parse_remote(u) if u else None
    if parsed:
        host, owner, name = parsed
        return f"{forges.canon_host(host)}/{owner}/{name}".lower()
    u = re.sub(r"^[a-z][a-z0-9+.-]*://", "", u.lower()).rstrip("/")
    return u[:-4] if u.endswith(".git") else u


# ── the pure proposal ───────────────────────────────────────────────────────

def _repo(provider: str, d: Dict[str, Any], web: str = "") -> Dict[str, Any]:
    url = strip_credentials(d.get("html_url") or "")
    return {"provider": provider, "url": url, "key": repo_key(url),
            "keys": {repo_key(url), repo_key(d.get("clone_url") or ""),
                     repo_key(d.get("ssh_url") or "")} - {""},
            "name": (d.get("name") or "").lower(), "full_name": d.get("full_name") or "",
            "default_branch": d.get("default_branch") or "main",
            "mirror_of": repo_key(d["original_url"]) if d.get("mirror") and d.get("original_url") else "",
            "original_url": strip_credentials(d.get("original_url") or "") if d.get("mirror") else "",
            "push_targets": [repo_key(t) for t in d.get("push_mirrors") or []],
            "archived": bool(d.get("archived")), "fork": bool(d.get("fork"))}


def build_index(github: Iterable[Dict[str, Any]], forgejo: Iterable[Dict[str, Any]]
                ) -> Dict[str, Dict[str, Any]]:
    idx: Dict[str, Dict[str, Any]] = {}
    for provider, items in (("github", github), ("forgejo", forgejo)):
        for d in items:
            r = _repo(provider, d)
            for k in r["keys"]:
                idx.setdefault(k, r)
    return idx


def _same_name(idx: Dict[str, Dict[str, Any]], r: Dict[str, Any], provider: str
               ) -> Optional[Dict[str, Any]]:
    seen = {id(x): x for x in idx.values()}
    cands = [x for x in seen.values() if x["provider"] == provider and x["name"] == r["name"]]
    return cands[0] if len(cands) == 1 else None


def heads_needed(projects: List[Dict[str, Any]], idx: Dict[str, Dict[str, Any]]
                 ) -> List[Dict[str, Any]]:
    """Repos whose default-branch head decides a same-name pair (rule 3)."""
    out: Dict[str, Dict[str, Any]] = {}
    for p in projects:
        for lk in p.get("links") or []:
            r = idx.get(repo_key(lk.get("ref") or "")) if lk.get("kind") == "repo" else None
            if not r or r["mirror_of"] or r["push_targets"]:
                continue
            other = _same_name(idx, r, "forgejo" if r["provider"] == "github" else "github")
            if other and not other["mirror_of"] and not other["push_targets"]:
                out[r["key"]], out[other["key"]] = r, other
    return list(out.values())


def _codebase(r: Dict[str, Any], idx: Dict[str, Dict[str, Any]],
              heads: Dict[str, Optional[str]]) -> Dict[str, Any]:
    """{primary: {...}, mirrors: [{..., evidence}], evidence, confidence, notes}."""
    notes: List[str] = []
    if r["provider"] == "forgejo" and r["mirror_of"]:
        prim = idx.get(r["mirror_of"])
        primary = ({"provider": prim["provider"], "url": prim["url"]} if prim else
                   {"provider": "github" if r["mirror_of"].startswith("github.com/") else "other",
                    "url": r["original_url"]})
        return {"primary": primary, "mirrors": [{"provider": "forgejo", "url": r["url"],
                                                 "evidence": "forgejo_pull_mirror"}],
                "evidence": "forgejo_pull_mirror", "confidence": "certain", "notes": notes}
    if r["provider"] == "forgejo" and r["push_targets"]:
        mirrors = []
        for t in r["push_targets"]:
            m = idx.get(t)
            mirrors.append({"provider": m["provider"] if m else "other",
                            "url": m["url"] if m else f"https://{t}", "evidence": "forgejo_push_mirror"})
        return {"primary": {"provider": "forgejo", "url": r["url"]}, "mirrors": mirrors,
                "evidence": "forgejo_push_mirror", "confidence": "certain", "notes": notes}
    if r["provider"] == "github":
        pulled = [x for x in {id(x): x for x in idx.values()}.values()
                  if x["provider"] == "forgejo" and x["mirror_of"] in (r["keys"] or {r["key"]})]
        if pulled:
            return {"primary": {"provider": "github", "url": r["url"]},
                    "mirrors": [{"provider": "forgejo", "url": x["url"], "evidence": "forgejo_pull_mirror"}
                                for x in pulled],
                    "evidence": "forgejo_pull_mirror", "confidence": "certain", "notes": notes}
    other = _same_name(idx, r, "forgejo" if r["provider"] == "github" else "github")
    if other and not other["mirror_of"] and not other["push_targets"]:
        gh, fj = (r, other) if r["provider"] == "github" else (other, r)
        h1, h2 = heads.get(gh["key"]), heads.get(fj["key"])
        if h1 and h2 and h1 == h2:
            ev, conf = "same_head", "probable"
        else:
            ev, conf = "diverged", "diverged"
            notes.append("the Forgejo copy differs from GitHub: convert it into a pull mirror of "
                         "the GitHub repository (Forgejo → repository settings → mirror)")
        return {"primary": {"provider": "github", "url": gh["url"]},
                "mirrors": [{"provider": "forgejo", "url": fj["url"], "evidence": ev}],
                "evidence": ev, "confidence": conf, "notes": notes}
    if r["archived"]:
        notes.append("archived repository")
    if r["fork"]:
        notes.append("fork")
    return {"primary": {"provider": r["provider"], "url": r["url"]}, "mirrors": [],
            "evidence": f"{r['provider']}_only", "confidence": "certain", "notes": notes}


def _actions(links: List[Dict[str, Any]], cb: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The link changes that make the project match the codebase proposal."""
    by_key = {repo_key(lk["ref"]): lk for lk in links if lk.get("kind") == "repo"}
    want = [(cb["primary"], "primary", None)] + [(m, "mirror", cb["primary"]["url"])
                                                  for m in cb["mirrors"]]
    out = []
    for repo, role, mirror_of in want:
        cur = by_key.get(repo_key(repo["url"]))
        if cur is None:
            out.append({"op": "add_link", "kind": "repo", "ref": repo["url"], "role": role,
                        "mirror_of": mirror_of, "meta": {"provider": repo["provider"]}})
        elif cur.get("role") != role or (cur.get("mirror_of") or None) != mirror_of:
            out.append({"op": "set_role", "kind": "repo", "ref": cur["ref"], "role": role,
                        "mirror_of": mirror_of,
                        "meta": dict(cur.get("meta") or {}, provider=repo["provider"])})
    return out


def row_id(project_id: str, actions: List[Dict[str, Any]], primary_url: str) -> str:
    blob = json.dumps([project_id, primary_url, actions], sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def propose(projects: List[Dict[str, Any]], idx: Dict[str, Dict[str, Any]],
            heads: Dict[str, Optional[str]]) -> Dict[str, Any]:
    """The report. Pure: no network, no store."""
    rows: List[Dict[str, Any]] = []
    attached: set = set()
    for p in projects:
        links = [lk for lk in p.get("links") or [] if lk.get("kind") == "repo"]
        done: set = set()
        for lk in links:
            k = repo_key(lk.get("ref") or "")
            r = idx.get(k)
            if r is None:
                if k not in done:
                    rows.append({"id": None, "project_id": p["id"], "project_slug": p.get("slug"),
                                 "status": "unknown", "ref": strip_credentials(lk.get("ref") or ""),
                                 "notes": ["not visible with your forge connections"], "actions": []})
                done.add(k)
                continue
            cb = _codebase(r, idx, heads)
            pk = repo_key(cb["primary"]["url"])
            if pk in done:
                continue
            done.add(pk)
            attached.update({pk} | {repo_key(m["url"]) for m in cb["mirrors"]})
            acts = _actions(p.get("links") or [], cb)
            rows.append({"id": row_id(p["id"], acts, cb["primary"]["url"]) if acts else None,
                         "project_id": p["id"], "project_slug": p.get("slug"),
                         "status": "proposal" if acts else "ok",
                         "primary": cb["primary"], "mirrors": cb["mirrors"],
                         "evidence": cb["evidence"], "confidence": cb["confidence"],
                         "notes": cb["notes"], "actions": acts})
    unattached = sorted({(r["provider"], r["url"]) for r in {id(x): x for x in idx.values()}.values()
                         if r["key"] not in attached and not r["mirror_of"]})
    return {"rows": rows,
            "unattached": [{"provider": pv, "url": u} for pv, u in unattached],
            "counts": {s: sum(1 for r in rows if r["status"] == s)
                       for s in ("proposal", "ok", "unknown")}}


# ── collecting from the forges (read-only GETs) ─────────────────────────────

def _gh_headers(token: str) -> Dict[str, str]:
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28"}


def _fj_headers(token: str) -> Dict[str, str]:
    return {"Authorization": f"token {token}", "Accept": "application/json"}


async def _get(url: str, headers: Dict[str, str], params: Optional[Dict[str, Any]] = None) -> Any:
    r = await http.client().get(url, headers=headers, params=params, timeout=20,
                                follow_redirects=False)
    if r.status_code != 200:
        raise ApiError(502, "code.inventory_forge", f"forge answered HTTP {r.status_code}")
    return r.json()


async def _github_repos(token: str, installation: bool = False) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        if installation:      # SPEC §89: a space's App installation lists its own repositories
            d = await _get(f"{forges.github_api()}/installation/repositories", _gh_headers(token),
                           {"per_page": 100, "page": page})
            d = (d or {}).get("repositories") if isinstance(d, dict) else None
        else:
            d = await _get(f"{forges.github_api()}/user/repos", _gh_headers(token),
                           {"per_page": 100, "page": page,
                            "affiliation": "owner,collaborator,organization_member"})
        if not isinstance(d, list) or not d:
            break
        out += d
        if len(d) < 100:
            break
    return out


async def _forgejo_repos(base: str, token: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        d = await _get(f"{base}/api/v1/repos/search", _fj_headers(token), {"limit": 50, "page": page})
        data = (d or {}).get("data") if isinstance(d, dict) else None
        if not data:
            break
        out += data
        if len(data) < 50:
            break
    for repo in out:
        if repo.get("mirror"):
            continue
        try:
            pm = await _get(f"{base}/api/v1/repos/{quote(repo['full_name'], safe='/')}/push_mirrors",
                            _fj_headers(token))
        except ApiError:
            pm = []
        repo["push_mirrors"] = [strip_credentials(m.get("remote_address") or "")
                                for m in pm or [] if m.get("remote_address")]
    return out


async def _head(conn: Dict[str, Any], r: Dict[str, Any]) -> Optional[str]:
    branch = quote(r["default_branch"], safe="")
    try:
        await forges.ready(conn)
        if r["provider"] == "github":
            d = await _get(f"{forges.github_api()}/repos/{r['full_name']}/branches/{branch}",
                           _gh_headers(forges.token_of(conn)))
            return ((d or {}).get("commit") or {}).get("sha")
        base = await forges.validate_base_url(conn.get("base_url") or "")
        d = await _get(f"{base}/api/v1/repos/{quote(r['full_name'], safe='/')}/branches/{branch}",
                       _fj_headers(forges.token_of(conn)))
        return ((d or {}).get("commit") or {}).get("id")
    except ApiError:
        return None


async def collect(owner: str, conns: Optional[List[Dict[str, Any]]] = None
                  ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]],
                             List[Dict[str, Any]], List[str], Dict[str, Dict[str, Any]]]:
    """(github repos, forgejo repos, connections used, errors, repo→connection).
    `conns`: the connections to use (default: the person's own)."""
    gh: List[Dict[str, Any]] = []
    fj: List[Dict[str, Any]] = []
    used, errors = [], []
    origin: Dict[str, Dict[str, Any]] = {}
    for conn in (forges.rows(owner) if conns is None else conns):
        try:
            await forges.ready(conn)
            if conn["provider"] == "github":
                items = await _github_repos(forges.token_of(conn),
                                            forges.source_of(conn).get("kind") == "app_installation")
                gh += items
            else:
                base = await forges.validate_base_url(conn.get("base_url") or "")
                items = await _forgejo_repos(base, forges.token_of(conn))
                fj += items
            for it in items:
                origin[repo_key(it.get("html_url") or "")] = conn
            used.append({"id": conn["id"], "provider": conn["provider"], "login": conn.get("login"),
                         "repos": len(items)})
        except ApiError as e:
            errors.append(f"{conn['provider']} connection {conn['id']}: {e.message}")
    return gh, fj, used, errors, origin


async def report(owner: str, space_id: str) -> Dict[str, Any]:
    projects = await brain.space_projects(space_id, owner)      # 404 for a non-member
    # SPEC §54.7: a WORK space reads its own connections (its own or linked
    # with «use the saved connection»), never the person's personal ones
    conns = None if space_id.startswith("personal:") else forges.space_rows(space_id)
    gh, fj, used, errors, origin = await collect(owner, conns)
    idx = build_index(gh, fj)
    heads: Dict[str, Optional[str]] = {}
    for r in heads_needed(projects, idx):
        conn = origin.get(r["key"])
        heads[r["key"]] = await _head(conn, r) if conn else None
    out = propose(projects, idx, heads)
    out.update(space_id=space_id, connections=used, errors=errors)
    return out


# ── API ─────────────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/code")


def _space(p: Principal, space_id: str) -> str:
    return (space_id or "").strip() or f"personal:{p.user_id}"


@router.get("/repo-inventory")
async def get_inventory(space_id: str = "", p: Principal = Depends(require_principal)):
    """The proposal report. Read-only: forges are only asked GETs, nothing is written."""
    svc.require_owner(p)
    return await report(p.user_id, _space(p, space_id))


class ConfirmIn(BaseModel):
    space_id: str = Field("", max_length=64)
    rows: List[str] = Field(min_length=1, max_length=200)
    dry_run: bool = False


@router.post("/repo-inventory/confirm")
async def confirm_inventory(req: ConfirmIn, p: Principal = Depends(require_principal)):
    """Apply ONLY the rows the owner picked, each exactly as it was proposed.

    The report is recomputed first: a row id that is no longer proposed
    (something changed on a forge or in the project) is returned as `stale`
    and nothing of it is written."""
    svc.require_owner(p)
    space_id = _space(p, req.space_id)
    rep = await report(p.user_id, space_id)
    by_id = {r["id"]: r for r in rep["rows"] if r.get("id")}
    applied, stale = [], []
    for rid in dict.fromkeys(req.rows):
        row = by_id.get(rid)
        if row is None:
            stale.append(rid)
            continue
        if not req.dry_run:
            for a in row["actions"]:
                await brain.set_project_link(space_id, row["project_id"], p.user_id, {
                    "kind": "repo", "ref": a["ref"], "role": a["role"],
                    "mirror_of": a["mirror_of"], "meta": a["meta"]})
        applied.append({"id": rid, "project_slug": row["project_slug"], "actions": row["actions"]})
    log.info("code: repo inventory %s for %s: %d row(s) %s, %d stale", space_id, p.user_id,
             len(applied), "checked" if req.dry_run else "applied", len(stale))
    return {"space_id": space_id, "dry_run": req.dry_run, "applied": applied, "stale": stale}

