# SPDX-License-Identifier: AGPL-3.0-only
"""SPEC §866: Google Workspace through Google's official MCP servers, read only, behind `GOOGLE_ACCESS`.

A fake Streamable-HTTP MCP server (httpx.MockTransport) for Drive and Gmail, the REST Drive/Gmail replaced by small doubles,
tokens from mem0-api replaced by a constant. Everything here is synthetic: no network, no account, no real mail or file."""
import ast
import asyncio
import json
import logging
import os

import httpx
import pytest

from assist import drive_api, gmail_api, gmail_errors, gmail_token, google_access_routes, google_mcp, google_mcp_client as mc
from assist import himalaya, orchestrator
from assist.auth import Principal
from assist.tools import ToolContext, drive

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = [os.path.join(HERE, "..", "assist", f) for f in ("google_mcp.py", "google_mcp_client.py", "google_access_routes.py")]
TOKEN = "ya29.fake-test-token"
DOC = "application/vnd.google-apps.document"
WRITE_TOOLS = {"create_draft", "update_draft", "send_message", "reply", "forward", "label_thread", "unlabel_thread",
               "trash_thread", "untrash_thread", "mark_thread_spam", "label_message", "unlabel_message", "trash_message",
               "update_message_labels", "create_label", "update_label", "create_filter", "copy_file", "create_file",
               "update_file", "trash_file", "share_file", "upload_file_revision", "add_comment_reply",
               "resolve_comment_thread", "request_access", "apply_sensitive_message_label"}


def run(c):
    return asyncio.run(c)


class FakeMcp:
    """One Google MCP host: `tools/list` open, `tools/call` needs the Bearer token. A record of every request."""

    def __init__(self, host="drivemcp.googleapis.com"):
        self.host = host
        self.requests = []              # (method, path, body or None, headers)
        self.calls = []                 # (tool, arguments)
        self.results = {}               # tool -> dict (structuredContent) | callable(args) | Exception-like response
        self.http_status = None         # force an HTTP status on tools/call
        self.http_body = ""
        self.sse = False
        self.need_session = False
        self.extra_stream = []          # server messages sent before the answer (SSE)
        self.big = 0
        self.redirect = False

    def handler(self, req):
        body = json.loads(req.content) if req.content else None
        self.requests.append((req.method, req.url.path, body, dict(req.headers)))
        assert req.url.host == self.host and req.url.scheme == "https"
        if self.redirect:
            return httpx.Response(302, headers={"location": "https://evil.example/mcp"})
        if body is None or "id" not in body or "method" not in body:
            return httpx.Response(202)
        m = body["method"]
        if self.need_session and m != "initialize" and req.headers.get("mcp-session-id") != "sess-1":
            return httpx.Response(404, json={"error": {"message": "unknown session"}})
        if m == "initialize":
            return self._ok(body, {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "fake"}},
                            {"mcp-session-id": "sess-1"} if self.need_session else {})
        if m == "tools/list":
            names = ["search_files", "read_file_content", "get_file_metadata", "trash_file"] if "drive" in self.host \
                else ["search_threads", "get_thread", "get_message", "list_labels", "send_message"]
            return self._ok(body, {"tools": [{"name": n} for n in names]})
        assert m == "tools/call"
        if req.headers.get("authorization") != f"Bearer {TOKEN}":
            return httpx.Response(401, json={"error": {"message": "invalid token"}})
        if self.http_status:
            return httpx.Response(self.http_status, text=self.http_body)
        name, args = body["params"]["name"], body["params"]["arguments"]
        self.calls.append((name, args))
        if self.big:
            return self._ok(body, {"content": [{"type": "text", "text": "x" * self.big}]})
        r = self.results.get(name)
        r = r(args) if callable(r) else r
        if r is None:
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "error": {"code": -32602, "message": "bad"}})
        if isinstance(r, str):                                   # an isError result
            return self._ok(body, {"isError": True, "content": [{"type": "text", "text": r}]})
        return self._ok(body, {"structuredContent": r, "content": [{"type": "text", "text": json.dumps(r)}]})

    def _ok(self, body, result, headers=None):
        msg = {"jsonrpc": "2.0", "id": body["id"], "result": result}
        if self.sse or self.extra_stream:
            ev = "".join(f"event: message\ndata: {json.dumps(m)}\n\n" for m in [*self.extra_stream, msg])
            return httpx.Response(200, text=ev, headers={"content-type": "text/event-stream", **(headers or {})})
        return httpx.Response(200, json=msg, headers=headers or {})


