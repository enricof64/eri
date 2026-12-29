# SPDX-License-Identifier: MPL-2.0
"""What a role IS: its command, its working directory, the environment it is given and how it is probed.

Pure data and pure functions (no process is started here), so the role table is unit-tested without running anything.

Environment. The `api` role receives the whole environment of the container (it always did: `env_file: .env`, the
connector credentials are its business). The other roles receive an ALLOWLIST taken from what their own compose service
passes today, so a role that is exposed (the MCP) does not inherit the database password or the connector keys. This is
hygiene, not isolation: every role runs as the same uid in the same container, so a process that is compromised can still
read its neighbours' /proc/<pid>/environ. The real boundary for an exposed MCP is a second container of this same image
with `ERI_ROLES=mcp` (docs/operate/modular-core.md).
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, Optional, Tuple

# Start order is stop order reversed. rag first: it was made able to start before the API (migration 0026).
ORDER: Tuple[str, ...] = ("rag", "api", "mcp", "dashboard", "auth")
# What `ERI_ROLES` empty or `all` means. `auth` is a gate that needs an identity provider: it is never implied.
DEFAULT: Tuple[str, ...] = ("api", "rag", "dashboard", "mcp")

# Passed to every role that is filtered: the process basics, the proxy/CA settings of the operator's network.
COMMON = (
    "PATH", "HOME", "LANG", "LC_ALL", "TZ", "PYTHONPATH", "PYTHONUNBUFFERED", "PYTHONDONTWRITEBYTECODE", "LOG_LEVEL",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
)

# The `environment:` keys of docker-compose.yml's eri-rag-api (tests/test_core_overlay.py keeps this in step with it).
RAG_ENV = (
    "ERI_SOURCE_URL", "ERI_API_DOCS", "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB",
    "EMBED_BASE_URL", "EMBED_API_KEY", "EMBED_MODEL", "EMBED_DIMENSIONS", "EMBED_DIMENSIONS_MODE", "RERANK_URL",
    "RERANK_MODEL", "RERANK_TOPN", "RERANK_PATH",
    # tuning knobs the code reads and the compose service does not set
    "BRAIN_DEFAULT_USER", "DOC_QUERY_TIMEOUT_MS", "EMBED_BATCH", "EMBED_TIMEOUT", "EMBED_TOTAL_DEADLINE_S",
    "INGEST_JOB_MAX_ATTEMPTS", "PG_CONNECT_TIMEOUT_S", "PG_STATEMENT_TIMEOUT_MS", "RAG_CONTEXTUAL_EMBED",
    "REST_AUTH_MODE", "BRAIN_TRUST_IDENTITY_HEADER", "BRAIN_PROXY_SECRET", "BRAIN_REST_TOKEN", "BRAIN_REST_TOKEN_RO", "BRAIN_REST_TOKEN_ASSIST", "BRAIN_SERVICE_TOKEN_NAMES",
    "SPACES_ENABLED",
)

# eri-brain-dashboard: what the start script and the nginx template read (the envsubst whitelist, gen-config.sh, the CSP).
DASHBOARD_ENV = (
    "RAG_UPSTREAM", "BRAIN_ADMIN_TOKEN", "BRAIN_REST_TOKEN", "BRAIN_PROXY_SECRET", "VOICE_URL", "MAP_TILE_URL",
    "MAP_TILE_ATTRIBUTION", "MAP_TILE_ORIGIN", "MATRIX_HOMESERVER_ORIGIN", "OFFICE_EDITOR_ORIGIN", "FILES_PROXY_SECRET", "MESSAGES_WEB_URL", "ASSIST_URL", "ASSIST_PROXY_SECRET",
    "ASSIST_LAN_EMAIL", "ASSIST_REASONING_MODEL", "VOICE_CHAT_VOICE", "VOICE_CHAT_MODEL", "DASHBOARD_LAN_HOSTS", "DASHBOARD_LOGIN_PEERS",
    "ERI_PUBLISHED", "SB_CONFIG_FILE", "NGINX_GLOBALS", "NGINX_ARGS", "NGINX_CONF_OUT",
)

# eri-mcp: the keys its compose service passes, left as they are (the renamed ones are in mcp_env).
MCP_ENV = (
    "BRAIN_REST_TOKEN", "MCP_ENDPOINTS", "ERI_MODULES", "MCP_OAUTH", "MCP_OAUTH_MODE", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET",
    "BRAIN_MCP_PUBLIC_URL", "CODING_MCP_PUBLIC_URL", "BRAIN_DEFAULT_USER", "ERI_CATEGORIES", "OIDC_DEFAULT_SCOPE", "OIDC_SUB_MAP",
    "OIDC_REQUIRE_SUB", "OIDC_REQUIRE_VERIFIED_EMAIL", "OIDC_SCOPE_MAP", "BRAIN_MCP_OWNERS", "CODING_OWNERS", "BRAIN_DISPLAY_NAME",
    "MCP_SERVER_NAME", "BRAIN_MCP_SERVER_NAME", "CODING_MCP_SERVER_NAME", "ASSIST_URL",
    # tuning knobs the code reads and the compose service does not set
    "AGENT_HANDOFF_RECORD", "BRAIN_SHARED_SCOPE", "CODING_DISPLAY_NAME", "DOCS_INDEX_TOKEN", "DOCS_INDEX_URL", "KIWIX_URL",
    "GRAPHS_DIR", "REPOS_DIR", "RAG_API_URL", "PUBLIC_BASE_URL",
)
# (name in the container's environment, name the MCP server reads, default): docker-compose.yml's `environment:` of eri-mcp.
MCP_RENAMED = (
    ("MCP_AUTH_MODE", "AUTH_MODE", "bearer"),
    ("OIDC_ISSUER_URL", "OIDC_ISSUER", ""),
)
MCP_DEFAULTS = {
    "MCP_ENDPOINTS": "brain,coding", "MCP_OAUTH": "auto", "MCP_OAUTH_MODE": "oidc", "BRAIN_DEFAULT_USER": "owner",
    "OIDC_REQUIRE_SUB": "0", "OIDC_REQUIRE_VERIFIED_EMAIL": "strict", "ASSIST_URL": "http://brain-assist:8000",
}

AUTH_NEEDS = ("OIDC_ISSUER_URL", "OIDC_CLIENT_ID", "OIDC_CLIENT_SECRET", "BRAIN_COOKIE_SECRET", "OIDC_REDIRECT_URL")


def _pick(env: Mapping[str, str], names: Tuple[str, ...]) -> Dict[str, str]:
    return {k: env[k] for k in names if k in env}


def api_env(env: Mapping[str, str]) -> Dict[str, str]:
    return dict(env)


def rag_env(env: Mapping[str, str]) -> Dict[str, str]:
    return _pick(env, COMMON + RAG_ENV)


def dashboard_env(env: Mapping[str, str]) -> Dict[str, str]:
    out = _pick(env, COMMON + DASHBOARD_ENV)
    out.setdefault("VOICE_URL", "http://127.0.0.1:8884")
    # the nginx template names its upstreams by service name; inside this container they are the same container
    out.setdefault("NGINX_GLOBALS", " pid /run/eri-web/nginx.pid;")
    out.setdefault("NGINX_ARGS", "-e stderr")   # an error log opened by path would be refused to a role that is not root
    out.setdefault("NGINX_CONF_OUT", "/etc/nginx/nginx.conf")
    out.setdefault("SB_CONFIG_FILE", "/usr/share/nginx/html/config.js")
    return out


def mcp_env(env: Mapping[str, str]) -> Dict[str, str]:
    out = _pick(env, COMMON + MCP_ENV)
    for old, new, default in MCP_RENAMED:
        out[new] = env.get(old) or env.get(new) or default
    for k, v in MCP_DEFAULTS.items():   # compose's `${VAR:-default}`: unset OR empty
        if not out.get(k):
            out[k] = v
    return out


def auth_env(env: Mapping[str, str]) -> Dict[str, str]:
    """oauth2-proxy in front of the dashboard's identity port (8770), as docker-compose.yml's brain-auth."""
    out = _pick(env, COMMON)
    out.update({
        "OAUTH2_PROXY_HTTP_ADDRESS": "0.0.0.0:4180",
        "OAUTH2_PROXY_PROVIDER": "oidc",
        "OAUTH2_PROXY_OIDC_ISSUER_URL": env.get("OIDC_ISSUER_URL", ""),
        "OAUTH2_PROXY_CLIENT_ID": env.get("OIDC_CLIENT_ID", ""),
        "OAUTH2_PROXY_CLIENT_SECRET": env.get("OIDC_CLIENT_SECRET", ""),
        "OAUTH2_PROXY_COOKIE_SECRET": env.get("BRAIN_COOKIE_SECRET", ""),
        "OAUTH2_PROXY_REDIRECT_URL": env.get("OIDC_REDIRECT_URL", ""),
        "OAUTH2_PROXY_UPSTREAMS": "http://127.0.0.1:8770",
        "OAUTH2_PROXY_EMAIL_DOMAINS": env.get("OIDC_EMAIL_DOMAINS", "") or "unset.invalid",
        "OAUTH2_PROXY_PASS_USER_HEADERS": "true",
        "OAUTH2_PROXY_SKIP_AUTH_STRIP_HEADERS": "true",
        "OAUTH2_PROXY_PASS_BASIC_AUTH": "false",
        "OAUTH2_PROXY_PREFER_EMAIL_TO_USER": "true",
        "OAUTH2_PROXY_SKIP_PROVIDER_BUTTON": "true",
        "OAUTH2_PROXY_CODE_CHALLENGE_METHOD": "S256",
        "OAUTH2_PROXY_COOKIE_SECURE": env.get("OIDC_COOKIE_SECURE", "") or "true",
        "OAUTH2_PROXY_REVERSE_PROXY": "true",
    })
    return out


def auth_missing(env: Mapping[str, str]) -> List[str]:
    return [k for k in AUTH_NEEDS if not env.get(k)]


@dataclass(frozen=True)
class Probe:
    """How a role proves it works. `http`: GET http://127.0.0.1:port/path answers 200 (every path must). `cmd`: exits 0."""
    kind: str
    port: int = 0
    paths: Tuple[str, ...] = ()
    argv: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Role:
    name: str
    argv: Tuple[str, ...]
    cwd: str
    ports: Tuple[int, ...]
    probe: Probe
    env: Callable[[Mapping[str, str]], Dict[str, str]]
    what: str
    # The account the role runs as when the supervisor is root (None: it stays root). The API has always run as root in its own
    # image: it reads the connector key (mode 600, owned by whoever ran the installer) and is not changed here. Every other role
    # drops to an account of its own: they can no longer read each other's /proc/<pid>/environ, or each other's files.
    user: Optional[str] = None


