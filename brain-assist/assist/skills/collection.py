# SPDX-License-Identifier: AGPL-3.0-only
"""Import a whole GitHub repository of skills as a **catalog** (SPEC §42.8).

A collection repository (obra/superpowers, K-Dense-AI/scientific-agent-skills,
…) holds many `SKILL.md` files, usually `skills/<name>/SKILL.md`. Here:

- `preview(url)` pins the repository's commit, finds the skills, downloads
  ONLY each `SKILL.md` (and the repository's licence file) at that commit and
  returns a per-skill review summary: name, description, size, sha256,
  licence, notes (bundled scripts and references are not fetched from a plain
  repository; risky or non-commercial ones are flagged and not preselected).
  A hub skill that ships a whole folder (SPEC §184) also gets a `folder`
  summary: files, bytes, scripts, and the digest the install must present.
  Nothing is stored.
- `fetch_selected(…)` downloads again, at the SAME commit, only the skills
  the person ticked and keeps those whose text is the one they reviewed
  (same sha256).

A repository (or any https address) may instead publish a **hub index**
(`index.json`, format `second-brain-hub/index` version 1, SPEC §42.9): the list of its
skills with name, description, suggested mode, version, licence, upstream
source, sha256 and size. Then the index says where each `SKILL.md` is (no
tree walk) and the review shows the publisher's data next to ours; a skill
whose text does not match the index's sha256 is flagged and not ticked.

Every request goes through `tools.web.fetch` (the `read_url` SSRF guard).
GitHub's API is used without credentials (60 requests an hour per address;
`SKILLS_GITHUB_TOKEN` raises it): one call for the commit, one or two for
the tree. Nothing is ever executed.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from urllib.parse import urljoin, urlsplit

import httpx

from ..errors import ApiError
from . import files as _files
from . import infer_target, limits, parse_skill_md, sha256
from .importer import LICENCE_FILES, RAW, _get, _licence_line, _raw_bytes, github_auth

log = logging.getLogger("brain-assist.skills.collection")

API = "https://api.github.com"
_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?"
                  r"(?:/tree/([^/]+)((?:/[^?#]*)?))?/?$")
_SHA = re.compile(r"^[0-9a-f]{40}$")
SKIP_DIRS = {"node_modules", "__pycache__"}
MAX_DEPTH = 4                    # parts of a path: a/b/c/SKILL.md
CONCURRENCY = 6

# notes that leave a skill unticked in the review (the person may still tick it)
UNSELECTED = ("risk_offensive", "licence_noncommercial", "hidden_chars", "shell_pipe", "duplicate",
              "hub_sha_mismatch")
HUB_FORMAT = "second-brain-hub/index"
HUB_VERSION = 1
HUB_INDEX = "index.json"
HUB_MODES = ("always", "on_request", "catalog")
_HUB_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
_HIDDEN = re.compile(r"[\x00\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")
_PIPE = re.compile(r"\b(curl|wget)\b[^\n|]*\|\s*(sudo\s+)?(ba|z)?sh\b")
_REFS = re.compile(r"(^|[\s(`\[])(references|reference|resources|assets|templates)/|\]\((?!https?:)[^)]+\.md\)")


def max_skills() -> int:
    try:
        return max(1, int(os.getenv("SKILLS_COLLECTION_MAX") or 200))
    except ValueError:
        return 200


def index_max_bytes() -> int:
    """`SKILLS_HUB_INDEX_MAX_BYTES`: the size cap of a hub's `index.json` (default 1.9 MB, just under the
    2 MB that `tools.web.fetch` reads: a larger index is cut, so it is refused, never half-read)."""
    try:
        return max(131072, int(os.getenv("SKILLS_HUB_INDEX_MAX_BYTES") or 1_900_000))
    except ValueError:
        return 1_900_000


def max_hub_agents() -> int:
    """`HUB_AGENTS_MAX`: the agent presets read from one hub index (default 200)."""
    try:
        return max(1, int(os.getenv("HUB_AGENTS_MAX") or 200))
    except ValueError:
        return 200


def max_per_person() -> int:
    try:
        return max(1, int(os.getenv("SKILLS_MAX_PER_PERSON") or 1000))
    except ValueError:
        return 1000


@dataclass
class Repo:
    owner: str
    repo: str
    ref: str                     # as given ("HEAD" when none)
    path: str                    # folder inside the repository ("" = root)

    @property
    def label(self) -> str:
        return f"github.com/{self.owner}/{self.repo}"


def parse(url: str) -> Repo:
    m = _URL.match((url or "").strip())
    if not m:
        raise ApiError(422, "skills.collection_url",
                       "a collection is a GitHub repository or folder: https://github.com/<owner>/<repo>"
                       "[/tree/<branch>/<folder>]")
    return Repo(m.group(1), m.group(2), m.group(3) or "HEAD", (m.group(4) or "").strip("/"))


def _api_headers(accept: str) -> Dict[str, str]:
    h = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}
    tok = (os.getenv("SKILLS_GITHUB_TOKEN") or "").strip()
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return h


async def _api(path: str, accept: str = "application/vnd.github+json") -> Optional[bytes]:
    """The body of a GitHub API GET; None for a 404."""
    from ..tools import web
    try:
        f = await web.fetch(f"{API}{path}", headers=_api_headers(accept))
    except ValueError as e:
        raise ApiError(422, "skills.import_blocked", str(e)) from None
    except httpx.HTTPError as e:
        raise ApiError(502, "skills.import_fetch", f"cannot reach GitHub: {type(e).__name__}") from None
    if f.status == 404 or f.status == 422:
        return None
    if f.status in (403, 429):
        raise ApiError(502, "skills.collection_rate_limited",
                       "GitHub refused the request (rate limit?): try again later")
    if f.status >= 400:
        raise ApiError(502, "skills.import_fetch", f"GitHub answered HTTP {f.status}")
    return f.body


async def commit_of(r: Repo) -> str:
    body = await _api(f"/repos/{r.owner}/{r.repo}/commits/{r.ref}", "application/vnd.github.sha")
    sha = (body or b"").decode("ascii", "replace").strip()
    if not _SHA.match(sha):
        raise ApiError(404, "skills.import_not_found", "no such repository or branch on GitHub")
    return sha


async def _tree(r: Repo, commit: str, path: str, recursive: bool) -> Optional[List[Dict[str, Any]]]:
    """Entries of a folder at `commit`; None when the listing is too big or
    truncated (recursive) — or the folder does not exist."""
    from ..tools.web import MAX_BYTES
    spec = f"{commit}:{path}" if path else commit
    body = await _api(f"/repos/{r.owner}/{r.repo}/git/trees/{spec}" + ("?recursive=1" if recursive else ""))
    if body is None or len(body) >= MAX_BYTES:
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("truncated") or not isinstance(data.get("tree"), list):
        return None
    return [e for e in data["tree"] if isinstance(e, dict) and isinstance(e.get("path"), str)]


def _ok_path(p: str) -> bool:
    parts = p.split("/")
    return (parts[-1] == "SKILL.md" and 2 <= len(parts) <= MAX_DEPTH
            and not any(x.startswith(".") or x in SKIP_DIRS for x in parts[:-1]))


async def discover(r: Repo, commit: str) -> Tuple[str, List[str], bool]:
    """(folder, SKILL.md paths relative to it, listed exactly). A folder with a
    `skills/` subfolder and no SKILL.md of its own means that subfolder (the
    usual layout: mirrors under plugins/ or .cursor/ are left out)."""
    base = r.path
    top = await _tree(r, commit, base, False)
    if top is None:
        raise ApiError(404, "skills.import_not_found", "no such folder in the repository")
    kinds = {e["path"]: e.get("type") for e in top}
    if kinds.get("SKILL.md") == "blob":
        return base, ["SKILL.md"], True
    if kinds.get("skills") == "tree":
        base = f"{base}/skills" if base else "skills"
        top = await _tree(r, commit, base, False) or []
    deep = await _tree(r, commit, base, True)
    if deep is not None:
        paths = sorted((e["path"] for e in deep if e.get("type") == "blob" and _ok_path(e["path"])),
                       key=lambda p: (p.count("/"), p))
        return base, paths, True
    # too big to list at once: one level (<folder>/SKILL.md), checked on download
    return base, sorted(f"{e['path']}/SKILL.md" for e in top
                        if e.get("type") == "tree" and _ok_path(f"{e['path']}/SKILL.md")), False


def _raw(r: Repo, ref: str, base: str, rel: str) -> str:
    return f"{RAW}/{r.owner}/{r.repo}/{ref}/" + "/".join(x for x in (base, rel) if x)


async def repo_licence(r: Repo, commit: str) -> str:
    for f in LICENCE_FILES:
        t = await _get(_raw(r, commit, "", f))
        if t:
            return _licence_line(t)
    return ""


def review(text: str, rel: str, repo_lic: str) -> Dict[str, Any]:
    """One skill's review summary (no network)."""
    meta, body = parse_skill_md(text)
    name = (meta.get("name") or "").strip()[:80] or (rel.rsplit("/", 2)[-2] if "/" in rel else "skill")
    lic = (meta.get("license") or meta.get("licence") or "").strip()[:80]
    licence = lic or repo_lic
    notes: List[str] = []
    if "allowed-tools" in meta:
        notes.append("allowed_tools_ignored")
    if re.search(r"(^|[\s(`/])scripts?/", body) or "```bash" in body or "```sh" in body:
        notes.append("scripts_ignored")
    if _REFS.search(body):
        notes.append("references_not_fetched")
    if "offensive" in (meta.get("risk") or "").lower():
        notes.append("risk_offensive")
    low = licence.lower()
    if re.search(r"\bnc\b|non-?commercial", low):
        notes.append("licence_noncommercial")
    if re.search(r"\b(a?gpl|gnu (affero )?general public)", low):
        notes.append("licence_copyleft")
    if not licence:
        notes.append("no_licence")
    if _HIDDEN.search(text):
        notes.append("hidden_chars")
    if _PIPE.search(body):
        notes.append("shell_pipe")
    error = None
    if not body.strip():
        error = "skills.import_empty"
    elif len(body) > limits()["body"]:
        error = "skills.import_too_large"
    return {"path": rel, "name": name, "description": (meta.get("description") or "").strip()[:300],
            "body": body, "chars": len(body), "tokens": (len(body) + 3) // 4, "sha256": sha256(body),
            "licence": licence or None, "licence_from": ("front_matter" if lic else "file") if licence else None,
            "version": (meta.get("version") or "").strip()[:40] or None, "notes": notes, "error": error,
            "target": infer_target(name, meta.get("target") or meta.get("targets"))}


