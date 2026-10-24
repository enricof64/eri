"""Git hosting (GitHub, Forgejo/Gitea): push, pull requests, repo creation.

Runs in code-runner only, never in the sandbox, and only when brain-assist asks
for it after a phone approval. brain-assist owns the tokens (encrypted at rest)
and hands one to the runner for a single request in a `Forge` object; the runner
keeps it in memory for that request and never writes it anywhere:

- git gets it as an `http.<base>/.extraHeader` through `GIT_CONFIG_*`
  environment variables of the one `git push` process — not in argv (visible
  in `ps`), not in a remote URL, not in `.git/config`, not in a credential
  helper's store;
- errors are passed through `redact()` before they reach a log or an API answer.

GitHub App (SPEC §88): with no connection from brain-assist, the runner asks
brain-assist for an installation token scoped to the session's repository
(`github_app_token`) right before the push or the PR, uses it for that call
and drops it; only when there is none does it use its own `CODE_GITHUB_TOKEN_FILE`.

Provider differences handled here:
- GitHub: `Authorization: Bearer`, draft PRs (`draft: true`), repo creation at
  `/user/repos` or `/orgs/{org}/repos`.
- Forgejo (and Gitea): `Authorization: token`, API under `/api/v1`. There is no
  draft flag in `CreatePullRequestOption`: a title starting with `WIP:` is the
  forge's own "work in progress" marker (blocks merging until removed).
"""
from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

log = logging.getLogger("code-runner.forges")
PROVIDERS = ("github", "forgejo")
WIP_PREFIX = "WIP: "
NAME_RX = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


class ForgeError(RuntimeError):
    pass


@dataclass
class Forge:
    provider: str            # github | forgejo
    api_url: str             # https://api.github.com | http://forgejo:3000/api/v1
    git_url: str             # where git pushes: https://github.com | http://forgejo:3000
    token: str = field(repr=False)
    username: str = ""       # login of the token (basic auth user for git)
    owner: str = ""          # repo owner (user or organisation)
    repo: str = ""
    public_url: str = ""     # what goes into `origin` and links (default git_url)
    private: bool = True

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            raise ForgeError("unknown provider")
        for u in (self.api_url, self.git_url, self.public_url or self.git_url):
            if urlsplit(u).scheme not in ("http", "https", "file"):
                raise ForgeError("forge URLs must be http(s)")
        self.api_url = self.api_url.rstrip("/")
        self.git_url = self.git_url.rstrip("/")
        self.public_url = (self.public_url or self.git_url).rstrip("/")
        for v in (self.owner, self.repo):
            if v and not NAME_RX.match(v):
                raise ForgeError("invalid owner or repository name")

    # ── URLs ────────────────────────────────────────────────────────────────
    def repo_git_url(self) -> str:
        return f"{self.git_url}/{self.owner}/{self.repo}.git"

    def repo_public_url(self) -> str:
        return f"{self.public_url}/{self.owner}/{self.repo}.git"

    def headers(self) -> Dict[str, str]:
        if self.provider == "github":
            return {"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28"}
        return {"Authorization": f"token {self.token}", "Accept": "application/json"}

    def redact(self, text: str) -> str:
        return redact(text, self.token)


def redact(text: str, *secrets: str) -> str:
    """`text` without any of `secrets` (and their basic-auth encodings)."""
    out = str(text or "")
    for s in secrets:
        if not s:
            continue
        variants = {s}
        for user in ("x-access-token", "oauth2", ""):
            variants.add(base64.b64encode(f"{user}:{s}".encode()).decode())
        for v in sorted(variants, key=len, reverse=True):
            out = out.replace(v, "***")
    return re.sub(r"(?i)(authorization:\s*(?:basic|bearer|token)\s+)\S+", r"\1***", out)


def git_auth_env(f: Forge) -> Dict[str, str]:
    """GIT_CONFIG_* variables for one git process: `safe.directory=*` plus the
    auth header, scoped to the forge's git base URL (git sends it only there)."""
    user = f.username or ("x-access-token" if f.provider == "github" else "oauth2")
    basic = base64.b64encode(f"{user}:{f.token}".encode()).decode()
    return {"GIT_CONFIG_COUNT": "2",
            "GIT_CONFIG_KEY_0": "safe.directory", "GIT_CONFIG_VALUE_0": "*",
            "GIT_CONFIG_KEY_1": f"http.{f.git_url}/.extraheader",
            "GIT_CONFIG_VALUE_1": f"Authorization: Basic {basic}"}


# ── remotes ─────────────────────────────────────────────────────────────────

def clean_url(url: str) -> str:
    """A remote URL without credentials (`https://user:pw@host/...`)."""
    url = (url or "").strip()
    if "://" in url:
        p = urlsplit(url)
        if p.username or p.password:
            host = p.hostname or ""
            if p.port:
                host += f":{p.port}"
            return p._replace(netloc=host).geturl()
    return url


