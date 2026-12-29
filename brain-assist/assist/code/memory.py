# SPDX-License-Identifier: MPL-2.0
"""Code memory (SPEC §25.14): project context before a session, a summary after.

Before: brain-assist (never the sandbox: no new egress, no credentials in it)
builds a SHORT context block that code-runner prepends to the first prompt:

- the last Code sessions of the same project (local store, their summaries);
- the coding-session journal of the Second Brain (eri-brain-api `/v1/sessions/`,
  service token) — sessions of other clients, e.g. Claude Code;
- the project doc (eri-brain-api `/v1/knowledge/project-doc/<repo>`);
- the code graph: `query_graph(repo, task)` on the eri-coding MCP
  (`CODE_MEMORY_MCP_URL` + `CODE_MEMORY_MCP_TOKEN_FILE`, optional);
- lessons of the project from the native capture store (`/v1/capture/lessons`, SPEC §810, flag
  `CODE_CAPTURE_LESSONS`, on by default); the retired agentmemory (`CODE_AGENTMEMORY_URL`) is only a fallback
  when that store has none.

Every source is best effort with a short timeout: a slow or missing source
never delays a session by more than `CODE_MEMORY_TIMEOUT_S`, and the block is
capped (`CODE_MEMORY_CHARS`). The block is background, not instructions: the
runner wraps it with a note that the files in /work are the truth.

After: when a session is closed (keep / pr / publish / discard) a summary
(task, outcome, files, check, PR link, usage) goes to the history and to the
Second Brain coding journal (`POST /v1/sessions/`, `source_ui: eri-code`),
like the Claude Code SessionEnd hook does. Deterministic: no LLM call, no GPU.

Work spaces (SPEC §55): the journal is the SPACE's (`user_id` = the work
scope, the row's owner) keyed by the brain project's slug; earlier sessions
are the space's that the person sees (project ones, their own private ones);
the project doc of the legacy registry and the agentmemory lessons are the
owner's personal sources, so a work session does not read them; a private
session writes no journal entry (the journal is read by the whole space).
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from .. import http, untrusted

log = logging.getLogger("brain-assist.code.memory")

SOURCE_UI = "eri-code"
SLUG_RX = re.compile(r"[^a-z0-9._-]+")


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def cfg() -> Dict[str, Any]:
    e = os.environ
    return {"enabled": e.get("CODE_MEMORY", "1") not in ("0", "false", "no", "off"),
            "timeout": float(e.get("CODE_MEMORY_TIMEOUT_S", "4") or 4),
            "chars": int(float(e.get("CODE_MEMORY_CHARS", "5000") or 5000)),
            "mcp_url": e.get("CODE_MEMORY_MCP_URL", "").strip(),
            "mcp_token": _read(e.get("CODE_MEMORY_MCP_TOKEN_FILE", "")) or e.get("CODE_MEMORY_MCP_TOKEN", ""),
            "agentmemory_url": e.get("CODE_AGENTMEMORY_URL", "").rstrip("/"),
            "agentmemory_token": _read(e.get("CODE_AGENTMEMORY_TOKEN_FILE", "")),
            "journal": e.get("CODE_MEMORY_JOURNAL", "1") not in ("0", "false", "no", "off")}


def project_slug(path: Optional[str]) -> str:
    """`some/dir/My-Repo` -> `my-repo` (the project key of the journal)."""
    base = os.path.basename((path or "").rstrip("/"))
    return SLUG_RX.sub("-", base.lower()).strip("-")[:80]


def _clip(s: Any, n: int) -> str:
    t = str(s or "").strip()
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


def _one_line(s: Any, n: int) -> str:
    return _clip(" ".join(str(s or "").split()), n)


def _skip_sources() -> set:
    """Clients that write to the journal but are not coding sessions (same
    rule as eri-coding-mcp's NON_CODING_SOURCE_UIS)."""
    return {x.strip().lower() for x in os.getenv("NON_CODING_SOURCE_UIS", "hermes").split(",") if x.strip()}


# ── sources ─────────────────────────────────────────────────────────────────

def _local_sessions(owner: str, path: str, exclude: str, limit: int = 3,
                    space_id: Optional[str] = None, viewer: str = "") -> List[str]:
    from . import service as svc
    if space_id:
        rows = svc._q("SELECT id, title, summary, status, updated FROM code_sessions WHERE owner=? "
                      "AND space_id=? AND path=? AND id<>? AND summary IS NOT NULL AND status<>'deleted' "
                      "AND (COALESCE(visibility, 'project')<>'private' OR author=?) "
                      "ORDER BY updated DESC LIMIT ?", (owner, space_id, path, exclude, viewer, limit))
    else:
        rows = svc._q("SELECT id, title, summary, status, updated FROM code_sessions WHERE owner=? "
                      "AND path=? AND id<>? AND summary IS NOT NULL AND status<>'deleted' "
                      "ORDER BY updated DESC LIMIT ?", (owner, path, exclude, limit))
    return [f"- {time.strftime('%Y-%m-%d', time.localtime(r['updated']))} «{_one_line(r['title'], 80)}»: "
            f"{_one_line(r['summary'], 400)}" for r in rows]


async def _journal(owner: str, slug: str, limit: int = 3) -> List[str]:
    """Coding sessions of other clients (Claude Code...) for the project."""
    from ..brain import _m, _req
    d = await _req("GET", _m("/v1/sessions/"), params={"user_id": owner, "project": slug, "limit": 12},
                   timeout=cfg()["timeout"])
    out = []
    for s in (d or {}).get("results") or []:
        meta = s.get("metadata") or {}
        src = (meta.get("source_ui") or "").lower()
        if src == SOURCE_UI:                                 # ours are in the local store already
            continue
        if src in _skip_sources() or (meta.get("session_type") or "coding_session") != "coding_session":
            continue                                         # conversations, not development
        if (meta.get("project") or "").lower() != slug:
            continue
        body = _one_line(untrusted.unfence_recalled(s.get("memory")), 400)        # cut BEFORE fencing, never after
        if meta.get("trust") == "untrusted" or "capture" in (meta.get("tags") or []):
            # written by a summariser reading a transcript: this prompt goes to an agent with a shell, so DATA
            body = untrusted.wrap_untrusted("recalled coding session (capture)", body)
        out.append(f"- {str(s.get('created_at') or '')[:10]} ({meta.get('source_ui') or '?'}): {body}")
        if len(out) >= limit:
            break
    return out


async def _project_doc(slug: str) -> str:
    from ..brain import _m, _req
    d = await _req("GET", _m(f"/v1/knowledge/project-doc/{slug}"), timeout=cfg()["timeout"])
    data = (d or {}).get("data") if isinstance((d or {}).get("data"), dict) else {}
    text = data.get("kramdown") or (d or {}).get("markdown") or ""
    # SiYuan kramdown: drop the block attribute lines `{: id="…" …}`
    text = "\n".join(x for x in str(text).splitlines() if not x.strip().startswith("{:"))
    return _clip(re.sub(r"\{:[^}]*\}", "", text), 1500)


async def _graph(slug: str, task: str) -> str:
    """The graph's overview (start of GRAPH_REPORT.md, SPEC §28.4) + the part
    of the graph relevant to the task (`query_graph`)."""
    from . import graph
    if not graph.cfg()["url"]:
        return ""
    tmo = cfg()["timeout"]

    async def head_():
        try:
            return await graph.report_head(slug, 900, timeout=tmo)
        except graph.GraphError:
            return ""

    async def query_():
        try:
            return await graph.call("query_graph", {"repo": slug, "question": _clip(task, 400), "budget": 600},
                                    timeout=tmo)
        except graph.GraphError:
            return ""
    head, text = await asyncio.gather(head_(), query_())
    if text.lower().startswith(("no graph", "graph not found", "graphify")):
        text = ""
    parts = [x for x in (head and "Overview:\n" + head, _clip(text, 2000) if text.strip() else "") if x]
    return _clip("\n\n".join(parts), 2800)


async def _capture_lessons(owner: str, slug: str) -> List[str]:
    if os.environ.get("CODE_CAPTURE_LESSONS", "1").lower() in ("0", "false", "no", "off") or not slug:
        return []
    from ..brain import _m, _req
    try:
        d = await _req("GET", _m("/v1/capture/lessons"), params={"user_id": owner, "project": slug, "limit": 5},
                       timeout=cfg()["timeout"])
    except Exception as e:  # noqa: BLE001 - old server without the route: fall back
        log.info("capture lessons unavailable: %s", type(e).__name__)
        return []
    out = []
    for r in (d or {}).get("results") or []:
        t = re.sub(r"^\[Coding lesson[^\]]*\]\s*", "", untrusted.unfence_recalled(r.get("memory")))
        t = _one_line(t, 240)                                       # cut BEFORE fencing
        if t:
            out.append("- " + untrusted.wrap_untrusted("recalled coding lesson (capture)", t))
    return out[:3]


async def _lessons(task: str, owner: str = "", slug: str = "") -> List[str]:
    got = await _capture_lessons(owner, slug)
    if got:
        return got
    c = cfg()
    if not c["agentmemory_url"]:
        return []
    headers = {"Authorization": f"Bearer {c['agentmemory_token']}"} if c["agentmemory_token"] else {}
    r = await http.client().post(f"{c['agentmemory_url']}/agentmemory/smart-search",
                                 json={"query": _clip(task, 300), "limit": 5}, headers=headers,
                                 timeout=c["timeout"])
    if r.status_code != 200:
        return []
    d = r.json() or {}
    out = []
    for les in (d.get("lessons") or [])[:3]:
        out.append(f"- {_one_line(les.get('title') or les.get('content') or les.get('text'), 240)}")
    return [x for x in out if x != "- "]


async def _safe(coro, default):
    try:
        return await asyncio.wait_for(coro, cfg()["timeout"] + 0.5)
    except Exception as e:  # noqa: BLE001 - every source is optional
        log.info("code memory source skipped: %s", type(e).__name__)
        return default


async def context_block(owner: str, mode: str, path: Optional[str], task: str,
                        sid: str = "", graph_repo: str = "", *, slug: str = "",
                        space_id: Optional[str] = None, viewer: str = "") -> Tuple[str, Dict[str, Any]]:
    """(markdown block, info) for a new session; ("", {}) when disabled or empty.
    `graph_repo`: the code-graph id when the catalog knows it (SPEC §28).
    `space_id` (a work session, SPEC §55): `owner` is the work scope, `slug`
    the brain project's, `viewer` the person (their private sessions)."""
    c = cfg()
    if not c["enabled"]:
        return "", {}
    work = bool(space_id)
    if not work:
        slug = project_slug(path) if mode != "new" else ""
    local = (_local_sessions(owner, path or "", sid, space_id=space_id, viewer=viewer)
             if slug or (work and path) else [])
    gid = graph_repo or (project_slug(path) if work else slug)
    from .. import ledger_context
    journal, doc, graph, lessons, ledger = await asyncio.gather(
        _safe(_journal(owner, slug), []) if slug else asyncio.sleep(0, []),
        _safe(_project_doc(slug), "") if slug and not work else asyncio.sleep(0, ""),
        _safe(_graph(gid, task), "") if gid and (slug or work) else asyncio.sleep(0, ""),
        _safe(_lessons(task, owner, slug), []) if not work else asyncio.sleep(0, []),
        _safe(ledger_context.block(owner, slug, task), "") if slug and ledger_context.enabled() else asyncio.sleep(0, ""))
    parts: List[str] = []
    sessions = local + journal
    if sessions:
        parts.append("## Earlier sessions on this project\n" + "\n".join(sessions[:5]))
    if doc:
        parts.append("## Project notes\n" + doc)
    if graph:
        parts.append("## Code graph (relevant to the task)\n" + graph)
    if lessons:
        parts.append("## Lessons learned\n" + "\n".join(lessons))
    text = _clip("\n\n".join(parts), c["chars"])
    if ledger:
        # its own part, added AFTER the cap: the delimited data block is never cut, and it has its own cap
        text = (text + "\n\n" if text else "") + "## Already tried (agent ledger)\n" + ledger
    info = {"sessions": len(sessions[:5]), "graph": bool(graph), "lessons": len(lessons), "doc": bool(doc)}
    if ledger:
        info["ledger"] = True
    return text, (info if text else {})


# ── after ───────────────────────────────────────────────────────────────────

def summary_text(r: Dict[str, Any], live: Dict[str, Any], finished: Dict[str, Any],
                 cost: Optional[Dict[str, Any]] = None) -> str:
    """One paragraph: what was asked, how it ended, what changed."""
    action = finished.get("action") or "keep"
    outcome = {"keep": "kept", "discard": "discarded", "pr": "draft PR opened",
               "publish": "published to a new repository"}.get(action, action)
    bits = [f"Task: {_one_line(r.get('title') or live.get('task'), 200)}.",
            f"Outcome: {outcome} (last run: {live.get('last_outcome') or 'n/a'})."]
    if live.get("last_text"):
        bits.append(f"Agent: {_one_line(live['last_text'], 500)}")
    files = finished.get("files") or []
    if files:
        bits.append("Files: " + ", ".join(str(f.get("path")) for f in files[:15]) + ".")
    if finished.get("branch"):
        bits.append(f"Branch: {finished['branch']}" + (f" @ {finished['commit'][:10]}." if finished.get("commit")
                                                       else "."))
    url = finished.get("pr_url") or finished.get("repo_url")
    if url:
        bits.append(f"Link: {url}.")
    u = live.get("usage") or {}
    if u.get("llm_calls"):
        bits.append(f"Model {r.get('model')}: {u['llm_calls']} LLM calls, {u.get('input', 0)} in / "
                    f"{u.get('output', 0)} out tokens.")
    if cost and cost.get("amount"):
        bits.append(f"Estimated cost {cost['amount']:.4f} {cost.get('currency') or ''}.".strip())
    return " ".join(bits)


async def journal_session(r: Dict[str, Any], summary: str, files: List[Dict[str, Any]]) -> bool:
    """`POST /v1/sessions/` on eri-brain-api (the coding-session journal)."""
    c = cfg()
    if not c["journal"]:
        return False
    if r.get("space_id") and r.get("visibility") == "private":
        return False           # SPEC §55: the space's journal is read by every member
    slug = (r.get("project_slug") if r.get("space_id") else None) or project_slug(r.get("path")) or "eri-code"
    from ..brain import _m, _req
    try:
        await _req("POST", _m("/v1/sessions/"), timeout=20, json={
            "project": slug, "summary": summary, "decisions": [], "next_steps": [],
            "files_changed": [str(f.get("path")) for f in files[:15]], "tags": ["eri-code"],
            "user_id": r["owner"], "source_ui": SOURCE_UI, "session_id": r["id"]})
        return True
    except Exception as e:  # noqa: BLE001 - the journal never blocks closing a session
        log.warning("code session %s not journaled: %s", r["id"], type(e).__name__)
        return False


async def on_closed(r: Dict[str, Any], finished: Dict[str, Any], cost: Optional[Dict[str, Any]] = None) -> str:
    """A session was closed: summary to the local store, history and journal."""
    from . import service as svc
    live: Dict[str, Any] = {}
    try:
        live = await svc.runner("GET", f"/sessions/{r['id']}")
    except Exception:  # noqa: BLE001
        pass
    if not finished.get("files"):
        finished = {**finished, "files": _last_files(live)}
    text = summary_text(r, live, finished, cost)
    svc.update(r["id"], summary=text)
    svc.history_add(r.get("conversation_id"), "assistant", text, {"code": {"summary": True}})
    await journal_session(r, text, finished.get("files") or [])
    return text


def _last_files(live: Dict[str, Any]) -> List[Dict[str, Any]]:
    return list((live.get("last_files") or [])[:15])
