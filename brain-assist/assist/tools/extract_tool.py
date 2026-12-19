# SPDX-License-Identifier: MPL-2.0
"""estrai_da_documenti (SPEC §120): pull the same fields out of many Brain
documents at once. Filters select the documents exactly like `elenca_documenti`
(no semantic search); the actual reading and extraction happens in a
background job (`assist.extract`, queued through `assist.bgtasks`), because
reading dozens or hundreds of documents is far too slow for one turn.
"""
from __future__ import annotations

from typing import Any, Dict

from .. import bgtasks, brain, extract, extract_limits
from ..errors import ApiError
from ..eval import policy as eval_policy
from . import background
from ..tool_core import ServerTool, ToolContext, register
from .brain_tools import _DOC_FILTER_PROPS, _doc_filters, _doc_scopes, _doc_error, _fmt_doc_filters

# SPEC §120: below this estimate the job just runs; above it, the model must
# get the user's go-ahead first (ask_user) and call again with confirmed=true.
CONFIRM_THRESHOLD_S = 300.0

_FIELD_SCHEMA = {
    "type": "array", "minItems": 1, "maxItems": extract.MAX_FIELDS,
    "description": "the fields to pull out of each document (1-15)",
    "items": {"type": "object", "properties": {
        "name": {"type": "string",
                 "description": "lowercase, starts with a letter, only a-z/0-9/_, max 40 chars"},
        "type": {"type": "string", "enum": list(extract.FIELD_TYPES),
                 "description": "default 'string'"},
        "description": {"type": "string",
                        "description": "what the field means and how to recognise it, up to "
                                        "200 characters (helps the model find it in the document)"}},
        "required": ["name"]}}


async def _estrai(ctx: ToolContext, args: Dict[str, Any]) -> str:
    try:
        fields = extract.clean_schema(args.get("fields"))
    except ValueError as e:
        return f"Invalid fields: {e}. Fix it and call estrai_da_documenti again."
    body, err = _doc_filters(args)
    if err:
        return err
    scopes = await _doc_scopes(ctx, args)
    lim = await extract_limits.limits()
    raw_max = args.get("max_docs")
    try:
        max_docs = int(raw_max) if raw_max is not None else lim["max_docs"]
    except (TypeError, ValueError):
        return "'max_docs' must be a number."
    max_docs = max(1, min(lim["max_docs"], max_docs))
    count_body = dict(body)
    count_body.update({"mode": "count", "user_id": scopes[0], "user_ids": scopes})
    try:
        d = await brain.documents_query(count_body)
    except ApiError as e:
        return _doc_error(e)
    total = int(d.get("total") or 0)
    if total == 0:
        return f"No documents match{_fmt_doc_filters(body)}: nothing to extract."
    n = min(total, max_docs)
    est_s = extract.estimate_seconds(n)
    confirmed = bool(args.get("confirmed"))
    if est_s > CONFIRM_THRESHOLD_S and not confirmed:
        minutes = max(1, round(est_s / 60))
        more = f" (of {total} matching)" if total > n else ""
        return (f"{n} document(s){more} match{_fmt_doc_filters(body)}. Extracting {len(fields)} "
                f"field(s) from all of them would take about {minutes} minute(s) and run in the "
                "background. Use ask_user to confirm this wait with the user; if they agree, call "
                "estrai_da_documenti again with the SAME arguments plus confirmed=true.")
    meta = {"filters": body, "scopes": scopes, "fields": fields, "max_docs": n}
    goal = (f"Extract {', '.join(f['name'] for f in fields)} from {n} document(s)"
           f"{_fmt_doc_filters(body)}")
    if eval_policy.active(ctx.channel):
        # SPEC §162: an eval turn reads the documents in-process — no job row, no
        # artifact (no conversation), no notification — with the same extraction
        import json as _json
        out, _n = await extract.run("eval-extract", {"goal": goal, "meta": _json.dumps(meta)},
                                    ctx.principal)
        return out
    try:
        t = bgtasks.enqueue(ctx.principal, goal, origin=bgtasks.ORIGIN_EXTRACT,
                            conversation_id=getattr(ctx.session, "conversation_id", None), meta=meta,
                            same=lambda r: same_extraction(meta, bgtasks._meta(r)))
    except ApiError as e:
        if e.code == "bg.too_many":
            return "Too many jobs are already running: try again when one finishes."
        if e.code == "bg.disabled":
            return "Background jobs are turned off: this cannot run right now."
        raise
    minutes = max(1, round(est_s / 60))
    if t.get("duplicate"):
        head = (f"The same extraction is already {t['status']} (id {t['id']}): NOT started again, "
                "this is that job.")
    else:
        head = f"Extraction job queued (id {t['id']}, {n} document(s), about {minutes} minute(s))."
    # SPEC §151: a short job is waited for here, so the answer has the data
    wait_s = min(background.IN_TURN_WAIT_CAP_S, bgtasks.wait_in_turn_s())
    # (not when other jobs run first: the worker takes one at a time)
    if background.waits_here(ctx) and est_s <= wait_s and \
            (t["status"] == "running" or not bgtasks.ahead(t)):
        done = await background.wait_for_job(ctx, t, wait_s)
        if done is not None:
            return f"{head} It finished while you waited.\n{done}"
        head += f" Still running after {round(wait_s)} s of waiting."
    return (f"{head} The table (and CSV) will be saved as artifacts in this chat. "
            f"{bgtasks.next_step(t)}")