def parse_remotes(config_lines: str) -> List[Dict[str, str]]:
    """`git config --get-regexp '^remote\\..*\\.url$'` -> [{name, url}] (clean)."""
    out: List[Dict[str, str]] = []
    for line in (config_lines or "").splitlines():
        key, _, url = line.strip().partition(" ")
        if key.startswith("remote.") and key.endswith(".url") and url:
            out.append({"name": key[len("remote."):-len(".url")], "url": clean_url(url)})
    out.sort(key=lambda r: (r["name"] != "origin", r["name"]))
    return out


# ── HTTP API ────────────────────────────────────────────────────────────────

async def _post(f: Forge, path: str, body: Dict[str, Any], client: Any = None) -> Tuple[int, Any]:
    import httpx
    own = client is None
    c = client or httpx.AsyncClient(timeout=30, follow_redirects=False)
    try:
        r = await c.post(f"{f.api_url}{path}", headers=f.headers(), json=body)
    except Exception as e:  # noqa: BLE001
        raise ForgeError(f"{f.provider} unreachable ({type(e).__name__})")
    finally:
        if own:
            await c.aclose()
    try:
        data = r.json()
    except ValueError:
        data = {}
    return r.status_code, data


def _api_message(data: Any) -> str:
    if isinstance(data, dict):
        msg = data.get("message") or ""
        errs = data.get("errors")
        if isinstance(errs, list) and errs:
            msg += " " + "; ".join(str(e.get("message") if isinstance(e, dict) else e) for e in errs[:3])
        return str(msg)[:300]
    return ""


async def open_pr(f: Forge, head: str, base: str, title: str, body: str, client: Any = None) -> str:
    """Draft PR on GitHub, `WIP:` PR on Forgejo. Returns its web URL."""
    title = (title or "").strip()[:200] or head
    payload: Dict[str, Any] = {"head": head, "base": base, "body": (body or "")[:6000]}
    if f.provider == "github":
        payload.update(title=title, draft=True)
    else:
        payload["title"] = title if title.upper().startswith("WIP") else WIP_PREFIX + title
    st, data = await _post(f, f"/repos/{f.owner}/{f.repo}/pulls", payload, client)
    if st >= 300:
        raise ForgeError(f.redact(f"{f.provider} PR creation failed: HTTP {st} {_api_message(data)}".strip()))
    return str((data or {}).get("html_url") or "")


async def create_repo(f: Forge, description: str = "", client: Any = None) -> Dict[str, Any]:
    """Create `owner/repo` (private by default), empty (no auto-init)."""
    if not f.repo:
        raise ForgeError("repository name missing")
    under_org = bool(f.owner) and f.username and f.owner.lower() != f.username.lower()
    path = f"/orgs/{f.owner}/repos" if under_org else "/user/repos"
    body = {"name": f.repo, "private": bool(f.private), "description": (description or "")[:250],
            "auto_init": False}
    st, data = await _post(f, path, body, client)
    if st in (409, 422) and "exist" in _api_message(data).lower() + str(data).lower():
        raise ForgeError(f"a repository named {f.owner or f.username}/{f.repo} already exists")
    if st >= 300:
        raise ForgeError(f.redact(f"{f.provider} repository creation failed: HTTP {st} {_api_message(data)}".strip()))
    full = str((data or {}).get("full_name") or "")
    if "/" in full:
        f.owner, f.repo = full.split("/", 1)
    elif not f.owner:
        f.owner = f.username
    return {"full_name": f"{f.owner}/{f.repo}", "html_url": str((data or {}).get("html_url") or ""),
            "private": bool((data or {}).get("private", f.private))}


ASSIST_TRANSPORT: Any = None   # tests inject an httpx.MockTransport


async def github_app_token(assist_url: str, runner_token: str, session_id: str, owner: str,
                           repo: str) -> Optional[str]:
    """brain-assist's GitHub App token for `owner/repo` (SPEC §88), or None
    when the App cannot be used here (off, not set up, not installed on the
    repository, not this owner's, brain-assist unreachable): the caller then
    falls back to its own token. Never logs nor returns anything but the token."""
    if not (assist_url and runner_token):
        return None
    import httpx
    try:
        async with httpx.AsyncClient(transport=ASSIST_TRANSPORT, timeout=30, follow_redirects=False) as c:
            r = await c.post(f"{assist_url}/v1/code/github-app/token",
                             headers={"Authorization": f"Bearer {runner_token}"},
                             json={"session_id": session_id, "owner": owner, "repo": repo})
    except Exception as e:  # noqa: BLE001
        log.warning("github app token: brain-assist unreachable (%s)", type(e).__name__)
        return None
    if r.status_code != 200:
        try:
            code = ((r.json() or {}).get("error") or {}).get("code") or ""
        except ValueError:
            code = ""
        log.info("github app token for %s/%s: none (HTTP %s %s)", owner, repo, r.status_code, code)
        return None
    try:
        tok = str((r.json() or {}).get("token") or "")
    except ValueError:
        return None
    return tok or None


def from_dict(d: Optional[Dict[str, Any]]) -> Optional[Forge]:
    if not d:
        return None
    keys = Forge.__dataclass_fields__
    return Forge(**{k: v for k, v in d.items() if k in keys and v is not None})
