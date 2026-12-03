# SPDX-License-Identifier: AGPL-3.0-only
"""Project secrets in a Code session (design 2026-11-17 §13.2-§13.3): the runner's side of `request_project_secret` and
`run_with_secret`. The engine never receives a value:

- `request_project_secret(name, purpose)`: validates the name, emits `secret_pending` (name, purpose, project: NO value), and waits for
  the PERSON's card (`POST /sessions/{sid}/secrets/{rid}` through brain-assist). The value goes to the sealed store and to the session's
  scrubber; the tool's answer is «saved NAME» or «not saved».
- `run_with_secret(command, names)`: the owner approves the exact command and the NAMES on the phone (`_ask_owner`), then the runner
  runs it inside the session's sandbox container with ONLY those variables (read from the store, passed through the docker CLI's own
  environment, never argv), and returns stdout/stderr scrubbed and capped.
- every other tool output of the session is scrubbed too (`scrub_text`), so a value that reaches the worktree or a log is hidden.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from typing import Any, Dict, Tuple

from . import modes, project_secrets
from . import sandbox

SECRET_NAME_ERR = "invalid or reserved variable name"


class SecretsMixin:
    def _secret_store(self) -> project_secrets.Store:
        return project_secrets.Store(os.path.join(self.s.state_dir, "project-secrets"), self.s.secrets_key_file)

    def scrub_text(self, sess: Any, text: str) -> str:
        """What goes back to the model or the chat history from this session, without the values entered through cards."""
        return project_secrets.scrubber_for(sess.id).scrub(text) if text else text

    async def _secret(self, sess: Any, ev: Dict[str, Any]) -> Dict[str, Any]:
        req = ev.get("req") or {}
        op = str(req.get("op") or "")
        if not self.s.project_secrets:
            return {"ok": False, "error": "project secrets are off on this server"}
        if (getattr(sess, "meta", None) or {}).get("child_of") or (getattr(sess, "meta", None) or {}).get("space_id"):
            return {"ok": False, "error": "project secrets are only for the owner's own interactive session"}
        try:
            if op == "request":
                return await self._secret_request(sess, req)
            if op == "run":
                return await self._secret_run(sess, req)
            if op == "scrub":
                return {"ok": True, "output": self.scrub_text(sess, str(req.get("text") or ""))}
        except project_secrets.SecretError as e:
            return {"ok": False, "error": f"{e.code}: {e}"}
        return {"ok": False, "error": f"unknown op {op!r}"}

    # ── the card ────────────────────────────────────────────────────────────
    async def _secret_request(self, sess: Any, req: Dict[str, Any]) -> Dict[str, Any]:
        name = project_secrets.valid_name(str(req.get("name") or ""))
        purpose = " ".join(str(req.get("purpose") or "").split())[:200]
        project = self.project_of(sess)
        self._secret_store()._aes()                   # no key or no crypto: refuse BEFORE the person types anything
        rid = uuid.uuid4().hex
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        sess.secret_pending = getattr(sess, "secret_pending", None) or {}
        sess.secret_pending[rid] = {"future": fut, "name": name}
        await self.set_status(sess, "waiting_approval")
        # NO value, ever, in this event: it is stored with the session's events and shown to every client
        await self.emit(sess, {"type": "secret_pending", "request_id": rid, "name": name, "purpose": purpose, "project": project,
                               "target": "sealed project store, local to this server, not visible to the model"})
        try:
            res = await asyncio.wait_for(fut, self.s.secret_timeout_s)
        except asyncio.TimeoutError:
            res = {"saved": False, "why": "no answer in time"}
        finally:
            sess.secret_pending.pop(rid, None)
        await self.emit(sess, {"type": "secret_resolved", "request_id": rid, "name": name, "saved": bool(res.get("saved"))})
        if sess.status == "waiting_approval":
            await self.set_status(sess, "running")
        if res.get("saved"):
            return {"ok": True, "output": f"Saved {name} for this project. It is stored sealed on the server and you cannot read it; "
                                         f"use run_with_secret to run a command with it."}
        return {"ok": False, "error": f"{name} was not saved ({res.get('why') or 'the person cancelled'})"}

    async def resolve_secret(self, sid: str, rid: str, value: str, cancel: bool) -> Tuple[bool, str]:
        """The person's answer. Returns (ok, code). The value is written and forgotten here; it never reaches the engine."""
        sess = self.get(sid)
        slot = (getattr(sess, "secret_pending", None) or {}).get(rid)
        if slot is None or slot["future"].done():
            return False, "secret.not_pending"
        if cancel:
            slot["future"].set_result({"saved": False, "why": "the person cancelled"})
            return True, ""
        try:
            project_secrets.valid_value(value)
            self._secret_store().set(self.project_of(sess), slot["name"], value)
            project_secrets.scrubber_for(sess.id).add(value)
        except project_secrets.SecretError as e:
            return False, e.code
        finally:
            value = ""
        slot["future"].set_result({"saved": True})
        return True, ""

    # ── the command ─────────────────────────────────────────────────────────
    async def _secret_run(self, sess: Any, req: Dict[str, Any]) -> Dict[str, Any]:
        if modes.perm_of(sess) == "plan":
            return {"ok": False, "error": "plan mode is read-only: no command runs"}
        names = req.get("names")
        if not isinstance(names, list) or not names or len(names) > 8:
            return {"ok": False, "error": "name between 1 and 8 secrets"}
        names = [project_secrets.valid_name(str(n)) for n in names]
        command = str(req.get("command") or "")
        if not command.strip() or len(command) > 4000 or "\x00" in command:
            return {"ok": False, "error": "give a command (at most 4000 characters)"}
        project = self.project_of(sess)
        store = self._secret_store()
        missing = [n for n in names if n not in store.names(project)]
        if missing:
            return {"ok": False, "error": f"not set for this project: {', '.join(missing)}. Ask with request_project_secret first."}
        # the approval shows the exact command and the NAMES (never values): on the phone, every mode, never remembered
        summary = f"[with {', '.join(names)}] {command}"
        approved, _rid, why = await self._ask_owner(sess, "run_with_secret", "runs a command with project secrets in its environment",
                                                    summary)
        if not approved:
            return {"ok": False, "error": f"not approved: {why or 'the owner said no'}"}
        env = dict(os.environ)
        for n in names:
            v = store.get(project, n)
            if v is None:
                return {"ok": False, "error": f"{n} cannot be read"}
            env[n] = v
            project_secrets.scrubber_for(sess.id).add(v)
        res = await self._sandbox_exec(sess, command, names, env)
        env.clear()
        sc = project_secrets.scrubber_for(sess.id)
        out = sc.scrub(res["out"])[:project_secrets.OUTPUT_CAP]
        err = sc.scrub(res["err"])[:project_secrets.OUTPUT_CAP]
        text = f"exit {res['rc']}\n--- stdout ---\n{out}\n--- stderr ---\n{err}"
        return {"ok": res["rc"] == 0, "output": text} if res["rc"] == 0 else {"ok": False, "error": text}

    async def _sandbox_exec(self, sess: Any, command: str, names: list, env: Dict[str, str]) -> Dict[str, Any]:
        """`docker exec -e NAME ... <session container> sh -c command`: the docker CLI reads each value from ITS OWN environment
        (`-e NAME` without a value), so nothing sits in an argument list. The container is found by the session's label."""
        d = self.s.docker_bin
        found = await sandbox.exec_cmd([d, "ps", "-q", "--filter", f"label={sandbox.LABEL}={sess.id}"], timeout=15)
        cid = (found.get("out") or "").split()[:1]
        if not cid:
            return {"rc": 1, "out": "", "err": "the session's sandbox is not running"}
        argv = [d, "exec", "-w", "/work", *sum((["-e", n] for n in names), []), cid[0], "sh", "-c", command]
        proc = await asyncio.create_subprocess_exec(*argv, env=env, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), 300)
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            return {"rc": 124, "out": "", "err": "timeout"}
        return {"rc": proc.returncode, "out": out.decode(errors="replace"), "err": err.decode(errors="replace")}
