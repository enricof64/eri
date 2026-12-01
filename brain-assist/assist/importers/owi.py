# SPDX-License-Identifier: AGPL-3.0-only
"""Import from Open WebUI (SPEC §17.5): custom models -> agents, chats ->
conversations. Read-only on Open WebUI's side: this module receives Open
WebUI's own export shapes (what its "Export" buttons download, or what
`scripts/import_openwebui.py` reads from a `webui.db` opened read-only) and
writes only into brain-assist.

Idempotent: a chat becomes the conversation with `channel_key`
`openwebui:<chat id>`, a model the agent with `source_key`
`openwebui:<model id>`. Running the import again skips what is already there
(with `update`, it replaces what changed in Open WebUI — unless the
conversation was continued here, which is never overwritten).
"""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from ..auth import Principal, require_principal
from ..config import settings
from ..errors import ApiError
from ..history import service as history

router = APIRouter()

SOURCE = "openwebui"
CHANNEL = "openwebui"
KEY_PREFIX = "openwebui:"
DEFAULT_PROJECT = "Open WebUI"
MAX_CHATS = 200          # per request: the CLI sends batches

# Open WebUI tool ids / capabilities -> harness tools with the same purpose.
# Only generic ids here: tool servers have installation-specific names, which
# come from `OWI_TOOL_MAP` (JSON object) or the request's `tool_map`.
# Anything not mapped is reported as unmapped (and kept in the agent's meta).
TOOL_MAP: Dict[str, List[str]] = {
    "capability:web_search": ["web_search", "read_url"],
    "capability:memory": ["ask_brain", "remember"],
    "memory": ["ask_brain", "remember"],
    "weather": ["weather"],
    "fetch": ["read_url"],
    "server:fetch": ["read_url"],
    "time": [],                 # the date and time are in every turn's context
}


def tool_map(extra: Optional[Dict[str, Any]] = None) -> Dict[str, List[str]]:
    """The defaults, then `OWI_TOOL_MAP`, then the request's own map."""
    import json
    import os
    out = dict(TOOL_MAP)
    for src in (os.environ.get("OWI_TOOL_MAP") or "", extra or {}):
        try:
            d = json.loads(src) if isinstance(src, str) and src.strip() else src
        except ValueError:
            continue
        if isinstance(d, dict):
            out.update({str(k): [str(x) for x in v] for k, v in d.items() if isinstance(v, list)})
    return out
# Capabilities that are UI features, not tools: neither mapped nor reported.
NOT_TOOLS = {"vision", "file_upload", "file_context", "citations", "status_updates",
             "builtin_tools", "usage"}

_DETAILS = re.compile(r"<details\b[^>]*>.*?</details>\s*", re.S | re.I)
_TOOL_NAME = re.compile(r"<details\b[^>]*type=\"tool_calls\"[^>]*\bname=\"([^\"]+)\"", re.I)


# ── models -> agents ────────────────────────────────────────────────────────

def _jsonish(v: Any) -> Any:
    if isinstance(v, str):
        import json
        try:
            return json.loads(v)
        except ValueError:
            return {}
    return v or {}


def convert_model(m: Dict[str, Any], known_tools: List[str],
                  mapping: Optional[Dict[str, List[str]]] = None) -> Tuple[Dict[str, Any], List[str]]:
    """An Open WebUI custom model -> (agent fields, unmapped tool ids)."""
    mapping = mapping if mapping is not None else tool_map()
    meta, params = _jsonish(m.get("meta")), _jsonish(m.get("params"))
    ids = [str(t) for t in (meta.get("toolIds") or [])]
    caps = meta.get("capabilities") or {}
    ids += [f"capability:{k}" for k, on in caps.items() if on and k not in NOT_TOOLS]
    tools: List[str] = []
    unmapped: List[str] = []
    for t in ids:
        if t in mapping:
            for n in mapping[t]:
                if n in known_tools and n not in tools:
                    tools.append(n)
        else:
            unmapped.append(t)
    know = meta.get("knowledge") or []
    unmapped += [f"knowledge:{(k or {}).get('name') or (k or {}).get('id')}" for k in know
                 if isinstance(k, dict)]
    base = m.get("base_model_id")
    starters = [str((s or {}).get("content") or "") for s in (meta.get("suggestion_prompts") or [])
                if isinstance(s, dict)]
    fields = {"name": str(m.get("name") or m.get("id") or "Agent"),
              "description": str(meta.get("description") or ""),
              "instructions": str(params.get("system") or ""),
              "model": base if base in settings().models_allowed else None,
              "tools": tools, "knowledge": [], "starters": [s for s in starters if s.strip()],
              "visibility": "private"}
    return fields, unmapped


