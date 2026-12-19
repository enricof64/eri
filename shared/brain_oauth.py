# SPDX-License-Identifier: MPL-2.0
"""Shared AUTH_MODE selection + OAuth passthrough routes for the Second Brain
MCP servers (eri-brain-mcp, eri-coding-mcp).

AUTH_MODE=bearer (default): sbmcp_ show-once tokens (Hermes, Claude Code, Pi).
AUTH_MODE=oidc: OAuth front for DCR-only clients (Claude.ai/desktop/mobile
custom connectors) — FastMCP OAuthProxy handles Dynamic Client Registration
and delegates login to Pocket ID (one static upstream client, creds in env).
AUTH_MODE=oidc-direct: resource-server mode for connectors WITH an
admin-supplied OAuth client id/secret — we only advertise the AS and verify
its JWTs, plus passthrough routes (see register_oauth_routes).

Env: OIDC_ISSUER, OIDC_CLIENT_ID, OIDC_CLIENT_SECRET, PUBLIC_BASE_URL.
`build_auth` and `register_oauth_routes` take the mode and the public URL as arguments (default: the
process-wide AUTH_MODE / PUBLIC_BASE_URL), so ONE process can hold a bearer listener and an OAuth listener
side by side (`eri-mcp`).
The provider's endpoints come from its discovery document (any OIDC provider,
ADR 0007); OIDC_AUTHORIZATION_ENDPOINT, OIDC_TOKEN_ENDPOINT and OIDC_JWKS_URI
override it. Pocket ID's own paths are only the fallback when discovery is
unreachable at start, so an existing Pocket ID deployment behaves as before.
"""
import logging
import os

import httpx

from brain_auth import BrainTokenVerifier, mapped_jwt_verifier

AUTH_MODE = os.getenv("AUTH_MODE", "bearer")
log = logging.getLogger("brain_oauth")

# Pocket ID's paths: the fallback when discovery fails (they were hard-coded
# here until 2026-10-20).
_FALLBACK = {"authorization_endpoint": "/authorize", "token_endpoint": "/api/oidc/token",
             "jwks_uri": "/.well-known/jwks.json"}
_ENV = {"authorization_endpoint": "OIDC_AUTHORIZATION_ENDPOINT",
        "token_endpoint": "OIDC_TOKEN_ENDPOINT", "jwks_uri": "OIDC_JWKS_URI"}
_endpoints_cache: dict = {}


def oidc_endpoints(issuer: str, fetch=None) -> dict:
    """authorization_endpoint, token_endpoint, jwks_uri of `issuer`: env
    override > discovery document (its `issuer` must match) > Pocket ID's paths.
    Resolved once per process (start-up), like the rest of the auth config."""
    issuer = (issuer or "").rstrip("/")
    if issuer in _endpoints_cache:
        return _endpoints_cache[issuer]
    disc: dict = {}
    if issuer and not all(os.getenv(v) for v in _ENV.values()):
        try:
            get = fetch or (lambda u: httpx.get(u, timeout=8).json())
            d = get(f"{issuer}/.well-known/openid-configuration")
            if isinstance(d, dict) and str(d.get("issuer") or "").rstrip("/") == issuer:
                disc = d
            else:
                log.warning("OIDC discovery of %s: issuer mismatch, using fallback paths", issuer)
        except Exception as e:
            log.warning("OIDC discovery of %s failed (%s), using fallback paths", issuer, type(e).__name__)
    out = {k: (os.getenv(_ENV[k]) or disc.get(k) or f"{issuer}{_FALLBACK[k]}") for k in _FALLBACK}
    _endpoints_cache[issuer] = out
    return out


def forward_resource_enabled() -> bool:
    """Whether the OAuth proxy forwards the RFC 8707 `resource` parameter upstream.
    Off by default: Pocket ID v2 rejects any `resource` (invalid_request) and the
    connector login then fails. Set OIDC_FORWARD_RESOURCE=1 for a provider that
    supports RFC 8707."""
    return os.getenv("OIDC_FORWARD_RESOURCE", "").strip().lower() in ("1", "true", "yes", "on")