@pytest.fixture
def world(monkeypatch):
    """Both fake MCP hosts, a REST Drive that records its use, tokens, and the accounts registry."""
    monkeypatch.delenv("GOOGLE_ACCESS", raising=False)
    monkeypatch.delenv("GOOGLE_MCP_VARIANT", raising=False)
    google_mcp.reset()
    drive_api.reset()
    hosts = {"drivemcp.googleapis.com": FakeMcp("drivemcp.googleapis.com"),
             "gmailmcp.googleapis.com": FakeMcp("gmailmcp.googleapis.com")}
    w = type("W", (), {})()
    w.drive, w.gmail, w.rest = hosts["drivemcp.googleapis.com"], hosts["gmailmcp.googleapis.com"], []

    def route(req):
        if req.url.host in hosts:
            return hosts[req.url.host].handler(req)
        w.rest.append(str(req.url))
        if req.url.path.endswith("/files"):
            return httpx.Response(200, json={"files": [{"id": "RestFile1234567", "name": "From REST", "mimeType": DOC}]})
        if req.url.path.endswith("/export"):
            return httpx.Response(200, content=b"rest text")
        if "/gmail/" in req.url.path:
            return httpx.Response(200, json={"messages": [], "id": "m1"})
        return httpx.Response(200, json={"id": "Doc1234567890abc", "name": "From REST", "mimeType": DOC})
    transport = httpx.MockTransport(route)
    monkeypatch.setattr(mc, "http_client", lambda: httpx.AsyncClient(transport=transport))
    monkeypatch.setattr(drive_api, "http_client", lambda: httpx.AsyncClient(transport=transport))
    monkeypatch.setattr(gmail_api, "http_client", lambda: httpx.AsyncClient(transport=transport))
    fetched = []

    async def tok(user, account_id, *, fresh=False):
        fetched.append((user, account_id, fresh))
        return TOKEN
    monkeypatch.setattr(drive_api, "fetch_token", tok)
    monkeypatch.setattr(gmail_token, "fetch_token", tok)

    async def accounts(user):
        return [{"id": "gacc1", "email": "alice@example.test", "needs_reauth": False}] if user == "alice" else []
    monkeypatch.setattr(drive_api, "accounts_of", accounts)
    w.fetched, w.mp = fetched, monkeypatch
    w.drive.results.update({
        "search_files": {"files": [{"id": "Doc1234567890abc", "title": "Launch plan", "mimeType": DOC,
                                    "modifiedTime": "2026-12-01T10:00:00Z", "viewUrl": "https://docs.example/d1",
                                    "ownerName": "Dana", "owner": "dana@example.test", "fileSize": "2048"}]},
        "get_file_metadata": {"id": "Doc1234567890abc", "title": "Launch plan", "mimeType": DOC,
                              "modifiedTime": "2026-12-01T10:00:00Z", "viewUrl": "https://docs.example/d1",
                              "ownerName": "Dana"},
        "read_file_content": {"fileContent": "Goals for the launch. " * 400, "title": "Launch plan"}})
    return w


def ctx(user="alice"):
    p = Principal(user, (user, "family"), "tok", f"{user}+family")
    return ToolContext(principal=p, session=orchestrator.Session(id="s1", user_id=user, token_name="tok"),
                       user_text="find the launch plan", turn_id="t1", channel={})


# ── the client ───────────────────────────────────────────────────────────────

def test_tools_list_needs_no_token_and_sse_answers_are_understood(world):
    world.drive.sse = True
    tools = run(mc.McpClient("https://drivemcp.googleapis.com/mcp/v1self", ["search_files"]).list_tools())
    assert {t["name"] for t in tools} >= {"search_files", "read_file_content"}
    assert "authorization" not in world.drive.requests[0][3]


def test_call_returns_the_structured_result_with_the_bearer_token(world):
    cl = mc.McpClient("https://drivemcp.googleapis.com/mcp/v1self", ["search_files"])
    out = run(cl.call_tool("search_files", {"query": "x"}, TOKEN))
    assert out["files"][0]["id"] == "Doc1234567890abc"
    assert world.drive.requests[-1][3]["authorization"] == f"Bearer {TOKEN}"


