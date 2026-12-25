# SPDX-License-Identifier: MPL-2.0
"""Requests a session raises that need the person's approval: PR, publish, full auto, host access, direct exec, merge."""
from __future__ import annotations

from typing import Any, Dict, Optional

from .. import approvals
from ..auth import Principal
from ..errors import ApiError
from .texts import TEXTS
from .texts import t
from .access import assistant
from .runner_client import RunnerError
from .session_store import CLOSED, can_manage
from .pr_state import _remember_approval, pr_status
import assist.code.runner_client as runner_client


async def request_pr(p: Principal, r: Dict[str, Any], finish: Dict[str, Any]) -> Dict[str, Any]:
    """Push the session branch + (draft) PR, after a phone approval. The target
    is a remote of the repo matching one of the owner's forge connections
    (`connection_id` / `remote` choose among them); with no connection at all
    the runner's own GitHub token is used (older setups)."""
    from . import forges
    live = await runner_client.runner("GET", f"/sessions/{r['id']}")
    if live.get("mode") != "worktree":
        raise ApiError(422, "code.pr_mode", "draft PRs are available for worktree sessions only")
    branch = live.get("branch") or ""
    cid, remote = finish.pop("connection_id", None), finish.pop("remote", None)
    for k in ("repo_name", "repo_owner", "private"):
        finish.pop(k, None)
    if r.get("space_id"):
        # SPEC §55: only the project's primary, through the space's connections
        from . import work
        pr = next((x for x in await work.projects(p) if x["id"] == r.get("project_id")), None)
        ts = work.targets(r["space_id"], live.get("remotes") or [], pr)
        target = forges.pick(ts, cid, remote)
        if target is None:
            raise ApiError(422, "code.no_target",
                           "no remote of this session is the project's primary repository "
                           "with a connection of the space")
    elif cid == "app":
        # SPEC §88: through the install's GitHub App — the runner asks for a
        # token for the session's own repository at push time
        from . import github_app
        if not await github_app.may_use(r["owner"]):
            raise ApiError(422, "code.no_target", "the GitHub App is not available for this session")
        target, cid = None, None
    else:
        target = forges.choose(r["owner"], live.get("remotes") or [], cid, remote)
    if target is None and (cid or remote):
        raise ApiError(422, "code.no_target", "no remote of this repository matches the chosen connection")
    where = (f"{target['provider']} {target['owner']}/{target['repo']}" if target
             else live.get("repo") or "")
    payload = {"session_id": r["id"], "action": "pr", "finish": {**finish, "action": "pr"}}
    if target:
        payload["target"] = {k: target[k] for k in ("connection_id", "owner", "repo")}
    res = await approvals.create_custom(
        p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "pr", branch,
        t("label_pr", branch=branch), payload,
        t("approval_pr_title", assistant=assistant(r.get("owner"))),
        t("approval_pr_body", branch=branch, repo=where, title=r.get("title") or ""),
        "eri-code", hold_for=p)
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    _remember_approval(r["id"], "pr", res["row"]["id"])
    return {"status": "approval_pending", "approval_id": res["row"]["id"], "target": target}


