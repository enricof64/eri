# SPDX-License-Identifier: AGPL-3.0-only
"""The mem0 client (with the extraction guards) and the Postgres connection."""

import json
import os
import psycopg2
import threading
from mem0 import Memory
from .config import EMBED_API_KEY, EMBED_BASE_URL
from brain_core import embed_dims as _embed_dims

# SPEC §830.1: `dimensions` goes to the API only for models that accept it (it used
# to go to every model); a vector of another width is refused with the fix.
_EMBED_DIMS = _embed_dims.load(model=os.getenv("EMBED_MODEL", "eri-embed"))

def _batch_model_name() -> str:
    """The BATCH role's model (brain_core.model_roles: BATCH_MODEL, else FAST_MODEL, else LLM_MODEL). Not llm.batch_role():
    llm imports identity, which imports this module."""
    try:
        from brain_core import instance as _inst, model_roles as _mr
        return _mr.resolve_role("batch", _inst.resolve({}, os.environ), os.environ).name
    except Exception:  # noqa: BLE001 - nothing configured: the mem0 client then fails on its first call, as before
        return os.getenv("LLM_MODEL", "")


config = {
    "vector_store": {"provider":"pgvector","config":{"host":os.getenv("POSTGRES_HOST"),"port":int(os.getenv("POSTGRES_PORT","5432")),"user":os.getenv("POSTGRES_USER"),"password":os.getenv("POSTGRES_PASSWORD"),"dbname":os.getenv("POSTGRES_DB"),"embedding_model_dims":1024,"collection_name":"mem0_memories"}},
    "llm":      {"provider":"openai","config":{"model":_batch_model_name(),"api_key":os.getenv("LLM_API_KEY","dummy"),"openai_base_url":os.getenv("LLM_BASE_URL"),"temperature":0.1,"max_tokens":8000}},
    "embedder": {"provider":"openai","config":{"model":os.getenv("EMBED_MODEL","eri-embed"),"api_key":EMBED_API_KEY,"openai_base_url":EMBED_BASE_URL,"embedding_dims":(_EMBED_DIMS.target if _EMBED_DIMS.send_dimensions else None)}},
}
# ── Qwopus guard for mem0 extraction (2026-07-21) ────────────────────────────
# The mem0 library parses message.content as JSON; with Qwopus the content may
# be null (thinking that consumes max_tokens) or dirty (fence/prose) →
# "Error parsing extraction response" in bursts. Same pattern already proven
# in the direct call sites (_diary_analyze, graph extract): thinking OFF + fallback.
from mem0.llms.openai import OpenAILLM as _OpenAILLM

_orig_parse_response = _OpenAILLM._parse_response

# Last failed extraction, per thread (sync FastAPI routes run in a threadpool).
# mem0 swallows a JSON parse failure of the extraction (it sets
# extracted_memories = [] and the route answers 200 {"results": []}), which
# is indistinguishable from the legitimate "no fact to extract". This makes the
# failure visible again: add_memory reports it as `extraction_error`.
_extract_state = threading.local()

def _extract_reset():
    _extract_state.error = None

def _extract_error():
    return getattr(_extract_state, "error", None)


def _repair_json(text: str):
    """Repair ONLY the missing closers of an almost-valid JSON document.

    Returns the repaired string, or None when it cannot be repaired without
    inventing content.

    Why (2026-09-09): some local models emit a correct extraction but OMIT
    the final brace — `{"memory": [{"id": "0", ...}]` — with
    finish_reason=stop, so it is not a max_tokens truncation.

    Deliberately strict rules:
      - only `}` and `]` are appended, for the brackets still open, in reverse
        order of opening;
      - if the text ends INSIDE a string, or right after `:` (missing value),
        give up: completing it would mean guessing content;
      - a dangling comma before the closers is dropped.
    """
    if not text:
        return None
    stack, in_str, esc = [], False, False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if not stack or stack[-1] != {"}": "{", "]": "["}[ch]:
                return None          # inconsistent structure: not our defect
            stack.pop()
    if in_str or not stack:
        return None                  # cut inside a string, or already closed
    tail = text.rstrip()
    if tail.endswith((":", ",")):
        if tail.endswith(":"):
            return None              # a VALUE is missing: never guess it
        tail = tail[:-1].rstrip()    # dangling comma
    repaired = tail + "".join("}" if c == "{" else "]" for c in reversed(stack))
    try:
        json.loads(repaired)
    except Exception:
        return None
    return repaired