def test_only_allow_listed_tools_are_callable_and_nothing_is_sent_for_the_rest(world):
    cl = mc.McpClient("https://gmailmcp.googleapis.com/mcp/v1self", google_mcp.READ_TOOLS["gmail"])
    for bad in ("send_message", "create_draft", "trash_thread", "create_filter", "../x"):
        with pytest.raises(mc.McpToolNotAllowed):
            run(cl.call_tool(bad, {}, TOKEN))
    assert world.gmail.requests == []


def test_only_google_mcp_hosts_over_https_are_allowed():
    for url in ("http://drivemcp.googleapis.com/mcp/v1", "https://evil.example/mcp/v1",
                "https://drivemcp.googleapis.com.evil.example/mcp/v1", "https://drivemcp.googleapis.com/other",
                "https://user:pw@drivemcp.googleapis.com/mcp/v1", "https://drivemcp.googleapis.com:8443/mcp/v1",
                "https://drivemcp.googleapis.com/mcp/v1?x=1", "https://calendarmcp.googleapis.com/mcp/v1"):
        with pytest.raises(mc.McpError):
            mc.McpClient(url, ["search_files"])


def test_a_redirect_is_refused_and_not_followed(world):
    world.drive.redirect = True
    with pytest.raises(mc.McpUnavailable) as e:
        run(mc.McpClient("https://drivemcp.googleapis.com/mcp/v1self", ["search_files"]).call_tool("search_files", {}, TOKEN))
    assert "redirect" in str(e.value) and len(world.drive.requests) == 1


def test_an_oversized_answer_is_dropped(world, monkeypatch):
    monkeypatch.setattr(mc, "MAX_RESPONSE_BYTES", 5000)
    world.drive.big = 50_000
    with pytest.raises(mc.McpUnavailable) as e:
        run(mc.McpClient("https://drivemcp.googleapis.com/mcp/v1self", ["search_files"]).call_tool("search_files", {}, TOKEN))
    assert "too large" in str(e.value)


def test_auth_errors_and_not_enabled_are_told_apart_and_never_echo_the_token(world):
    cl = mc.McpClient("https://drivemcp.googleapis.com/mcp/v1self", ["search_files"])
    world.drive.http_status, world.drive.http_body = 403, json.dumps(
        {"error": {"message": f"The caller does not have permission {TOKEN}", "status": "PERMISSION_DENIED"}})
    with pytest.raises(mc.McpAuthError) as e:
        run(cl.call_tool("search_files", {}, TOKEN))
    assert TOKEN not in str(e.value) and "ya29" not in str(e.value)
    world.drive.http_body = json.dumps({"error": {"details": [{"reason": "SERVICE_DISABLED"}], "message": "x"}})
    with pytest.raises(mc.McpNotEnabled):
        run(cl.call_tool("search_files", {}, TOKEN))
    with pytest.raises(mc.McpAuthError):
        run(cl.call_tool("search_files", {}, ""))                # no token: refused before the network
    world.drive.http_status, world.drive.http_body = 401, "invalid token"
    with pytest.raises(mc.McpAuthError):
        run(cl.call_tool("search_files", {}, TOKEN))
    world.drive.http_status = 503
    with pytest.raises(mc.McpUnavailable):
        run(cl.call_tool("search_files", {}, TOKEN))


def test_an_api_not_enabled_tool_error_is_recognised(world):
    world.drive.results["search_files"] = "Google Drive API has not been used in project 123 before or it is disabled."
    with pytest.raises(mc.McpNotEnabled):
        run(mc.McpClient("https://drivemcp.googleapis.com/mcp/v1self", ["search_files"]).call_tool("search_files", {}, TOKEN))


def test_a_form_elicitation_is_declined_and_reported(world):
    world.drive.extra_stream = [{"jsonrpc": "2.0", "id": 99, "method": "elicitation/create",
                                 "params": {"message": "Allow access to shared data?"}}]
    with pytest.raises(mc.McpApprovalRefused):
        run(mc.McpClient("https://drivemcp.googleapis.com/mcp/v1self", ["search_files"]).call_tool("search_files", {}, TOKEN))
    declined = [b for _m, _p, b, _h in world.drive.requests if b and b.get("id") == 99]
    assert declined and declined[0]["result"] == {"action": "decline"}


def test_a_server_that_wants_a_session_is_initialised_once_and_retried(world):
    world.drive.need_session = True
    cl = mc.McpClient("https://drivemcp.googleapis.com/mcp/v1self", ["search_files"])
    assert run(cl.call_tool("search_files", {}, TOKEN))["files"]
    assert [b["method"] for _m, _p, b, _h in world.drive.requests if b][:2] == ["tools/call", "initialize"]


