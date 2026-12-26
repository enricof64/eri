# SPDX-License-Identifier: MPL-2.0
"""Host access: grants, audit, the host tool flow."""

from __future__ import annotations

import asyncio
import json
import os
import posixpath
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from . import allowlist, approval_policy, asklist, autorules, classic_params
from . import engine as engines
from . import fullauto, hostd, hostops, modes, protectedwrite, readonly, taint, workspace
from . import approvalguard
from .session_common import (
    HOST_ENABLE_MAX_DENIALS,
    ModeError,
    _clip,
    log,
    summarize_args,
)
from .session_model import (
    Session,
)
from .session_text import (
    host_access_public,
    host_grant_applies,
)


class HostMixin:
    """Host access: grants, audit, the host tool flow."""

    # ── host tools (SPEC §27, §27.7) ────────────────────────────────────────
    @staticmethod
    def project_of(sess: Any) -> str:
        """The top-level project of a session (worktree mode: the main repo)."""
        ws = getattr(sess, "ws", None)
        if ws is None:
            return ""
        return os.path.basename((getattr(ws, "repo", None) or getattr(ws, "path", "") or "").rstrip("/"))

    def host_allowed(self, sess: Any) -> bool:
        """The session has the host tools now: by project (`host_always`),
        through a grant (SPEC §27.9), or — SPEC §25.22, one capability set in
        every mode — from the start in every personal session of a person who
        may use them (each action then follows the mode's ask list)."""
        meta = getattr(sess, "meta", None) or {}
        if not self.host_person_ok(sess):
            return False          # the person comes FIRST: a project, a grant or the default never gives the server to a member
        return (self.host_always(sess) or self._grant_applies(sess)
                or (self.s.host_default_on and not meta.get("space_id") and not meta.get("host_off")
                    and not self.host_request_problem(sess)))

    def host_person_ok(self, sess: Any, person: Optional[str] = None) -> bool:
        """May THIS person use the server's tools at all, whatever the project, the grant or the defaults say (server-side, not
        a client's word). `CODE_HOST_OWNERS`, when set, is the list. When it is empty that does NOT mean «everybody»: only an
        administrator (the `admin` the session was created with, `meta.approval_policy`, set by brain-assist from its own
        roles) or the full-access owner. Fail closed: no valid policy in the session, no host tools."""
        who = (person if person is not None else self.host_person(sess)).strip().lower()
        if not who:
            return False
        meta = getattr(sess, "meta", None) or {}
        if self.s.host_owners:
            return who in self.s.host_owners
        if self.s.full_access and self.s.full_access_owner and who == self.s.full_access_owner.strip().lower():
            return True
        if meta.get("space_id"):
            return False          # a work space: only the owners above (SPEC §143)
        pol = approval_policy.from_meta(meta)
        return bool(pol.admin and not pol.invalid and who == self.host_person(sess))

    @staticmethod
    def _grant_applies(sess: Any) -> bool:
        return host_grant_applies(sess) is not None

    def host_always(self, sess: Any) -> bool:
        """Host tools by project: only the projects of CODE_HOST_PROJECTS
        (default `server`). Every other session starts WITHOUT them: one on an
        ordinary repo may read untrusted text (issues, READMEs, mail pasted in
        a prompt), so a root command there needs the owner to turn the tools
        on first (§27.9). Fail closed: no workspace = no host tools."""
        if (getattr(sess, "meta", None) or {}).get("space_id"):
            return False      # never «always» in a work space (SPEC §55); on request only (§143)
        allowed = self.s.host_projects
        if "*" in allowed:
            return True
        name = self.project_of(sess)
        return bool(name) and name in allowed

    # ── host tools on request (SPEC §27.9) ──────────────────────────────────
    @staticmethod
    def host_person(sess: Any) -> str:
        """The PERSON the session acts for: in a work space the viewer who
        drives it (the row's owner is the work scope), else its owner."""
        meta = getattr(sess, "meta", None) or {}
        who = ((meta.get("viewer") or getattr(sess, "actor", "")) if meta.get("space_id")
               else getattr(sess, "owner", ""))
        return str(who or "").strip().lower()

    def host_space_owners(self) -> Tuple[str, ...]:
        """Who may get the server tools in a work space (SPEC §143): the
        server's owners (CODE_HOST_OWNERS), else the full-access profile
        (CODE_FULL_ACCESS_OWNER, when full access is on), else nobody."""
        if self.s.host_owners:
            return tuple(self.s.host_owners)
        if self.s.full_access and self.s.full_access_owner:
            return (self.s.full_access_owner.strip().lower(),)
        return ()

    def host_request_problem(self, sess: Any, person: Optional[str] = None,
                             manager: Optional[bool] = None) -> str:
        """Why the host tools cannot be turned on in this session ('' = they can).
        `manager`: in a work space, whether `person` is an owner/admin of the
        space (brain-assist says so; None = the session's driver's, as last
        reported in `meta.space_manager`)."""
        who0 = (person if person is not None else self.host_person(sess)).strip().lower()
        if not self.host_person_ok(sess, who0):
            return ("the server's tools are for the server's owners and administrators "
                    "(CODE_HOST_OWNERS, or an administrator account)")
        if self.host_always(sess):
            return ""
        if not self.s.host_on_request:
            return "server tools on request are disabled on this server (CODE_HOST_ON_REQUEST)"
        if getattr(sess, "ws", None) is None:
            return "the session has no workspace"
        if getattr(sess, "status", "") in ("finished", "discarded"):
            return "the session is closed"
        who = (person if person is not None else self.host_person(sess)).strip().lower()
        owners = self.s.host_owners
        meta = getattr(sess, "meta", None) or {}
        if meta.get("space_id"):
            # SPEC §143: an owner/admin of the space who is also the server's owner
            if not who or who not in self.host_space_owners():
                return ("in a work space only the server's owner (CODE_HOST_OWNERS) may turn the "
                        "server tools on")
            if manager is None:
                manager = bool(meta.get("space_manager")) and who == self.host_person(sess)
            if not manager:
                return "in a work space only an owner or admin of the space may turn the server tools on"
        elif owners and who not in owners:
            return "only the server's owner (CODE_HOST_OWNERS) may turn the server tools on"
        return ""

    def _refresh_host(self, sess: Session) -> None:
        sess.host_always = self.host_always(sess)
        sess.host_tools = self.host_allowed(sess)
        sess.host_request_why = "" if sess.host_tools else self.host_request_problem(sess)
        sess.perm_options = self.permission_options(sess)

    def _host_audit(self, sess: Session, rec: Dict[str, Any]) -> None:
        """One JSON line per grant/revoke in `<state>/host-access.jsonl`,
        flushed to disk. Raises OSError: a grant that cannot be audited is
        not given (fail closed)."""
        row = {"ts": round(time.time(), 3), "session": sess.id, "project": self.project_of(sess),
               "owner": sess.owner, "space": (sess.meta or {}).get("space_id") or None, **rec}
        path = os.path.join(self.s.state_dir, "host-access.jsonl")
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())

    async def grant_host(self, sess: Session, by: str, via: str, request_id: str,
                         reason: str = "", manager: Optional[bool] = None) -> Dict[str, Any]:
        """Turn the host tools on for this session, AFTER the owner approved it
        on the phone (`request_id`: the approval). Never called on the
        model's word alone."""
        if not request_id:
            raise ModeError("host.approval", "turning the server tools on needs a phone approval", 403)
        why = self.host_request_problem(sess, by, manager)
        if why:
            raise ModeError("host.forbidden", why, 403)
        if sess.meta.get("space_id"):
            # SPEC §143: the grant is the person's; they now drive the server work
            sess.meta["viewer"] = by.strip().lower()
            if manager is not None:
                sess.meta["space_manager"] = bool(manager)
        until = time.time() + self.s.host_grant_hours * 3600
        g = {"until": round(until, 3), "by": by.strip().lower(), "via": via, "request_id": request_id,
             "at": round(time.time(), 3)}
        self._host_audit(sess, {"event": "grant", **g, "reason": _clip(reason, 300)})
        sess.meta["host_grant"] = g
        sess.meta.pop("host_off", None)
        sess.meta.pop("host_denied", None)
        self._refresh_host(sess)
        self.save(sess)
        await self.emit(sess, {"type": "host_access", "state": "on", "until": g["until"], "by": g["by"]})
        return host_access_public(sess)

    async def revoke_host(self, sess: Session, by: str) -> Dict[str, Any]:
        """Turn them off at once (no approval: it only takes power away).
        Calls already running finish; every later host call is refused."""
        had = sess.meta.pop("host_grant", None)
        sess.meta["host_off"] = True       # also the default «on» of SPEC §25.22, until turned on again
        try:
            self._host_audit(sess, {"event": "revoke", "by": by.strip().lower(), "had": had is not None})
        except OSError:
            log.exception("session %s: host access revoke not audited", sess.id)
        self._refresh_host(sess)
        self.save(sess)
        await self.emit(sess, {"type": "host_access", **host_access_public(sess)})
        return host_access_public(sess)

    async def host_access(self, sid: str, enable: bool, by: str, approval_id: str = "",
                          reason: str = "", dry_run: bool = False,
                          manager: Optional[bool] = None) -> Dict[str, Any]:
        """`POST /sessions/{id}/host-access`: brain-assist after the owner's
        phone approval (enable), the app's «Revoca» (disable), or a check
        before asking the phone (`dry_run`)."""
        sess = self.get(sid)
        if not enable:
            return {"host_access": await self.revoke_host(sess, by)}
        if self.host_allowed(sess):
            return {"host_access": host_access_public(sess)}
        if dry_run:
            why = self.host_request_problem(sess, by, manager)
            if why:
                raise ModeError("host.forbidden", why, 403)
            return {"host_access": host_access_public(sess), "ok": True}
        return {"host_access": await self.grant_host(sess, by, "app", approval_id, reason, manager)}

    def set_driver(self, sess: Session, person: str, manager: Optional[bool]) -> None:
        """A work-space member sent a message (brain-assist SPEC §55): they
        drive the session now, with their role in the space. A server grant
        of another person stops applying (`_grant_applies`)."""
        if not (sess.meta or {}).get("space_id"):
            return
        who = (person or "").strip().lower()
        if not who:
            return
        changed = who != sess.meta.get("viewer") or (manager is not None
                                                     and bool(manager) != bool(sess.meta.get("space_manager")))
        if not changed:
            return
        sess.meta["viewer"] = who
        sess.meta["space_manager"] = bool(manager)
        self._refresh_host(sess)
        self.save(sess)

    @staticmethod
    def _scratch_note(sess: Session) -> str:
        d = fullauto.scratch_dir(str(getattr(sess, "id", "") or ""))
        return (f"Your scratch folder on the server is {d}/ (created on first use, root only): put your own temporary "
                "files there; writing, mv and rm inside it need no approval. Delete them when you are done." if d else "")

    async def _host_enable(self, sess: Session, reason: str) -> Dict[str, Any]:
        """The agent's `enable_host_tools`: a phone approval, never automatic
        (not in Auto, not in Bypass). The agent may have read untrusted text
        before asking, so only the person on the phone can say yes."""
        activate = list(engines.HOST_TOOLS)
        if self.host_allowed(sess):
            return {"ok": True, "output": "The server tools are already on in this session. " + self._scratch_note(sess),
                    "activate": activate}
        why = self.host_request_problem(sess)
        if why:
            return {"ok": False, "error": f"cannot turn the server tools on: {why}. Do not retry; tell the owner."}
        if int(sess.meta.get("host_denied") or 0) >= HOST_ENABLE_MAX_DENIALS:
            return {"ok": False, "error": "the owner already refused server access in this session. Do not "
                                          "ask again; continue without the server or stop and explain."}
        why_text = " ".join(str(reason or "").split())[:300] or "(no reason given)"
        project = self.project_of(sess) or "?"
        hours = self.s.host_grant_hours
        args = (f"Reason: {why_text}\n"
                f"For this session only, {hours:g} h, revocable from the app.\n"
                "Reads (files, logs, docker ps/inspect) then run without asking; every write and every "
                "command that is not read-only still asks you, also in Auto.\n"
                "The agent may have read untrusted text (issues, READMEs, web pages): approve only if you "
                "want it to work on the server.")
        approved, rid, why_no = await self._ask_owner(
            sess, engines.HOST_ENABLE_TOOL, _clip(f"ERI Code on {project} asks for access to the server: "
                                                  f"{why_text}", 160), args)
        if not approved:
            if approvalguard.is_limit(why_no):
                return {"ok": False, "error": approvalguard.limit_text(why_no)}
            sess.meta["host_denied"] = int(sess.meta.get("host_denied") or 0) + 1
            self.save(sess)
            return {"ok": False, "error": self.refused_text(
                why_no, "Not approved by the owner. Do not retry; continue without the "
                        "server or stop and explain.")}
        try:
            await self.grant_host(sess, self.host_person(sess), "agent", rid, why_text)
        except OSError:
            log.exception("session %s: host access grant not audited", sess.id)
            return {"ok": False, "error": "server access refused: the audit log cannot be written (fail "
                                          "closed). Tell the owner."}
        except ModeError as e:
            return {"ok": False, "error": f"cannot turn the server tools on: {e}. Do not retry."}
        until = time.strftime("%H:%M UTC", time.gmtime(float(sess.meta["host_grant"]["until"])))
        return {"ok": True, "activate": activate, "output": (
            f"Server access approved for this session until {until}. host_ls, host_read, host_exec and "
            "host_write are available (if they are not in your tool list yet, they will be from the next "
            "message). Reads run at once; every write and every command that is not read-only still needs "
            "the owner's approval, in every mode. " + self._scratch_note(sess))}

    async def _host_call(self, action: str, req: Dict[str, Any],
                         meta: Dict[str, Any], signed: bool = False) -> Dict[str, Any]:
        """Run a host action: through code-hostd when configured (production),
        else in this process (legacy: server root bind-mounted at /host)."""
        if signed and action == "execute" and self.s.hostd_socket:
            # a phone approval (or a session rule born from one, or the owner's own typed command): the broker
            # only believes it with this HMAC (audit 2026-12-04, N3). auto:/semiauto:/fullauto: ids are not signed:
            # the broker re-derives them from its own policy.
            meta = hostd.sign(req, meta)
        if not self.s.hostd_socket:
            if action == "preview":
                return await asyncio.to_thread(hostops.approval_preview, req)
            return await asyncio.to_thread(hostops.execute, req, bool(meta.get("approval")))
        timeout = 60.0
        if req.get("op") == "exec":
            try:
                t = int(req.get("timeout") or hostops.DEFAULT_TIMEOUT)
            except (TypeError, ValueError):
                t = hostops.DEFAULT_TIMEOUT
            timeout = min(max(5, t), hostops.EXEC_TIMEOUT) + 30.0
        try:
            return await asyncio.to_thread(hostd.call, self.s.hostd_socket, action, req, meta, timeout)
        except hostd.BrokerError as e:
            log.warning("host broker: %s", e)
            return {"ok": False, "error": f"host access unavailable ({e}). Do not retry; tell the owner "
                                          "that code-hostd is not running."}

    def untrusted_roots(self) -> List[str]:
        """Server trees the sandbox can write (planted symlinks): the projects
        root and the runner state, as runner and as Docker-host paths."""
        return list(dict.fromkeys((self.s.root, self.s.host_root, self.s.state_dir, self.s.host_state_dir)))

    def _session_paths(self, sess: Session) -> tuple:
        """The session's worktree and repository, as runner and Docker-host paths."""
        ws = sess.ws
        out = []
        for p in (getattr(ws, "path", "") or "", getattr(ws, "repo", "") or ""):
            if p:
                out.append(p)
                try:
                    out.append(self.s.host_path(p))
                except Exception:  # noqa: BLE001
                    pass
        return tuple(dict.fromkeys(out))

    def _own_paths(self, sess: Session) -> tuple:
        """The session's OWN worktree (not the repository it belongs to), as runner and Docker-host paths (SPEC §855)."""
        p = getattr(getattr(sess, "ws", None), "path", "") or ""
        out = []
        if p:
            out.append(p)
            try:
                out.append(self.s.host_path(p))
            except Exception:  # noqa: BLE001
                pass
        return tuple(dict.fromkeys(out))

    def _own_root(self, sess: Session, path: str) -> str:
        """The own worktree path (runner or Docker-host view) that contains `path`, '' when none does."""
        n = posixpath.normpath(str(path or "/"))
        for o in self._own_paths(sess):
            o = posixpath.normpath(o)
            if len(o) > 1 and (n == o or n.startswith(o.rstrip("/") + "/")):
                return o
        return ""

    @staticmethod
    def _repo_slug(sess: Session) -> str:
        """`owner/repo` of the session's origin, "" when unknown."""
        for r in (getattr(sess.ws, "extra", None) or {}).get("remotes") or []:
            if str(r.get("name") or "") == "origin":
                m = re.search(r"[:/]([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$", str(r.get("url") or ""))
                if m:
                    return f"{m.group(1)}/{m.group(2)}"
        return ""

    def _taint_exec(self, sess: Session, req: Dict[str, Any]) -> None:
        """A server command that fetches what strangers wrote (a forge CLI, an HTTP client) taints the session (see `taint.py`)."""
        prog = taint.command_fetches(str(req.get("command") or ""))
        if prog and taint.mark(sess.meta, "forge" if prog in ("gh", "glab", "tea", "hub") else "net", time.time()):
            self.save(sess)

    async def _host(self, sess: Session, ev: Dict[str, Any]) -> Dict[str, Any]:
        tok = classic_params.use(classic_params.from_meta(getattr(sess, "meta", None)))
        ptok = approval_policy.use(approval_policy.from_meta(getattr(sess, "meta", None)))
        try:
            return await self._host_inner(sess, ev)
        finally:
            approval_policy.restore(ptok)
            classic_params.restore(tok)

    async def _host_inner(self, sess: Session, ev: Dict[str, Any]) -> Dict[str, Any]:
        """The sandbox's host_* tools (SPEC §27, §27.8). Only in the projects of
        CODE_HOST_PROJECTS. The verdict is the host side's result JSON.

        - host_ls / host_read: instant; a path of the secrets denylist asks
          the owner (any permission mode) and is then read with that approval;
        - host_exec: a provably read-only command (`readonly.classify`, host
          flavour) runs at once and is logged «auto (sola lettura)»; anything
          else gets a category (`fullauto.host_exec_class`: plain, destructive,
          cannot be checked, /boot, protected path, ERI Code's own services)
          and the mode's ask list decides (`asklist.verdict`); Plan refuses it;
        - host_write: the same with HOST_WRITE / HOST_BOOT; `.bak` and the same
          inode are automatic (`hostops`).
        An approval the mode gives by itself carries an id `semiauto:…` /
        `fullauto:…` that code-hostd checks again (`hostd.handle`)."""
        # `_approved_target` (and any other `_` key) is the runner's, never the sandbox's
        req = {k: v for k, v in (ev.get("req") or {}).items() if not str(k).startswith("_")}
        op = str(req.get("op") or "")
        project = self.project_of(sess)
        if op == "enable":
            return await self._host_enable(sess, str(req.get("reason") or ""))
        if not self.host_allowed(sess):
            why = self.host_request_problem(sess)
            hint = ("ask the owner with enable_host_tools" if not why
                    else f"{why}; server work happens in the `server` project "
                         f"(allowed: {', '.join(self.s.host_projects) or 'none'})")
            return {"ok": False, "error": f"host tools are off in this session (project {project or '?'!r}): "
                                          f"{hint}. Do not retry them; tell the owner."}
        meta = {"session": str(getattr(sess, "id", "") or ""), "project": project}
        perm = modes.perm_of(sess)
        await self._circumvention_check(sess, op, req)
        if op in ("ls", "read"):
            res = await self._host_call("execute", req, meta)
            if not res.get("protected"):
                return res
            prev = await self._host_call("preview", req, meta)
            if "reason" not in prev:
                return {"ok": False, "error": prev.get("error") or res.get("error") or "host preview failed"}
            mode = modes.code_mode_of(sess)
            if asklist.verdict(mode, asklist.HOST_PROTECTED_READ) == "auto":
                what = prev.get("args") or summarize_args(f"host_{op}", req)
                await self._auto_approved(sess, f"host_{op}", what, prev["reason"])
                self._risky(sess, asklist.HOST_PROTECTED_READ, f"host_{op}", what, "auto")
                return await self._host_call("execute", req, {**meta, "approval": self._mode_approval(mode)}, signed=True)
            approved, rid, why_no = await self._ask_owner(sess, f"host_{op}", prev["reason"],
                                                          prev.get("args") or "", category=asklist.HOST_PROTECTED_READ)
            if not approved:
                self._host_refused(sess, prev["reason"], str(req.get("path") or ""))
                return {"ok": False, "error": self.refused_text(
                    why_no, f"Not approved by the owner ({prev['reason']}). Do not retry; "
                            "find another way or stop and explain.")}
            return await self._host_call("execute", req, {**meta, "approval": rid}, signed=True)
        if op == "exec":
            admin = bool(approval_policy.current().admin)
            # a member gets the STRICT classifier (form (a), SPEC §998.4): no `$(…)`, `$?`, here-document, inline interpreter or
            # curl; an administrator keeps the wider one, under a signed id the broker checks with the wider one
            v = readonly.classify(str(req.get("command") or ""), host=True, cwd=str(req.get("cwd") or "/"),
                                  untrusted=self.untrusted_roots(), strict=not admin)
            if v.readonly:
                self._taint_exec(sess, req)
                summary = summarize_args("host_exec", req)
                await self._auto_approved(sess, "host_exec", summary, "read-only", read_only=True, note=v.note)
                if admin:
                    return await self._host_call("execute", {**req, "command": v.command},
                                                 {**meta, "approval": f"adminread:{uuid.uuid4().hex[:12]}"}, signed=True)
                return await self._host_call("execute", {**req, "command": v.command},
                                             {**meta, "approval": f"auto:readonly:{uuid.uuid4().hex[:12]}"})
        if op in ("write", "exec") and perm == "plan":
            what = "a server file" if op == "write" else "a command that is not read-only"
            return {"ok": False, "error": f"{modes.PLAN_PERM_REASON} host_{op} of {what} is refused; "
                                          "put it in the plan instead. Do not retry it."}
        if op not in ("write", "exec"):
            return await self._host_call("execute", req, meta)
        if op == "exec":
            why_not = autorules.host_git_workaround(str(req.get("command") or ""), str(req.get("cwd") or ""),
                                                    self._session_paths(sess), self._repo_slug(sess))
            if why_not:
                return {"ok": False, "error": f"refused: {why_not}. Do not retry it through the server; if a "
                                              "tool refuses, stop and tell the owner why."}
        if op == "exec" and hostops.forbidden_reason(str(req.get("command") or "")):
            return {"ok": False, "error": f"refused: {hostops.forbidden_reason(str(req.get('command') or ''))}. "
                                          "Do not retry it; tell the owner."}
        if op == "exec":
            # curl never reads ~/.curlrc and never leaves http(s): the hardened text is what is previewed, signed and checked again
            req = {**req, "command": fullauto.harden_curl(str(req.get("command") or ""))}
        # the card shows what will change: a write's diff, an exec's whole command
        prev = await self._host_call("preview", req, meta)
        if "reason" not in prev:          # broker down / error: fail closed, no card
            return {"ok": False, "error": prev.get("error") or "host preview failed"}
        reason = prev["reason"]
        mode = modes.code_mode_of(sess)
        own_exec = False
        if op == "exec":
            cat, why = fullauto.host_exec_class(str(req.get("command") or ""), self.s.protected_containers,
                                                session=meta["session"], cwd=str(req.get("cwd") or ""))
            root = self._own_root(sess, str(req.get("cwd") or ""))
            own = allowlist.own_roots(root, meta["session"])
            if approval_policy.current().admin and cat in (asklist.HOST_EXEC, asklist.HOST_FILE_WRITE, asklist.HOST_DESTRUCTIVE, asklist.HOST_NET_WRITE):
                # SPEC §998.5: the forms the allowlist POSITIVELY recognises (the session's own tools, installs, cp/mv, fetch, a
                # structured curl GET) are not asked for an administrator either; the broker re-judges them with the signed root.
                # What no form recognises keeps the category the classifier gave it.
                cat2, _form = allowlist.member_exec_category(cat, str(req.get("command") or ""), str(req.get("cwd") or ""), own)
                if cat2 in (asklist.HOST_OWN, asklist.HOST_OWN_REWRITE, asklist.NET_READ):
                    cat = cat2
                    if cat2 != asklist.NET_READ:
                        req["_own_root"] = root
            if not approval_policy.current().admin:
                # a member: nothing runs by itself unless a form of the positive allowlist recognises the whole command
                # (SPEC §998.4); the broker calls the same function with the same root. What no form matched asks.
                cat0 = cat
                cat, form = allowlist.member_exec_category(cat, str(req.get("command") or ""), str(req.get("cwd") or ""), own)
                if cat in (asklist.HOST_OWN, asklist.HOST_OWN_REWRITE):
                    req["_own_root"] = root
                elif cat == asklist.HOST_UNCHECKED and cat0 != asklist.HOST_UNCHECKED:
                    why = "a command that is not one of the forms ERI Code runs by itself for a member"
            elif cat == asklist.HOST_EXEC and (autorules.host_own_exec(str(req.get("command") or ""), str(req.get("cwd") or ""),
                                                                     self._own_paths(sess))
                                             or fullauto.plain_read(str(req.get("command") or ""))):
                cat = asklist.HOST_OWN          # tests, build, lint, git add/commit in the session's own worktree (SPEC §855), a plain read
                own_exec = True                 # signed as `:own:` so code-hostd judges it the same way (an unclassified command asks)
            elif cat == asklist.HOST_FILE_WRITE and autorules.host_own_file_write(
                    str(req.get("command") or ""), str(req.get("cwd") or ""), self._own_paths(sess)):
                cat = asklist.HOST_OWN          # `sed -i` / `tee` / `>` on files of the session's own worktree
            elif cat == asklist.HOST_DESTRUCTIVE and autorules.host_own_rewrite(
                    str(req.get("command") or ""), str(req.get("cwd") or ""), self._own_paths(sess)):
                cat = asklist.HOST_OWN_REWRITE  # rm / git reset --hard … inside the own worktree: snapshot first, then no tap
        else:
            why = (fullauto.host_write_risk(str(req.get("path") or ""))
                   or fullauto.host_write_risk(str(prev.get("target") or "")))
            cat = asklist.HOST_BOOT if why else asklist.HOST_WRITE
            target = hostops._server_path(str(prev.get("target") or req.get("path") or ""))
            pw = protectedwrite.write_reason(str(req.get("path") or ""), str(prev.get("target") or ""),
                                             protected=self.s.protected_containers) or str(prev.get("protected") or "")
            if pw and cat == asklist.HOST_WRITE:
                cat, why = asklist.HOST_PROTECTED_WRITE, f"a protected file: {pw}"
            if cat == asklist.HOST_WRITE and autorules.host_own_write(target, self._own_paths(sess)):
                cat = asklist.HOST_OWN          # a file of the session's own worktree (SPEC §855)
                req["_own_root"] = self._own_root(sess, target)      # signed: the broker re-judges a member's write against it
        what = prev.get("args") or summarize_args(f"host_{op}", req)
        v = taint.verdict(asklist.verdict(mode, cat), mode, cat, sess.meta)
        if op == "exec":
            self._taint_exec(sess, req)       # from the NEXT call on: a read of strangers' text is what taints
        if v == "block":
            return {"ok": False, "error": f"refused in {modes.CODE_MODE_LABELS[mode]}: {why}. Do not run it: "
                                          "propose the command to the owner instead (they run it or switch "
                                          "the mode)."}
        if op == "write" and prev.get("target"):
            req["_approved_target"] = prev["target"]
        approval = self._mode_approval(mode)
        if v == "auto" and own_exec:
            approval = approval.replace(":", ":own:", 1)
        if v == "auto" and asklist.verdict_default(mode, cat) != "auto":
            approval = self._mode_approval(mode, policy=True)   # the person's own policy lets it through: code-hostd checks the floor
        safety: Dict[str, Any] = {}
        if v == "auto" and cat == asklist.HOST_OWN_REWRITE:
            # the net first: the worktree (tracked, changed and untracked files) as a commit under refs/eri/snapshots
            try:
                # category only: the command (a file name may be personal or secret) never goes into a git commit or a log
                safety = await asyncio.to_thread(workspace.snapshot, sess.ws, "a cleanup in the session worktree")
            except Exception as e:  # noqa: BLE001
                log.warning("session %s: snapshot before a worktree cleanup failed (%s)", sess.id, type(e).__name__)
                safety = {}
            if safety.get("ref"):
                approval = approval.replace(":", ":ownrw:", 1)   # code-hostd re-checks the command is confined to the cwd (`hostd.handle`)
                why = f"{why or 'inside the session worktree'}; snapshot {safety['ref']}"
            else:
                # No snapshot, no automatic cleanup. Nobody was asked and nobody will be: the command (a file name may be personal or
                # secret) goes into no approval card, activity, event or log, only this category-only refusal to the agent
                return {"ok": False, "error": "refused: a cleanup in the session worktree needs a safety snapshot first, and it could "
                                              "not be taken. Do not retry it; tell the owner (they can run it themselves)."}
        if v == "auto":
            if cat == asklist.HOST_OWN_REWRITE:
                # nobody was asked, so the record carries the category, not the file names (they may be personal or secret)
                what = reason = "cleanup in the session worktree"
            await self._auto_approved(sess, f"host_{op}", what, reason, note=why)
            if cat in asklist.RISKY and not (cat == asklist.HOST_EXEC and op == "exec"
                                             and fullauto.plain_read(str(req.get("command") or ""))):
                self._risky(sess, cat, f"host_{op}", what, "auto", safety)
            out = await self._host_call("execute", req, {**meta, "approval": approval}, signed=True)
            if cat == asklist.HOST_DESTRUCTIVE and out.get("ok"):
                # nobody approved it: the owner hears about it at once (brain-assist pushes)
                await self.emit(sess, {"type": "risky_action", "category": cat, "tool": f"host_{op}",
                                       "what": _clip(what, 300), "why": why})
            return out
        if why:
            reason = _clip(f"{reason} — {why}", hostops.REASON_CHARS + 120)
        key = None
        if op == "write" and prev.get("target") and cat != asklist.HOST_PROTECTED_WRITE:
            req["_approved_target"] = prev["target"]
            # N writes in the same server folder: «approva per questa sessione» (SPEC §97.5)
            key = self._rule_key("host_write", reason, os.path.dirname(str(prev["target"])))
            hit = self._rule_hit(sess, key)
            if hit is not None:
                await self._auto_approved(sess, "host_write", prev.get("args") or summarize_args("host_write", req),
                                          reason, note="approved for this session")
                return await self._host_call("execute", req, {**meta, "approval": f"session:{hit}"}, signed=True)
        elif op == "exec" and cat in (asklist.HOST_UNCHECKED, asklist.HOST_EXEC) \
                and fullauto.rememberable(str(req.get("command") or "")):
            # SPEC §744: one tap may cover the same programs on the same paths for the rest of the session
            key = self._rule_key("host_exec", f"{cat}:{fullauto.exec_signature(str(req.get('command') or ''))}", "")
            hit = self._rule_hit(sess, key)
            if hit is not None:
                await self._auto_approved(sess, "host_exec", prev.get("args") or summarize_args("host_exec", req),
                                          reason, note="approved for this session")
                return await self._host_call("execute", req, {**meta, "approval": f"session:{hit}"}, signed=True)
        approved, rid, why_no = await self._ask_owner(sess, f"host_{op}", reason,
                                                      prev.get("args") or summarize_args(f"host_{op}", req),
                                                      remember_key=key, category=cat)
        if not approved:
            self._host_refused(sess, reason, self._host_text(req))
            return {"ok": False, "error": self.refused_text(
                why_no, f"Not approved by the owner ({reason}). Do not retry; "
                        "find another way or stop and explain.")}
        self._risky(sess, cat, f"host_{op}", what, "approved")
        return await self._host_call("execute", req, {**meta, "approval": rid}, signed=True)
