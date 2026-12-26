# SPDX-License-Identifier: MPL-2.0
"""A fake Wealthfolio 3.13 native MCP server for the tests (SPEC §878), on 127.0.0.1.

What it copies from the real one (verified 2026-12-11 on a throwaway 3.13.1): `POST /mcp` streamable HTTP with
SSE replies and an `Mcp-Session-Id`, a Bearer personal access token whose SCOPES decide which tools `tools/list`
shows, a refusal «Scope denied: tool 'x' requires <scope>» (`isError: true`) when a hidden tool is called anyway,
a `Host` allowlist (403 «Host header is not allowed»), `prepare_*`/`record_*` previews that declare
`readOnlyHint: true` and change nothing, `commit_*` tools that do. The tool list is the verified catalogue
(`integrations/portfolio-tracker/mcp/catalog.json`: names, scopes, annotations); the data is invented.

Tokens: `wf-read-token` (the eight read scopes), `wf-advisor-token` (read + drafts and suggestions) and
`wf-full-token` (every scope). `STATE.committed` lists what a commit would have written.
"""
from __future__ import annotations

import json
import socket
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

CATALOG = json.loads((Path(__file__).resolve().parents[2] / "integrations" / "portfolio-tracker" / "mcp"
                      / "catalog.json").read_text(encoding="utf-8"))
READ_SCOPES = ["accounts:read", "holdings:read", "performance:read", "activities:read",
               "financial-planning:read", "health:read", "classification:read", "spending:read"]
ADVISOR_SCOPES = READ_SCOPES + ["activities:draft", "classification:suggest"]
ALL_SCOPES = CATALOG["scopes"]
TOKENS = {"wf-read-token": READ_SCOPES, "wf-advisor-token": ADVISOR_SCOPES, "wf-full-token": ALL_SCOPES}
ALLOWED_HOSTS: Optional[List[str]] = None            # None: any host; else exact `Host` values

# Invented portfolio: one account, one fund, one deposit.
ACCOUNTS = {"accounts": [{"id": "acc-1", "name": "Test Brokerage", "accountType": "SECURITIES", "currency": "EUR",
                          "isActive": True, "isArchived": False, "trackingMode": "TRANSACTIONS"}], "count": 1}
READS: Dict[str, Any] = {
    "get_accounts": ACCOUNTS,
    "get_net_worth": {"valueStatus": "complete", "currency": "EUR", "totalAssets": 1000.0,
                      "totalLiabilities": 0.0, "netWorth": 1000.0, "assets": [], "liabilities": []},
    "get_holdings": {"holdings": [{"symbol": "TESTETF", "quantity": 10.0, "marketValue": 1000.0}],
                     "totalValue": 1000.0, "currency": "EUR"},
    "get_health_status": {"overallSeverity": "INFO", "issues": [], "isStale": False},
}


class State:
    def __init__(self) -> None:
        self.sessions: Dict[str, str] = {}
        self.calls: List[Dict[str, Any]] = []
        self.committed: List[Dict[str, Any]] = []
        self.hosts: List[str] = []

    def reset(self) -> None:
        self.sessions.clear()
        self.calls.clear()
        self.committed.clear()
        self.hosts.clear()
        REV.clear()
        QUOTES.clear()
        CATEGORIES.clear()


STATE = State()


def _schema(tool: Dict[str, Any]) -> Dict[str, Any]:
    return {"type": "object", "properties": {k: {"type": "string"} for k in tool["required"]},
            "required": list(tool["required"])}


def tools_for(scopes: List[str]) -> List[Dict[str, Any]]:
    """What `tools/list` shows a token: the tools whose every scope the token has."""
    out = []
    for t in CATALOG["tools"]:
        if not set(t["scopes"]) <= set(scopes):
            continue
        ann: Dict[str, Any] = {"title": t["tool"].replace("_", " ").capitalize(), "readOnlyHint": t["readOnlyHint"]}
        if not t["readOnlyHint"]:
            ann["destructiveHint"] = t["destructiveHint"]
        out.append({"name": t["tool"], "title": ann["title"], "description": f"Fake {t['tool']} (invented data).",
                    "inputSchema": _schema(t), "annotations": ann})
    return out


def _result(mid: Any, payload: Any, error: bool = False) -> Dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    res: Dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": error}
    if not error and not isinstance(payload, str):
        res["structuredContent"] = payload
    return {"jsonrpc": "2.0", "id": mid, "result": res}


# ── what Wealthfolio 3.13.1 was OBSERVED to do (2026-12-11, throwaway; invented data here) ─────────────────────────────
# review pairs: the preview returns the commit's arguments in `change`; `expected` carries the state revision, and a replay
# (or any other change in between) is `isError: true` "... rejected; review again"
STALE = {"commit_spending_splits": "Tool execution failed: Split change rejected: transaction, allocations or validation changed; prepare and review again",
         "commit_budget_change": "Tool execution failed: Budget change rejected; refresh configuration and review again",
         "commit_categorization_rule_change": "Tool execution failed: Rule change rejected; refresh and review again",
         "commit_spending_event": "Tool execution failed: Event changed since review; refresh and review again",
         "commit_spending_event_tag": "Tool execution failed: Event tag changed since review; refresh and review again"}
