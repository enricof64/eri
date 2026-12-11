# SPDX-License-Identifier: AGPL-3.0-only
"""The native MCP side of the fake Wealthfolio (SPEC §879): an httpx transport that answers like Wealthfolio 3.13.1's `/mcp`.

It mirrors what was OBSERVED on a throwaway 3.13.1 (2026-12-11), with invented data: SSE replies and an `Mcp-Session-Id`
(404 for an unknown session), a Bearer token whose scopes decide which tools run (`Scope denied: tool 'x' requires <scope>`,
`isError: true`), errors as a list of "field: message" strings, `isDuplicate`, `financialRows[].activityId`,
`duplicate_skipped`, `committed: false` with `errors` for a provider that returns no quote, `errors: [...]` on commit
(without `isError`), `splitReview` in the update preview.

It works on the SAME `FakeWF` state as the REST fake (it asks the REST handler for the check, the import, the edit, the
delete...), so a test can run against REST or native and look at the same recorders (`fake.imported`, `fake.edited`,
`fake.deleted`, `fake.quotes`, `fake.profile_puts`, `fake.mode_puts`, `fake.unlinked`).
"""
import json
from typing import Any, Dict, List, Optional

import httpx

TOKENS = {"wf-write": None,                        # every scope
          "wf-read": ["accounts:read", "holdings:read", "activities:read"]}
NEEDS = {"prepare_activity_import": "activities:draft", "commit_activity_import": "activities:write",
         "prepare_activity_updates": "activities:draft", "commit_activity_updates": "activities:write",
         "prepare_activity_deletions": "activities:draft", "commit_activity_deletions": "activities:write",
         "unlink_transfer_activities": "activities:write", "prepare_quote_import": "market-data:write",
         "commit_quote_import": "market-data:write", "prepare_asset_update": "market-data:write",
         "commit_asset_update": "market-data:write", "refresh_market_data": "market-data:write"}
COOKIE = {"cookie": "wf_session=sess-alice"}


