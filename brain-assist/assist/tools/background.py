"""delegate_task: lavoro lungo in background (P5, P9 §4.8).

Il turno risponde subito; il lavoro gira dopo, con piu' passi e piu' tempo,
e il risultato arriva come notifica (vedi assist/bgtasks.py)."""
from __future__ import annotations

from typing import Any, Dict

from ..errors import ApiError
from . import ServerTool, ToolContext, register


async def _delegate(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from .. import bgtasks
    goal = (args.get("goal") or "").strip()
    if not goal:
        return "Serve una descrizione del compito."
    try:
        t = bgtasks.enqueue(ctx.principal, goal, origin="assist",
                            conversation_id=getattr(ctx.session, "conversation_id", None))
    except ApiError as e:
        if e.code == "bg.too_many":
            return "Ci sono già troppi lavori in corso: riprova quando ne finisce uno."
        if e.code == "bg.disabled":
            return "I lavori in background sono disattivati: rispondi nel turno se puoi."
        raise
    return (f"Lavoro accodato e verificabile (id {t['id']}, stato {t['status']}). Di' all'utente in una frase "
            "che ci lavori e che arriverà una notifica col risultato; per controllarlo usa background_task_status.")


async def _status(ctx: ToolContext, args: Dict[str, Any]) -> str:
    from .. import bgtasks
    tid = str(args.get("task_id") or "").strip()
    row = bgtasks.get(tid)
    if not bgtasks.visible_to(row, ctx.principal):
        return "Task non trovato."
    task = bgtasks._public(row, full=True)
    status = task["status"]
    if status == "done":
        return f"Task {task['id']}: completato. Risultato: {task.get('result') or 'nessun resoconto'}"
    if status == "failed":
        return f"Task {task['id']}: non riuscito ({task.get('error') or 'errore non specificato'})."
    return f"Task {task['id']}: {status} ({task.get('steps') or 0} passi finora)."


register(ServerTool(
    "delegate_task",
    "Affida un compito LUNGO a un lavoro in background (ricerche approfondite sul web o nel "
    "Brain, confronti, riepiloghi di molte fonti) quando l'utente dice «fammi sapere», «con "
    "calma», «cercami… e avvisami» o la risposta richiederebbe molti passi. Il risultato arriva "
    "dopo come notifica. NON usarlo per domande veloci o azioni immediate.",
    {"type": "object", "properties": {
        "goal": {"type": "string",
                 "description": "il compito completo e autonomo, con tutti i dettagli utili"}},
     "required": ["goal"]},
    _delegate))

register(ServerTool(
    "background_task_status",
    "Controlla lo stato e il risultato di un lavoro creato con delegate_task. Usalo quando l'utente chiede "
    "se il lavoro e' partito, a che punto e', o vuole il risultato; richiede l'id restituito da delegate_task.",
    {"type": "object", "properties": {"task_id": {"type": "string"}}, "required": ["task_id"]},
    # the report is written from web pages and mail: data (SPEC §39)
    _status, untrusted="resoconto del lavoro in background", max_chars=8000))