async def _download(r: Repo, commit: str, base: str, rels: List[str], repo_lic: str) -> List[Dict[str, Any]]:
    sem = asyncio.Semaphore(CONCURRENCY)

    async def one(rel: str) -> Optional[Dict[str, Any]]:
        async with sem:
            try:
                text = await _get(_raw(r, commit, base, rel))
            except ApiError as e:
                return {"path": rel, "name": rel.rsplit("/", 2)[-2] if "/" in rel else rel,
                        "description": "", "body": "", "chars": 0, "tokens": 0, "sha256": None,
                        "licence": None, "licence_from": None, "version": None, "notes": [],
                        "error": e.code}
        return None if text is None else review(text, rel, repo_lic)

    got = await asyncio.gather(*(one(x) for x in rels))
    return [g for g in got if g is not None]


# ── hub index (SPEC §42.9) ──────────────────────────────────────────────────

def is_index_url(url: str) -> bool:
    u = (url or "").strip()
    return u.lower().startswith("https://") and urlsplit(u).path.lower().endswith(".json")


def _safe_loc(loc: str) -> bool:
    return bool(loc) and (loc.lower().startswith("https://")
                          or not (loc.startswith("/") or ".." in loc.split("/")))


def _variants(it: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
    """`variants: {lang: {path, sha256, name?, description?}}` (§42.9.1),
    normalised (`en-GB` → `en`), unsafe or malformed entries dropped."""
    from ..agents.studio import norm_lang
    out: Dict[str, Dict[str, str]] = {}
    raw = it.get("variants")
    if not isinstance(raw, dict):
        return out
    for k, v in raw.items():
        lg = norm_lang(k)
        if not lg or lg in out or not isinstance(v, dict) or len(out) >= 12:
            continue
        loc = str(v.get("path") or v.get("url") or "").strip()
        if not _safe_loc(loc):
            continue
        out[lg] = {"loc": loc, "sha256": str(v.get("sha256") or "").lower()[:64],
                   "name": str(v.get("name") or "")[:80], "description": str(v.get("description") or "")[:300]}
    return out


def _choose(it: Dict[str, Any], variants: Dict[str, Dict[str, str]], lang: Optional[str]) -> Tuple[
        Optional[str], List[str]]:
    """(the variant to use, every language): the caller's language, else
    English, else the item's first language (§17.8's rule)."""
    from ..agents.studio import norm_lang, pick_lang
    langs = [x for x in (norm_lang(v) for v in (it.get("languages") or []) if isinstance(v, str)) if x]
    base = langs[0] if langs else norm_lang(it.get("lang"))
    for lg in variants:
        if lg not in langs:
            langs.append(lg)
    return (pick_lang(variants, lang, base) if variants else None), langs


def parse_index(text: str, lang: Optional[str] = None) -> Dict[str, Any]:
    """The hub index, validated (422 `skills.hub_index` otherwise). Unknown
    keys are ignored. With per-language `variants`, each item points at the
    variant for `lang` (else English, else its first language)."""
    try:
        data = json.loads(text)
    except ValueError:
        raise ApiError(422, "skills.hub_index", "the index is not JSON") from None
    if not isinstance(data, dict) or data.get("format") != HUB_FORMAT:
        raise ApiError(422, "skills.hub_index", f"not a hub index (format: {HUB_FORMAT})")
    if data.get("version") != HUB_VERSION:
        raise ApiError(422, "skills.hub_index_version",
                       f"index version {str(data.get('version'))[:10]}: this server reads {HUB_VERSION}")
    items, seen = [], set()
    for it in data.get("skills") or []:
        if not isinstance(it, dict):
            continue
        sid = str(it.get("id") or "").strip()
        loc = str(it.get("path") or it.get("url") or "").strip()
        if not _HUB_ID.match(sid) or sid in seen or not _safe_loc(loc):
            continue
        seen.add(sid)
        variants = _variants(it)
        chosen, langs = _choose(it, variants, lang)
        v = variants.get(chosen or "", {})
        mode = it.get("mode") if it.get("mode") in HUB_MODES else "catalog"
        targets = [t for t in (it.get("targets") or ["chat", "code"]) if t in ("chat", "code")]
        tags = [str(t)[:30] for t in (it.get("tags") or [])][:10]
        # §42.11: what the index declares, else coding skills (tag `code`) → ERI Code
        target = infer_target(str(it.get("name") or sid), it.get("targets") or it.get("target"), tags)
        meta_loc = str(it.get("meta") or "").strip()
        bundle = it.get("bundle") if isinstance(it.get("bundle"), dict) else {}
        src = it.get("source")
        if isinstance(src, dict):       # {kind: original|adapted|verbatim, upstream, upstream_licence, …}
            kind = str(src.get("kind") or "")[:20]
            up = str(src.get("upstream") or "")[:300]
            up_lic = str(src.get("upstream_licence") or "")[:80]
        else:
            kind, up, up_lic = "", str(src or "")[:300], ""
        items.append({"id": sid, "loc": v.get("loc") or loc, "mode": mode, "targets": targets or ["chat", "code"],
                      "name": (v.get("name") or str(it.get("name") or ""))[:80],
                      "version": str(it.get("version") or "")[:40], "languages": langs,
                      "description": (v.get("description") or str(it.get("description") or ""))[:300],
                      "licence": str(it.get("licence") or it.get("license") or "")[:80],
                      "source": up, "source_kind": kind, "upstream_licence": up_lic,
                      "lang": chosen or str(it.get("lang") or "")[:10],
                      "authors": [str(a)[:80] for a in (it.get("authors") or []) if isinstance(a, (str, int))][:5],
                      "sha256": (v.get("sha256") if v else str(it.get("sha256") or "")).lower()[:64],
                      "tokens": it.get("tokens") if isinstance(it.get("tokens"), int) and not v else None,
                      "tags": tags, "target": target,
                      # SPEC §184: the folder the skill ships, listed with sha256 in its meta.json
                      "meta": meta_loc if _safe_loc(meta_loc) else "",
                      "bundle_files": bundle.get("files") if isinstance(bundle.get("files"), int) else 0,
                      "bundle_bytes": bundle.get("bytes") if isinstance(bundle.get("bytes"), int) else 0,
                      "has_scripts": bool(it.get("has_scripts"))})
    agents, seen_a = [], set()
    for a in data.get("agents") or []:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or "").strip()
        loc = str(a.get("path") or a.get("url") or "").strip()
        if not _HUB_ID.match(aid) or aid in seen_a or not _safe_loc(loc) or len(agents) >= max_hub_agents():
            continue
        seen_a.add(aid)
        variants = _variants(a)
        chosen, langs = _choose(a, variants, lang)
        v = variants.get(chosen or "", {})
        agents.append({"id": aid, "loc": loc, "sha256": str(a.get("sha256") or "").lower()[:64],
                       "variants": variants, "languages": langs, "lang": chosen,
                       "name": (v.get("name") or str(a.get("name") or ""))[:80],
                       "emoji": str(a.get("emoji") or "")[:8],
                       "description": (v.get("description") or str(a.get("description") or ""))[:300],
                       "version": str(a.get("version") or "")[:40],
                       "licence": str(a.get("licence") or a.get("license") or "")[:80],
                       "requires": _requires(a.get("requires"))})
    from ..crews.model import TEMPLATES_MAX, clean_template   # crew templates (SPEC §854.18): validated, never trusted
    crews = [c for c in (clean_template(x) for x in (data.get("crews") or [])[:TEMPLATES_MAX]) if c]
    # the official hub's index still declares its former name (SPEC §42.12)
    from ..hub.catalog import canonical_repo
    repo = canonical_repo(data["repo"]) if isinstance(data.get("repo"), str) and data.get("repo") else ""
    return {"name": str(data.get("name") or repo or "")[:80],
            "homepage": str(data.get("homepage") or (f"https://github.com/{repo}" if repo else ""))[:300],
            "skills": items, "agents": agents, "crews": crews}


