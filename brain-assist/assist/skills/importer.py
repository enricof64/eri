# SPDX-License-Identifier: AGPL-3.0-only
"""Import a skill from the internet (SPEC §42.7): a GitHub repository or
folder, or a raw `SKILL.md`.

- Fetched by the server through the same SSRF guard as `read_url`
  (`tools.web.fetch`: public addresses only, every redirect re-vetted, one
  deadline), then cut at `SKILLS_IMPORT_MAX_BYTES`.
- The `SKILL.md` text (and, for GitHub, the repository's LICENSE file to
  record the licence) is downloaded; for a skill in a GitHub folder, also the
  text files next to it (SPEC §184: references, schemas, scripts — as DATA,
  within `files.limits()`, binaries and symlinks skipped). Nothing is ever
  run; `allowed-tools` in the front matter is ignored (a skill grants nothing).
- Nothing is stored by `preview`: the person reads the text first; `import`
  stores exactly the text they reviewed (same sha256) or refuses.
"""
from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx

from ..errors import ApiError
from . import files as _files
from . import infer_target, limits, parse_skill_md, sha256, slug

_GH = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?"
                 r"(?:/(tree|blob)/([^/]+)((?:/[^?#]*)?))?/?$")
_RAW = re.compile(r"^https://raw\.githubusercontent\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/([^/]+)(/[^?#]*)$")
RAW = "https://raw.githubusercontent.com"
LICENCE_FILES = ("LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING")
LICENCE_CHARS = 80


def max_bytes() -> int:
    try:
        return max(1024, int(os.getenv("SKILLS_IMPORT_MAX_BYTES") or 131072))
    except ValueError:
        return 131072


@dataclass
class Plan:
    candidates: List[str]          # raw URLs to try for SKILL.md, in order
    licences: List[str]            # raw URLs of the repository's licence file
    ref: str = ""


def plan(url: str) -> Plan:
    """Where to look for the SKILL.md (and the licence) of `url`."""
    u = (url or "").strip()
    if not u.lower().startswith("https://"):
        raise ApiError(422, "skills.import_url", "use an https:// URL")
    m = _GH.match(u)
    if m:
        owner, repo, kind, ref, path = m.group(1), m.group(2), m.group(3), m.group(4), (m.group(5) or "")
        ref = ref or "HEAD"
        base = f"{RAW}/{owner}/{repo}/{ref}"
        path = path.strip("/")
        lic = [f"{base}/{f}" for f in LICENCE_FILES]
        if kind == "blob":
            return Plan([f"{base}/{path}"], lic, ref)
        if path:
            return Plan([f"{base}/{path}/SKILL.md"], lic, ref)
        return Plan([f"{base}/SKILL.md", f"{base}/skills/{repo}/SKILL.md"], lic, ref)
    m = _RAW.match(u)
    if m:
        base = f"{RAW}/{m.group(1)}/{m.group(2)}/{m.group(3)}"
        return Plan([u], [f"{base}/{f}" for f in LICENCE_FILES], m.group(3))
    return Plan([u], [], "")


GITHUB_HOSTS = ("raw.githubusercontent.com", "api.github.com")


def github_auth(url: str) -> Dict[str, str]:
    """`SKILLS_GITHUB_TOKEN` as a header, for GitHub's own hosts only (a
    private hub, the API rate limit). Never logged, never in an error text;
    `web.fetch` drops it on a redirect to another host."""
    tok = (os.getenv("SKILLS_GITHUB_TOKEN") or "").strip()
    host = (urlsplit(url).hostname or "").lower()
    return {"Authorization": f"Bearer {tok}"} if tok and host in GITHUB_HOSTS else {}


async def _raw_bytes(url: str) -> Optional[bytes]:
    """The bytes at `url` (a bundled file: any text type, own size limit);
    None for a 404; ApiError for anything refused."""
    from ..tools import web
    try:
        auth = github_auth(url)
        f = await (web.fetch(url, headers=auth) if auth else web.fetch(url))
    except ValueError as e:
        raise ApiError(422, "skills.import_blocked", str(e)) from None
    except httpx.HTTPError as e:
        raise ApiError(502, "skills.import_fetch", f"cannot fetch {urlsplit(url).hostname}: "
                       f"{type(e).__name__}") from None
    if f.status == 404:
        return None
    if f.status >= 400:
        raise ApiError(502, "skills.import_fetch", f"{urlsplit(url).hostname} answered HTTP {f.status}")
    return f.body