class FakeMcp:
    def __init__(self, fake: Any, token: str = "wf-write"):
        self.fake = fake
        self.token = token
        self.calls: List[Dict[str, Any]] = []
        self.sessions: Dict[str, bool] = {}
        self.forget_sessions = 0            # >0: answer the next tools/call with 404 (a restarted server) this many times
        self.provider_quote: Dict[str, float] = {}   # (provider code) -> price the provider returns for any asset it is bound to
        self.fail_commit: Optional[str] = None       # a tool name whose commit answers isError

    # ── transport ────────────────────────────────────────────────────────
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)

    def _sse(self, msg: Dict[str, Any], sid: str = "") -> httpx.Response:
        headers = {"content-type": "text/event-stream"}
        if sid:
            headers["mcp-session-id"] = sid
        return httpx.Response(200, headers=headers, text="event: message\ndata: " + json.dumps(msg) + "\n\n")

    def _result(self, mid: Any, payload: Any, error: bool = False) -> httpx.Response:
        text = payload if isinstance(payload, str) else json.dumps(payload)
        res: Dict[str, Any] = {"content": [{"type": "text", "text": text}], "isError": error}
        if not error and not isinstance(payload, str):
            res["structuredContent"] = payload
        return self._sse({"jsonrpc": "2.0", "id": mid, "result": res})

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path != "/mcp":
            return httpx.Response(404, text="not found")
        if request.headers.get("authorization") != f"Bearer {self.token}" or self.token not in TOKENS:
            return httpx.Response(401, text="unauthorized")
        msg = json.loads(request.content)
        method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if method == "initialize":
            sid = f"sess-{len(self.sessions) + 1}"
            self.sessions[sid] = True
            return self._sse({"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}},
                                                                    "serverInfo": {"name": "wealthfolio", "version": "3.13.1"}}}, sid)
        sid = request.headers.get("mcp-session-id", "")
        if not self.sessions.get(sid) or (method == "tools/call" and self.forget_sessions > 0):
            if method == "tools/call" and self.forget_sessions > 0:
                self.forget_sessions -= 1
                self.sessions.pop(sid, None)
            return httpx.Response(404, text="unknown session")
        if mid is None:
            return httpx.Response(202)
        name, args = params.get("name"), params.get("arguments") or {}
        self.calls.append({"name": name, "args": args})
        need = NEEDS.get(name)
        scopes = TOKENS[self.token]
        if need and scopes is not None and need not in scopes:
            return self._result(mid, f"Scope denied: tool '{name}' requires {need}", True)
        fn = getattr(self, "t_" + str(name), None)
        if fn is None:
            return self._result(mid, f"unknown tool {name}", True)
        if self.fail_commit == name:
            return self._result(mid, "Tool execution failed: the writer refused", True)
        try:
            return self._result(mid, fn(args))
        except _Refuse as e:
            return self._result(mid, str(e), True)

    # ── the REST fake underneath ─────────────────────────────────────────
    def _rest(self, method: str, path: str, body: Any = None, record: bool = True) -> httpx.Response:
        req = httpx.Request(method, "http://wealthfolio.test/api/v1" + path, headers=COOKIE,
                            content=json.dumps(body).encode() if body is not None else b"")
        n = len(self.fake.calls)
        res = self.fake.handler(req)
        if not record:                        # an internal look-up of this fake, not something the client called
            del self.fake.calls[n:]
        return res

    def _asset(self, aid: str) -> Optional[Dict[str, Any]]:
        return next((a for a in self.fake.assets if a["id"] == aid), None)

    # ── activities ───────────────────────────────────────────────────────
    @staticmethod
    def _msgs(errs: Optional[Dict[str, List[str]]]) -> List[str]:
        return [f"{k}: {m}" for k, v in (errs or {}).items() for m in v]

    def _rest_row(self, a: Dict[str, Any]) -> Dict[str, Any]:
        row = dict(a, isDraft=False, isValid=True)
        row.setdefault("symbol", "")
        return row

    def t_prepare_activity_import(self, args: Dict[str, Any], record: bool = True) -> Dict[str, Any]:
        rows, valid = [], 0
        for i, a in enumerate(args["activities"], 1):
            checked = self._rest("POST", "/activities/import/check", {"activities": [self._rest_row(a)]}, record).json()[0]
            errs = self._msgs(checked.get("errors"))
            out = {"lineNumber": i, "date": a["date"], "symbol": a.get("symbol") or "", "activityType": a["activityType"],
                   "isValid": not errs, "isDuplicate": bool(checked.get("duplicateOfId"))}
            for k in ("symbolName", "exchangeMic", "quoteCcy", "instrumentType", "quoteMode"):
                if a.get(k):
                    out[k] = a[k]
            if errs:
                out["errors"] = errs
            valid += not errs
            rows.append(out)
        return {"summary": {"total": len(rows), "valid": valid, "invalid": len(rows) - valid,
                            "duplicates": sum(r["isDuplicate"] for r in rows)}, "rows": rows}

    def t_commit_activity_import(self, args: Dict[str, Any]) -> Dict[str, Any]:
        prep = self.t_prepare_activity_import(args, record=False)
        if prep["summary"]["invalid"]:
            raise _Refuse("Nothing was imported: " + "; ".join(prep["rows"][0].get("errors") or ["invalid row"]))
        rows, imported, dups = [], 0, 0
        for i, (a, p) in enumerate(zip(args["activities"], prep["rows"])):
            if p["isDuplicate"] and not a.get("forceImport"):
                rows.append({"index": i, "lineNumber": i + 1, "financialStatus": "duplicate_skipped", "activityId": "existing-0000"})
                dups += 1
                continue
            res = self._rest("POST", "/activities/import", {"activities": [self._rest_row(a)]}).json()
            rows.append({"index": i, "lineNumber": i + 1, "financialStatus": "imported",
                         "activityId": res["persistedRows"][0]["activityId"]})
            imported += 1
        return {"financialRows": rows, "importRunId": "run-n1", "draft": 0,
                "summary": {"total": len(rows), "imported": imported, "skipped": dups, "duplicates": dups, "assetsCreated": 0,
                            "success": True, "errorMessage": None}}

    def _stored(self, activity_id: str) -> Optional[Dict[str, Any]]:
        return next((a for a in self.fake.activities if a["id"] == activity_id), None)

    def t_prepare_activity_updates(self, args: Dict[str, Any]) -> Dict[str, Any]:
        out = []
        for i, u in enumerate(args["updates"]):
            a = self._stored(u["activityId"])
            if a is None:
                out.append({"splitReview": [], "index": i, "activityId": u["activityId"], "status": "invalid",
                            "error": "Activity error: Not found: Record not found"})
                continue
            out.append({"splitReview": [{"activityId": a["id"], "removedSplits": 0, "hasRetainedCategoryAssignment": False,
                                         "fingerprint": "f" * 8}], "index": i, "activityId": a["id"], "status": "ready", "changes": []})
        return {"rows": out, "summary": {"total": len(out), "ready": sum(r["status"] == "ready" for r in out),
                                         "invalid": sum(r["status"] != "ready" for r in out)}}

    def t_commit_activity_updates(self, args: Dict[str, Any]) -> Dict[str, Any]:
        updated, errors = [], []
        for i, u in enumerate(args["updates"]):
            a = self._stored(u["activityId"])
            if a is None:
                errors.append({"index": i, "activityId": u["activityId"], "message": "Activity error: Not found: Record not found"})
                continue
            body = {"id": a["id"], "accountId": u.get("accountId", a["accountId"]), "activityType": u.get("activityType", a["activityType"]),
                    "activityDate": u.get("date", a["date"][:10]), "quantity": u.get("quantity", a.get("quantity")),
                    "unitPrice": u.get("unitPrice", a.get("unitPrice")), "amount": u.get("amount", a.get("amount")),
                    "fee": u.get("fee", a.get("fee")), "comment": u.get("notes", a.get("comment")),
                    "currency": u.get("currency", a.get("currency"))}
            self._rest("PUT", "/activities", body)
            updated.append({"index": i, "activityId": a["id"], "changes": []})
        return {"updated": updated, "errors": errors}

    def t_prepare_activity_deletions(self, args: Dict[str, Any]) -> Dict[str, Any]:
        ids = args["activityIds"]
        rows = []
        for i, aid in enumerate(ids):
            a = self._stored(aid)
            if a is None:
                rows.append({"index": i, "activityId": aid, "status": "invalid", "error": "Activity error: Not found: Record not found"})
            elif a.get("sourceGroupId") and not any((self._stored(o) or {}).get("sourceGroupId") == a["sourceGroupId"]
                                                    for o in ids if o != aid):
                rows.append({"index": i, "activityId": aid, "status": "invalid",
                             "error": f"Activity {aid} is a linked transfer leg; deleting it also deletes the other leg. "
                                      "Preview and delete both ids together, or unlink them first"})
            else:
                rows.append({"index": i, "activityId": aid, "status": "ready"})
        return {"rows": rows, "summary": {"total": len(rows), "ready": sum(r["status"] == "ready" for r in rows),
                                          "invalid": sum(r["status"] != "ready" for r in rows)}}

    def t_commit_activity_deletions(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Observed: a linked pair is ONE `deleted` entry (the first leg, with `linkedActivity`) and the second leg in `deletedWithPair`."""
        deleted, with_pair, errors, groups = [], [], [], set()
        for i, aid in enumerate(args["activityIds"]):
            a = self._stored(aid)
            if a is None:
                errors.append({"index": i, "activityId": aid, "message": "Activity error: Not found: Record not found"})
                continue
            if a.get("sourceGroupId") and a["sourceGroupId"] in groups:
                with_pair.append({"index": i, "activityId": aid, "deletedWith": 0})
            else:
                deleted.append({"index": i, "activityId": aid, "activity": {"activityType": a["activityType"]}})
            if a.get("sourceGroupId"):
                groups.add(a["sourceGroupId"])
            self._rest("DELETE", f"/activities/{aid}")
        return {"deleted": deleted, "deletedWithPair": with_pair, "errors": errors}

    def t_unlink_transfer_activities(self, args: Dict[str, Any]) -> Dict[str, Any]:
        done, errors = [], []
        for i, p in enumerate(args["pairs"]):
            a, b = self._stored(p["activityAId"]), self._stored(p["activityBId"])
            if not (a and b and a.get("sourceGroupId") and a.get("sourceGroupId") == b.get("sourceGroupId")):
                errors.append({"index": i, "message": "Activity error: Invalid data: Both activities must already be linked"})
                continue
            self._rest("POST", "/activities/unlink", {"activityAId": p["activityAId"], "activityBId": p["activityBId"]})
            done.append({"transferInId": p["activityBId"], "transferOutId": p["activityAId"]})
        return {"unlinked": done, "errors": errors}

    # ── prices ───────────────────────────────────────────────────────────
    def _quote_rows(self, args: Dict[str, Any]) -> List[Dict[str, Any]]:
        rows = []
        for i, q in enumerate(args["quotes"]):
            a = self._asset(q["assetId"])
            if a is None:
                rows.append({"index": i, **q, "outcome": "invalid", "errors": [f"Asset not found: '{q['assetId']}'"]})
                continue
            rows.append({"index": i, **q, "outcome": "create", "asset": {"symbol": a["displayCode"], "quoteMode": a["quoteMode"]}})
        return rows

    def t_prepare_quote_import(self, args: Dict[str, Any]) -> Dict[str, Any]:
        rows = self._quote_rows(args)
        return {"summary": {"total": len(rows), "invalid": sum(r["outcome"] == "invalid" for r in rows)}, "rows": rows}

    def t_commit_quote_import(self, args: Dict[str, Any]) -> Dict[str, Any]:
        rows = self._quote_rows(args)
        if any(r["outcome"] == "invalid" for r in rows):
            return {"committed": False, "saved": 0, "rows": rows, "message": "Nothing was saved: fix or remove invalid rows"}
        for q in args["quotes"]:
            self.fake.quotes.append((q["assetId"], {"assetId": q["assetId"], "close": q["price"], "currency": q["currency"],
                                                    "timestamp": q["date"] + "T00:00:00Z", "dataSource": "MANUAL"}))
        return {"committed": True, "saved": len(rows), "rows": rows, "recalculation": "queued"}

    def _asset_change(self, args: Dict[str, Any]) -> Dict[str, Any]:
        a = self._asset(args["assetId"])
        if a is None:
            return {"assetId": args["assetId"], "ready": False, "errors": [f"Asset not found: '{args['assetId']}'"]}
        out: Dict[str, Any] = {"assetId": a["id"], "ready": True, "changes": []}
        prov = args.get("preferredProvider")
        if prov:
            code = prov.split(":", 1)[1]
            if (a["id"], code) not in self.fake.fetch and code not in self.provider_quote:
                out.update(ready=False, errors=[f"{prov} returned no quote for {a['displayCode']}; check the symbol, exchange and provider"])
        return out

    def t_prepare_asset_update(self, args: Dict[str, Any]) -> Dict[str, Any]:
        return self._asset_change(args)

    def t_commit_asset_update(self, args: Dict[str, Any]) -> Dict[str, Any]:
        chk = self._asset_change(args)
        if chk.get("errors"):
            return {"assetId": args["assetId"], "committed": False, "changes": [], "recalculation": "none", "errors": chk["errors"]}
        a = self._asset(args["assetId"])
        if args.get("quoteMode") and args["quoteMode"] != a["quoteMode"]:
            a["quoteMode"] = args["quoteMode"]
            self.fake.mode_puts.append((a["id"], {"quoteMode": args["quoteMode"]}))
        if args.get("preferredProvider"):
            code = args["preferredProvider"].split(":", 1)[1]
            self.fake.profile_puts.append((a["id"], {"providerConfig": {"preferred_provider": "CUSTOM_SCRAPER",
                                                                         "custom_provider_code": code}}))
            if (a["id"], code) in self.fake.fetch:                   # the queued sync lands: the quote is there when we look
                self.fake.history.setdefault(a["id"], []).append(self.fake.fetch[(a["id"], code)])
        return {"assetId": a["id"], "committed": True, "changes": [], "recalculation": "queued"}

    def t_refresh_market_data(self, args: Dict[str, Any]) -> Dict[str, Any]:
        for aid in args.get("assetIds") or []:
            self.fake.synced.append(aid)
        return {"mode": args["mode"], "status": "queued", "recalculation": "queued"}


class _Refuse(Exception):
    """A tool answers `isError: true` with this text."""