def _requires(raw: Any) -> Dict[str, Any]:
    """`requires` of a hub agent, typed (shown before installing)."""
    r = raw if isinstance(raw, dict) else {}
    strs = lambda v: [str(x)[:80] for x in (v or []) if isinstance(x, str)][:30]  # noqa: E731
    servers = []
    for t in r.get("tool_servers") or []:
        if isinstance(t, dict):
            servers.append({k: (bool(t.get(k)) if k == "self_hosted" else str(t.get(k) or "")[:400])
                            for k in ("template", "slug", "protocol", "self_hosted", "note")})
    return {"eri_tools": strs(r.get("eri_tools")), "tool_servers": servers[:10],
            "connectors": strs(r.get("connectors")), "device": bool(r.get("device"))}


# A big hub splits a collection into its own index file and lists it under `more` in index.json (SPEC §852).
# Only the main index may list parts; a part is a file `index-<name>.json` in the SAME folder as the main index
# (never a path or an address), read at the same commit with the same size cap.
MAX_INDEX_PARTS = 8
_PART_PATH = re.compile(r"^index-[a-z0-9-]{1,40}\.json$")


async def _with_parts(text: str, base: str, lang: Optional[str], parsed: Dict[str, Any]) -> Dict[str, Any]:
    """`parsed` plus the items of the part indexes named by `more` in the main index `text`. A part that cannot be
    read is skipped with a warning: the hub stays usable without it. A reader that never calls this sees exactly
    the items the main index lists."""
    try:
        more = (json.loads(text) or {}).get("more")
    except (ValueError, AttributeError):
        return parsed
    if not isinstance(more, list):
        return parsed
    seen = {s["id"] for s in parsed["skills"]}
    seen_a = {a["id"] for a in parsed["agents"]}
    for m in more[:MAX_INDEX_PARTS]:
        path = str(m.get("path") or "") if isinstance(m, dict) else ""
        if not _PART_PATH.match(path):
            continue
        try:
            body = await _get(urljoin(base, path), index_max_bytes())
            part = parse_index(body, lang) if body is not None else None
        except ApiError as e:
            log.warning("hub part index %s unreadable (%s): skipped", path, e.code)
            continue
        if part is None:
            log.warning("hub part index %s not found: skipped", path)
            continue
        for sk in part["skills"]:
            if sk["id"] not in seen:
                seen.add(sk["id"])
                parsed["skills"].append(sk)
        for ag in part["agents"]:
            if ag["id"] not in seen_a and len(parsed["agents"]) < max_hub_agents():
                seen_a.add(ag["id"])
                parsed["agents"].append(ag)
    return parsed