def _qwopus_parse_response(self, response, tools):
    if tools:
        return _orig_parse_response(self, response, tools)
    _extract_reset()
    msg = response.choices[0].message
    content = (msg.content or getattr(msg, "reasoning_content", None) or "").strip()
    if content.startswith("```"):
        content = content.strip("`").strip()
        if content[:4].lower() == "json":
            content = content[4:].strip()
    try:
        json.loads(content)
        return content
    except Exception:
        pass
    # 1) prose around the JSON: first '{' ... last '}'
    s, e = content.find("{"), content.rfind("}")
    if s != -1 and e > s:
        candidate = content[s:e + 1]
        try:
            json.loads(candidate)
            return candidate
        except Exception:
            pass
    # 2) missing closers
    head = content[s:] if s != -1 else content
    repaired = _repair_json(head)
    if repaired is not None:
        print(f"[extract] JSON repaired (missing closers): {len(head)} chars", flush=True)
        return repaired
    # 3) unrecoverable: do NOT mask it. mem0 will use [] and answer 200, so the
    #    signal has to travel separately up to the route.
    _extract_state.error = (
        f"LLM extraction is not parseable as JSON ({len(content)} chars): "
        f"(content not logged)" if content else "empty LLM extraction")
    # Only the size: the model's output is made of the person's facts (audit P-8).
    print(f"[extract] UNRECOVERABLE: {len(content)} chars (content not logged)", flush=True)
    return content

_OpenAILLM._parse_response = _qwopus_parse_response

# The width check lives on the embedder: a vector the column cannot hold fails here with
# the fix (EMBED_DIMENSIONS_MODE), not later as an obscure pgvector error.
# The width check lives on the embedder: a vector the column cannot hold fails here with
# the fix (EMBED_DIMENSIONS_MODE), not later as an obscure pgvector error.
try:
    from mem0.embeddings.openai import OpenAIEmbedding as _OpenAIEmbedding
except ImportError:   # a stub of mem0 (tests) has no embedders
    _OpenAIEmbedding = None

if _OpenAIEmbedding is not None:
    _orig_embed = _OpenAIEmbedding.embed

    def _embed_fit(self, text, memory_action=None):
        return _EMBED_DIMS.fit(_orig_embed(self, text, memory_action))

    _OpenAIEmbedding.embed = _embed_fit
    if hasattr(_OpenAIEmbedding, "embed_batch"):
        _orig_embed_batch = _OpenAIEmbedding.embed_batch

        def _embed_batch_fit(self, texts, *a, **k):
            return [_EMBED_DIMS.fit(v) for v in _orig_embed_batch(self, texts, *a, **k)]

        _OpenAIEmbedding.embed_batch = _embed_batch_fit

memory = Memory.from_config(config)

# Thinking OFF on all of mem0's internal LLM calls (fact extraction/update):
# content always present and much lower latency per call.
_orig_llm_create = memory.llm.client.chat.completions.create

def _coerce_response_format(rf):
    """`json_object` -> an equivalent, permissive `json_schema`; else unchanged."""
    if rf == {"type": "json_object"}:
        return {"type": "json_schema",
                "json_schema": {"name": "any_object", "schema": {"type": "object"}}}
    return rf

def _create_no_thinking(**kw):
    extra = kw.setdefault("extra_body", {})
    extra.setdefault("chat_template_kwargs", {"enable_thinking": False})
    # `{"type": "json_object"}` -- what mem0 asks for -- is accepted and IGNORED
    # by some OpenAI-compatible local backends (measured 2026-09-09: same
    # question with and without it, prose both times), while `json_schema`
    # really applies a grammar. The schema is the most permissive one ("a JSON
    # object", no required properties) because it must fit the extraction and
    # every other json_object call: it constrains the SYNTAX (balanced braces,
    # exactly what the model got wrong), not the content. _repair_json stays
    # as the safety net.
    if "response_format" in kw:
        kw["response_format"] = _coerce_response_format(kw["response_format"])
    return _orig_llm_create(**kw)

memory.llm.client.chat.completions.create = _create_no_thinking

# Pre-warm bge-m3 so the first real add/search doesn't pay the load.
# Note this no longer keeps it resident: llama-swap unloads it 30s after the
# last request by design, trading a ~2s reload for the VRAM it gives back.
# Best-effort; never blocks startup on failure.
try:
    memory.embedding_model.embed("warmup")
    print("bge-m3 pre-warmed via LiteLLM")
except Exception as _e:
    print(f"embedder warmup skipped: {_e}")

# Reliability audit 2026-12-04 (R12): a Postgres in recovery or stalled must fail a request in
# seconds, not leave it hanging on the TCP timeout. `statement_timeout` is the default of
# request-time queries and tunable by env; a long job (a backfill, a rebuild) passes
# `long_running=True` and gets none.
PG_CONNECT_TIMEOUT_S = int(os.getenv("PG_CONNECT_TIMEOUT_S", "5"))
PG_STATEMENT_TIMEOUT_MS = int(os.getenv("PG_STATEMENT_TIMEOUT_MS", "120000"))


def get_pg_conn(long_running: bool = False):
    kw = {"connect_timeout": PG_CONNECT_TIMEOUT_S}
    if not long_running and PG_STATEMENT_TIMEOUT_MS > 0:
        kw["options"] = f"-c statement_timeout={PG_STATEMENT_TIMEOUT_MS}"
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST"), port=os.getenv("POSTGRES_PORT","5432"),
        user=os.getenv("POSTGRES_USER"), password=os.getenv("POSTGRES_PASSWORD"),
        dbname=os.getenv("POSTGRES_DB"), **kw
    )
