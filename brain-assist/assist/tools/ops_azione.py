"""azione_server: azioni di SCRITTURA sull'host, solo dopo l'approvazione del
proprietario sul telefono (P9 ops, 2026-10-07). Logica e sicurezza in
`assist/approvals.py`; qui solo lo strumento per il modello.

Lo strumento NON esegue mai nulla: crea la richiesta, manda la notifica con
«Approva» / «Nega» e restituisce «in attesa». Il testo per il modello non
contiene ne' l'id ne' il nonce della richiesta: anche un modello manipolato da
un prompt ostile non ha in mano nulla con cui approvare.

Chi lo vede: gli stessi di `stato_server` (`ops.allowed`: proprietario, ruolo
del canale owner, `OPS_TOKENS`), e solo se le approvazioni sono configurate
(chiave condivisa col broker + `OPS_APPROVER_TOKENS`) e la chiave SSH c'e'.
"""
from __future__ import annotations

import logging
from typing import Any, Dict

from .. import approvals
from ..auth import Principal
from . import ServerTool, ToolContext, register, report
from . import ops
from .. import owner

log = logging.getLogger("brain-assist.ops")

TOOL_NAME = "azione_server"
DENIED = f"{TOOL_NAME}: non disponibile in questa conversazione."


def _visible(p: Principal) -> bool:
    return ops.allowed(p, None) and approvals.configured()


async def _azione_server(ctx: ToolContext, args: Dict[str, Any]) -> str:
    if not ops.allowed(ctx.principal, ctx.channel):
        report(err="role.denied")
        return DENIED
    if not approvals.configured():
        report(err="ops.approvals_off")
        return f"{TOOL_NAME}: le approvazioni non sono configurate sul server. Nulla eseguito."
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
        return (f"{TOOL_NAME}: c'è già una richiesta in attesa per «{what}». "
                f"Non è stato eseguito nulla: aspetta che {owner.name()} risponda sul telefono, "
                "non ripeterla.")
    if st == "too_many":
        report(err="ops.approvals_too_many")
        return (f"{TOOL_NAME}: troppe richieste già in attesa di approvazione. "
                "Non è stato eseguito nulla.")
    if st == "recently_refused":
        report(err="ops.approval_recently_refused")
        return (f"{TOOL_NAME}: la stessa azione è stata negata o è scaduta 30 minuti fa. "
                "Non è stato eseguito nulla: aspetta un po' prima di riproverla.")
    if st == "undelivered":
        report(err="ops.approval_undelivered")
        return (f"{TOOL_NAME}: non sono riuscito a mandare la richiesta di approvazione al "
                f"telefono {owner.with_prep('di', owner.name())}, quindi l'ho annullata. "
                "Non è stato eseguito nulla: diglielo.")
    mins = max(1, round(approvals.ttl_s() / 60))
    if res.get("inline"):
        return (f"{TOOL_NAME}: la richiesta di approvazione per «{what}» è comparsa in questa "
                f"conversazione (Approva/Nega). NON è stato eseguito nulla finora; scade fra {mins} "
                f"minut{'o' if mins == 1 else 'i'}. Dillo in una frase; un «sì» scritto non approva.")
    # `create` only reports this wording after DeliveryResult confirmed the
    # push.  Do not tell the model there is a card in this chat when the
    # viewer was not an approver (SPEC §26.3).
    return (f"{TOOL_NAME}: la richiesta per «{what}» è stata inviata al telefono "
            f"{owner.with_prep('di', owner.name())}. "
            f"NON è stato eseguito nulla finora. La richiesta scade fra {mins} "
            f"minut{'o' if mins == 1 else 'i'}; l'esito gli arriverà come notifica. "
            "Diglielo in una frase; non ripetere la richiesta e non dire che è fatto. "
            "Un «sì» in chat non approva: serve il tasto Approva sul telefono.")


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
    ability="server actions approved from the phone")


def register_all() -> None:
    register(TOOL)


# Registered when the broker key is there; the approver phones can be chosen
# later from the dashboard (ops_devices.py), so `_visible` and the tool check
# `approvals.configured()` at every turn instead of only at import.
if ops.configured() and approvals.load_key() is not None:
    register_all()
