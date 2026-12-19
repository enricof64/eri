# SPDX-License-Identifier: MPL-2.0
"""`github_repo`: read a whole repository without guessing paths (SPEC §110).

One read-only tool for GitHub (and the Forgejo/Gitea hosts of a forge
connection saved in ERI Code): the file tree in one call, files in batches,
text search, README, issues and pull requests. The token is resolved server
side (the person's «Connetti GitHub», their saved connection, or the work
space's installation/connection) and never reaches the model, the result or
the logs; without one the public API is used. What the forge returns is
external text: wrapped as untrusted by the orchestrator (`untrusted`).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, unquote, urlsplit

import httpx

from ..tool_core import REGISTRY, ServerTool, ToolContext, register, report

log = logging.getLogger("brain-assist.github_repo")

NAME = "github_repo"
ACTIONS = ("tree", "read", "search", "readme", "issues", "pulls")
HTTP_TIMEOUT = 12.0
FILE_CAP = 10_000          # chars shown per file (read)
TOTAL_CAP = 24_000         # chars shown per read call
MAX_PATHS = 10
MAX_FILE_BYTES = 200_000   # larger files are skipped by read
TREE_LINES = 800
SEARCH_FILES = 150         # text-search fallback: files fetched at most
SEARCH_BYTES = 1_500_000   # ... and bytes
SEARCH_FILE_BYTES = 100_000
SEARCH_HITS = 40
LIST_LIMIT = 20
BODY_SHOWN = 3000
COMMENTS_SHOWN = 10
RAW_GITHUB = "https://raw.githubusercontent.com"
BINARY_EXT = frozenset(
    "png jpg jpeg gif ico webp bmp pdf zip gz tgz bz2 xz 7z jar war so dll dylib exe bin class o a "
    "woff woff2 ttf otf eot mp3 mp4 wav ogg mov avi webm psd sqlite db pyc".split())


@dataclass
class Target:
    host: str              # "github.com" or a Forgejo host (lowercase netloc)
    owner: str
    name: str
    ref: str = ""          # branch/tag/sha, "" = default branch
    path: str = ""         # subpath, "" = root
    number: int = 0        # from an /issues/N or /pull/N URL


@dataclass
class Forge:
    kind: str              # "github" | "forgejo"
    api: str               # API base, no trailing slash
    token: str = ""        # "" = unauthenticated
    auth: str = "public"   # user | installation | connection | public
    remaining: str = ""    # last X-RateLimit-* seen
    limit: str = ""
    reset: str = ""


class RepoError(Exception):
    def __init__(self, code: str, msg: str):
        super().__init__(msg)
        self.code, self.msg = code, msg


# ── repo / URL parsing ───────────────────────────────────────────────────────

def _ok(owner: str, name: str) -> bool:
    from ..code import forges
    return bool(forges.NAME_RX.match(owner) and forges.NAME_RX.match(name))


def _num(v: str) -> int:
    return int(v) if v.isdigit() else 0


def parse_repo(value: Any) -> Optional[Target]:
    """`owner/name`, `git@host:owner/name.git` or a repository URL (github.com
    tree/blob/commit/issues/pull, raw.githubusercontent.com, api.github.com,
    Forgejo/Gitea src/branch|tag|commit) -> Target; None when unusable. A ref
    with "/" is ambiguous in a URL: its first segment is taken as the ref."""
    v = str(value or "").strip()
    m = re.match(r"^git@([^:/]+):([^/]+)/([^/]+?)(?:\.git)?/?$", v)
    if m:
        host = m.group(1).lower()
        host = "github.com" if host in ("github.com", "www.github.com") else host
        return Target(host, m.group(2), m.group(3)) if _ok(m.group(2), m.group(3)) else None
    if "://" not in v:
        parts = v.strip("/").split("/")
        if len(parts) != 2:
            return None
        o, n = parts[0], parts[1].removesuffix(".git")
        return Target("github.com", o, n) if _ok(o, n) else None
    u = urlsplit(v)
    if u.scheme not in ("http", "https"):
        return None
    host = (u.netloc or "").lower()
    seg = [unquote(s) for s in u.path.split("/") if s]
    if host == "raw.githubusercontent.com":
        if len(seg) < 3 or not _ok(seg[0], seg[1]):
            return None
        return Target("github.com", seg[0], seg[1], seg[2], "/".join(seg[3:]))
    if host == "api.github.com":
        if len(seg) < 3 or seg[0] != "repos" or not _ok(seg[1], seg[2]):
            return None
        path = "/".join(seg[4:]) if len(seg) > 4 and seg[3] == "contents" else ""
        return Target("github.com", seg[1], seg[2], path=path)
    if host in ("github.com", "www.github.com"):
        host = "github.com"
    if len(seg) < 2:
        return None
    o, n = seg[0], seg[1].removesuffix(".git")
    if not _ok(o, n):
        return None
    t = Target(host, o, n)
    rest = seg[2:]
    if len(rest) >= 2 and rest[0] in ("tree", "blob", "commit"):
        t.ref, t.path = rest[1], "/".join(rest[2:])
    elif len(rest) >= 3 and rest[0] == "src" and rest[1] in ("branch", "tag", "commit"):
        t.ref, t.path = rest[2], "/".join(rest[3:])
    elif len(rest) >= 2 and rest[0] in ("issues", "pull", "pulls"):
        t.number = _num(rest[1])
    return t


# ── auth resolution (server side, the token never leaves this module) ───────

def _space_own_rows(space_id: str) -> List[Dict[str, Any]]:
    """A work space's OWN connections only (SPEC §133): a connection a member
    linked from their personal ones (§54.7) carries that person's token, which
    can read their private personal repositories — never through a work chat."""
    from ..code import forges
    return [r for r in forges.space_rows(space_id) if not r.get("linked_from")]


async def _github_token(p: Any) -> Tuple[str, str]:
    from ..code import forges, github_app, github_users
    sp = getattr(p, "space", None)
    if sp is not None:
        # a work space: its installation, else its own connection; a member's
        # personal GitHub never feeds a work-space conversation
        for iid in sorted(github_users.space_installations(sp.id)):
            return await github_app.installation_token(iid), "installation"
        rows = _space_own_rows(sp.id)
    else:
        got = await github_users.user_token(p.user_id)
        if got is not None:
            return got[0], "user"
        rows = forges.rows(p.user_id)
    for r in rows:
        if r.get("provider") == "github":
            await forges.ready(r)
            return forges.token_of(r), "connection"
    return "", "public"


async def resolve(ctx: ToolContext, host: str) -> Optional[Forge]:
    """The forge to read `host` through, with the caller's token when there is
    one. None = a host that is neither GitHub nor a connected Forgejo."""
    from .. import authz
    from ..code import forges
    p = ctx.principal
    person = (p is not None and not getattr(p, "unrestricted", False)
              and not getattr(p, "speaker", "") and not authz.is_service(p))
    sp = getattr(p, "space", None)
    if host in ("github.com", (urlsplit(forges.github_web()).netloc or "").lower()):
        f = Forge("github", forges.github_api())
        if person:
            try:
                tok, how = await _github_token(p)
                if tok:
                    f.token, f.auth = tok, how
            except Exception as e:  # noqa: BLE001 - no token = the public API, never a broken turn
                log.warning("github_repo: token not resolved (%s), public API", type(e).__name__)
        return f
    try:
        rows = _space_own_rows(sp.id) if sp is not None else (forges.rows(p.user_id) if person else [])
    except Exception as e:  # noqa: BLE001
        log.warning("github_repo: connections not readable (%s)", type(e).__name__)
        return None
    for r in rows:
        if r.get("provider") != "forgejo" or not r.get("base_url"):
            continue
        hosts = {(urlsplit(forges.web_url(r)).netloc or "").lower(),
                 (urlsplit(r["base_url"]).netloc or "").lower()}
        if host not in hosts:
            continue
        f = Forge("forgejo", str(r["base_url"]).rstrip("/") + "/api/v1")
        try:
            await forges.ready(r)
            f.token, f.auth = forges.token_of(r), "connection"
        except Exception as e:  # noqa: BLE001
            log.warning("github_repo: forgejo token not resolved (%s)", type(e).__name__)
        return f
    return None


# ── HTTP ─────────────────────────────────────────────────────────────────────

def _headers(f: Forge, accept: str = "") -> Dict[str, str]:
    h = {"Accept": accept or ("application/vnd.github+json" if f.kind == "github" else "application/json")}
    if f.kind == "github":
        h["X-GitHub-Api-Version"] = "2022-11-28"
    if f.token:
        h["Authorization"] = (f"Bearer {f.token}" if f.kind == "github" else f"token {f.token}")
    return h


def _note_rate(f: Forge, r: httpx.Response) -> None:
    for attr, key in (("remaining", "x-ratelimit-remaining"), ("limit", "x-ratelimit-limit"),
                      ("reset", "x-ratelimit-reset")):
        if r.headers.get(key):
            setattr(f, attr, r.headers[key])


def _rate_text(f: Forge) -> str:
    out = ""
    if f.remaining:
        out = f" (API quota left: {f.remaining}/{f.limit or '?'}"
        try:
            out += ", resets " + time.strftime("%H:%M UTC", time.gmtime(float(f.reset)))
        except (TypeError, ValueError):
            pass
        out += ")"
    if f.kind == "github" and not f.token:
        out += "; connect GitHub in Settings to raise the limit"
    return out


def _check(f: Forge, r: httpx.Response, what: str) -> None:
    _note_rate(f, r)
    s = r.status_code
    if s < 400:
        return
    if s == 429 or (s == 403 and f.remaining == "0"):
        raise RepoError("rate_limited", "rate limit reached" + _rate_text(f))
    if s == 401:
        raise RepoError("auth", "the forge refused the saved token: reconnect it in Settings")
    if s in (403, 404):
        raise RepoError("not_found", f"{what} not found (a private repository needs a GitHub connection)")
    raise RepoError("upstream", f"HTTP {s} for {what}" + _rate_text(f))


async def _json(f: Forge, path: str, params: Optional[Dict[str, Any]] = None, what: str = "",
                accept: str = "") -> Any:
    from .. import http
    try:
        r = await http.client().get(f.api + path, params=params, headers=_headers(f, accept),
                                    timeout=HTTP_TIMEOUT, follow_redirects=False)
    except httpx.HTTPError as e:
        raise RepoError("unreachable", f"forge unreachable ({type(e).__name__})")
    _check(f, r, what or path)
    try:
        return r.json()
    except ValueError:
        raise RepoError("upstream", "the forge answer was not JSON")


async def _raw(f: Forge, url: str, params: Dict[str, Any], max_bytes: int, what: str
               ) -> Tuple[Optional[bytes], int]:
    """Bytes at `url`, or (None, size) when larger than `max_bytes`
    (size -1 = unknown). Stops reading as soon as the budget is passed."""
    from .. import http
    accept = "application/vnd.github.raw+json" if f.kind == "github" else "*/*"
    try:
        async with http.client().stream("GET", url, params=params, headers=_headers(f, accept),
                                        timeout=HTTP_TIMEOUT, follow_redirects=False) as r:
            _check(f, r, what)
            try:
                size = int(r.headers.get("content-length") or -1)
            except ValueError:
                size = -1
            if size > max_bytes:
                return None, size
            buf = bytearray()
            async for chunk in r.aiter_bytes():
                buf += chunk
                if len(buf) > max_bytes:
                    return None, -1
            return bytes(buf), len(buf)
    except httpx.HTTPError as e:
        raise RepoError("unreachable", f"forge unreachable ({type(e).__name__})")


def _repo_path(t: Target) -> str:
    return f"/repos/{quote(t.owner)}/{quote(t.name)}"


async def _file(f: Forge, t: Target, ref: str, path: str, max_bytes: int) -> Tuple[Optional[bytes], int]:
    from ..code import forges
    qp = quote(path.strip("/"))
    if f.kind == "forgejo":
        return await _raw(f, f"{f.api}{_repo_path(t)}/raw/{qp}", {"ref": ref}, max_bytes, path)
    if not f.token and forges.github_api() == "https://api.github.com":
        # public repository, no token: raw.githubusercontent.com costs no API quota
        url = f"{RAW_GITHUB}/{quote(t.owner)}/{quote(t.name)}/{quote(ref)}/{qp}"
        return await _raw(f, url, {}, max_bytes, path)
    return await _raw(f, f"{f.api}{_repo_path(t)}/contents/{qp}", {"ref": ref}, max_bytes, path)


def _binary(path: str, data: bytes = b"") -> bool:
    ext = path.rsplit(".", 1)[-1].lower() if "." in path.rsplit("/", 1)[-1] else ""
    return ext in BINARY_EXT or b"\0" in data[:8000]


def _size(n: Any) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "?"
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / 1048576:.1f} MB"


async def _info(f: Forge, t: Target) -> Dict[str, Any]:
    return await _json(f, _repo_path(t), what=f"{t.owner}/{t.name}") or {}


async def _ref(f: Forge, t: Target) -> str:
    return t.ref or str((await _info(f, t)).get("default_branch") or "main")


def _in(path: str, prefix: str) -> bool:
    return not prefix or path == prefix or path.startswith(prefix + "/")


async def _listing(f: Forge, t: Target, ref: str, prefix: str) -> Tuple[List[Dict[str, Any]], int, bool]:
    """(blobs under prefix, number of folders, truncated) from the git trees API."""
    params = {"recursive": "1"} if f.kind == "github" else {"recursive": "true", "per_page": 10000}
    d = await _json(f, f"{_repo_path(t)}/git/trees/{quote(ref)}", params, what=f"{t.owner}/{t.name}@{ref}") or {}
    items, base = d.get("tree") or [], ""
    if d.get("truncated") and prefix and f.kind == "github":
        # a huge repository: list only the folder (tree-ish "<ref>:<folder>")
        sub = await _json(f, f"{_repo_path(t)}/git/trees/{quote(ref + ':' + prefix, safe='/')}", params,
                          what=f"{prefix} in {t.owner}/{t.name}@{ref}") or {}
        items, base, d = sub.get("tree") or [], prefix + "/", sub
    items = [dict(i, path=base + str(i.get("path") or "")) for i in items]
    blobs = [i for i in items if i.get("type") == "blob" and _in(i["path"], prefix)]
    dirs = sum(1 for i in items if i.get("type") == "tree" and _in(i["path"], prefix) and i["path"] != prefix)
    return blobs, dirs, bool(d.get("truncated"))


# ── actions ──────────────────────────────────────────────────────────────────

async def _tree(f: Forge, t: Target, args: Dict[str, Any]) -> str:
    prefix = str(args.get("path") or t.path or "").strip("/")
    ref = await _ref(f, t)
    blobs, dirs, cut = await _listing(f, t, ref, prefix)
    report(results=len(blobs))
    if not blobs:
        return f"No files{' under ' + prefix if prefix else ''} in {t.owner}/{t.name}@{ref}."
    hdr = (f"{t.owner}/{t.name}@{ref} · {len(blobs)} files, {dirs} folders"
           + (f" in {prefix}/" if prefix else "")
           + (" · the forge truncated this listing: pass path to list a subfolder" if cut else ""))
    lines = [hdr] + [f"{b['path']} ({_size(b.get('size'))})" for b in blobs[:TREE_LINES]]
    if len(blobs) > TREE_LINES:
        lines.append(f"… +{len(blobs) - TREE_LINES} more files: pass path to narrow")
    return "\n".join(lines)


async def _read(f: Forge, t: Target, args: Dict[str, Any]) -> str:
    raw = args.get("paths")
    paths = raw if isinstance(raw, list) else []
    if not paths:
        one = args.get("path") or t.path
        paths = [one] if one else []
    paths = list(dict.fromkeys(str(p).strip().strip("/") for p in paths if str(p or "").strip().strip("/")))
    if not paths:
        return "github_repo: read needs paths (use action tree first)."
    extra = len(paths) > MAX_PATHS
    paths = paths[:MAX_PATHS]
    ref = await _ref(f, t)
    sem = asyncio.Semaphore(5)

    async def one(p: str) -> Any:
        if _binary(p):
            return "binary"
        async with sem:
            try:
                return await _file(f, t, ref, p, MAX_FILE_BYTES)
            except RepoError as e:
                if e.code != "not_found":
                    raise
                return "not_found"

    got = await asyncio.gather(*(one(p) for p in paths))
    out, left, n = [f"{t.owner}/{t.name}@{ref}"], TOTAL_CAP, 0
    for p, g in zip(paths, got):
        if g == "not_found":
            out.append(f"=== {p}: not found (check the path with action tree) ===")
        elif g == "binary" or (g[0] is not None and _binary(p, g[0])):
            out.append(f"=== {p}: skipped, binary file ===")
        elif g[0] is None:
            out.append(f"=== {p}: skipped, larger than {MAX_FILE_BYTES // 1000} KB ===")
        elif left <= 0:
            out.append(f"=== {p}: not shown, total limit reached: read it in another call ===")
        else:
            text = g[0].decode("utf-8", errors="replace")
            cap = min(FILE_CAP, left)
            shown = text[:cap] + (f"\n… truncated at {cap} of {len(text)} chars" if len(text) > cap else "")
            left -= min(len(text), cap)
            n += 1
            out.append(f"=== {p} ({_size(g[1])}) ===\n{shown}")
    if extra:
        out.append(f"(only the first {MAX_PATHS} paths per call: ask again for the rest)")
    report(results=n)
    return "\n".join(out)


async def _code_search(f: Forge, t: Target, query: str) -> str:
    d = await _json(f, "/search/code", {"q": f"{query} repo:{t.owner}/{t.name}", "per_page": 20},
                    what="code search", accept="application/vnd.github.text-match+json") or {}
    items = d.get("items") or []
    report(results=len(items))
    lines = [f"{t.owner}/{t.name}: {d.get('total_count', len(items))} files match «{query}» "
             "(GitHub code search, default branch)"]
    for i in items:
        frag = " ".join(str(((i.get("text_matches") or [{}])[0]).get("fragment") or "").split())[:200]
        lines.append(f"{i.get('path')}: {frag}" if frag else str(i.get("path")))
    return "\n".join(lines)


async def _grep(f: Forge, t: Target, query: str, prefix: str) -> str:
    ref = await _ref(f, t)
    blobs, _, _ = await _listing(f, t, ref, prefix)
    cands = [b for b in blobs if not _binary(b["path"]) and int(b.get("size") or 0) <= SEARCH_FILE_BYTES]
    chosen, budget = [], 0
    for b in cands:
        if len(chosen) >= SEARCH_FILES or budget + int(b.get("size") or 0) > SEARCH_BYTES:
            break
        chosen.append(b)
        budget += int(b.get("size") or 0)
    sem, q = asyncio.Semaphore(8), query.lower()

    async def one(b: Dict[str, Any]) -> List[str]:
        async with sem:
            try:
                data, _ = await _file(f, t, ref, b["path"], SEARCH_FILE_BYTES)
            except RepoError as e:
                if e.code in ("rate_limited", "auth"):
                    raise
                return []
        if data is None or _binary(b["path"], data):
            return []
        hits = []
        for no, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
            if q in line.lower():
                hits.append(f"{b['path']}:{no}: {line.strip()[:200]}")
                if len(hits) >= 5:
                    break
        return hits

    hits = [h for hs in await asyncio.gather(*(one(b) for b in chosen)) for h in hs][:SEARCH_HITS]
    report(results=len(hits))
    rest = "; the rest was over budget: narrow with path" if len(chosen) < len(cands) else ""
    return "\n".join([f"{t.owner}/{t.name}@{ref}: {len(hits)} hits for «{query}» (text search over "
                      f"{len(chosen)} of {len(cands)} text files, {_size(budget)}{rest})"] + hits)


async def _search(f: Forge, t: Target, args: Dict[str, Any]) -> str:
    query = " ".join(str(args.get("query") or "").split())[:200]
    if not query:
        return "github_repo: search needs query."
    prefix = str(args.get("path") or t.path or "").strip("/")
    if f.kind == "github" and f.token and not prefix and not t.ref:
        try:
            return await _code_search(f, t, query)
        except RepoError as e:
            if e.code in ("rate_limited", "auth", "unreachable"):
                raise
    return await _grep(f, t, query, prefix)


async def _readme(f: Forge, t: Target, args: Dict[str, Any]) -> str:
    i = await _info(f, t)
    ref = t.ref or str(i.get("default_branch") or "main")
    lic = (i.get("license") or {}).get("spdx_id") or ""
    parts = [str(i.get("full_name") or f"{t.owner}/{t.name}"), str(i.get("description") or "").strip()[:300],
             f"default branch {i.get('default_branch') or '?'}",
             f"★{i.get('stargazers_count', i.get('stars_count', 0))}", str(i.get("language") or ""),
             f"license {lic}" if lic else "", f"updated {str(i.get('pushed_at') or i.get('updated_at') or '')[:10]}",
             "archived" if i.get("archived") else "", "private" if i.get("private") else ""]
    head = " · ".join(x for x in parts if x)
    sub = str(args.get("path") or t.path or "").strip("/")
    data = None
    if f.kind == "github":
        url = f"{f.api}{_repo_path(t)}/readme" + (f"/{quote(sub)}" if sub else "")
        try:
            data, _ = await _raw(f, url, {"ref": ref}, MAX_FILE_BYTES, "README")
        except RepoError as e:
            if e.code != "not_found":
                raise
    else:
        for nm in ("README.md", "README", "README.rst", "README.txt", "readme.md"):
            try:
                data, _ = await _file(f, t, ref, f"{sub}/{nm}" if sub else nm, MAX_FILE_BYTES)
                break
            except RepoError as e:
                if e.code != "not_found":
                    raise
    report(results=1)
    if not data:
        return head + "\n(no README)"
    text = data.decode("utf-8", errors="replace")
    return f"{head}\n\n{text[:FILE_CAP]}" + (f"\n… truncated at {FILE_CAP} of {len(text)} chars"
                                              if len(text) > FILE_CAP else "")


def _line(i: Dict[str, Any]) -> str:
    labels = ", ".join(str((lb or {}).get("name") or "") for lb in i.get("labels") or [])[:120]
    return (f"#{i.get('number')} {str(i.get('title') or '')[:150]} — {i.get('state')}"
            f"{' · draft' if i.get('draft') else ''} · @{(i.get('user') or {}).get('login') or '?'}"
            f" · updated {str(i.get('updated_at') or '')[:10]}" + (f" · labels: {labels}" if labels else ""))


async def _items(f: Forge, t: Target, args: Dict[str, Any], kind: str) -> str:
    try:
        num = int(args.get("number") or t.number or 0)
    except (TypeError, ValueError):
        num = 0
    base = _repo_path(t)
    if num > 0:
        i = await _json(f, f"{base}/issues/{num}", what=f"#{num} in {t.owner}/{t.name}") or {}
        out = [_line(i), str(i.get("html_url") or "")]
        if kind == "pulls" or "pull_request" in i:
            pr = await _json(f, f"{base}/pulls/{num}", what=f"PR #{num}") or {}
            out.append(f"PR: {'merged' if pr.get('merged') else pr.get('state')} · "
                       f"{(pr.get('head') or {}).get('ref') or '?'} → {(pr.get('base') or {}).get('ref') or '?'}"
                       f" · +{pr.get('additions', 0)} −{pr.get('deletions', 0)} in {pr.get('changed_files', 0)} files")
        body = str(i.get("body") or "").strip()
        if body:
            out.append("\n" + body[:BODY_SHOWN] + ("…" if len(body) > BODY_SHOWN else ""))
        total = int(i.get("comments") or 0)
        if total:
            # the LAST comments: the last page (and the one before when it is short)
            per, key = (100, "per_page") if f.kind == "github" else (50, "limit")
            last = max(1, (total - 1) // per + 1)
            cs: List[Any] = []
            for page in ([last - 1] if last > 1 and total % per and total % per < COMMENTS_SHOWN else []) + [last]:
                got = await _json(f, f"{base}/issues/{num}/comments", {key: per, "page": page}, what="comments")
                cs += got if isinstance(got, list) else []
            cs = cs[-COMMENTS_SHOWN:]
            out.append(f"\nComments (last {len(cs)} of {total}):")
            out += [f"- @{(c.get('user') or {}).get('login') or '?'} {str(c.get('created_at') or '')[:10]}: "
                    f"{' '.join(str(c.get('body') or '').split())[:500]}" for c in cs]
        report(results=1)
        return "\n".join(out)
    state = str(args.get("state") or "open").lower()
    state = state if state in ("open", "closed", "all") else "open"
    if f.kind == "github":
        params: Dict[str, Any] = {"state": state, "sort": "updated", "direction": "desc",
                                  "per_page": LIST_LIMIT * 2 if kind == "issues" else LIST_LIMIT}
    else:
        params = {"state": state, "limit": LIST_LIMIT, **({"type": "issues"} if kind == "issues" else {})}
    d = await _json(f, f"{base}/{kind}", params, what=f"{kind} of {t.owner}/{t.name}")
    items = [i for i in (d if isinstance(d, list) else [])
             if kind == "pulls" or "pull_request" not in i][:LIST_LIMIT]
    report(results=len(items))
    if not items:
        return f"No {kind} in {t.owner}/{t.name} ({state})."
    return f"{t.owner}/{t.name} {kind} ({state}):\n" + "\n".join(_line(i) for i in items)


async def _github_repo(ctx: ToolContext, args: Dict[str, Any]) -> str:
    action = str(args.get("action") or "").strip().lower()
    if action not in ACTIONS:
        return "github_repo: action must be one of " + ", ".join(ACTIONS) + "."
    t = parse_repo(args.get("repo"))
    if t is None:
        return "github_repo: repo must be owner/name or a repository URL (github.com or a connected Forgejo)."
    if str(args.get("ref") or "").strip():
        t = replace(t, ref=str(args["ref"]).strip())
    f = await resolve(ctx, t.host)
    if f is None:
        return f"github_repo: {t.host} is neither github.com nor a Forgejo/Gitea connected in ERI Code."
    report(source=f"github_repo:{f.kind}:{f.auth}")
    try:
        if action == "tree":
            return await _tree(f, t, args)
        if action == "read":
            return await _read(f, t, args)
        if action == "search":
            return await _search(f, t, args)
        if action == "readme":
            return await _readme(f, t, args)
        return await _items(f, t, args, action)
    except RepoError as e:
        report(err=e.code)
        return f"github_repo: {e.msg}"


TOOL = ServerTool(
    name=NAME,
    description=("Read a GitHub repository (or a Forgejo/Gitea one connected in ERI Code) without guessing "
                 "paths. Use it for ANY question about a repository and prefer it to read_url for github.com, "
                 "raw.githubusercontent.com and api.github.com links. Start with action=tree (every file "
                 "with its size in one call), then action=read with up to 10 paths per call; search finds "
                 "text in the code; readme gives the summary and README; issues/pulls list them, or open "
                 "one with number. repo: owner/name or any repository URL (branch, tag, commit or folder "
                 "in the URL are understood). Private repositories need the person's GitHub connection. "
                 "For a whole-repository analysis or for changes, offer to hand the work to ERI Code."),
    parameters={"type": "object", "required": ["action", "repo"], "properties": {
        "action": {"type": "string", "enum": list(ACTIONS)},
        "repo": {"type": "string", "description": "owner/name or a repository URL"},
        "ref": {"type": "string", "description": "branch, tag or commit (default: the default branch)"},
        "path": {"type": "string", "description": "tree/search: folder prefix; read: one file"},
        "paths": {"type": "array", "items": {"type": "string"}, "description": "read: up to 10 file paths"},
        "query": {"type": "string", "description": "search: text to find"},
        "number": {"type": "integer", "description": "issues/pulls: open this one"},
        "state": {"type": "string", "enum": ["open", "closed", "all"],
                  "description": "issues/pulls list, default open"}}},
    handler=_github_repo, timeout_s=45.0, source="github_repo", untrusted="GitHub", max_chars=26000,
    ability="reading GitHub/Forgejo repositories", idempotency="natural")


def install() -> bool:
    """Registered unless `GITHUB_REPO_TOOL` is 0/false/off/no. Idempotent; called at import."""
    on = (os.getenv("GITHUB_REPO_TOOL") or "1").strip().lower() not in ("0", "false", "off", "no")
    if on:
        register(TOOL)
    else:
        REGISTRY.pop(NAME, None)
    return on


install()