def build_auth(resource_name: str, bearer_scopes: list[str], accept_narrowed: bool = False,
               mode: str | None = None, public_base_url: str | None = None):
    """Return the FastMCP auth provider for `mode` (default: the process-wide AUTH_MODE)."""
    mode = mode or AUTH_MODE
    public = public_base_url or os.environ.get("PUBLIC_BASE_URL", "")
    if mode in ("oidc", "oidc-direct") and not public:
        raise KeyError("PUBLIC_BASE_URL")
    if mode == "oidc-direct":
        from fastmcp.server.auth import RemoteAuthProvider
        issuer = os.getenv("OIDC_ISSUER", "")
        ep = oidc_endpoints(issuer)
        # authorization_servers points at OURSELVES, not Pocket ID: our custom
        # /.well-known/oauth-authorization-server advertises our /authorize and
        # /token passthroughs, so we can fix up requests (e.g. Claude omits the
        # scope param, which stalls Pocket ID's consent page) before delegating.
        return RemoteAuthProvider(
            token_verifier=mapped_jwt_verifier(
                jwks_uri=ep["jwks_uri"],
                issuer=issuer,
                audience=os.environ["OIDC_CLIENT_ID"],
            ),
            authorization_servers=[public],
            base_url=public,
            scopes_supported=["openid", "profile", "email"],
            resource_name=resource_name,
        )
    if mode == "oidc":
        from fastmcp.server.auth import OAuthProxy
        issuer = os.getenv("OIDC_ISSUER", "")
        ep = oidc_endpoints(issuer)
        return OAuthProxy(
            upstream_authorization_endpoint=ep["authorization_endpoint"],
            upstream_token_endpoint=ep["token_endpoint"],
            upstream_client_id=os.environ["OIDC_CLIENT_ID"],
            upstream_client_secret=os.environ["OIDC_CLIENT_SECRET"],
            token_verifier=mapped_jwt_verifier(
                jwks_uri=ep["jwks_uri"],
                issuer=issuer,
                audience=os.environ["OIDC_CLIENT_ID"],
            ),
            base_url=public,
            redirect_path="/auth/callback",
            valid_scopes=["openid", "profile", "email"],
            forward_resource=forward_resource_enabled(),
        )
    # SPEC §65: only a server that enforces a token's project binding and
    # capabilities accepts narrowed tokens (eri-coding-mcp, SPEC §67)
    return BrainTokenVerifier(scopes=bearer_scopes, accept_narrowed=accept_narrowed)


TOKEN_BODY_MAX = 64 * 1024     # bytes accepted by the /token passthrough


def register_oauth_routes(mcp, mode: str | None = None, public_base_url: str | None = None) -> None:
    """mode (default AUTH_MODE) = oidc-direct only (no-op otherwise): some OAuth clients
    (Claude connectors with legacy MCP-auth behavior, or with cached
    discovery) treat the MCP origin itself as the authorization server and
    hit /authorize, /token and the AS well-known HERE instead of following
    resource metadata to Pocket ID. Serve passthroughs so both behaviors
    land on Pocket ID with the same registered client."""
    if (mode or AUTH_MODE) != "oidc-direct":
        return

    from starlette.requests import Request
    from starlette.responses import JSONResponse, RedirectResponse, Response

    issuer = os.getenv("OIDC_ISSUER", "")
    ep = oidc_endpoints(issuer)
    public = (public_base_url or os.environ["PUBLIC_BASE_URL"]).rstrip("/")

    @mcp.custom_route("/.well-known/oauth-authorization-server", methods=["GET"])
    async def _as_metadata(request: Request) -> JSONResponse:
        # issuer must match the URL this metadata is served from (RFC 8414);
        # endpoints are our passthroughs so we can normalize requests.
        return JSONResponse({
            "issuer": public,
            "authorization_endpoint": f"{public}/authorize",
            "token_endpoint": f"{public}/token",
            "jwks_uri": ep["jwks_uri"],
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
            "scopes_supported": ["openid", "profile", "email"],
        })

    @mcp.custom_route("/authorize", methods=["GET"])
    async def _authorize_redirect(request: Request) -> RedirectResponse:
        # Claude omits `scope`; Pocket ID's consent flow stalls without it.
        from urllib.parse import urlencode
        params = dict(request.query_params)
        params.setdefault("scope", "openid profile email")
        return RedirectResponse(f"{ep['authorization_endpoint']}?{urlencode(params)}", status_code=307)

    @mcp.custom_route("/token", methods=["POST"])
    async def _token_proxy(request: Request) -> Response:
        # unauthenticated and forwarded to the IdP: a token request is a few hundred bytes
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > TOKEN_BODY_MAX:
            return Response("request body too large", status_code=413)
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > TOKEN_BODY_MAX:
                return Response("request body too large", status_code=413)
        fwd = {k: v for k, v in request.headers.items()
               if k.lower() in ("content-type", "authorization")}
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(ep["token_endpoint"], content=body, headers=fwd)
        return Response(r.content, status_code=r.status_code,
                        media_type=r.headers.get("content-type", "application/json"))
