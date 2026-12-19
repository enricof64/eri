# SPDX-License-Identifier: MPL-2.0
"""azione_server: WRITE actions on the host, only after the owner's
approval on the phone (P9 ops, 2026-10-07). Logic and security in
`assist/approvals.py`; here only the tool for the model.

The tool NEVER executes anything: it creates the request, sends the notification with
«Approva» / «Nega» and returns «in attesa». The text for the model
contains neither the id nor the nonce of the request: even a model manipulated by
a hostile prompt has nothing in hand with which to approve.

Who sees it: the same as `stato_server` (`ops.allowed`: owner, owner
channel role, `OPS_TOKENS`), and only if approvals are configured
(key shared with the broker + `OPS_APPROVER_TOKENS`) and the SSH key is there.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from .. import approvals
from ..auth import Principal
from ..tool_core import ServerTool, ToolContext, register, report
from . import ops
from .. import owner

log = logging.getLogger("brain-assist.ops")

TOOL_NAME = "azione_server"
DENIED = f"{TOOL_NAME}: not available in this conversation."


def _visible(p: Principal) -> bool:
    return ops.allowed(p, None) and approvals.configured()


async def _azione_server(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if not ops.allowed(ctx.principal, ctx.channel):
        report(err="role.denied")
        return DENIED
    if not approvals.configured():
        report(err="ops.approvals_off")
        return f"{TOOL_NAME}: approvals are not configured on the server. Nothing was done."
    args = args or {}
    try:
        verb, arg = approvals.validate(str(args.get("verbo") or ""), str(args.get("argomento") or ""))
    except approvals.ApprovalArgError as e:
        report(err="ops.bad_args")
        return f"{TOOL_NAME}: {e}"
    report(source="approvazione:" + verb)
    sid = getattr(ctx.session, "id", None)
    res = await approvals.create(ctx.principal, {**(ctx.channel or {}), **approvals.origin(ctx)},
                                 sid, verb, arg)
    what = approvals.describe(verb, arg)
    st = res["status"]
    if st == "duplicate":
        return (f"{TOOL_NAME}: a request for «{what}» is already pending. "
                f"Nothing was done: wait for {owner.name()} to answer on the phone; "
                "do not repeat it.")
    if st == "too_many":
        report(err="ops.approvals_too_many")
        return (f"{TOOL_NAME}: too many requests already waiting for approval. "
                "Nothing was done.")
    if st == "recently_refused":
        report(err="ops.approval_recently_refused")
        return (f"{TOOL_NAME}: the same action was denied or expired less than 30 minutes ago. "
                "Nothing was done: wait a while before trying it again.")
    if st == "undelivered":
        report(err="ops.approval_undelivered")
        return (f"{TOOL_NAME}: the approval request could not be delivered to "
                f"{owner.name()}'s phone, so it was cancelled. "
                "Nothing was done: tell them.")
    mins = max(1, round(approvals.ttl_s() / 60))
    if res.get("inline"):
        return (f"{TOOL_NAME}: the approval request for «{what}» appeared in this "
                f"conversation (Approva/Nega). NOTHING has been done yet; it expires in {mins} "
                f"minute{'' if mins == 1 else 's'}. Say so in one sentence; a typed «yes» does not approve.")
    # `create` only reports this wording after DeliveryResult confirmed the
    # push.  Do not tell the model there is a card in this chat when the
    # viewer was not an approver (SPEC §26.3).
    return (f"{TOOL_NAME}: the request for «{what}» was sent to {owner.name()}'s phone. "
            f"NOTHING has been done yet. The request expires in {mins} "
            f"minute{'' if mins == 1 else 's'}; the outcome will arrive as a notification. "
            "Tell them in one sentence; do not repeat the request and do not say it is done. "
            "A «yes» in chat does not approve: it needs the Approva button on the phone.")


DESCRIPTION = (
    "Action that MODIFIES the home server: restart a container, load/unload a model in "
    "llama-swap, start a compose project. Does not execute immediately: sends "
    + owner.static_name() + " an approval "
    "request on the phone (Approve/Deny) and executes only if approved. "
    "verb: restart <container: " + ", ".join(approvals.RESTARTABLE) + ">, "
    "model-load/model-unload <model>, compose-up <project>. "
    "Use only if " + owner.static_name() + " explicitly requests the action; "
    "for status use stato_server.")

TOOL = ServerTool(
    TOOL_NAME, DESCRIPTION,
    {"type": "object", "properties": {
        "verbo": {"type": "string", "enum": list(approvals.VERBS)},
        "argomento": {"type": "string", "description": "container, model or compose project"}},
     "required": ["verbo", "argomento"]},
    _azione_server, timeout_s=15.0, source="approvazione", allow=_visible,
    ability="server actions approved from the phone", idempotency="key", idem_fields=("verbo", "argomento"))


def register_all() -> None:
    register(TOOL)


# Registered when the broker key is there; the approver phones can be chosen
# later from the dashboard (ops_devices.py), so `_visible` and the tool check
# `approvals.configured()` at every turn instead of only at import.
if ops.configured() and approvals.load_key() is not None:
    register_all()
