# SPDX-License-Identifier: MPL-2.0
"""ERI Chat reads GitHub for the person speaking (SPEC §89.6).

Read only: repositories, issues and pull requests. In the personal space,
with the person's own «Connetti GitHub» token — so ERI never sees more than
they can on GitHub. In a work space, only with the space's linked App
installation (what its owners chose to share with the team): a member's
personal GitHub never feeds a work-space conversation.

Offered only where it can be used (connected, or a space with an
installation), after every other built-in tool, so the prompt prefix of
everyone else is unchanged. What GitHub returns is external text: wrapped as
untrusted (SPEC §39). Nothing here writes; ERI Code's push/PR keeps its phone
approval, and the ticket tools keep their drafts.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlencode

from ..errors import ApiError
from ..tool_core import ServerTool, ToolContext, clip, register, report

NAMES = ("github_repos", "github_issues", "github_issue")
LIMIT = 30
BODY_SHOWN = 2000
COMMENTS_SHOWN = 10


def offer(p: Any, allowed_tools: Any) -> List[str]:
    """The GitHub tools for this turn: chat clients only (no closed channel
    profile), a person (not a service token, not a shared conversation), who
    connected GitHub — or a work space with a linked installation."""
    if p is None or allowed_tools is not None or getattr(p, "unrestricted", False):
        return []
    sp = getattr(p, "space", None)
    if sp is None and getattr(p, "speaker", ""):
        return []
    try:
        from ..code import github_users as gu
        if sp is not None:
            return list(NAMES) if gu.space_installations(sp.id) else []
        if not gu.available():
            return []
        r = gu.user_row(p.user_id)
        if r is not None and not r.get("broken"):
            return list(NAMES)
    except Exception:  # noqa: BLE001 - a store problem never breaks a turn: no tools
        return []
    return []


async def _token(ctx: ToolContext) -> Optional[Tuple[str, str]]:
    from ..code import github_app as ga
    from ..code import github_users as gu
    p = ctx.principal
    sp = getattr(p, "space", None)
    if sp is not None:
        for iid in sorted(gu.space_installations(sp.id)):
            return await ga.installation_token(iid), "installation"
        return None
    got = await gu.user_token(p.user_id)
    return (got[0], "user") if got is not None else None


NOT_CONNECTED = ("GitHub is not connected for this person. Tell them to tap «Connetti GitHub» in "
                 "Impostazioni → GitHub (Settings → GitHub), then ask again.")


def _repo(v: Any) -> Optional[Tuple[str, str]]:
    from ..code import forges
    parts = str(v or "").strip().removeprefix("https://github.com/").strip("/").split("/")
    if len(parts) != 2 or not all(forges.NAME_RX.match(x) for x in parts):
        return None
    return parts[0], parts[1].removesuffix(".git")


def _day(v: Any) -> str:
    return str(v or "")[:10]


async def _call(ctx: ToolContext, path: str) -> Tuple[Any, str]:
    from ..code import github_users as gu
    tok = await _token(ctx)
    if tok is None:
        raise LookupError(NOT_CONNECTED)
    report(source=f"github:{tok[1]}")
    return await gu.api("GET", path, tok[0]), tok[1]


def _err(e: ApiError) -> str:
    report(err=e.code)
    if e.code == "github.not_found":
        return "Not found on GitHub, or this repository is not shared with ERI's GitHub App."
    if e.code == "github.reconnect":
        return NOT_CONNECTED
    return f"GitHub error: {e.code}."


async def _repos(ctx: ToolContext, args: Dict[str, Any]) -> str:
    q = str(args.get("query") or "").strip().lower()
    from ..code import github_users as gu
    try:
        tok = await _token(ctx)
        if tok is None:
            return NOT_CONNECTED
        report(source=f"github:{tok[1]}")
        if tok[1] == "installation":
            d = await gu.api("GET", "/installation/repositories?per_page=100", tok[0])
            items = (d or {}).get("repositories") or []
        else:
            d = await gu.api("GET", "/user/repos?per_page=100&sort=updated", tok[0])
            items = d if isinstance(d, list) else []
    except LookupError as e:
        return str(e)
    except ApiError as e:
        return _err(e)
    if q:
        items = [r for r in items if q in str(r.get("full_name") or "").lower()
                 or q in str(r.get("description") or "").lower()]
    report(results=len(items))
    if not items:
        return "No repository found." if q else "No repository is shared with ERI's GitHub App."
    lines = [f"{r.get('full_name')} · {'private' if r.get('private') else 'public'} · "
             f"open issues {r.get('open_issues_count', 0)} · updated {_day(r.get('pushed_at') or r.get('updated_at'))}"
             + (f" · {str(r.get('description'))[:80]}" if r.get("description") else "")
             for r in items[:LIMIT]]
    more = f"\n(+{len(items) - LIMIT} more: narrow with query)" if len(items) > LIMIT else ""
    return clip("\n".join(lines) + more)


def _issue_line(i: Dict[str, Any]) -> str:
    pr = "[PR] " if "pull_request" in i else ""
    labels = ", ".join(str((lb or {}).get("name") or "") for lb in i.get("labels") or [])[:120]
    return (f"#{i.get('number')} {pr}{str(i.get('title') or '')[:150]} — {i.get('state')} · "
            f"@{(i.get('user') or {}).get('login') or '?'} · updated {_day(i.get('updated_at'))}"
            + (f" · labels: {labels}" if labels else ""))


async def _issues(ctx: ToolContext, args: Dict[str, Any]) -> str:
    rp = _repo(args.get("repo"))
    if rp is None:
        return "repo must be owner/name (e.g. acme/app)."
    state = str(args.get("state") or "open").lower()
    state = state if state in ("open", "closed", "all") else "open"
    kind = str(args.get("type") or "all").lower()
    try:
        limit = max(1, min(int(args.get("limit") or 20), LIMIT))
    except (TypeError, ValueError):
        limit = 20
    query = " ".join(str(args.get("query") or "").split())[:200]
    o, n = rp
    try:
        if query:
            q = f"repo:{o}/{n} {query}" + (f" state:{state}" if state != "all" else "") \
                + {"issue": " is:issue", "pr": " is:pr"}.get(kind, "")
            d, _ = await _call(ctx, "/search/issues?" + urlencode({"q": q, "per_page": limit}))
            items = (d or {}).get("items") or []
        else:
            d, _ = await _call(ctx, f"/repos/{quote(o)}/{quote(n)}/issues?"
                               + urlencode({"state": state, "per_page": 100 if kind != "all" else limit,
                                            "sort": "updated"}))
            items = d if isinstance(d, list) else []
            if kind == "issue":
                items = [i for i in items if "pull_request" not in i]
            elif kind == "pr":
                items = [i for i in items if "pull_request" in i]
    except LookupError as e:
        return str(e)
    except ApiError as e:
        return _err(e)
    items = items[:limit]
    report(results=len(items))
    if not items:
        return f"Nothing in {o}/{n} ({state})."
    return clip(f"{o}/{n}:\n" + "\n".join(_issue_line(i) for i in items))


async def _issue(ctx: ToolContext, args: Dict[str, Any]) -> str:
    rp = _repo(args.get("repo"))
    try:
        num = int(args.get("number") or 0)
    except (TypeError, ValueError):
        num = 0
    if rp is None or num <= 0:
        return "repo must be owner/name and number a positive integer."
    o, n = rp
    base = f"/repos/{quote(o)}/{quote(n)}"
    try:
        i, _ = await _call(ctx, f"{base}/issues/{num}")
        out = [_issue_line(i or {}), f"{(i or {}).get('html_url') or ''}"]
        if "pull_request" in (i or {}):
            pr, _ = await _call(ctx, f"{base}/pulls/{num}")
            pr = pr or {}
            out.append(f"PR: {'merged' if pr.get('merged') else pr.get('state')}"
                       f"{' · draft' if pr.get('draft') else ''} · {(pr.get('head') or {}).get('ref')} → "
                       f"{(pr.get('base') or {}).get('ref')} · +{pr.get('additions', 0)} −{pr.get('deletions', 0)} "
                       f"in {pr.get('changed_files', 0)} files")
        body = str((i or {}).get("body") or "").strip()
        if body:
            out.append("\n" + body[:BODY_SHOWN] + ("…" if len(body) > BODY_SHOWN else ""))
        if int((i or {}).get("comments") or 0):
            cs, _ = await _call(ctx, f"{base}/issues/{num}/comments?per_page=100")
            cs = (cs if isinstance(cs, list) else [])[-COMMENTS_SHOWN:]
            out.append(f"\nComments (last {len(cs)} of {(i or {}).get('comments')}):")
            out += [f"- @{(c.get('user') or {}).get('login') or '?'} {_day(c.get('created_at'))}: "
                    f"{' '.join(str(c.get('body') or '').split())[:300]}" for c in cs]
    except LookupError as e:
        return str(e)
    except ApiError as e:
        return _err(e)
    report(results=1)
    return clip("\n".join(out))


_REPO = {"type": "string", "description": "owner/name, e.g. acme/app"}

register(ServerTool(
    name="github_repos",
    description=("List the GitHub repositories the person shared with ERI («Connetti GitHub»): name, "
                 "visibility, open issues, last update. Use before github_issues when the repository is unclear."),
    parameters={"type": "object", "properties": {
        "query": {"type": "string", "description": "Optional filter on name or description"}}},
    handler=_repos, source="github", untrusted="GitHub", timeout_s=25.0,
    ability="GitHub issues and pull requests", idempotency="natural"))

register(ServerTool(
    name="github_issues",
    description=("List or search issues and pull requests of one GitHub repository (newest activity first). "
                 "Returns number, title, state, author, labels."),
    parameters={"type": "object", "required": ["repo"], "properties": {
        "repo": _REPO,
        "state": {"type": "string", "enum": ["open", "closed", "all"], "description": "Default open"},
        "type": {"type": "string", "enum": ["issue", "pr", "all"], "description": "Default all"},
        "query": {"type": "string", "description": "Optional search words (GitHub search syntax)"},
        "limit": {"type": "integer", "description": "1-30, default 20"}}},
    handler=_issues, source="github", untrusted="GitHub", timeout_s=25.0,
    ability="GitHub issues and pull requests", idempotency="natural"))

register(ServerTool(
    name="github_issue",
    description=("Read one GitHub issue or pull request: its text, state, the PR's branches and size, and the "
                 "last comments."),
    parameters={"type": "object", "required": ["repo", "number"], "properties": {
        "repo": _REPO, "number": {"type": "integer"}}},
    handler=_issue, source="github", untrusted="GitHub", timeout_s=25.0,
    ability="GitHub issues and pull requests", idempotency="natural"))