async def request_publish(p: Principal, r: Dict[str, Any], finish: Dict[str, Any]) -> Dict[str, Any]:
    """A `new` project: create a (private) repository on a forge, push `main`
    and set `origin` — only after a phone approval."""
    from . import forges
    if r.get("space_id"):
        raise ApiError(422, "code.publish_mode", "publishing to a new repository is for personal projects only")
    live = await runner_client.runner("GET", f"/sessions/{r['id']}")
    if live.get("mode") != "new":
        raise ApiError(422, "code.publish_mode", "publishing to a new repository is for new projects only")
    cid = str(finish.pop("connection_id", None) or "")
    conn = forges.get(r["owner"], cid) if cid else None
    if conn is None:
        raise ApiError(422, "code.connection_required", "choose a GitHub or Forgejo connection")
    if conn.get("kind") in forges.APP_KINDS:
        raise ApiError(422, "code.connection_app_publish",
                       "«Connetti GitHub» cannot create repositories: create it on GitHub, then clone it")
    name = str(finish.pop("repo_name", None) or live.get("path") or "").strip()
    owner = str(finish.pop("repo_owner", None) or conn.get("login") or "").strip()
    private = bool(finish.pop("private", True))
    finish.pop("remote", None)
    if not forges.NAME_RX.match(name) or (owner and not forges.NAME_RX.match(owner)):
        raise ApiError(422, "code.repo_name", "invalid repository name or owner")
    where = f"{conn['provider']} {owner}/{name}"
    res = await approvals.create_custom(
        p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "publish", where,
        t("label_publish", repo=where),
        {"session_id": r["id"], "action": "publish", "finish": {**finish, "action": "publish"},
         "target": {"connection_id": cid, "owner": owner, "repo": name, "private": private}},
        t("approval_publish_title", assistant=assistant(r.get("owner")), provider=conn["provider"]),
        t("approval_publish_body", repo=where, visibility=t("private" if private else "public"),
          title=r.get("title") or ""),
        "eri-code", hold_for=p)
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    _remember_approval(r["id"], "publish", res["row"]["id"])
    return {"status": "approval_pending", "approval_id": res["row"]["id"],
            "target": {"connection_id": cid, "provider": conn["provider"], "owner": owner, "repo": name,
                       "private": private}}


async def request_full_auto(p: Principal, r: Dict[str, Any]) -> Dict[str, Any]:
    """Request full_auto approval: first dry-run to check if available, then phone approval."""
    from .. import approval_policy_settings, spaces
    # open to everyone by default; an administrator may close it for a person (approval policy, `full_auto_allowed`)
    if not approval_policy_settings.full_auto_allowed(str(spaces.person(p) or p.user_id)):
        raise ApiError(403, "code.full_auto_not_allowed", "Full-auto is turned off for this person: ask an administrator")
    try:
        out = await runner_client.runner("POST", f"/sessions/{r['id']}/mode", {"code_mode": "full_auto", "dry_run": True})
    except RunnerError as e:
        if e.code == "mode.full_auto":
            raise ApiError(409, "code.mode_full_auto", e.message)
        raise

    # If changed is False, full_auto is already on
    if not out.get("changed"):
        return {"code_mode": "full_auto", "changed": False}

    # Ask for phone approval
    res = await approvals.create_custom(
        p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "full_auto",
        r.get("title") or "", t("label_full_auto", title=r.get("title") or ""),
        {"session_id": r["id"], "action": "full_auto", "by": spaces.person(p)},
        t("approval_full_auto_title", assistant=assistant(r.get("owner"))),
        t("approval_full_auto_body", title=r.get("title") or ""),
        "eri-code", hold_for=p)
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    _remember_approval(r["id"], "full_auto", res["row"]["id"])
    return {"status": "approval_pending", "approval_id": res["row"]["id"]}


async def request_host_access(p: Principal, r: Dict[str, Any], reason: str) -> Dict[str, Any]:
    """Enable host access for a session, after a phone approval. First a dry run
    to check if the person may enable it; if already on, return without asking."""
    from .. import spaces
    person = spaces.person(p)
    # the runner decides who may (SPEC §27.9): a refusal never reaches the phone
    work = {"manager": spaces.manager(p)} if r.get("space_id") else {}
    out = await runner_client.runner("POST", f"/sessions/{r['id']}/host-access",
                       {"enable": True, "by": person, "dry_run": True, "reason": reason, **work})
    # If already on, return immediately
    state = out.get("host_access", {}).get("state")
    if state in ("on", "always"):
        return {"status": "already_on", "host_access": out.get("host_access")}
    # Ask for phone approval
    project = r.get("project_id") or (r.get("title") or "")
    res = await approvals.create_custom(
        p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "host_access",
        project, t("label_host_access", title=r.get("title") or ""),
        {"session_id": r["id"], "action": "host_access", "by": person, "reason": reason, **work},
        t("approval_host_access_title", assistant=assistant(r.get("owner"))),
        t("approval_host_access_body", title=r.get("title") or "",
          reason=reason or t("host_access_default_reason")),
        "eri-code", hold_for=p)
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    _remember_approval(r["id"], "host_access", res["row"]["id"])
    return {"status": "approval_pending", "approval_id": res["row"]["id"]}