async def _hub_from(url: str, commit: str = "", lang: Optional[str] = None) -> Tuple[
        Optional[Repo], str, str, Dict[str, Any]]:
    """(repo or None, commit, base URL the paths are relative to, index). A
    GitHub repository/folder with an `index.json` at its top, or the https
    address of an index."""
    if is_index_url(url):
        text = await _get(url.strip(), index_max_bytes())
        if text is None:
            raise ApiError(404, "skills.import_not_found", "no index at that address")
        return None, "", url.strip(), await _with_parts(text, url.strip(), lang, parse_index(text, lang))
    r = parse(url)
    commit = commit or await commit_of(r)
    idx = _raw(r, commit, r.path, HUB_INDEX)
    text = await _get(idx, index_max_bytes())
    if text is None:
        raise ApiError(404, "skills.import_not_found", "no index.json in that repository or folder")
    return r, commit, idx, await _with_parts(text, idx, lang, parse_index(text, lang))


async def index_if_changed(url: str, last: Dict[str, str], lang: Optional[str] = None) -> Optional[Tuple[
        Optional[Repo], str, str, Dict[str, Any], Dict[str, str]]]:
    """The hub index only when it changed since `last` (the validators returned by the previous call), else None.
    A GitHub hub: the branch's commit is the validator (one small API call, the index is not downloaded when it
    is the same). An address of an index: a conditional GET (`If-None-Match`, 304 = unchanged). Returns
    `(repo, commit, base, index, validators)`."""
    from ..tools import web
    if is_index_url(url):
        etag = (last or {}).get("etag", "")
        headers = {**github_auth(url), **({"If-None-Match": etag} if etag else {})}
        try:
            f = await web.fetch(url.strip(), headers=headers or None)
        except ValueError as e:
            raise ApiError(422, "skills.import_blocked", str(e)) from None
        except httpx.HTTPError as e:
            raise ApiError(502, "skills.import_fetch", f"cannot fetch {urlsplit(url).hostname}: "
                           f"{type(e).__name__}") from None
        if f.status == 304:
            return None
        if f.status >= 400:
            raise ApiError(502, "skills.import_fetch", f"{urlsplit(url).hostname} answered HTTP {f.status}")
        if len(f.body) >= index_max_bytes():
            raise ApiError(413, "skills.import_too_large", f"the index is larger than {index_max_bytes()} bytes")
        try:
            text = f.body.decode("utf-8")
        except UnicodeDecodeError:
            raise ApiError(422, "skills.import_not_text", "the index is not UTF-8 text") from None
        return None, "", url.strip(), await _with_parts(text, url.strip(), lang, parse_index(text, lang)), {"etag": f.etag}
    r = parse(url)
    commit = await commit_of(r)
    if commit and commit == (last or {}).get("commit"):
        return None
    r, commit, base, idx = await _hub_from(url, commit, lang)
    return r, commit, base, idx, {"commit": commit}