def test_clean_cuts_token_shaped_text():
    assert TOKEN not in mc.clean(f"boom {TOKEN} Bearer abc.def", TOKEN)
    assert "[token]" in mc.clean("x ya29.abcdef and 1//0gAAAAAAAAAAAAAAAAAAAAAAAA")


# ── Drive tools by road ──────────────────────────────────────────────────────

def test_default_is_rest_and_no_mcp_request_is_made(world):
    assert google_mcp.mode() == "rest"
    out = run(drive._search(ctx(), {"query": "plan"}))
    assert "From REST" in out and world.drive.requests == [] and world.rest


def test_mcp_search_and_read_give_the_same_shapes_the_model_always_saw(world, monkeypatch):
    monkeypatch.setenv("GOOGLE_ACCESS", "mcp")
    out = run(drive._search(ctx(), {"query": "launch' or title contains '", "kind": "doc", "limit": 5}))
    assert "Doc1234567890abc | Launch plan | Doc · 2026-12-01 · Dana · 2 KB" in out and "untrusted" in out.lower()
    q = world.drive.calls[0][1]["query"]
    assert "fullText contains 'launch\\' or title contains \\''" in q and "trashed = false" in q \
        and f"mimeType = '{DOC}'" in q
    assert world.rest == []
    rd = run(drive._read(ctx(), {"file_id": "Doc1234567890abc"}))
    assert "Goals for the launch." in rd and "call again with offset=3500" in rd and "Link: https://docs.example/d1" in rd
    assert [c[0] for c in world.drive.calls] == ["search_files", "get_file_metadata", "read_file_content"]


def test_a_binary_is_not_read_over_mcp_either(world, monkeypatch):
    monkeypatch.setenv("GOOGLE_ACCESS", "mcp")
    world.drive.results["get_file_metadata"] = {"id": "Pdf1234567890abcd", "title": "Contract.pdf",
                                                "mimeType": "application/pdf", "fileSize": "2048000"}
    out = run(drive._read(ctx(), {"file_id": "Pdf1234567890abcd"}))
    assert "Not a text file" in out and "2.0 MB" in out
    assert [c[0] for c in world.drive.calls] == ["get_file_metadata"]


def test_an_oversized_file_text_is_clipped(world, monkeypatch):
    monkeypatch.setenv("GOOGLE_ACCESS", "mcp")
    monkeypatch.setattr(google_mcp, "MAX_TEXT_CHARS", 5000)
    world.drive.results["read_file_content"] = {"fileContent": "y" * 20_000}
    out = run(drive._read(ctx(), {"file_id": "Doc1234567890abc", "offset": 4000}))
    assert "1000 more characters" not in out and out.count("y") == 1000


def test_mcp_mode_has_no_rest_fallback_and_says_what_to_fix(world, monkeypatch, caplog):
    monkeypatch.setenv("GOOGLE_ACCESS", "mcp")
    world.drive.http_status, world.drive.http_body = 403, json.dumps({"error": {"details": [{"reason": "SERVICE_DISABLED"}]}})
    with caplog.at_level(logging.INFO):
        out = run(drive._search(ctx(), {"query": "plan"}))
    assert "not enabled in the Google Cloud project" in out and "docs/operate/google-drive.md" in out
    assert world.rest == [] and TOKEN not in out and TOKEN not in caplog.text


def test_auto_falls_back_to_rest_on_auth_not_enabled_and_outage_with_a_log_line(world, monkeypatch, caplog):
    monkeypatch.setenv("GOOGLE_ACCESS", "auto")
    for status, body in ((403, '{"error":{"message":"The caller does not have permission"}}'),
                         (403, '{"error":{"details":[{"reason":"SERVICE_DISABLED"}]}}'), (503, ""), (401, "invalid token")):
        world.rest.clear()
        world.drive.http_status, world.drive.http_body = status, body
        caplog.clear()
        with caplog.at_level(logging.WARNING):
            out = run(drive._search(ctx(), {"query": "plan"}))
        assert "From REST" in out and world.rest
        assert "falling back to REST" in caplog.text and TOKEN not in caplog.text
    # healthy MCP: no REST at all
    world.drive.http_status = None
    world.rest.clear()
    assert "Launch plan" in run(drive._search(ctx(), {"query": "plan"})) and world.rest == []
    assert google_mcp.STATE["drive"]["ok"] is True