async def _get(url: str, limit: Optional[int] = None) -> Optional[str]:
    """The text at `url`; None for a 404; ApiError for anything refused. `limit`: the size cap
    (default `max_bytes()`, a SKILL.md; the hub index passes its own)."""
    from ..tools import web
    try:
        auth = github_auth(url)
        f = await (web.fetch(url, headers=auth) if auth else web.fetch(url))
    except ValueError as e:                      # the SSRF guard
        raise ApiError(422, "skills.import_blocked", str(e)) from None
    except httpx.HTTPError as e:
        raise ApiError(502, "skills.import_fetch", f"cannot fetch {urlsplit(url).hostname}: "
                       f"{type(e).__name__}") from None
    if f.status == 404:
        return None
    if f.status >= 400:
        raise ApiError(502, "skills.import_fetch", f"{urlsplit(url).hostname} answered HTTP {f.status}")
    cap = limit or max_bytes()
    if len(f.body) >= cap:
        raise ApiError(413, "skills.import_too_large", f"the file is larger than {cap} bytes")
    try:
        text = f.body.decode("utf-8")
    except UnicodeDecodeError:
        raise ApiError(422, "skills.import_not_text", "the file is not UTF-8 text") from None
    if "html" in (f.ctype or "").lower() or text.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
        raise ApiError(422, "skills.import_not_markdown",
                       "that is a web page, not a SKILL.md (use the repository or the raw file URL)")
    return text


def _licence_line(text: str) -> str:
    for line in (text or "").splitlines():
        s = " ".join(line.split()).strip("#* ")
        if s:
            return s[:LICENCE_CHARS]
    return ""


_RAW_SKILL = re.compile(r"^https://raw\.githubusercontent\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/([^/]+)/"
                        r"((?:[^?#]*/)?)SKILL\.md$", re.I)


async def _discover_one(url: str) -> Optional[str]:
    """A GitHub repository or folder without a SKILL.md where `plan` looks:
    the raw URL of its ONE skill (e.g. `skills/<name>/SKILL.md`), found with
    the tree listing; None when there is none; 422 when there are several
    (that is a collection, §42.8)."""
    from . import collection as col
    m = _GH.match((url or "").strip())
    if not m or m.group(3) == "blob":
        return None
    r = col.Repo(m.group(1), m.group(2), m.group(4) or "HEAD", (m.group(5) or "").strip("/"))
    try:
        commit = await col.commit_of(r)
        base, paths, _exact = await col.discover(r, commit)
    except ApiError:
        return None             # best effort: the address simply has no SKILL.md we can find
    if not paths:
        return None
    if len(paths) > 1:
        raise ApiError(422, "skills.import_many",
                       f"that repository holds {len(paths)} skills: import it as a collection "
                       "(«Importa una raccolta») or give the folder of one skill")
    return col._raw(r, r.ref, base, paths[0])


async def bundle(src: str) -> Dict[str, Any]:
    """The text files next to a GitHub `SKILL.md` (SPEC §184), pinned to the
    ref's current commit: `{files: [{path, content, sha256, bytes}], skipped:
    [{path, reason}], commit, error}`. Best effort: a listing that fails
    gives no files and an `error` code (the skill imports as text only)."""
    from . import collection as col
    out: Dict[str, Any] = {"files": [], "skipped": [], "commit": None, "error": None}
    m = _RAW_SKILL.match(src or "")
    if not m:
        return out
    folder = m.group(4).strip("/")
    r = col.Repo(m.group(1), m.group(2), m.group(3), folder)
    lim = _files.limits()
    try:
        commit = await col.commit_of(r)
        tree = await col._tree(r, commit, folder, True)
    except ApiError as e:
        out["error"] = e.code
        return out
    out["commit"] = commit
    if tree is None:
        out["error"] = "skills.files_unlisted"
        return out
    want: List[Tuple[str, int]] = []
    total = 0
    for e in sorted(tree, key=lambda x: str(x.get("path"))):
        p = str(e.get("path") or "")
        if e.get("type") != "blob":
            if e.get("type") == "commit":
                out["skipped"].append({"path": p[:200], "reason": "submodule"})
            continue
        if p.lower() == "skill.md":
            continue
        if str(e.get("mode") or "") == "120000":
            out["skipped"].append({"path": p[:200], "reason": "symlink"})
            continue
        if _files.safe_path(p) is None:
            # hidden files and folders (.github, .gitignore) are not part of a skill: silent
            if not any(x.startswith(".") for x in p.split("/")):
                out["skipped"].append({"path": p[:200], "reason": "path"})
            continue
        if not _files.is_text_name(p):
            out["skipped"].append({"path": p, "reason": "not_text"})
            continue
        size = int(e.get("size") or 0)
        if size > lim["file"]:
            out["skipped"].append({"path": p, "reason": "too_large"})
            continue
        if len(want) >= lim["count"]:
            out["skipped"].append({"path": p, "reason": "too_many"})
            continue
        if total + size > lim["total"]:
            out["skipped"].append({"path": p, "reason": "total"})
            continue
        total += size
        want.append((p, size))
    sem = asyncio.Semaphore(col.CONCURRENCY)

    async def one(p: str) -> Tuple[str, Optional[str], Optional[str]]:
        async with sem:
            try:
                raw = await _raw_bytes(col._raw(r, commit, folder, p))
            except ApiError as e:
                return p, None, e.code
        if raw is None:
            return p, None, "not_found"
        text = _files.decode(raw)
        return (p, text, None) if text is not None else (p, None, "binary")

    got = await asyncio.gather(*(one(p) for p, _ in want))
    kept, refused = _files.check([{"path": p, "content": t} for p, t, err in got if t is not None])
    out["files"] = kept
    out["skipped"] += [{"path": p, "reason": err} for p, t, err in got if t is None] + refused
    return out