def import_models(p: Any, acc: Any, models: List[Dict[str, Any]], ids: Optional[List[str]],
                  dry_run: bool, update: bool,
                  extra_map: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    from ..agents import service as agents
    known = sorted(agents.known_tools(p))
    mapping = tool_map(extra_map)
    st = agents.store()
    out: Dict[str, Any] = {"dry_run": dry_run, "agents": []}
    for m in models:
        mid = str((m or {}).get("id") or "")
        if not mid or (ids and mid not in ids) or not (m.get("base_model_id") or ids):
            continue          # a plain connection model, not a custom one
        fields, unmapped = convert_model(m, known, mapping)
        fields = agents.validate(fields, p)
        key = KEY_PREFIX + mid
        cur = st.by_source(p.user_id, key)
        row = {"source_id": mid, "name": fields["name"], "tools": fields["tools"],
               "model": fields["model"], "unmapped": unmapped}
        meta = {"source": SOURCE, "source_id": mid, "unmapped_tools": unmapped}
        if cur is not None and not update:
            row.update(status="exists", id=cur["id"])
        elif dry_run:
            row["status"] = "would_update" if cur else "would_create"
        elif cur is not None:
            st.update(cur["id"], {**fields, "meta": meta})
            row.update(status="updated", id=cur["id"])
        else:
            a = st.create(p.user_id, {**fields, "meta": meta}, source_key=key)
            row.update(status="created", id=a["id"])
        out["agents"].append(row)
    return out


# ── chats -> conversations ──────────────────────────────────────────────────

def _text_of(m: Dict[str, Any]) -> Tuple[str, List[str]]:
    """Visible text of a message (reasoning and tool-call blocks removed) and
    the names of the tools it called."""
    raw = m.get("content") if isinstance(m.get("content"), str) else ""
    tools = _TOOL_NAME.findall(raw or "")
    text = _DETAILS.sub("", raw or "").strip()
    for o in m.get("output") or []:
        if not isinstance(o, dict):
            continue
        if o.get("type") == "function_call" and o.get("name"):
            tools.append(str(o["name"]))
        elif o.get("type") == "message" and not text:
            parts = o.get("content") or []
            if isinstance(parts, list):
                text = "\n".join(str(x.get("text") or "") for x in parts
                                 if isinstance(x, dict)).strip()
    return text, list(dict.fromkeys(tools))


def _attachments(m: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    for f in m.get("files") or []:
        if not isinstance(f, dict):
            continue
        inner = f.get("file") if isinstance(f.get("file"), dict) else {}
        meta = inner.get("meta") if isinstance(inner.get("meta"), dict) else {}
        name = str(f.get("name") or inner.get("filename") or meta.get("name") or "")
        kind = "image" if f.get("type") == "image" else "file"
        out.append({"name": name[:200] or kind, "mime": str(meta.get("content_type") or "")[:100],
                    "size": f.get("size") or meta.get("size"), "kind": kind})
    return out


def _ts(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x / 1000.0 if x > 1e11 else x      # Open WebUI mixes seconds and milliseconds


def convert_chat(row: Dict[str, Any]) -> Dict[str, Any]:
    """An Open WebUI chat (export shape) -> messages in insertion order
    (parents first), with branches and the active leaf."""
    chat = _jsonish(row.get("chat"))
    hist = chat.get("history") or {}
    msgs: Dict[str, Dict[str, Any]] = {k: v for k, v in (hist.get("messages") or {}).items()
                                       if isinstance(v, dict)}
    kids: Dict[Optional[str], List[str]] = {}
    for mid, m in msgs.items():
        par = m.get("parentId") if m.get("parentId") in msgs else None
        kids.setdefault(par, []).append(mid)
    for v in kids.values():
        v.sort(key=lambda i: (_ts(msgs[i].get("timestamp")) or 0, i))
    ordered: List[str] = []
    stack = list(reversed(kids.get(None, [])))
    seen = set()
    while stack:
        mid = stack.pop()
        if mid in seen:
            continue
        seen.add(mid)
        ordered.append(mid)
        stack.extend(reversed(kids.get(mid, [])))
    out_msgs, skipped = [], 0
    for mid in ordered:
        m = msgs[mid]
        role = m.get("role")
        text, tools = _text_of(m)
        if role not in ("user", "assistant") or not text:
            skipped += 1
            out_msgs.append({"id": mid, "skip": True, "parent_id": m.get("parentId")})
            continue
        out_msgs.append({"id": mid, "parent_id": m.get("parentId"), "role": role, "content": text,
                         "created_at": _ts(m.get("timestamp")),
                         "model": m.get("model") if role == "assistant" else None,
                         "tools": tools, "attachments": _attachments(m)})
    models = [x for x in (chat.get("models") or []) if isinstance(x, str)]
    branched = any(len(v) > 1 for v in kids.values())
    return {"id": str(row.get("id") or chat.get("id") or ""),
            "title": str(row.get("title") or chat.get("title") or "").strip(),
            "created_at": _ts(row.get("created_at")) or _ts(chat.get("timestamp")),
            "updated_at": _ts(row.get("updated_at")),
            "pinned": bool(row.get("pinned")), "archived": bool(row.get("archived")),
            "current_id": hist.get("currentId") or row.get("current_message_id"),
            "models": models, "messages": out_msgs, "skipped": skipped, "branched": branched}


def _project(owner: str, name: str, create: bool) -> Optional[str]:
    st = history.store()
    for pr in st.list_projects(owner, viewer=owner):
        if pr["owner"] == owner and (pr.get("kind") or "user") == "user" and pr["name"] == name:
            return pr["id"]
    if not create:
        return None
    return st.create_project(owner, name, description="Conversations imported from Open WebUI.")["id"]


def _agent_for(owner: str, models: List[str], msgs: List[Dict[str, Any]]) -> Optional[str]:
    from ..agents import service as agents
    st = agents.store()
    names = list(models) + [m.get("model") for m in msgs if m.get("model")]
    for n in dict.fromkeys(names):
        a = st.by_source(owner, KEY_PREFIX + str(n))
        if a is not None:
            return a["id"]
    return None


def _write(owner: str, c: Dict[str, Any], project_id: Optional[str], category: str) -> int:
    st = history.store()
    agent_id = _agent_for(owner, c["models"], c["messages"])
    meta: Dict[str, Any] = {"imported_from": SOURCE, "source_id": c["id"],
                            "source_updated_at": c["updated_at"]}
    if agent_id:
        meta["agent_id"] = agent_id
    model = next((m["model"] for m in reversed(c["messages"]) if m.get("model")), None)
    conv = st.create_conversation(owner, CHANNEL, title=c["title"][:200] or "Open WebUI",
                                  title_source="channel", project_id=project_id,
                                  channel_key=KEY_PREFIX + c["id"], model=model, meta=meta,
                                  created_at=c["created_at"], category=category)
    idmap: Dict[str, Optional[str]] = {}
    n = 0
    for m in c["messages"]:
        parent = idmap.get(m.get("parent_id") or "")
        if m.get("skip"):
            idmap[m["id"]] = parent          # children of a skipped message hang on its parent
            continue
        nm = st.add_message(conv["id"], m["role"], m["content"], parent, channel=CHANNEL,
                            model=m.get("model"),
                            meta={"tools": m["tools"]} if m.get("tools") else {},
                            created_at=m.get("created_at") or c["created_at"])
        if m.get("attachments"):
            st.add_attachments(nm["id"], conv["id"], m["attachments"])
        idmap[m["id"]] = nm["id"]
        n += 1
    leaf = idmap.get(c.get("current_id") or "") or None
    upd: Dict[str, Any] = {"pinned": 1 if c["pinned"] else 0, "archived": 1 if c["archived"] else 0}
    if leaf:
        upd["current_leaf_id"] = leaf
    st.update_conversation(conv["id"], upd)
    last = c["updated_at"] or max((m.get("created_at") or 0 for m in c["messages"]), default=0)
    if last:
        st.execute("UPDATE conversations SET updated_at=? WHERE id=?", (float(last), conv["id"]))
    return n


def import_chats(owner: str, chats: List[Dict[str, Any]], dry_run: bool, update: bool,
                 project: Optional[str], category: str) -> Dict[str, Any]:
    st = history.store()
    rep = {"dry_run": dry_run, "chats": 0, "imported": 0, "updated": 0, "skipped_existing": 0,
           "skipped_modified_here": 0, "skipped_empty": 0, "messages": 0,
           "messages_skipped_empty": 0, "branched": 0, "with_agent": 0}
    pid = _project(owner, project, create=not dry_run) if project else None
    for row in chats:
        if not isinstance(row, dict):
            continue
        c = convert_chat(row)
        if not c["id"]:
            continue
        rep["chats"] += 1
        real = [m for m in c["messages"] if not m.get("skip")]
        if not real:
            rep["skipped_empty"] += 1
            continue
        cur = st.latest_by_key(owner, KEY_PREFIX + c["id"])
        if cur is not None:
            src = float((cur.get("meta") or {}).get("source_updated_at") or 0)
            if not update or (c["updated_at"] or 0) <= src:
                rep["skipped_existing"] += 1
                continue
            if float(cur["updated_at"]) > src + 1:
                rep["skipped_modified_here"] += 1      # continued in ERI: never overwritten
                continue
        rep["messages"] += len(real)
        rep["messages_skipped_empty"] += c["skipped"]
        rep["branched"] += 1 if c["branched"] else 0
        if _agent_for(owner, c["models"], c["messages"]):
            rep["with_agent"] += 1
        if dry_run:
            rep["updated" if cur else "imported"] += 1
            continue
        if cur is not None:
            st.delete_conversation(cur["id"])
        _write(owner, c, pid if cur is None else cur.get("project_id"), category)
        rep["updated" if cur else "imported"] += 1
    if pid:
        rep["project_id"] = pid
    return rep


# ── routes ──────────────────────────────────────────────────────────────────

class ChatsIn(BaseModel):
    chats: List[Dict[str, Any]] = Field(default_factory=list)
    dry_run: bool = False
    update: bool = False
    # project the conversations are filed in ("" = none)
    project: Optional[str] = Field(DEFAULT_PROJECT, max_length=120)
    category: str = Field("imported", max_length=16)


class ModelsIn(BaseModel):
    models: List[Dict[str, Any]] = Field(default_factory=list)
    # import only these model ids (default: every custom model, i.e. with a base model)
    ids: Optional[List[str]] = None
    dry_run: bool = False
    update: bool = False
    # extra Open WebUI tool id -> harness tools (installation-specific tool servers)
    tool_map: Optional[Dict[str, List[str]]] = None


async def _body(request: Request, key: str) -> Dict[str, Any]:
    try:
        doc = await request.json()
    except ValueError:
        raise ApiError(422, "import.invalid", "body must be JSON")
    if isinstance(doc, list):                 # Open WebUI's own export file: a bare list
        doc = {key: doc}
    if not isinstance(doc, dict):
        raise ApiError(422, "import.invalid", "body must be a JSON object or list")
    return doc


@router.post("/v1/history/import/openwebui")
async def import_owi_chats(request: Request, p: Principal = Depends(require_principal)):
    """Open WebUI chats (its export file, or `{chats, dry_run, update,
    project, category}`) -> conversations of the caller."""
    req = ChatsIn(**await _body(request, "chats"))
    if len(req.chats) > MAX_CHATS:
        raise ApiError(413, "import.too_many", f"at most {MAX_CHATS} chats per request")
    if req.category not in history.CATEGORIES or req.category in ("secretary", "whatsapp"):
        raise ApiError(422, "history.category_invalid", "category must be imported, chat or api")
    t0 = time.perf_counter()
    rep = import_chats(p.user_id, req.chats, req.dry_run, req.update,
                       (req.project or "").strip() or None, req.category)
    rep["ms"] = round((time.perf_counter() - t0) * 1000)
    return rep


@router.post("/v1/agents/import/openwebui")
async def import_owi_models(request: Request, p: Principal = Depends(require_principal)):
    """Open WebUI custom models (its export file, or `{models, ids, dry_run,
    update}`) -> agents of the caller. Tool ids without an equivalent here
    are listed under `unmapped`."""
    req = ModelsIn(**await _body(request, "models"))
    acc = await history.access(p)
    return import_models(p, acc, req.models, req.ids, req.dry_run, req.update, req.tool_map)