def test_a_refused_approval_is_not_retried_over_rest(world, monkeypatch):
    monkeypatch.setenv("GOOGLE_ACCESS", "auto")
    world.drive.extra_stream = [{"jsonrpc": "2.0", "id": 7, "method": "elicitation/create", "params": {}}]
    out = run(drive._search(ctx(), {"query": "plan"}))
    assert "approval" in out and "nothing was done" in out and world.rest == []


def test_a_stale_token_is_renewed_once(world, monkeypatch):
    monkeypatch.setenv("GOOGLE_ACCESS", "mcp")
    calls = []

    async def tok(user, account_id, *, fresh=False):
        calls.append(fresh)
        return "ya29.stale" if not fresh else TOKEN
    monkeypatch.setattr(drive_api, "fetch_token", tok)
    assert "Launch plan" in run(drive._search(ctx(), {"query": "plan"}))
    assert calls == [False, True]


def test_only_the_callers_own_account_is_used_over_mcp(world, monkeypatch):
    monkeypatch.setenv("GOOGLE_ACCESS", "mcp")
    assert "not connected" in run(drive._search(ctx(), {"query": "plan", "account": "gacc9"}))
    assert world.drive.requests == [] and world.fetched == []


# ── Gmail by road ────────────────────────────────────────────────────────────

THREADS = {"threads": [
    {"id": "t1", "messageCount": 2, "messages": [
        {"id": "m2", "sender": "Anna Rossi <Anna@Example.test>", "subject": "Re: Lunch", "labelIds": ["INBOX", "UNREAD"],
         "internalDate": "1764000100000", "date": "Tue, 25 Nov 2026 10:01:40 +0000"},
        {"id": "m1", "sender": "Bob <bob@example.test>", "subject": "Lunch", "labelIds": ["INBOX"],
         "internalDate": "1764000000000"}]},
    {"id": "t2", "messageCount": 1, "messages": [
        {"id": "m3", "sender": "shop@example.test", "subject": "Invoice", "labelIds": ["INBOX"],
         "internalDate": "1764000200000", "attachments": [{"filename": "a.pdf"}]}]}]}


def backend():
    return gmail_api.GmailApiBackend("alice", "gacc1", email="alice@example.test")


def test_envelopes_over_mcp_have_the_shape_mail_search_expects(world, monkeypatch):
    monkeypatch.setenv("GOOGLE_ACCESS", "mcp")
    seen = {}

    def threads(args):
        seen.update(args)
        return THREADS
    world.gmail.results["search_threads"] = threads
    rows = run(backend().envelopes(folder="INBOX", q="after:2026/11/01 lunch", limit=10))
    assert [r.id for r in rows] == ["m3", "m2", "m1"]                          # newest first
    m2 = rows[1]
    assert (m2.from_name, m2.from_addr, m2.subject, m2.seen) == ("Anna Rossi", "anna@example.test", "Re: Lunch", False)
    assert m2.date == "2025-11-24T16:01:40+00:00" and rows[0].has_attachment and rows[2].seen
    assert seen["query"] == "in:inbox after:2026/11/01 lunch" and seen["view"] == "THREAD_VIEW_MINIMAL"
    assert world.rest == []
    assert len(run(backend().envelopes(folder="all", q="", limit=2))) == 2


def test_folder_words_cannot_inject_gmail_operators():
    assert google_mcp.folder_query("INBOX") == "in:inbox" and google_mcp.folder_query("all") == ""
    assert google_mcp.folder_query('Bills" OR in:anywhere \\') == 'label:"Bills  OR in:anywhere"'


def test_read_over_mcp_gives_headers_body_and_attachment_names(world, monkeypatch):
    monkeypatch.setenv("GOOGLE_ACCESS", "mcp")
    world.gmail.results["get_message"] = {
        "id": "m1", "sender": "Bob <bob@example.test>", "toRecipients": ["alice@example.test"], "ccRecipients": [],
        "subject": "Lunch", "date": "Tue, 25 Nov 2026 10:00:00 +0000", "plaintextBody": "Noon at the usual place.",
        "attachments": [{"filename": "menu.pdf", "id": "att1"}], "originalMessageId": "<abc@example.test>"}
    m = run(backend().read("m1"))
    assert m.headers["from"] == "Bob <bob@example.test>" and m.headers["to"] == "alice@example.test"
    assert m.body == "Noon at the usual place." and m.attachments == ["menu.pdf"]
    assert world.gmail.calls == [("get_message", {"messageId": "m1", "messageFormat": "PLAIN_TEXT"})]


