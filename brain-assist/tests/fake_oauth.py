# SPDX-License-Identifier: AGPL-3.0-only
"""An in-process fake OAuth-protected MCP server and its authorization server
(SPEC §247 tests). Served through an `httpx.MockTransport`: no socket, no real
vendor. Host names are fictional (`*.example.test`); the tests map them to a
public address with `netguard.RESOLVER`."""
import base64
import hashlib
import json
import secrets
import time
from urllib.parse import parse_qs, urlsplit

import httpx

MCP_HOST = "mcp.example.test"
AS_HOST = "auth.example.test"
ISSUER = f"https://{AS_HOST}"
MCP_URL = f"https://{MCP_HOST}/mcp"
REDIRECT = "https://brain.example.org/"


class FakeOAuth:
    def __init__(self):
        self.reset()

    def reset(self):
        self.meta_patch = {}
        self.dcr = True
        self.revocation = True
        self.iss = True               # authorization responses carry `iss`
        self.confidential = False     # DCR hands out a client secret (basic auth)
        self.clients = {}
        self.codes = {}
        self.access = {}              # token -> {"exp", "client"}
        self.refresh = {}             # token -> {"client", "used"}
        self.log = []                 # (host, method, path, form/json)
        self.revoked = []
        self.lifetime = 3600
        self.refresh_delay = 0.0
        self.refresh_calls = 0
        self.refresh_mode = "ok"      # ok | invalid_grant | 500
        self.rotate = True
        self.prm_resource = MCP_URL
        self.www_resource_metadata = f"https://{MCP_HOST}/.well-known/oauth-protected-resource/mcp"
        self.prm_servers = [ISSUER]
        self.scopes_supported = ["read", "write", "offline_access"]
        self.www_scope = "read"
        self.token_error_description = "SECRET-DESC-CANARY"
        self.id_token = None
        self.tool_calls = 0
        self.mcp_401_always = False
        self.counter = 0

    # ── helpers for the test ────────────────────────────────────────────
    def meta(self):
        m = {"issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/authorize",
             "token_endpoint": f"{ISSUER}/token", "code_challenge_methods_supported": ["S256"],
             "response_types_supported": ["code"], "grant_types_supported": ["authorization_code", "refresh_token"],
             "scopes_supported": self.scopes_supported,
             "authorization_response_iss_parameter_supported": self.iss}
        if self.dcr:
            m["registration_endpoint"] = f"{ISSUER}/register"
        if self.revocation:
            m["revocation_endpoint"] = f"{ISSUER}/revoke"
        m.update(self.meta_patch)
        return {k: v for k, v in m.items() if v is not None}

    def add_client(self, client_id="manual-client", secret=None):
        self.clients[client_id] = {"secret": secret, "redirect_uris": [REDIRECT]}

    def authorize(self, url: str):
        """What the person's browser does: the provider checks the request and
        redirects back with a code. Returns (code, state, iss) or raises."""
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert urlsplit(url).netloc == AS_HOST
        c = self.clients.get(q["client_id"])
        assert c is not None, "unknown client"
        assert q["redirect_uri"] in c["redirect_uris"], "redirect_uri mismatch"   # exact match
        assert q["response_type"] == "code" and q["code_challenge_method"] == "S256"
        assert q["resource"], "resource missing"
        code = secrets.token_urlsafe(16)
        self.codes[code] = {"client_id": q["client_id"], "redirect_uri": q["redirect_uri"],
                            "challenge": q["code_challenge"], "resource": q["resource"],
                            "scope": q.get("scope", ""), "used": False}
        self.log.append((AS_HOST, "GET", "/authorize", q))
        return code, q["state"], (ISSUER if self.iss else None)

    def kill_access_tokens(self):
        self.access.clear()

    # ── transport ───────────────────────────────────────────────────────
    def transport(self):
        return httpx.MockTransport(self.handle)

    async def handle(self, req: httpx.Request) -> httpx.Response:
        host = (req.headers.get("host") or "").split(":")[0]
        path = req.url.path
        body = req.content.decode() if req.content else ""
        form = {}
        ctype = req.headers.get("content-type", "")
        if "json" in ctype and body:
            try:
                form = json.loads(body)
            except ValueError:
                form = {}
        elif body and "x-www-form-urlencoded" in ctype:
            form = {k: v[0] for k, v in parse_qs(body).items()}
        self.log.append((host, req.method, path, form))
        if host == MCP_HOST:
            return self.mcp(req, path, form)
        if host == AS_HOST:
            return await self.auth_server(req, path, form)
        return httpx.Response(404)

    # ── the MCP server ──────────────────────────────────────────────────
    def mcp(self, req, path, form):
        if path.startswith("/.well-known/oauth-protected-resource"):
            return httpx.Response(200, json={"resource": self.prm_resource,
                                             "authorization_servers": self.prm_servers,
                                             "scopes_supported": ["read", "write"]})
        if path != "/mcp":
            return httpx.Response(404)
        auth = req.headers.get("authorization", "")
        tok = auth[7:] if auth.lower().startswith("bearer ") else ""
        rec = self.access.get(tok)
        if self.mcp_401_always or rec is None or rec["exp"] < time.time():
            h = f'Bearer resource_metadata="{self.www_resource_metadata}"'
            if self.www_scope:
                h += f', scope="{self.www_scope}"'
            return httpx.Response(401, headers={"WWW-Authenticate": h}, json={"error": "unauthorized"})
        method = form.get("method")
        mid = form.get("id")
        if method == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": form["params"]["protocolVersion"], "capabilities": {},
                "serverInfo": {"name": "Fake Vendor", "version": "1"}}})
        if mid is None:
            return httpx.Response(202)
        if method == "tools/list":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                {"name": "ping", "description": "Ping", "inputSchema": {"type": "object"},
                 "annotations": {"readOnlyHint": True}}]}})
        if method == "tools/call":
            self.tool_calls += 1
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": mid, "result": {
                "content": [{"type": "text", "text": "pong"}]}})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": mid, "result": {}})

    # ── the authorization server ────────────────────────────────────────
    def _auth_client(self, req, form):
        cid = form.get("client_id")
        c = self.clients.get(cid)
        if c is None:
            return None
        if c["secret"]:
            basic = req.headers.get("authorization", "")
            if basic.startswith("Basic "):
                user, _, pw = base64.b64decode(basic[6:]).decode().partition(":")
                if user != cid or pw != c["secret"]:
                    return None
            elif form.get("client_secret") != c["secret"]:
                return None
        return c

    def _issue(self, cid, scope):
        self.counter += 1
        at = f"at-{self.counter}-{secrets.token_hex(6)}"
        self.access[at] = {"exp": time.time() + self.lifetime, "client": cid}
        out = {"access_token": at, "token_type": "Bearer", "expires_in": self.lifetime, "scope": scope}
        rt = f"rt-{self.counter}-{secrets.token_hex(6)}"
        self.refresh[rt] = {"client": cid, "used": False}
        out["refresh_token"] = rt
        if self.id_token:
            out["id_token"] = self.id_token
        return out

    async def auth_server(self, req, path, form):
        import asyncio
        if path.startswith("/.well-known/"):
            return httpx.Response(200, json=self.meta())
        if path == "/register":
            if not self.dcr:
                return httpx.Response(404)
            cid = f"dyn-{secrets.token_hex(4)}"
            sec = secrets.token_hex(8) if self.confidential else None
            self.clients[cid] = {"secret": sec, "redirect_uris": list(form.get("redirect_uris") or [])}
            self.registered = form
            out = {"client_id": cid, "redirect_uris": form.get("redirect_uris"),
                   "token_endpoint_auth_method": "client_secret_basic" if sec else "none"}
            if sec:
                out["client_secret"] = sec
            return httpx.Response(201, json=out)
        if path == "/revoke":
            self.revoked.append(form.get("token"))
            return httpx.Response(200)
        if path == "/token":
            c = self._auth_client(req, form)
            if c is None:
                return httpx.Response(401, json={"error": "invalid_client", "error_description": self.token_error_description})
            gt = form.get("grant_type")
            if gt == "authorization_code":
                rec = self.codes.get(form.get("code"))
                if rec is None or rec["used"] or rec["client_id"] != form["client_id"] \
                        or rec["redirect_uri"] != form.get("redirect_uri") or rec["resource"] != form.get("resource"):
                    return httpx.Response(400, json={"error": "invalid_grant", "error_description": self.token_error_description})
                rec["used"] = True
                ver = form.get("code_verifier", "")
                chal = base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).decode().rstrip("=")
                if chal != rec["challenge"]:
                    return httpx.Response(400, json={"error": "invalid_grant", "error_description": self.token_error_description})
                return httpx.Response(200, json=self._issue(form["client_id"], rec["scope"]))
            if gt == "refresh_token":
                self.refresh_calls += 1
                if self.refresh_delay:
                    await asyncio.sleep(self.refresh_delay)
                if self.refresh_mode == "500":
                    return httpx.Response(500, json={"error": "server_error", "error_description": self.token_error_description})
                rec = self.refresh.get(form.get("refresh_token"))
                if self.refresh_mode == "invalid_grant" or rec is None or rec["used"]:
                    return httpx.Response(400, json={"error": "invalid_grant", "error_description": self.token_error_description})
                if not form.get("resource"):
                    return httpx.Response(400, json={"error": "invalid_target"})
                rec["used"] = self.rotate
                return httpx.Response(200, json=self._issue(form["client_id"], "read"))
        return httpx.Response(400, json={"error": "unsupported_grant_type"})
