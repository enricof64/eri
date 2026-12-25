# SPDX-License-Identifier: MPL-2.0
"""The pipeline: quarantine -> policy -> antivirus -> sandbox -> validated extract. Everything is audited.

Order matters: the policy runs BEFORE the antivirus so archives, Office files and executables are refused by
magic bytes without ever reaching clamd's own (large, historically exploitable) parsers.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List

from . import channels, policy, schema
from .clamd import AvResult
from .sandbox import Runner, SandboxError
from .body import Body
from .store import Audit, Store
from .textclean import one_line
from .untrusted import render


@dataclass
class Outcome:
    verdict: str                     # delivered | rejected | blocked
    reason: str = ""
    sha256: str = ""
    kind: str = ""
    text: str = ""                   # the wrapped, untrusted rendering for the agent ("" unless delivered)
    mode: str = ""                   # sandbox | av_only: how it was handled
    extract: str = ""                # the bare cleaned text, for a consumer that wraps it its own way
    images: List[schema.Image] = field(default_factory=list)


class Pipeline:
    def __init__(self, store: Store, av: Any, runner: Runner, limits: policy.Limits = policy.Limits(),
                 trusted_mode: str = channels.MODE_AV_ONLY):
        self.store, self.av, self.runner, self.limits = store, av, runner, limits
        self.trusted_mode = trusted_mode

    def process(self, owner: str, name: str, data: "bytes | Body", *, sender: str = "", source: str = "email",
                channel: str = "mail", trust: str = channels.TRUST_UNKNOWN, media_kind: str = "file",
                mime: str = "") -> Outcome:
        """`owner` is the person whose mailbox / number received the file (taken from the caller's identity, not from
        the message). `name` and `sender` are untrusted labels. `trust` is the caller's own judgement of the sender
        (`unknown` unless it is a configured contact): see `channels.py`. The antivirus runs in EVERY mode.

        `data` is bytes or a spooled `Body` (the gate). With a `Body` nothing here loads the file whole: the type
        checks read its first `body.HEAD` bytes, and the antivirus and the sandbox read it in chunks (a test double
        that wants bytes gets them, see `_bytes_for`)."""
        body = data if isinstance(data, Body) else Body.from_bytes(data)
        size, head, sha = body.size, body.head, body.sha256
        a = Audit(owner=owner, sha256=sha, size=size, name=one_line(name, 80), source=source,
                  channel=str(channel)[:20], trust=trust if trust == channels.TRUST_TRUSTED else channels.TRUST_UNKNOWN)

        def done(verdict: str, reason: str = "", **kw: Any) -> Outcome:
            a.verdict, a.reason = verdict, reason
            self.store.record(a)
            return Outcome(verdict, reason, sha, a.kind, mode=a.mode, **kw)

        plan = channels.plan(channel, trust, media_kind, mime, size, self.limits, self.trusted_mode)
        if isinstance(plan, policy.Reject):                      # 0. channel policy, before anything is read
            return done("rejected", plan.reason)
        a.mode = plan.mode
        if size > plan.limits.max_bytes:
            return done("rejected", policy.R_TOO_LARGE)          # never kept (the gate's spool is removed)
        safe_name, bad = policy.check_name(name)                 # the name is checked in every mode
        if bad:
            return done("rejected", bad.reason)

        self.store.put(owner, body)                              # 1. quarantine

        dec = None
        if plan.mode == channels.MODE_SANDBOX:
            dec = policy.decide(name, head, plan.limits, size=size)   # 2. policy (magic bytes, allowlist)
            if isinstance(dec, policy.Reject):
                return done("rejected", dec.reason)
            a.kind = dec.kind
            if dec.kind not in plan.allowed_kinds:
                return done("rejected", channels.R_NOT_ALLOWED)

        if plan.mode == channels.MODE_AV_ONLY and channel == "mail":
            # A trusted mail sender is not opened in the sandbox, but an executable, archive or Office file is never
            # "delivered", whoever sent it: the type allowlist applies in every mode for mail. (Chat media has its own
            # per-kind rules in channels.plan, and trusted voice notes are not a format the sandbox knows.)
            dec = policy.decide(name, head, plan.limits, size=size)
            if isinstance(dec, policy.Reject):
                return done("rejected", dec.reason)
            a.kind = dec.kind

        if plan.mode == channels.MODE_AV_ONLY and channel == "whatsapp":
            # The declared mime of trusted chat media is the sender's word: bytes that are an executable, archive,
            # Office/HTML/XML file never pass as a picture or document, whoever sent them.
            bad = policy._deny_by_content(head, size)
            if bad is not None:
                return done("rejected", bad.reason)

        res: AvResult = (self.av.scan_body(body) if hasattr(self.av, "scan_body")   # 3. antivirus, fails closed
                         else self.av.scan(_bytes_for(body)))
        a.av_status, a.av_signature = res.status, res.signature
        if res.status == "infected":
            return done("blocked", "malware")
        if res.status != "clean":
            if getattr(res, "limit", False):                     # clamd's own limits: not scanned, not malware, not "down"
                return done("rejected", policy.R_AV_LIMIT)
            return done("blocked", "av_unavailable")

        if plan.mode == channels.MODE_AV_ONLY:
            # A trusted sender: scanned, NOT opened here. The caller uses the file itself, as it did before.
            a.kind = a.kind or "unchecked"
            a.sandbox_status = "skipped_trusted"
            return done("delivered", "av_only")

        try:                                                     # 4. sandbox
            raw = self.runner.run(dec.safe_name, body if getattr(self.runner, "accepts_body", False)
                                  else _bytes_for(body), plan.limits)
            ex = schema.validate(raw, plan.limits)
        except schema.Rejected as e:
            a.sandbox_status = "refused"
            return done("rejected", e.reason)
        except (SandboxError, schema.SchemaError) as e:
            a.sandbox_status = "error"
            return done("blocked", getattr(e, "reason", None) or str(e) or "sandbox_error")
        a.sandbox_status = "ok"
        text = render(ex, name=dec.safe_name, sender=sender, sha256=sha, source=source)
        return done("delivered", "", text=text, extract=ex.text, images=ex.images)


def _bytes_for(body: Body) -> bytes:
    """The whole body for a scanner or runner that only takes bytes (test doubles, the in-process runner). The
    production ones (`Clamd`, `DockerSandbox`) stream instead, so the gate never comes here with a large file."""
    return body.read_all()