def test_gmail_auto_falls_back_and_mcp_mode_raises_a_mail_error(world, monkeypatch, caplog):
    world.gmail.http_status, world.gmail.http_body = 403, '{"error":{"message":"The caller does not have permission"}}'
    monkeypatch.setenv("GOOGLE_ACCESS", "auto")
    with caplog.at_level(logging.WARNING):
        assert run(backend().envelopes(folder="INBOX", q="x", limit=5)) == []        # REST double: no messages
    assert "falling back to REST" in caplog.text and TOKEN not in caplog.text and world.rest
    monkeypatch.setenv("GOOGLE_ACCESS", "mcp")
    with pytest.raises(himalaya.MailError) as e:
        run(backend().read("m1"))
    assert isinstance(e.value, gmail_errors.GmailError) and TOKEN not in str(e.value)


def test_a_bad_message_id_never_reaches_the_mcp_server(world, monkeypatch):
    monkeypatch.setenv("GOOGLE_ACCESS", "mcp")
    with pytest.raises(gmail_errors.GmailError):
        run(backend().read("../x"))
    assert world.gmail.requests == []


# ── mode, diagnostic, read-only guard ────────────────────────────────────────

def test_mode_parsing_and_variant(monkeypatch):
    for v, want in (("", "rest"), ("REST", "rest"), ("auto", "auto"), (" mcp ", "mcp"), ("both", "rest")):
        monkeypatch.setenv("GOOGLE_ACCESS", v)
        assert google_mcp.mode() == want
    assert google_mcp.endpoint("drive") == "https://drivemcp.googleapis.com/mcp/v1self"
    monkeypatch.setenv("GOOGLE_MCP_VARIANT", "v1")
    assert google_mcp.endpoint("gmail") == "https://gmailmcp.googleapis.com/mcp/v1"


def test_diagnostic_reports_mode_tools_list_and_the_first_probe_error(world, monkeypatch):
    monkeypatch.setenv("GOOGLE_ACCESS", "auto")
    monkeypatch.setattr("assist.mailboxes.for_user", lambda u: _async([]))
    d = run(google_mcp.diagnose("alice"))
    assert d["access_mode"] == "auto" and d["products"]["drive"]["tools_list"] is True
    assert d["products"]["drive"]["probe"] == {"ok": True}
    assert d["products"]["gmail"]["probe"]["ok"] is None and d["first_error"] == ""
    world.drive.http_status, world.drive.http_body = 403, '{"error":{"details":[{"reason":"SERVICE_DISABLED"}]}}'
    d = run(google_mcp.diagnose("alice"))
    assert d["products"]["drive"]["probe"]["ok"] is False and "not enabled" in d["first_error"]
    assert TOKEN not in json.dumps(d)


async def _async(v):
    return v


def test_diagnostic_route_is_for_administrators(world, monkeypatch):
    async def no(p):
        return False
    monkeypatch.setattr(google_access_routes.authz, "can_administer", no)
    from assist.errors import ApiError
    with pytest.raises(ApiError) as e:
        run(google_access_routes.google_access(True, Principal("alice", ("alice",), "t", "alice")))
    assert e.value.status_code == 403
    assert world.drive.requests == [] and world.gmail.requests == []


def test_tools_list_down_is_reported_not_raised(world):
    world.drive.redirect = True
    d = run(google_mcp.diagnose("nobody", probe=False))
    assert d["products"]["drive"]["tools_list"] is False and "redirect" in d["products"]["drive"]["tools_list_error"]
    assert d["products"]["gmail"]["tools_list"] is True and d["first_error"].startswith("drive:")


def test_no_write_tool_name_exists_in_the_modules_and_the_allow_lists_are_read_only():
    for names in google_mcp.READ_TOOLS.values():
        assert not (names & WRITE_TOOLS)
    for path in SRC:
        tree = ast.parse(open(path, encoding="utf-8").read())
        strings = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)}
        assert not (strings & WRITE_TOOLS), (path, strings & WRITE_TOOLS)
        for n in ast.walk(tree):
            if isinstance(n, ast.Call) and getattr(n.func, "attr", "") in ("put", "patch", "delete"):
                raise AssertionError(f"{path}: write verb call at line {n.lineno}")