def _norm(v: Any) -> str:
    from ..steps import args_key
    return args_key(v if isinstance(v, dict) else {})


def same_extraction(new: Dict[str, Any], old: Dict[str, Any]) -> bool:
    """SPEC §151: `old` (a queued/running job) already covers `new`: the same
    documents (filters and scopes, case and spacing aside), at least as many,
    and every field asked for now (by name)."""
    if _norm(new.get("filters")) != _norm(old.get("filters")):
        return False
    if sorted(new.get("scopes") or []) != sorted(old.get("scopes") or []):
        return False
    if int(new.get("max_docs") or 0) > int(old.get("max_docs") or 0):
        return False
    names = {f.get("name") for f in old.get("fields") or []}
    return all(f.get("name") in names for f in new.get("fields") or [])


register(ServerTool(
    "estrai_da_documenti",
    "Pull the SAME fields (date, amount, supplier, status…) out of MANY indexed Brain documents "
    "at once: exact filters select the documents (source, category, tag, correspondent, date "
    "ranges — same filters as elenca_documenti, no semantic search), then a background job reads "
    "each one and returns a table plus a CSV artifact, with the document's words for every value. "
    "Never use ask_brain for this: it finds by relevance, not a value from every document. To read "
    "a value inside ONE document you already know, leggi_documento is far faster. A short "
    "job is waited for in this call; call it ONCE per request, never again with the same "
    "arguments. If the estimate says the job takes more than a few minutes, ask the user to "
    "confirm with ask_user, then call again with confirmed=true.",
    {"type": "object", "properties": {
        **_DOC_FILTER_PROPS,
        "fields": _FIELD_SCHEMA,
        "max_docs": {"type": "integer",
                    "description": "cap on documents processed (default/limit set by the owner)"},
        "confirmed": {"type": "boolean",
                     "description": "set true only after the user agreed to the estimated wait"}},
     "required": ["fields"]},
    # SPEC §151: the call may wait for a short job (BG_WAIT_IN_TURN_S, capped)
    _estrai, source="rag", timeout_s=background.IN_TURN_WAIT_CAP_S + 60,
    ability="extracting fields from many documents",
    hint="To pull the same fields (date, amount, supplier…) out of many documents use "
         "estrai_da_documenti: it reads each document in the background and returns a table.", idempotency="natural"))