PAIRS = {"prepare_spending_splits": "commit_spending_splits", "prepare_budget_change": "commit_budget_change",
         "prepare_categorization_rule_change": "commit_categorization_rule_change", "prepare_spending_event": "commit_spending_event",
         "prepare_spending_event_tag": "commit_spending_event_tag", "prepare_spending_allocation_clear": "commit_spending_allocation_clear"}
STALE["commit_spending_allocation_clear"] = "Tool execution failed: Allocation changed since review; prepare and review again"
REV: Dict[str, int] = {}
KNOWN_PROVIDERS = {"CUSTOM:bf-isin-frac"}                      # a provider that returns a quote for the invented asset
QUOTES: Dict[str, float] = {}                                   # "asset|date" -> price already stored
ACTIVITIES = {"act-1": {"type": "BUY"}, "leg-a": {"type": "TRANSFER_OUT", "pair": "p1"}, "leg-b": {"type": "TRANSFER_IN", "pair": "p1"}}
LINKED = {("leg-a", "leg-b")}
CATEGORIES: set = set()


def behave(name: str, args: Dict[str, Any]) -> Optional[tuple]:
    """(payload, is_error) for the tools the preset offers, as they answered on the throwaway; None = the generic answer."""
    if name in PAIRS:
        fam = PAIRS[name]
        return {"change": {"expected": {"rev": REV.get(fam, 0)}, "proposed": args}, "effect": "no write"}, False
    if name in STALE:
        exp = (args.get("expected") or {}).get("rev")
        if exp != REV.get(name, 0):
            return STALE[name], True
        REV[name] = REV.get(name, 0) + 1
        return {"draftStatus": "applied"}, False
    if name == "prepare_asset_update":
        prov = args.get("preferredProvider")
        bad = bool(prov) and prov not in KNOWN_PROVIDERS
        out: Dict[str, Any] = {"assetId": args.get("assetId"), "ready": not bad, "changes": []}
        if bad:
            out["errors"] = [f"{prov} returned no quote for the asset; check the symbol, exchange and provider"]
        return out, False
    if name == "commit_asset_update":                           # the provider is asked first: no quote = nothing saved, NO isError
        prov = args.get("preferredProvider")
        if prov and prov not in KNOWN_PROVIDERS:
            return {"assetId": args.get("assetId"), "committed": False, "changes": [], "recalculation": "none",
                    "errors": [f"{prov} returned no quote for the asset; check the symbol, exchange and provider"]}, False
        return {"assetId": args.get("assetId"), "committed": True, "changes": [], "recalculation": "queued"}, False
    if name == "commit_quote_import":
        rows, conflict = [], False
        for q in args.get("quotes") or []:
            key = f"{q['assetId']}|{q['date']}"
            old = QUOTES.get(key)
            if old is not None and old != q["price"] and not q.get("overwrite"):
                conflict = True
                rows.append(dict(q, outcome="conflict", errors=["a MANUAL quote is stored for this day; set overwrite to replace it"]))
            else:
                rows.append(dict(q, outcome="skip" if old == q["price"] else "create"))
        if conflict:
            return {"committed": False, "saved": 0, "rows": rows, "message": "Nothing was saved"}, False
        for q in args.get("quotes") or []:
            QUOTES[f"{q['assetId']}|{q['date']}"] = q["price"]
        return {"committed": True, "saved": len(rows), "rows": rows, "recalculation": "queued"}, False
    if name == "commit_activity_deletions":
        ids = args.get("activityIds") or []
        errors = [{"index": i, "activityId": a, "message": "Activity error: Not found: Record not found"}
                  for i, a in enumerate(ids) if a not in ACTIVITIES]
        deleted = [{"index": i, "activityId": a, "activity": {"activityType": ACTIVITIES[a]["type"]}} for i, a in enumerate(ids) if a in ACTIVITIES]
        pair = [d for d in deleted if ACTIVITIES[d["activityId"]].get("pair")]
        with_pair = []
        if len(pair) == 2:                                      # a linked pair: ONE deleted entry + the second leg apart
            with_pair = [{"index": pair[1]["index"], "activityId": pair[1]["activityId"], "deletedWith": pair[0]["index"]}]
            deleted = [d for d in deleted if d is not pair[1]]
        elif pair:
            return {"deleted": [], "errors": [{"index": 0, "message": "a linked transfer leg needs both ids"}]}, False
        return {"deleted": deleted, "deletedWithPair": with_pair, "errors": errors}, False
    if name == "commit_activity_updates":
        ups = args.get("updates") or []
        bad = [{"index": i, "activityId": u["activityId"], "message": "Activity error: Not found: Record not found"}
               for i, u in enumerate(ups) if u["activityId"] not in ACTIVITIES]
        ok = [{"index": i, "activityId": u["activityId"], "changes": []} for i, u in enumerate(ups) if u["activityId"] in ACTIVITIES]
        return {"updated": ok, "errors": bad}, False
    if name == "commit_activity_import":
        rows = [{"index": i, "financialStatus": "duplicate_skipped" if a.get("comment") == "dup" else "imported",
                 "activityId": f"new-{i}"} for i, a in enumerate(args.get("activities") or [])]
        n = sum(r["financialStatus"] == "imported" for r in rows)
        return {"financialRows": rows, "importRunId": "run-1", "summary": {"total": len(rows), "imported": n, "duplicates": len(rows) - n,
                                                                           "success": True}}, False
    if name in ("link_transfer_activities", "unlink_transfer_activities"):
        key = "linked" if name.startswith("link") else "unlinked"
        done, errors = [], []
        for i, p in enumerate(args.get("pairs") or []):
            if p["activityAId"] in ACTIVITIES and p["activityBId"] in ACTIVITIES:
                done.append({"transferInId": p["activityBId"], "transferOutId": p["activityAId"]})
            else:
                errors.append({"index": i, "message": "Activity error: Not found: Record not found"})
        return {key: done, "errors": errors}, False
    if name == "commit_transaction_category":
        cid = (args.get("category") or {}).get("id")
        if cid in CATEGORIES:
            return "A category with this ID already exists in the taxonomy", True
        CATEGORIES.add(cid)
        return {"created": args["category"]}, False
    if name == "commit_transaction_categories":
        if any(a.get("categoryId") == "nope" for a in args.get("assignments") or []):
            return "Tool execution failed: Invalid input: Category does not belong to the selected cash-flow taxonomy", True
        return {"draftStatus": "applied", "assignmentCount": len(args.get("assignments") or [])}, False
    return None