async def _hub_download(base: str, items: List[Dict[str, Any]], repo_lic: str) -> List[Dict[str, Any]]:
    sem = asyncio.Semaphore(CONCURRENCY)

    async def one(h: Dict[str, Any]) -> Dict[str, Any]:
        loc = h["loc"] if h["loc"].lower().startswith("https://") else urljoin(base, h["loc"])
        async with sem:
            try:
                text = await _get(loc)
                err = None if text is not None else "skills.import_not_found"
            except ApiError as e:
                text, err = None, e.code
        if text is None:
            it = {"path": h["id"], "name": h["name"] or h["id"], "description": "", "body": "", "chars": 0,
                  "tokens": 0, "sha256": None, "licence": h["licence"] or None, "licence_from": None,
                  "version": h["version"] or None, "notes": [], "error": err}
        else:
            it = review(text, h["id"], h["licence"] or repo_lic)
            it["path"] = h["id"]
            if h.get("description"):       # the publisher's one line beats a front matter we may misread
                it["description"] = h["description"]
            if h["licence"] and it["licence_from"] != "front_matter":
                it["licence"], it["licence_from"] = h["licence"], "index"
            if h["version"]:
                it["version"] = h["version"]
            if h["sha256"] and h["sha256"] != it["sha256"]:
                it["notes"].append("hub_sha_mismatch")
        it.update({"source_url": loc, "suggested_mode": h["mode"], "targets": h["targets"],
                   "target": h.get("target") or it.get("target"),
                   "upstream": h["source"] or None, "source_kind": h["source_kind"] or None,
                   "upstream_licence": h["upstream_licence"] or None, "lang": h["lang"] or None,
                   "languages": h.get("languages") or [],
                   "authors": h["authors"], "tags": h["tags"], "declared_tokens": h["tokens"]})
        return it

    return list(await asyncio.gather(*(one(h) for h in items)))


# ── the whole folder of a hub skill (SPEC §184) ─────────────────────────────

_TOP_SKILL = re.compile(r"^SKILL(\.[a-z]{2}(-[A-Z]{2})?)?\.md$")


def _has_folder(h: Dict[str, Any]) -> bool:
    """The index says the skill ships more than its SKILL.md text."""
    return bool(h.get("meta")) and (h.get("bundle_files") or 0) > 1


