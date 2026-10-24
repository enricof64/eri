"""Import a skill from the internet (SPEC §42.7): a GitHub repository or
folder, or a raw `SKILL.md`.

- Fetched by the server through the same SSRF guard as `read_url`
  (`tools.web.fetch`: public addresses only, every redirect re-vetted, one
  deadline), then cut at `SKILLS_IMPORT_MAX_BYTES`.
- Only the `SKILL.md` text (and, for GitHub, the repository's LICENSE file to
  record the licence) is ever downloaded. Scripts, references and other
  files a skill bundles are never fetched and never run; `allowed-tools` in
  the front matter is ignored (a skill grants nothing).
- Nothing is stored by `preview`: the person reads the text first; `import`
  stores exactly the text they reviewed (same sha256) or refuses.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

import httpx

from ..errors import ApiError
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


async def _get(url: str) -> Optional[str]:
    """The text at `url`; None for a 404; ApiError for anything refused."""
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
    if len(f.body) >= max_bytes():
        raise ApiError(413, "skills.import_too_large", f"the file is larger than {max_bytes()} bytes")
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


async def fetch(url: str) -> Dict[str, Any]:
    """Preview of the skill at `url` (nothing stored)."""
    p = plan(url)
    text, src = None, ""
    for cand in p.candidates:
        text = await _get(cand)
        if text is not None:
            src = cand
            break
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
    notes: List[str] = []
    if "allowed-tools" in meta:
        notes.append("allowed_tools_ignored")
    if re.search(r"(^|[\s(`/])scripts?/", body) or "```bash" in body or "```sh" in body:
        notes.append("scripts_ignored")
    if not licence:
        notes.append("no_licence")
    name = (meta.get("name") or "").strip()[:80] or slug(urlsplit(src).path.rsplit("/", 2)[-2] or "skill")
    version = (meta.get("version") or "").strip()[:40]
    return {"url": url.strip(), "source_url": src, "ref": p.ref or None, "name": name,
            "description": (meta.get("description") or "").strip()[:300], "body": body,
            "chars": len(body), "sha256": sha256(body), "licence": licence or None,
            "licence_from": licence_from, "version": version or None,
            "fits_always": len(body) <= limits()["always"], "notes": notes,
            "target": infer_target(name, meta.get("target") or meta.get("targets"))}


def unchanged(preview: Dict[str, Any], reviewed: Optional[str]) -> Tuple[bool, str]:
    """Is the text the one the person reviewed? (sha256 of the body)."""
    return (bool(reviewed) and preview["sha256"] == reviewed), preview["sha256"]
