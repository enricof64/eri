# SPDX-License-Identifier: MPL-2.0
"""The mem0 client (with the extraction guards) and the Postgres connection.

mem0 is imported LAZILY (Phase 0.4 of the data plane): `memory` is a stand-in that builds the
real `mem0.Memory` on the first call that needs it (a write: add, update, delete, or anything
else of mem0's). The three reads (get, get_all, search) are answered by brain_api.memory_sql
with the same results, so a process that only reads never imports mem0 (~88 MiB).
MEMORY_READS=mem0 sends the reads back to mem0."""

import json
import os
import psycopg2
import threading
from .config import EMBED_API_KEY, EMBED_BASE_URL
from brain_core import embed_dims as _embed_dims

# SPEC §830.1: `dimensions` goes to the API only for models that accept it (it used
# to go to every model); a vector of another width is refused with the fix.
_EMBED_DIMS = _embed_dims.load(model=os.getenv("EMBED_MODEL", "local-embed"))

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
    "embedder": {"provider":"openai","config":{"model":os.getenv("EMBED_MODEL","local-embed"),"api_key":EMBED_API_KEY,"openai_base_url":EMBED_BASE_URL,"embedding_dims":(_EMBED_DIMS.target if _EMBED_DIMS.send_dimensions else None)}},
}
# ── Qwopus guard for mem0 extraction (2026-07-21) ────────────────────────────
# The mem0 library parses message.content as JSON; with Qwopus the content may
# be null (thinking that consumes max_tokens) or dirty (fence/prose) →
# "Error parsing extraction response" in bursts. Same pattern already proven
# in the direct call sites (_diary_analyze, graph extract): thinking OFF + fallback.
_orig_parse_response = None      # mem0's OpenAILLM._parse_response, kept when mem0 is loaded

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

def _patch_mem0_classes():
    """The extraction guard and the width check, installed on mem0's classes when mem0 is loaded."""
    global _orig_parse_response
    from mem0.llms.openai import OpenAILLM as _OpenAILLM
    if _OpenAILLM._parse_response is not _qwopus_parse_response:
        _orig_parse_response = _OpenAILLM._parse_response
        _OpenAILLM._parse_response = _qwopus_parse_response
    # The width check lives on the embedder: a vector the column cannot hold fails here with
    # the fix (EMBED_DIMENSIONS_MODE), not later as an obscure pgvector error.
    try:
        from mem0.embeddings.openai import OpenAIEmbedding as _OpenAIEmbedding
    except ImportError:   # a stub of mem0 (tests) has no embedders
        return
    if getattr(_OpenAIEmbedding.embed, "_eri_fit", False):
        return
    _orig_embed = _OpenAIEmbedding.embed

    def _embed_fit(self, text, memory_action=None):
        return _EMBED_DIMS.fit(_orig_embed(self, text, memory_action))

    _embed_fit._eri_fit = True
    _OpenAIEmbedding.embed = _embed_fit
    if hasattr(_OpenAIEmbedding, "embed_batch"):
        _orig_embed_batch = _OpenAIEmbedding.embed_batch

        def _embed_batch_fit(self, texts, *a, **k):
            return [_EMBED_DIMS.fit(v) for v in _orig_embed_batch(self, texts, *a, **k)]

        _OpenAIEmbedding.embed_batch = _embed_batch_fit


# Thinking OFF on all of mem0's internal LLM calls (fact extraction/update):
# content always present and much lower latency per call.

def _coerce_response_format(rf):
    """`json_object` -> an equivalent, permissive `json_schema`; else unchanged."""
    if rf == {"type": "json_object"}:
        return {"type": "json_schema",
                "json_schema": {"name": "any_object", "schema": {"type": "object"}}}
    return rf

def _no_thinking(orig_create):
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
        return orig_create(**kw)
    return _create_no_thinking


def _build_mem0():
    """The real mem0.Memory, with the guards above (first write, or MEMORY_READS=mem0)."""
    from mem0 import Memory
    _patch_mem0_classes()
    m = Memory.from_config(config)
    m.llm.client.chat.completions.create = _no_thinking(m.llm.client.chat.completions.create)
    return m