async def fetch(url: str, with_files: bool = True) -> Dict[str, Any]:
    """Preview of the skill at `url` (nothing stored). `with_files`: also the
    files a GitHub skill folder bundles (SPEC §184)."""
    p = plan(url)
    text, src = None, ""
    for cand in p.candidates:
        text = await _get(cand)
        if text is not None:
            src = cand
            break
    if text is None:
        found = await _discover_one(url)
        if found:
            text = await _get(found)
            src = found if text is not None else ""
    if text is None:
        raise ApiError(404, "skills.import_not_found", "no SKILL.md found at that address")
    meta, body = parse_skill_md(text)
    if not body.strip():
        raise ApiError(422, "skills.import_empty", "the SKILL.md has no text")
    if len(body) > limits()["body"]:
        raise ApiError(413, "skills.import_too_large", f"the skill is longer than {limits()['body']} characters")
    licence, licence_from = "", None
    for lic in p.licences:
        t = await _get(lic)
        if t:
            licence, licence_from = _licence_line(t), "file"
            break
    if not licence and (meta.get("license") or meta.get("licence")):
        licence, licence_from = (meta.get("license") or meta.get("licence") or "")[:LICENCE_CHARS], "front_matter"
    b = await bundle(src) if with_files else {"files": [], "skipped": [], "commit": None, "error": None}
    notes: List[str] = []
    if "allowed-tools" in meta:
        notes.append("allowed_tools_ignored")
    if b["files"]:
        notes.append("files_bundled")
    elif re.search(r"(^|[\s(`/])scripts?/", body) or "```bash" in body or "```sh" in body:
        notes.append("scripts_ignored")
    if b["skipped"]:
        notes.append("files_skipped")
    if b["error"]:
        notes.append("files_unavailable")
    if not licence:
        notes.append("no_licence")
    name = (meta.get("name") or "").strip()[:80] or slug(urlsplit(src).path.rsplit("/", 2)[-2] or "skill")
    version = (meta.get("version") or "").strip()[:40]
    return {"url": url.strip(), "source_url": src, "ref": p.ref or None, "name": name,
            "description": (meta.get("description") or "").strip()[:300], "body": body,
            "chars": len(body), "sha256": sha256(body), "licence": licence or None,
            "licence_from": licence_from, "version": version or None,
            "fits_always": len(body) <= limits()["always"], "notes": notes,
            "target": infer_target(name, meta.get("target") or meta.get("targets")),
            # SPEC §184: what the folder bundles, for review (content included)
            "files": b["files"], "files_skipped": b["skipped"][:200],
            "files_sha256": _files.digest(b["files"]) if b["files"] else None,
            "files_bytes": sum(f["bytes"] for f in b["files"]), "files_commit": b["commit"]}


def unchanged(preview: Dict[str, Any], reviewed: Optional[str]) -> Tuple[bool, str]:
    """Is the text the one the person reviewed? (sha256 of the body)."""
    return (bool(reviewed) and preview["sha256"] == reviewed), preview["sha256"]