async def request_direct_exec(p: Principal, r: Dict[str, Any], command: str) -> Dict[str, Any]:
    """`!<command>` (SPEC §27.10): the owner's own freshly-typed `!` is itself
    the approval, so this calls the runner's `direct_exec` straight away —
    no `approvals.create_custom`, no phone, unlike `request_host_access`
    right above (which is the normal host_exec flow this one is explicitly
    NOT). The route below already proved `p` is the account owner, in their
    own personal space (`require_owner`, not `require_code`); this function
    re-asserts both facts one more time rather than trust the route forever
    keeps doing so, because the cost of checking twice is nothing next to
    what skipping it would be.
    """
    if r.get("space_id"):
        raise ApiError(403, "code.direct_exec_space", "the ! bypass is never available in a work space")
    if getattr(p, "space", None) is not None:
        raise ApiError(403, "code.direct_exec_space", "the ! bypass is never available in a work space")
    return await runner_client.runner("POST", f"/sessions/{r['id']}/direct-exec", {"command": command, "by": p.user_id})


async def request_merge(p: Principal, r: Dict[str, Any], method: Optional[str]) -> Dict[str, Any]:
    """Request merge approval. Requires PR to be merge_ready."""
    from .. import spaces
    if r["status"] in CLOSED and r["status"] != "finished":
        raise ApiError(409, "code.state", f"session is {r['status']}")
    if r.get("space_id"):
        if not can_manage(r, p):
            raise ApiError(403, "code.forbidden", "only the session author or space admin can merge")
    st = await pr_status(r)
    if not st.get("available"):
        raise ApiError(422, "code.pr_unavailable", st.get("reason") or "PR not available")
    if not st.get("merge_ready"):
        blockers = st.get("blockers") or []
        blocker_text = (", ".join(t(f"blocker_{b}") if f"blocker_{b}" in TEXTS else b for b in blockers)
                        if blockers else "unknown")
        raise ApiError(409, "code.merge_not_ready", f"PR not ready to merge: {blocker_text}")
    pr = st["pr"]
    person = spaces.person(p)
    res = await approvals.create_custom(
        p, {"channel": "code", "conversation_id": r.get("conversation_id")}, None, "code", "merge",
        str(pr.get("number") or ""),
        t("label_merge", number=pr.get("number") or ""),
        {"session_id": r["id"], "action": "merge", "method": method or "",
         "expected_sha": pr.get("head_sha") or "", "number": pr.get("number") or "",
         "by": person or ""},
        t("approval_merge_title", assistant=assistant(r.get("owner")), number=pr.get("number") or ""),
        t("approval_merge_body", title=pr.get("title") or "", branch=f"{pr.get('head') or '?'} → {pr.get('base') or '?'}",
          checks=f"{st.get('ci', {}).get('passed') or 0}/{st.get('ci', {}).get('total') or 0}",
          files=pr.get("changed_files") or 0),
        "eri-code", hold_for=p)
    if res.get("status") not in ("created", "duplicate"):
        raise ApiError(503, "code.approval_unavailable", f"cannot ask for the approval ({res.get('status')})")
    _remember_approval(r["id"], "merge", res["row"]["id"])
    return {"status": "approval_pending", "approval_id": res["row"]["id"]}


async def extend_session(p: Principal, r: Dict[str, Any]) -> Dict[str, Any]:
    """Extend session budget."""
    from .. import spaces
    if r["status"] in CLOSED:
        raise ApiError(409, "code.state", f"session is {r['status']}")
    if r.get("space_id"):
        if not can_manage(r, p):
            raise ApiError(403, "code.forbidden", "only the session author or space admin can extend")
    person = spaces.person(p)
    return await runner_client.runner("POST", f"/sessions/{r['id']}/extend",
                       {"by": person or ""})