PY = sys.executable or "python"

ROLES: Dict[str, Role] = {
    "api": Role(
        "api", ("uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8050"), "/opt/eri/api", (8050,),
        Probe("http", 8050, ("/health",)), api_env, "eri-brain-api: memories, journal, /v1/ask, users and tokens"),
    "rag": Role(
        "rag", ("uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8771"), "/opt/eri/rag", (8771,),
        Probe("http", 8771, ("/health",)), rag_env, "eri-rag-api: document search", "eri-rag"),
    "mcp": Role(
        "mcp", (PY, "-m", "eri_mcp"), "/app", (8766, 8767, 8776, 8777),
        Probe("cmd", argv=(PY, "-m", "eri_mcp", "--check")), mcp_env, "eri-mcp: the Brain and Coding MCP listeners", "eri-mcp"),
    "dashboard": Role(
        "dashboard", ("/bin/sh", "/etc/nginx/start.sh"), "/etc/nginx", (8769, 8770),
        Probe("http", 8769, ("/", "/js/app.js", "/locales/en.json")), dashboard_env,
        "eri-brain-dashboard: nginx, the web UI and the identity gate", "eri-web"),
    "auth": Role(
        "auth", ("/usr/local/bin/oauth2-proxy",), "/tmp", (4180,),
        Probe("http", 4180, ("/ping",)), auth_env, "brain-auth: oauth2-proxy in front of the dashboard", "eri-auth"),
}


class RoleError(ValueError):
    pass


def parse_roles(raw: Optional[str]) -> List[str]:
    """`ERI_ROLES` -> role names in start order. Empty or `all` = api,rag,dashboard,mcp; `all,auth` adds the gate."""
    words = [w.strip().lower() for w in (raw or "").replace(";", ",").replace(" ", ",").split(",") if w.strip()]
    if not words:
        words = ["all"]
    chosen = set()
    for w in words:
        if w == "all":
            chosen.update(DEFAULT)
        elif w in ROLES:
            chosen.add(w)
        else:
            raise RoleError(f"unknown role {w!r} in ERI_ROLES (known: {', '.join(ORDER)}, all)")
    return [r for r in ORDER if r in chosen]