def handle(msg: Dict[str, Any], scopes: List[str]) -> Optional[Dict[str, Any]]:
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
            "serverInfo": {"name": "wealthfolio", "version": "3.13.1"},
            "instructions": "Read and write access to the user's Wealthfolio portfolio (fake)."}}
    if mid is None:
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": tools_for(scopes)}}
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        STATE.calls.append({"name": name, "args": args})
        meta = next((t for t in CATALOG["tools"] if t["tool"] == name), None)
        if meta is None:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "unknown tool"}}
        missing = [s for s in meta["scopes"] if s not in scopes]
        if missing:
            return _result(mid, f"Scope denied: tool '{name}' requires {missing[0]}", error=True)
        seen = behave(name, args)                                  # the OBSERVED behaviour of the tools the preset offers
        if seen is not None:
            payload, error = seen
            if meta["kind"] == "write" and not error and payload.get("committed") is not False and not payload.get("_refused"):
                STATE.committed.append({"name": name, "args": args})
            if isinstance(payload, dict):
                payload.pop("_refused", None)
            return _result(mid, payload, error)
        if meta["kind"] == "write":
            STATE.committed.append({"name": name, "args": args})
            return _result(mid, {"committed": True, "message": f"{name} done (fake)"})
        if meta["kind"] == "preview":
            return _result(mid, {"ready": True, "changes": [], "warnings": [], "errors": []})
        return _result(mid, READS.get(name, {"ok": True}))
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found"}}


async def mcp(request: Request) -> Response:
    host = request.headers.get("host", "")
    STATE.hosts.append(host)
    if ALLOWED_HOSTS is not None and host not in ALLOWED_HOSTS:
        return Response("Forbidden: Host header is not allowed", status_code=403)
    auth = request.headers.get("authorization", "")
    token = auth[7:] if auth.startswith("Bearer ") else ""
    if token not in TOKENS:
        return JSONResponse({"error": "invalid or revoked token"}, status_code=401)
    msg = json.loads(await request.body())
    sid = request.headers.get("mcp-session-id")
    headers: Dict[str, str] = {}
    if msg.get("method") == "initialize":
        sid = uuid.uuid4().hex
        STATE.sessions[sid] = token
        headers["Mcp-Session-Id"] = sid
    elif STATE.sessions.get(sid or "") != token:
        return JSONResponse({"error": "unknown session"}, status_code=404)
    out = handle(msg, TOKENS[token])
    if out is None:
        return Response(status_code=202, headers=headers)
    body = "event: message\ndata: " + json.dumps(out) + "\n\n"       # like the real server: always SSE
    return Response(body, media_type="text/event-stream", headers=headers)


app = Starlette(routes=[Route("/mcp", mcp, methods=["POST"])])


def start() -> str:
    """Start the server in a thread; returns its base URL."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    t0 = time.time()
    while not server.started:
        if time.time() - t0 > 10:
            raise RuntimeError("fake Wealthfolio MCP server did not start")
        time.sleep(0.02)
    return f"http://127.0.0.1:{port}"
