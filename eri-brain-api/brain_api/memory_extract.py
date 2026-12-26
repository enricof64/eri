# SPDX-License-Identifier: MPL-2.0
"""Fact extraction without mem0 (step B of docs/dev/mem0-replacement.md): `MEMORY_EXTRACT=ours`.

What mem0's `add(infer=True)` does, in our own words: read the new messages and the 10 nearest existing memories,
ask the batch model ONCE for ADD / UPDATE / SUPERSEDE operations (JSON schema, thinking off), check each fact against the
person's own words (memory_verify), apply them through the SQL writes. NOTHING IS EVER DELETED here: a contradicted memory is
kept and stamped superseded (memory_supersede). mem0's own `add(infer=True)` was ADD-only, so this is the stricter rule.
The result keeps mem0's shape (`{"results": [{"id", "memory", "event"}]}`; a superseding fact is an ADD that also carries
`supersedes`), so the routes (supersession, `fact_key`, provenance, fencing) stay exactly as they are.

Off by default (`MEMORY_EXTRACT` unset or `mem0`): the quality gate of the plan (equal or better recall on the
evaluation set, no more spurious DELETE/UPDATE) has not run yet. A failure is reported the way mem0's was: empty
results and the extraction error in the thread-local the route reads (`store._extract_error`)."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from . import memory_supersede, memory_verify
from .enrich import prompts

log = logging.getLogger("brain_api.extract")

NEAREST = 10
MAX_CONVERSATION_CHARS = 8000
MAX_FACT_CHARS = 1000
MAX_OPERATIONS = 20


_last = threading.local()

# Counters for /metrics (ops.py): counts and fixed labels only, never text. Reasons come from memory_verify's fixed strings.
_stats_lock = threading.Lock()
STATS: Dict[str, Counter] = {k: Counter() for k in ("runs", "returned", "kept", "dropped", "failures", "retries")}
STATS_SECONDS = [0.0]
_KINDS = ("ADD", "UPDATE", "SUPERSEDE", "NONE", "DELETE")


def _kind(op: dict) -> str:
    k = str(op.get("op") or "").upper()
    return k if k in _KINDS else "OTHER"


def _bump(group: str, key: str) -> None:
    with _stats_lock:
        STATS[group][key] += 1


def _record(*, returned: Counter, kept: Counter, dropped: List[str], failure: str = "", seconds: float = 0.0) -> None:
    """One INFO line per extraction (counts only, no message content) and the /metrics counters."""
    hist = Counter(dropped)
    log.info("extract: returned=%s kept=%s dropped=%d reasons=%s failure=%s model_seconds=%.2f",
             dict(returned) or "{}", dict(kept) or "{}", len(dropped), dict(hist) or "{}", failure or "none", seconds)
    with _stats_lock:
        STATS["runs"]["total"] += 1
        STATS["returned"].update(returned)
        STATS["kept"].update(kept)
        STATS["dropped"].update(hist)
        if failure:
            STATS["failures"][failure] += 1
        STATS_SECONDS[0] += seconds


def stats_snapshot() -> Dict[str, Any]:
    with _stats_lock:
        return {"seconds": STATS_SECONDS[0], **{k: dict(v) for k, v in STATS.items()}}


def last_dropped() -> List[str]:
    """Why the last extraction of this thread dropped operations (reasons only, never text): read by the evaluation."""
    return list(getattr(_last, "dropped", None) or [])


# What the extractor may rewrite or retire: plain memories only. mem0 2.2.1 never touched anything else (it only added), and
# the nearest neighbours of a sentence are often a journal entry that says the same thing, a coding session, a belief, the
# weekly hierarchy rows or a supersession trail: none of those is "the person's fact" to be updated by a chat message.
_NOT_CANDIDATE_TAGS = {"superseded", "archived", "supersession", "full-consolidation", "l2-scenario", "l3-persona"}


def _candidate(m: dict) -> bool:
    meta = m.get("metadata") or {}
    if _NOT_CANDIDATE_TAGS & set(meta.get("tags") or []):
        return False
    if meta.get("type") not in (None, "", "memory") or meta.get("kind") == "belief" or meta.get("trust") == "untrusted":
        return False
    return True


def candidates(rows: List[dict]) -> List[dict]:
    from . import agent_notes
    return [m for m in agent_notes.exclude([m for m in rows if _candidate(m)])][:NEAREST]


def enabled() -> bool:
    return (os.getenv("MEMORY_EXTRACT") or "ours").strip().lower() != "mem0"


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


def _first_object(text: str) -> Optional[Any]:
    """The first balanced JSON object found in `text` (anything before or after it is ignored), else None."""
    dec = json.JSONDecoder()
    i = text.find("{")
    while i != -1:
        try:
            obj, _end = dec.raw_decode(text, i)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            pass
        i = text.find("{", i + 1)
    return None


def _complete_ops(text: str) -> Optional[List[dict]]:
    """A reply cut off (max_tokens) or never closed: keep the operations that are COMPLETE, drop the one cut in half.
    Only whole `{...}` elements of the "operations" array are taken, nothing is guessed."""
    k = text.find('"operations"')
    i = text.find("[", k) if k != -1 else -1
    if i == -1:
        return None
    dec, out, i = json.JSONDecoder(), [], i + 1
    while i < len(text):
        while i < len(text) and text[i] in " \t\r\n,":
            i += 1
        if i >= len(text) or text[i] != "{":
            break
        try:
            obj, i = dec.raw_decode(text, i)
        except ValueError:
            break
        if isinstance(obj, dict):
            out.append(obj)
    return out or None


def _parse(content: str) -> Optional[List[dict]]:
    """The operations of a reply: strict JSON, else the first balanced object (text or whitespace around it is ignored),
    else the closers-only repair of `store`, else the complete operations of a truncated reply."""
    from .store import _repair_json
    content = (content or "").strip()
    if content.startswith("```"):
        content = content.strip("`").strip()
        if content[:4].lower() == "json":
            content = content[4:].strip()
    obj = _first_object(content)
    if isinstance(obj, dict) and isinstance(obj.get("operations"), list):
        return [o for o in obj["operations"] if isinstance(o, dict)]
    s = content.find("{")
    if s != -1:
        r = _repair_json(content[s:])
        if r:
            try:
                ops = json.loads(r).get("operations")
                if isinstance(ops, list):
                    return [o for o in ops if isinstance(o, dict)]
            except Exception:  # noqa: BLE001
                pass
        return _complete_ops(content[s:])
    return None


def _call_llm(system: str, user: str, *, retry: bool = False) -> str:
    import httpx
    from brain_core import llm_guard
    from brain_core.llm_text import completion_text
    from .llm import assert_private_ok, llm_conf
    base, key, model = llm_conf()
    assert_private_ok(model)          # the privacy policy of every job that reads personal text (SPEC 826.7)
    r = httpx.post(f"{base}/chat/completions", headers={"Authorization": f"Bearer {key}"}, timeout=120, json={
        "model": model, "temperature": 0.4 if retry else 0.1, "max_tokens": 1200 if retry else 2000,
        "metadata": llm_guard.service_tag("memory-extract"),
        "chat_template_kwargs": llm_guard.no_thinking(),
        "response_format": {"type": "json_schema", "json_schema": {"name": "memory_operations", "schema": prompts.SCHEMA}},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]})
    r.raise_for_status()
    return completion_text((r.json().get("choices") or [{}])[0].get("message"))


def _retry_llm(system: str, user: str) -> str:
    """The second try after an unparseable reply: another sample (temperature 0.4) with a smaller cap, so a runaway costs less."""
    return _call_llm(system, user, retry=True)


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
    observed = str((metadata or {}).get("created_at") or "")[:10] or datetime.now(timezone.utc).date().isoformat()
    filters = {k: v for k, v in (("user_id", user_id), ("agent_id", agent_id), ("run_id", run_id)) if v}
    t0 = time.perf_counter()
    try:
        near = memory_sql.search(convo[-500:], top_k=NEAREST * 2, filters=filters)["results"] if filters else []
        # only plain, live memories are shown to the model: it could "update" or retire anything it sees
        near = candidates(near)
        existing = [(m.get("id"), m.get("memory") or "") for m in near]
        prompt = prompts.user_prompt([t for _i, t in existing], convo, observed)
        reply = (llm or _call_llm)(prompts.SYSTEM, prompt)
        if reply and _parse(reply) is None:
            # a reply that never closes (the model rambled to the token cap): ask once more, differently sampled; counted
            _bump("retries", "parse")
            retry_reply = (llm or _retry_llm)(prompts.SYSTEM, prompt)
            if _parse(retry_reply) is not None:
                _bump("retries", "recovered")
            reply = retry_reply or reply
    except Exception as e:  # noqa: BLE001 - reported, never raised: the route answers 200 with the error attached
        log.warning("extract: model call failed (%s)", type(e).__name__)
        _record(returned=Counter(), kept=Counter(), dropped=[], failure="model", seconds=time.perf_counter() - t0)
        store._extract_state.error = f"LLM extraction failed ({type(e).__name__}): content not logged"
        return {"results": []}
    model_seconds = time.perf_counter() - t0
    ops = _parse(reply)
    _last.dropped = []
    returned = Counter(_kind(o) for o in ops[:MAX_OPERATIONS]) if ops is not None else Counter()
    if ops is not None:
        # a fact the person's own words do not support is dropped here, before anything is written
        ops, _last.dropped = memory_verify.supported(ops[:MAX_OPERATIONS], memory_verify.user_text(messages), observed)
        if _last.dropped:
            log.info("extract: %d operation(s) dropped by the quote check", len(_last.dropped))
    if ops is None:
        _record(returned=returned, kept=Counter(), dropped=[], failure="parse", seconds=model_seconds)
        store._extract_state.error = (f"LLM extraction is not parseable as JSON ({len(reply or '')} chars): (content not logged)"
                                      if reply else "empty LLM extraction")
        return {"results": []}
    kept_n = Counter(_kind(o) for o in ops[:MAX_OPERATIONS])
    results: List[Dict[str, Any]] = []
    touched: set = set()
    for op in ops[:MAX_OPERATIONS]:
        kind = str(op.get("op") or "").upper()
        text = " ".join(str(op.get("text") or "").split())[:MAX_FACT_CHARS]
        if kind in ("UPDATE", "SUPERSEDE") and "id" not in op and text:
            kind = "ADD"          # the model sent no index to point at (the schema cannot require it): keep the fact, retire nothing
        try:
            if kind == "ADD" and text:
                res = memory_sql.add([{"role": "user", "content": text}], user_id=user_id, agent_id=agent_id, run_id=run_id,
                                     metadata=metadata, infer=False)
                results += [{"id": r["id"], "memory": r["memory"], "event": "ADD"} for r in res["results"]]
            elif kind in ("UPDATE", "SUPERSEDE"):
                idx = op.get("id")
                if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < len(existing) or idx in touched or not text:
                    continue                          # an index the model invented, the same memory twice, or no new text
                touched.add(idx)
                mem_id, old = existing[idx]
                if kind == "UPDATE" and text != old:
                    memory_sql.update(mem_id, text=text)         # text only, as mem0 did: the route owns metadata and supersession
                    results.append({"id": mem_id, "memory": text, "event": "UPDATE", "previous_memory": old})
                elif kind == "SUPERSEDE":
                    res = memory_sql.add([{"role": "user", "content": text}], user_id=user_id, agent_id=agent_id, run_id=run_id,
                                         metadata=metadata, infer=False)
                    for r in res["results"]:
                        state = memory_supersede.retire(mem_id, r["id"])
                        # still an ADD for every consumer; `supersedes` says which memory it replaced
                        results.append({"id": r["id"], "memory": r["memory"], "event": "ADD", "supersedes": mem_id,
                                        "previous_memory": old, "superseded": state == "retired"})
            elif kind == "DELETE":
                _last.dropped.append("delete is not an extractor operation")     # forgetting is the person's explicit DELETE route
        except Exception as e:  # noqa: BLE001 - one bad operation never loses the others
            log.warning("extract: %s failed (%s)", kind, type(e).__name__)
    _record(returned=returned, kept=kept_n, dropped=_last.dropped, seconds=model_seconds)
    return {"results": results}