async def _manifest(base: str, h: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """(files to fetch, refused): the skill's `meta.json` (same commit as the
    index) lists every file with sha256 and size; the hub's own files and the
    top-level SKILL texts are left out. Raises ApiError when unreadable."""
    loc = h["meta"] if h["meta"].lower().startswith("https://") else urljoin(base, h["meta"])
    text = await _get(loc)
    try:
        meta = json.loads(text) if text is not None else None
    except ValueError:
        meta = None
    if not isinstance(meta, dict) or meta.get("id") != h["id"] or not isinstance(meta.get("files"), list):
        raise ApiError(422, "skills.files_manifest", f"the hub gives no valid file list for {h['id'][:60]}")
    entries = [f for f in meta["files"] if isinstance(f, dict) and not _TOP_SKILL.match(str(f.get("path") or ""))]
    return _files.plan(entries)


def _folder_of(base: str, h: Dict[str, Any]) -> str:
    loc = h["loc"] if h["loc"].lower().startswith("https://") else urljoin(base, h["loc"])
    return loc.rsplit("/", 1)[0] + "/"


async def _folder_summary(base: str, h: Dict[str, Any]) -> Dict[str, Any]:
    """What the review shows about a skill's folder: counts, whether it holds
    scripts, which, and the digest the install must present again."""
    try:
        want, refused = await _manifest(base, h)
    except ApiError as e:
        return {"count": 0, "bytes": 0, "has_scripts": bool(h.get("has_scripts")), "scripts": [],
                "files_sha256": None, "refused": [], "error": e.code}
    scripts = [f["path"] for f in want if _files.is_script(f["path"])]
    return {"count": len(want), "bytes": sum(f["bytes"] for f in want), "has_scripts": bool(scripts),
            "scripts": scripts[:30], "files_sha256": _files.digest(want) if want else None,
            "refused": refused[:50], "error": None}


async def _download_folder(base: str, h: Dict[str, Any], reviewed: str) -> Dict[str, Any]:
    """The files of a hub skill, each one's BYTES checked against the sha256
    of the list the person reviewed. Nothing is run. `{files, scripts}` or
    ApiError (409: changed or tampered)."""
    want, _ = await _manifest(base, h)
    if _files.digest(want) != reviewed:
        raise ApiError(409, "skills.import_changed", "the skill's files changed since the preview: review them again")
    root = _folder_of(base, h)
    sem = asyncio.Semaphore(CONCURRENCY)

    async def one(f: Dict[str, Any]) -> Dict[str, Any]:
        async with sem:
            raw = await _raw_bytes(urljoin(root, f["path"]))
        if raw is None:
            raise ApiError(404, "skills.files_missing", f"missing in the hub: {f['path'][:120]}")
        if len(raw) != f["bytes"] or hashlib.sha256(raw).hexdigest() != f["sha256"]:
            raise ApiError(409, "skills.files_hash_mismatch", f"{f['path'][:120]} does not match the hub's sha256")
        text = _files.decode(raw)
        if text is None:
            raise ApiError(422, "skills.files_binary", f"{f['path'][:120]} is not UTF-8 text")
        return {"path": f["path"], "content": text}

    got = await asyncio.gather(*(one(f) for f in want))
    kept, refused = _files.check(got)
    if refused:
        raise ApiError(422, "skills.files_refused", f"refused: {refused[0]['path'][:120]} ({refused[0]['reason']})")
    return {"files": kept, "scripts": _files.has_scripts(kept)}


async def _has_index(r: Repo, commit: str) -> bool:
    top = await _tree(r, commit, r.path, False)
    return bool(top) and any(e["path"] == HUB_INDEX and e.get("type") == "blob" for e in top)


async def _get_checked_json(base: str, loc: str, sha: str) -> Dict[str, Any]:
    """A hub agent file: fetched, its BYTES checked against the index's
    sha256 (required), parsed as a JSON object."""
    if not sha:
        raise ApiError(422, "agents.hub_no_sha", "the index gives no sha256 for this agent file")
    url = loc if loc.lower().startswith("https://") else urljoin(base, loc)
    text = await _get(url)
    if text is None:
        raise ApiError(404, "agents.hub_not_found", f"missing in the hub: {loc[:120]}")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != sha:
        raise ApiError(409, "agents.hub_sha_mismatch", f"{loc[:120]} does not match the index's sha256")
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ApiError(422, "agents.preset_invalid", f"{loc[:120]} is not a JSON object")
    return data


async def hub_agent_preset(base: str, a: Dict[str, Any]) -> Dict[str, Any]:
    """The preset of a hub agent in the format §17.8 installs: `agent.json`
    + `lang` (the first of `languages`) + `i18n` (each other language's
    `i18n/<lang>.json`). Every file sha256-checked."""
    preset = await _get_checked_json(base, a["loc"], a["sha256"])
    base_lang = a["languages"][0] if a.get("languages") else None
    i18n: Dict[str, Any] = {}
    for lg, v in (a.get("variants") or {}).items():
        if lg == base_lang or v["loc"] == a["loc"]:
            continue
        i18n[lg] = await _get_checked_json(base, v["loc"], v["sha256"])
    preset = {k: v for k, v in preset.items() if k not in ("lang", "i18n")}
    if base_lang:
        preset["lang"] = base_lang
    if i18n:
        preset["i18n"] = i18n
    return preset


AGENT_PUBLIC = ("id", "name", "emoji", "description", "version", "licence", "requires", "languages", "lang",
                "sha256")


async def _agent_cards(base: str, agents: List[Dict[str, Any]], lang: Optional[str]) -> List[Dict[str, Any]]:
    """Each hub agent as the review shows it: its texts in the chosen
    language, tools, `requires`, or the error that stops its install."""
    from ..agents.studio import localize
    out = []
    for a in agents[:20]:
        card = {k: a.get(k) for k in AGENT_PUBLIC}
        try:
            preset = await hub_agent_preset(base, a)
            texts, chosen, _ = localize(preset, lang)
            card.update({"lang": chosen or card["lang"], "name": str(texts.get("name") or card["name"])[:80],
                         "description": str(texts.get("description") or card["description"])[:300],
                         "instructions": str(texts.get("instructions") or "")[:20000],
                         "starters": [str(x)[:200] for x in (texts.get("starters") or [])][:10],
                         "tools": [str(x)[:80] for x in (preset.get("tools") or [])][:60]
                         if isinstance(preset.get("tools"), list) else None,
                         "error": None})
        except ApiError as e:
            card["error"] = e.code
        out.append(card)
    return out


async def _hub_preview(url: str, r: Optional[Repo], commit: str, base: str,
                       idx: Dict[str, Any], lang: Optional[str] = None) -> Dict[str, Any]:
    lic = await repo_licence(r, commit) if r is not None else ""
    cap = max_skills()
    chosen = idx["skills"][:cap]
    items = await _hub_download(base, chosen, lic)
    agents = await _agent_cards(base, idx["agents"], lang)
    by_id = {h["id"]: h for h in chosen}
    sem = asyncio.Semaphore(CONCURRENCY)

    async def folder(it: Dict[str, Any]) -> None:
        h = by_id.get(it["path"])
        if h is None or not _has_folder(h) or it["error"]:
            return
        async with sem:
            it["folder"] = await _folder_summary(base, h)
        if it["folder"]["has_scripts"]:
            it["notes"].append("contains_scripts")      # shown with a confirmation (§184)

    await asyncio.gather(*(folder(it) for it in items))
    out = []
    for it in items:
        it["selected"] = not it["error"] and not any(n in it["notes"] for n in UNSELECTED)
        it["excerpt"] = it.pop("body")[:600]
        if r is not None:          # as stored: at the branch (see _hub_selected)
            it["source_url"] = it["source_url"].replace(f"/{commit}/", f"/{r.ref}/", 1)
        out.append(it)
    if not out and not agents:
        raise ApiError(404, "skills.import_not_found", "the index lists no skills")
    label = (r.label + (f"/{r.path}" if r.path else "")) if r is not None else \
        (urlsplit(url).netloc + urlsplit(url).path)[:200]
    return {"url": url.strip(), "kind": "hub", "repo": f"{r.owner}/{r.repo}" if r else None,
            "ref": r.ref if r else None, "commit": commit or None, "folder": r.path if r else "",
            "collection": label, "licence": lic or None, "found": len(idx["skills"]),
            "listed_exactly": True, "truncated": len(idx["skills"]) > cap, "max": cap,
            "hub": {"name": idx["name"] or None, "homepage": idx["homepage"] or None, "format": HUB_FORMAT,
                    "version": HUB_VERSION, "agents": len(idx["agents"]), "agent_list": agents},
            "skills": out, "selected": sum(1 for x in out if x["selected"]),
            "tokens_selected": sum(x["tokens"] for x in out if x["selected"])}


def _match(words: List[str], text: str) -> bool:
    t = text.lower()
    return all(w in t for w in words)


async def preview(url: str, filter_: str = "", lang: Optional[str] = None) -> Dict[str, Any]:
    """`filter_`: words that must all be in a skill's path (hub: its id, name
    or tags) — how a collection bigger than SKILLS_COLLECTION_MAX is browsed.
    `lang`: the person's language, for a hub's per-language variants."""
    words = [w for w in (filter_ or "").lower().split() if w][:5]
    if is_index_url(url):
        r0, c0, base0, idx0 = await _hub_from(url, "", lang)
        if words:
            idx0["skills"] = [h for h in idx0["skills"]
                              if _match(words, " ".join([h["id"], h["name"], *h["tags"]]))]
        return await _hub_preview(url, r0, c0, base0, idx0, lang)
    r = parse(url)
    commit = await commit_of(r)
    if await _has_index(r, commit):
        _, _, base0, idx0 = await _hub_from(url, commit, lang)
        if words:
            idx0["skills"] = [h for h in idx0["skills"]
                              if _match(words, " ".join([h["id"], h["name"], *h["tags"]]))]
        return await _hub_preview(url, r, commit, base0, idx0, lang)
    base, rels, exact = await discover(r, commit)
    if words:
        rels = [p for p in rels if _match(words, p)]
    total = len(rels)
    cap = max_skills()
    truncated = total > cap
    rels = rels[:cap]
    lic = await repo_licence(r, commit)
    items = await _download(r, commit, base, rels, lic)
    seen: Dict[str, str] = {}
    out = []
    for it in items:
        key = it["name"].lower()
        if not it["error"]:
            if key in seen:
                it["notes"].append("duplicate")
            else:
                seen[key] = it["path"]
        it["selected"] = not it["error"] and not any(n in it["notes"] for n in UNSELECTED)
        body = it.pop("body")
        it["excerpt"] = body[:600]
        out.append(it)
    if not out:
        raise ApiError(404, "skills.import_not_found", "no SKILL.md found in that repository or folder")
    label = r.label + (f"/{base}" if base else "")
    return {"url": url.strip(), "kind": "skills", "repo": f"{r.owner}/{r.repo}", "ref": r.ref, "commit": commit,
            "folder": base, "collection": label, "licence": lic or None, "found": total,
            "listed_exactly": exact, "truncated": truncated, "max": cap, "skills": out,
            "selected": sum(1 for x in out if x["selected"]),
            "tokens_selected": sum(x["tokens"] for x in out if x["selected"])}


async def hub_agent(url: str, commit: str, aid: str, lang: Optional[str] = None) -> Tuple[
        Optional[Repo], Dict[str, Any], Dict[str, Any]]:
    """(repo, index entry, preset) of one hub agent, at the reviewed commit."""
    if not is_index_url(url) and not _SHA.match(commit or ""):
        raise ApiError(422, "skills.collection_commit", "commit: the 40-hex commit of the preview")
    r, commit, base, idx = await _hub_from(url, commit, lang)
    a = next((x for x in idx["agents"] if x["id"] == aid), None)
    if a is None:
        raise ApiError(404, "agents.hub_not_found", "no such agent in the hub index")
    return r, a, await hub_agent_preset(base, a)


async def _hub_selected(url: str, commit: str, wanted: Dict[str, str], lang: Optional[str] = None,
                        files_reviewed: Optional[Dict[str, str]] = None) -> Tuple[
        str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    if not is_index_url(url) and not _SHA.match(commit or ""):
        raise ApiError(422, "skills.collection_commit", "commit: the 40-hex commit of the preview")
    r, commit, base, idx = await _hub_from(url, commit, lang)
    by = {h["id"]: h for h in idx["skills"]}
    lic = await repo_licence(r, commit) if r is not None else ""
    items = await _hub_download(base, [by[k] for k in sorted(wanted) if k in by], lic)
    skipped = [{"path": k, "reason": "skills.import_not_found"} for k in sorted(wanted) if k not in by]
    keep = []
    for it in items:
        if it["error"]:
            skipped.append({"path": it["path"], "reason": it["error"]})
        elif it["sha256"] != wanted.get(it["path"]):
            skipped.append({"path": it["path"], "reason": "skills.import_changed"})
        else:
            if r is not None:      # updates follow the branch, not the reviewed commit
                it["source_url"] = it["source_url"].replace(f"/{commit}/", f"/{r.ref}/", 1)
            reviewed = (files_reviewed or {}).get(it["path"])
            if reviewed is not None:      # SPEC §184: the whole folder, as reviewed
                try:
                    got = await _download_folder(base, by[it["path"]], reviewed)
                except ApiError as e:
                    skipped.append({"path": it["path"], "reason": e.code})
                    continue
                it["files"], it["has_scripts"] = got["files"], got["scripts"]
            keep.append(it)
    label = (r.label + (f"/{r.path}" if r.path else "")) if r is not None else \
        (urlsplit(url).netloc + urlsplit(url).path)[:200]
    return label, keep, skipped


async def fetch_selected(url: str, commit: str, folder: str, wanted: Dict[str, str],
                         kind: str = "skills", lang: Optional[str] = None,
                         files_reviewed: Optional[Dict[str, str]] = None) -> Tuple[
                             str, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(collection label, skills to store, skipped): the ticked paths (hub:
    ids), at the reviewed commit, kept only when the text is the reviewed one.
    `files_reviewed` (hub): per id, the digest of the folder the person reviewed;
    those skills come with their whole folder (each file's sha256 checked)."""
    if len(wanted) > max_skills():
        raise ApiError(422, "skills.collection_too_many", f"at most {max_skills()} skills per import")
    if kind == "hub" or is_index_url(url):
        return await _hub_selected(url, commit, wanted, lang, files_reviewed)
    r = parse(url)
    if not _SHA.match(commit or ""):
        raise ApiError(422, "skills.collection_commit", "commit: the 40-hex commit of the preview")
    folder = (folder or "").strip("/")
    if folder and folder != r.path and folder != (f"{r.path}/skills" if r.path else "skills"):
        raise ApiError(422, "skills.collection_folder", "folder: the one of the preview")
    bad = [p for p in wanted if not _ok_path(p) and p != "SKILL.md"]
    if bad:
        raise ApiError(422, "skills.collection_path", f"not a SKILL.md path: {bad[0][:80]}")
    lic = await repo_licence(r, commit)
    items = await _download(r, commit, folder, sorted(wanted), lic)
    keep: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    got = {it["path"] for it in items}
    for p in sorted(set(wanted) - got):
        skipped.append({"path": p, "reason": "skills.import_not_found"})
    for it in items:
        if it["error"]:
            skipped.append({"path": it["path"], "reason": it["error"]})
        elif it["sha256"] != wanted.get(it["path"]):
            skipped.append({"path": it["path"], "reason": "skills.import_changed"})
        else:
            it["source_url"] = _raw(r, r.ref, folder, it["path"])
            keep.append(it)
    return r.label + (f"/{folder}" if folder else ""), keep, skipped
