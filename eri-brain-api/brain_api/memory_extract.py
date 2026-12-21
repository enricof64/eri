# SPDX-License-Identifier: MPL-2.0
"""Fact extraction without mem0 (step B of docs/dev/mem0-replacement.md): `MEMORY_EXTRACT=ours`.

What mem0's `add(infer=True)` does, in our own words: read the new messages and the 10 nearest existing memories,
ask the batch model ONCE for ADD / UPDATE / DELETE operations (JSON schema, thinking off), apply them through the SQL
writes, and return mem0's result shape (`{"results": [{"id", "memory", "event"}]}`) so the routes (supersession,
`fact_key`, provenance, fencing) stay exactly as they are.

Off by default (`MEMORY_EXTRACT` unset or `mem0`): the quality gate of the plan (equal or better recall on the
evaluation set, no more spurious DELETE/UPDATE) has not run yet. A failure is reported the way mem0's was: empty
results and the extraction error in the thread-local the route reads (`store._extract_error`)."""
from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from . import memory_verify
from .enrich import prompts

log = logging.getLogger("brain_api.extract")

NEAREST = 10
MAX_CONVERSATION_CHARS = 8000
MAX_FACT_CHARS = 1000
MAX_OPERATIONS = 20


_last = threading.local()


def last_dropped() -> List[str]:
    """Why the last extraction of this thread dropped operations (reasons only, never text): read by the evaluation."""
    return list(getattr(_last, "dropped", None) or [])


def enabled() -> bool:
    return (os.getenv("MEMORY_EXTRACT") or "mem0").strip().lower() == "ours"


def _conversation(messages: Any) -> str:
    if isinstance(messages, str):
        messages = [{"role": "user", "content": messages}]
    elif isinstance(messages, dict):
        messages = [messages]
    lines = []
    for m in messages or []:
        if not isinstance(m, dict) or m.get("role") == "system" or not isinstance(m.get("content"), str):
            continue
        lines.append(f"{m.get('role', 'user')}: {m['content'].strip()}")
    return "\n".join(lines)[-MAX_CONVERSATION_CHARS:]


def _parse(content: str) -> Optional[List[dict]]:
    """The operations of a reply: strict JSON, else the outermost braces, else the closers-only repair of `store`."""
    from .store import _repair_json
    content = (content or "").strip()
    if content.startswith("```"):
        content = content.strip("`").strip()
        if content[:4].lower() == "json":
            content = content[4:].strip()
    candidates = [content]
    s, e = content.find("{"), content.rfind("}")
    if s != -1 and e > s:
        candidates.append(content[s:e + 1])
    if s != -1:
        r = _repair_json(content[s:])
        if r:
            candidates.append(r)
    for c in candidates:
        try:
            ops = json.loads(c).get("operations")
        except Exception:  # noqa: BLE001
            continue
        if isinstance(ops, list):
            return [o for o in ops if isinstance(o, dict)]
    return None


def _call_llm(system: str, user: str) -> str:
    import httpx
    from brain_core import llm_guard
    from brain_core.llm_text import completion_text
    from .llm import assert_private_ok, llm_conf
    base, key, model = llm_conf()
    assert_private_ok(model)          # the privacy policy of every job that reads personal text (SPEC 826.7)
    r = httpx.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=120, json={
        "model": model, "temperature": 0.1, "max_tokens": 2000,
        "metadata": llm_guard.service_tag("memory-extract"),
        "chat_template_kwargs": llm_guard.no_thinking(),
        "response_format": {"type": "json_schema", "json_schema": {"name": "memory_operations", "schema": prompts.SCHEMA}},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    r.raise_for_status()
    return completion_text((r.json().get("choices") or [{}])[0].get("message"))


def extract(messages: Any, *, user_id: Optional[str] = None, agent_id: Optional[str] = None, run_id: Optional[str] = None,
            metadata: Optional[Dict[str, Any]] = None, llm: Optional[Callable[[str, str], str]] = None,
            **_ignored) -> Dict[str, Any]:
    """`memory.add(..., infer=True)` with our extractor. Never raises for a model failure: it reports it."""
    from . import memory_sql
    from . import store
    store._extract_reset()
    convo = _conversation(messages)
    if not convo:
        return {"results": []}
    filters = {k: v for k, v in (("user_id", user_id), ("agent_id", agent_id), ("run_id", run_id)) if v}
    try:
        near = memory_sql.search(convo[-500:], top_k=NEAREST, filters=filters)["results"] if filters else []
        existing = [(m.get("id"), m.get("memory") or "") for m in near]
        reply = (llm or _call_llm)(prompts.SYSTEM, prompts.user_prompt([t for _i, t in existing], convo))
    except Exception as e:  # noqa: BLE001 - reported, never raised: the route answers 200 with the error attached
        log.warning("extract: model call failed (%s)", type(e).__name__)
        store._extract_state.error = f"LLM extraction failed ({type(e).__name__}): content not logged"
        return {"results": []}
    ops = _parse(reply)
    _last.dropped = []
    if ops is not None:
        # a fact the person's own words do not support is dropped here, before anything is written
        observed = str((metadata or {}).get("created_at") or "")[:10] or datetime.now(timezone.utc).date().isoformat()
        ops, _last.dropped = memory_verify.supported(ops[:MAX_OPERATIONS], memory_verify.user_text(messages), observed)
        if _last.dropped:
            log.info("extract: %d operation(s) dropped by the quote check", len(_last.dropped))
    if ops is None:
        store._extract_state.error = (f"LLM extraction is not parseable as JSON ({len(reply or '')} chars): (content not logged)"
                                      if reply else "empty LLM extraction")
        return {"results": []}
    results: List[Dict[str, Any]] = []
    touched: set = set()
    for op in ops[:MAX_OPERATIONS]:
        kind = str(op.get("op") or "").upper()
        text = " ".join(str(op.get("text") or "").split())[:MAX_FACT_CHARS]
        try:
            if kind == "ADD" and text:
                res = memory_sql.add([{"role": "user", "content": text}], user_id=user_id, agent_id=agent_id, run_id=run_id,
                                     metadata=metadata, infer=False)
                results += [{"id": r["id"], "memory": r["memory"], "event": "ADD"} for r in res["results"]]
            elif kind in ("UPDATE", "DELETE"):
                idx = op.get("id")
                if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < len(existing) or idx in touched:
                    continue                          # an index the model invented, or the same memory twice
                touched.add(idx)
                mem_id, old = existing[idx]
                if kind == "UPDATE" and text and text != old:
                    memory_sql.update(mem_id, text=text)         # text only, as mem0 did: the route owns metadata and supersession
                    results.append({"id": mem_id, "memory": text, "event": "UPDATE", "previous_memory": old})
                elif kind == "DELETE":
                    memory_sql.delete(mem_id)
                    results.append({"id": mem_id, "memory": old, "event": "DELETE"})
        except Exception as e:  # noqa: BLE001 - one bad operation never loses the others
            log.warning("extract: %s failed (%s)", kind, type(e).__name__)
    return {"results": results}