class _LazyMemory:
    """`store.memory`: the reads from SQL, everything else from mem0, loaded on first use
    (with MEMORY_WRITES=sql also add(infer=False), update, delete, delete_all from SQL)."""

    _READS = ("get", "get_all", "search")

    def __init__(self):
        self._real = None
        self._lock = threading.Lock()

    def loaded(self) -> bool:
        return self._real is not None

    def _mem0(self):
        if self._real is None:
            with self._lock:
                if self._real is None:
                    self._real = _build_mem0()
        return self._real

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return getattr(self._mem0(), name)

    def _sql_or_mem0(self, name, *a, **k):
        from . import memory_sql
        if memory_sql.enabled():
            try:
                return getattr(memory_sql, name)(*a, **k)
            except memory_sql.NeedsMem0:
                pass                       # a filter or option only mem0 implements
        return getattr(self._mem0(), name)(*a, **k)

    def get(self, *a, **k):
        return self._sql_or_mem0("get", *a, **k)

    def get_all(self, *a, **k):
        return self._sql_or_mem0("get_all", *a, **k)

    def search(self, *a, **k):
        return self._sql_or_mem0("search", *a, **k)

    # Writes: mem0 unless MEMORY_WRITES=sql (the replacement, step A); then only add(infer=True)
    # (the LLM fact extraction) still needs mem0.
    def _write(self, name, *a, **k):
        from . import memory_sql
        if memory_sql.writes_enabled():
            try:
                return getattr(memory_sql, name)(*a, **k)
            except memory_sql.NeedsMem0:
                pass
        return getattr(self._mem0(), name)(*a, **k)

    def add(self, *a, **k):
        from . import memory_extract
        if k.get("infer", True) and memory_extract.enabled():
            return memory_extract.extract(*a, **{x: v for x, v in k.items() if x != "infer"})
        return self._write("add", *a, **k)

    def update(self, *a, **k):
        return self._write("update", *a, **k)

    def delete(self, *a, **k):
        return self._write("delete", *a, **k)

    def delete_all(self, *a, **k):
        return self._write("delete_all", *a, **k)


memory = _LazyMemory()

# Pre-warm bge-m3 so the first real add/search doesn't pay the load: through the SQL reads'
# own embedder, so the warm-up does not import mem0. llama-swap unloads it 30 s after the last
# request by design. Best-effort; never blocks startup on failure; BRAIN_WARMUP=0 skips it.
if (os.getenv("BRAIN_WARMUP") or "1").strip() != "0":
    try:
        from . import memory_sql as _memory_sql
        _memory_sql.embed("warmup")
        print("bge-m3 pre-warmed via LiteLLM")
    except Exception as _e:
        print(f"embedder warmup skipped: {type(_e).__name__}")

# Reliability audit 2026-12-04 (R12): a Postgres in recovery or stalled must fail a request in
# seconds, not leave it hanging on the TCP timeout. `statement_timeout` is the default of
# request-time queries and tunable by env; a long job (a backfill, a rebuild) passes
# `long_running=True` and gets none.
PG_CONNECT_TIMEOUT_S = int(os.getenv("PG_CONNECT_TIMEOUT_S", "5"))
PG_STATEMENT_TIMEOUT_MS = int(os.getenv("PG_STATEMENT_TIMEOUT_MS", "120000"))


PG_POOL_MAX = int(os.getenv("BRAIN_PG_POOL_MAX") or "6")
PG_POOL_PING_S = float(os.getenv("BRAIN_PG_POOL_PING_S") or "30")


def _connect(long_running: bool = False):
    kw = {"connect_timeout": PG_CONNECT_TIMEOUT_S}
    if not long_running and PG_STATEMENT_TIMEOUT_MS > 0:
        kw["options"] = f"-c statement_timeout={PG_STATEMENT_TIMEOUT_MS}"
    return psycopg2.connect(
        host=os.getenv("POSTGRES_HOST"), port=os.getenv("POSTGRES_PORT","5432"),
        user=os.getenv("POSTGRES_USER"), password=os.getenv("POSTGRES_PASSWORD"),
        dbname=os.getenv("POSTGRES_DB"), **kw
    )


_pool = None


def get_pg_conn(long_running: bool = False, pooled: bool = True):
    """A connection for one request. From a small idle pool (BRAIN_PG_POOL_MAX, 0 = off): `close()` hands it
    back instead of closing it, saving the ~10 ms of a new connection on every request. `long_running=True`
    (no statement_timeout) and `pooled=False` (session-level state, e.g. an advisory lock) always get a fresh one."""
    global _pool
    if long_running or not pooled or PG_POOL_MAX <= 0:
        return _connect(long_running)
    if _pool is None:
        from .pgpool import Pool
        _pool = Pool(_connect, max_idle=PG_POOL_MAX, ping_s=PG_POOL_PING_S)
    return _pool.acquire()
