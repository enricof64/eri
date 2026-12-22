# SPDX-License-Identifier: MPL-2.0
"""Templates of tool servers for the Agent Studio's «Tool sources» (SPEC §19.8).

A template is a ready-made `POST /v1/mcp/servers` body with a few fields to
fill (a base URL, a token…). It never contains a secret, an address of this
installation or anything a person did not type: the built-in agents' servers
(ERI Chef, Finance, Health) default to the Docker service names the compose
file uses, which `MCP_ALLOWED_HOSTS` must list anyway.

`build()` turns a template + the person's values into the same body the
normal form sends, so the usual checks still apply afterwards: the SSRF guard
(`netguard`) on every URL, encryption of the secret (`MCP_SECRET_KEY`), owner
scope, write tools behind the phone approval (nothing is marked trusted here).

`agent` is what «Create agent from this server» starts from: a packaged
preset (`preset`, see agents/studio.py) or the generic «tool specialist»
template filled with the server's tools.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

from ..errors import ApiError

log = logging.getLogger(__name__)
_L = Dict[str, str]


def _f(key: str, kind: str, label: _L, placeholder: str = "", required: bool = True,
       help: Optional[_L] = None, default: str = "") -> Dict[str, Any]:
    return {"key": key, "kind": kind, "label": label, "placeholder": placeholder,
            "required": required, "help": help or {}, "default": default}


BASE = {"it": "Indirizzo del server", "en": "Server address"}
TOKEN = {"it": "Token", "en": "Token"}
API_KEY = {"it": "Chiave API (facoltativa)", "en": "API key (optional)"}
# For the OAuth templates (SPEC §247): only for a provider that does not register clients by itself.
OAUTH_FIELDS = [
    _f("oauth_client_id", "text", {"it": "ID client OAuth (solo se il servizio non registra da solo)",
                                   "en": "OAuth client ID (only if the service does not register clients itself)"},
       "", required=False),
    _f("oauth_client_secret", "secret", {"it": "Segreto client OAuth (se il tuo client ne ha uno)",
                                         "en": "OAuth client secret (if your client has one)"},
       "", required=False)]

TEMPLATES: List[Dict[str, Any]] = [
    # ── ERI's own agents (packaged with Second Brain) ──────────────────────
    {"id": "eri-chef", "group": "eri", "per_person": True, "emoji": "🧑‍🍳", "name": "ERI Chef", "slug": "chef",
     "type": "openapi", "url": "{base}", "offer_to_eri": False, "timeout_s": 120,
     "description": {"it": "Ricettario Mealie, cotture, menu e spesa (servizio chef-agent).",
                     "en": "Mealie recipes, cooking times, menus and shopping (chef-agent service)."},
     "fields": [_f("base", "url", BASE, "http://chef-agent:8000", default="http://chef-agent:8000"),
                _f("token", "secret", API_KEY, "", required=False)],
     "auth": {"header": "Authorization", "value": "Bearer {token}"},
     "agent": {"preset": "eri-chef"}, "docs": "integrations/mealie/server/docs"},
    {"id": "eri-finance", "group": "eri", "per_person": True, "emoji": "📈", "name": "ERI Finance", "slug": "finance",
     "type": "openapi", "url": "{base}", "offer_to_eri": False, "timeout_s": 60,
     "description": {"it": "Patrimonio Wealthfolio e movimenti bancari (servizio finance-agent).",
                     "en": "Wealthfolio portfolio and bank transactions (finance-agent service)."},
     "fields": [_f("base", "url", BASE, "http://finance-agent:8000", default="http://finance-agent:8000"),
                _f("token", "secret", API_KEY, "", required=False)],
     "auth": {"header": "Authorization", "value": "Bearer {token}"},
     "agent": {"preset": "eri-finance"}},
    # Wealthfolio's own MCP server (SPEC §878, 3.13+): the NATIVE interface of the product, with scoped personal
    # access tokens (read-only / advisor / bookkeeper, see integrations/portfolio-tracker/docs/NATIVE_MCP.md). Not
    # `per_person`: it is ONE Wealthfolio user's portfolio behind ONE token, so each person adds their own
    # server (owner = that person) and it is never shared by accident. Previews (`prepare_*`, `record_*`) declare
    # `readOnlyHint` and run at once; every `commit_*` is a write and goes through the phone approval, frozen.
    {"id": "wealthfolio-native", "group": "eri", "emoji": "📈", "name": "Wealthfolio (native MCP)",
     "slug": "wealthfolio", "type": "mcp", "transport": "streamable_http", "url": "{base}/mcp",
     "offer_to_eri": False, "timeout_s": 60,
     "description": {"it": "Il server MCP nativo di Wealthfolio (3.13+): conti, posizioni, operazioni, prezzi, "
                           "spese e budget con un token a permessi. Le scritture chiedono conferma sul telefono.",
                     "en": "Wealthfolio's own MCP server (3.13+): accounts, holdings, activities, prices, "
                           "spending and budgets with a scoped token. Writes ask for approval on the phone."},
     "fields": [_f("base", "url", BASE, "http://wealthfolio:8088", default="http://wealthfolio:8088",
                   help={"it": "Indirizzo che vede brain-assist; deve essere in WF_MCP_ALLOWED_HOSTS di "
                               "Wealthfolio e in MCP_ALLOWED_HOSTS qui.",
                         "en": "The address brain-assist sees; it must be in Wealthfolio's WF_MCP_ALLOWED_HOSTS "
                               "and in MCP_ALLOWED_HOSTS here."}),
                _f("token", "secret", {"it": "Token di accesso agente di Wealthfolio",
                                       "en": "Wealthfolio agent access token"}, "", required=False,
                   help={"it": "Creato con mcp_token.py (sola lettura per cominciare). I permessi del token "
                               "decidono quali strumenti esistono. Lascialo vuoto se usi il file qui sotto.",
                         "en": "Made with mcp_token.py (read-only to start). The token's scopes decide which "
                               "tools exist. Leave it empty if you use the file below."}),
                _f("token_file", "text", {"it": "File del token (al posto del token)",
                                          "en": "Token file (instead of the token)"}, "wf_mcp_read",
                   required=False,
                   help={"it": "Nome del file nella tua cartella dei segreti del server "
                               "(MCP_SECRET_FILES_DIR/<tu>/): il token non passa mai da qui e si legge a ogni "
                               "chiamata.",
                         "en": "Name of the file in your secrets folder on the server "
                               "(MCP_SECRET_FILES_DIR/<you>/): the token never goes through this form and is "
                               "read at every call."})],
     "auth": {"header": "Authorization", "value": "Bearer {token}"}, "auth_file_field": "token_file",
     "auth_one_of": ["token", "token_file"],
     "agent": {"preset": "eri-finance"}, "docs": "integrations/portfolio-tracker/docs/NATIVE_MCP.md"},
    {"id": "eri-health", "group": "eri", "per_person": True, "emoji": "🩺", "name": "ERI Health", "slug": "health",
     "type": "openapi", "url": "{base}", "offer_to_eri": False, "timeout_s": 60,
     "description": {"it": "Esami, farmaci, dispositivi indossabili (servizio health-agent).",
                     "en": "Labs, medicines, wearables (health-agent service)."},
     "fields": [_f("base", "url", BASE, "http://health-agent:8000", default="http://health-agent:8000"),
                _f("token", "secret", API_KEY, "", required=False)],
     "auth": {"header": "Authorization", "value": "Bearer {token}"},
     "agent": {"preset": "eri-health"}},
    # ── home and self-hosted ───────────────────────────────────────────────
    {"id": "home-assistant", "group": "home", "emoji": "🏠", "name": "Home Assistant",
     "slug": "homeassistant", "type": "mcp", "transport": "auto", "url": "{base}/api/mcp",
     "offer_to_eri": False,
     "description": {"it": "L'integrazione «Model Context Protocol Server» di Home Assistant.",
                     "en": "Home Assistant's «Model Context Protocol Server» integration."},
     "fields": [_f("base", "url", BASE, "http://homeassistant.local:8123"),
                _f("token", "secret", {"it": "Token di accesso a lunga durata",
                                       "en": "Long-lived access token"}, "",
                   help={"it": "Profilo → Sicurezza → Token di accesso a lunga durata.",
                         "en": "Profile → Security → Long-lived access tokens."})],
     "auth": {"header": "Authorization", "value": "Bearer {token}"}},
    {"id": "n8n", "group": "home", "emoji": "🔁", "name": "n8n", "slug": "n8n", "type": "mcp",
     "transport": "auto", "url": "{url}", "offer_to_eri": False,
     "description": {"it": "I flussi di n8n esposti come strumenti (nodo «MCP Server Trigger» o accesso MCP "
                           "dell'istanza).",
                     "en": "n8n workflows as tools («MCP Server Trigger» node or the instance's MCP access)."},
     "fields": [_f("url", "url", {"it": "URL MCP (dal nodo o dalle impostazioni)",
                                  "en": "MCP URL (from the node or the settings)"},
                   "https://n8n.example.org/mcp/…"),
                _f("token", "secret", {"it": "Bearer token (se richiesto)", "en": "Bearer token (if required)"},
                   "", required=False)],
     "auth": {"header": "Authorization", "value": "Bearer {token}"}},
    {"id": "paperless", "group": "home", "emoji": "🗄️", "name": "Paperless-ngx", "slug": "paperless",
     "type": "openapi", "url": "{base}", "spec_url": "{base}/api/schema/?format=json", "offer_to_eri": False,
     "description": {"it": "Archivio documenti: le API REST di Paperless-ngx (le scritture chiedono "
                           "conferma).",
                     "en": "Document archive: Paperless-ngx's REST API (writes ask for approval)."},
     "fields": [_f("base", "url", BASE, "http://paperless:8000"),
                _f("token", "secret", {"it": "Token API", "en": "API token"}, "",
                   help={"it": "Profilo → «Auth Token».", "en": "Profile → «Auth Token»."})],
     "auth": {"header": "Authorization", "value": "Token {token}"}},
    # ── remote, hosted MCP servers ─────────────────────────────────────────
    {"id": "github", "group": "remote", "emoji": "🐙", "name": "GitHub", "slug": "github", "type": "mcp",
     "transport": "streamable_http", "url": "https://api.githubcopilot.com/mcp/", "offer_to_eri": False,
     "description": {"it": "Il server MCP remoto ufficiale di GitHub: issue, PR, repository.",
                     "en": "GitHub's official remote MCP server: issues, PRs, repositories."},
     "fields": [_f("token", "secret", {"it": "Personal access token", "en": "Personal access token"}, "",
                   help={"it": "Un token fine-grained con i soli permessi che servono.",
                         "en": "A fine-grained token with only the permissions you need."})],
     "auth": {"header": "Authorization", "value": "Bearer {token}"}},
    {"id": "huggingface", "group": "remote", "emoji": "🤗", "name": "Hugging Face", "slug": "huggingface",
     "type": "mcp", "transport": "streamable_http", "url": "https://huggingface.co/mcp",
     "offer_to_eri": False,
     "description": {"it": "Modelli, dataset, Spaces e articoli dell'Hub.",
                     "en": "Models, datasets, Spaces and papers on the Hub."},
     "fields": [_f("token", "secret", {"it": "Token HF (facoltativo)", "en": "HF token (optional)"}, "",
                   required=False)],
     "auth": {"header": "Authorization", "value": "Bearer {token}"}},
    {"id": "deepwiki", "group": "remote", "emoji": "📖", "name": "DeepWiki", "slug": "deepwiki",
     "type": "mcp", "transport": "streamable_http", "url": "https://mcp.deepwiki.com/mcp",
     "offer_to_eri": False,
     "description": {"it": "Documentazione generata dei repository pubblici di GitHub. Senza account.",
                     "en": "Generated documentation of public GitHub repositories. No account."},
     "fields": []},
    {"id": "context7", "group": "remote", "emoji": "🧩", "name": "Context7", "slug": "context7",
     "type": "mcp", "transport": "streamable_http", "url": "https://mcp.context7.com/mcp",
     "offer_to_eri": False,
     "description": {"it": "Documentazione aggiornata di librerie e framework.",
                     "en": "Up-to-date documentation of libraries and frameworks."},
     "fields": [_f("token", "secret", API_KEY, "", required=False)],
     "auth": {"header": "CONTEXT7_API_KEY", "value": "{token}"}},
    {"id": "cloudflare-docs", "group": "remote", "emoji": "☁️", "name": "Cloudflare Docs",
     "slug": "cf-docs", "type": "mcp", "transport": "streamable_http",
     "url": "https://docs.mcp.cloudflare.com/mcp", "offer_to_eri": False,
     "description": {"it": "Documentazione di Cloudflare. Senza account.",
                     "en": "Cloudflare documentation. No account."},
     "fields": []},
    # Verified against the vendors' public documentation on 2026-11-16 (SPEC §245), with the
    # API-token mode their docs describe; a token with the narrowest scope is the right one.
    {"id": "sanity", "group": "remote", "emoji": "🗂️", "name": "Sanity (headless CMS)", "slug": "cms",
     "type": "mcp", "transport": "streamable_http", "url": "https://mcp.sanity.io", "offer_to_eri": False,
     "description": {"it": "Un CMS headless: contenuti, schemi, rilasci. Serve un token API (le scritture "
                           "chiedono conferma).",
                     "en": "A headless CMS: content, schemas, releases. Needs an API token (writes ask "
                           "for approval)."},
     "fields": [_f("token", "secret", {"it": "Token API", "en": "API token"}, "",
                   help={"it": "Un token con i soli permessi che servono (meglio di sola lettura per un "
                               "agente autonomo).",
                         "en": "A token with only the permissions you need (read-only is best for an "
                               "autonomous agent)."})],
     "auth": {"header": "Authorization", "value": "Bearer {token}"}},
    {"id": "cloudflare-api", "group": "remote", "emoji": "🌐", "name": "Cloudflare API (hosting, CDN, analytics)",
     "slug": "cf-api", "type": "mcp", "transport": "streamable_http", "url": "https://mcp.cloudflare.com/mcp",
     "offer_to_eri": False,
     "description": {"it": "Le API di Cloudflare come strumenti: DNS, cache, Workers, statistiche. Serve un "
                           "token API con permessi ristretti.",
                     "en": "Cloudflare's API as tools: DNS, cache, Workers, analytics. Needs an API token "
                           "with narrow permissions."},
     "fields": [_f("token", "secret", {"it": "Token API", "en": "API token"}, "",
                   help={"it": "Un token a cui concedere solo le zone e i permessi necessari.",
                         "en": "A token limited to the zones and permissions you need."})],
     "auth": {"header": "Authorization", "value": "Bearer {token}"}},
    # ── hosted MCP servers that sign in with OAuth (SPEC §247) ──────────────
    # Endpoints read on the vendors' public documentation on 2026-11-16 (no vendor server was
    # contacted). Scopes are left to the server (its metadata decides). Not listed, on purpose:
    # Vercel (its MCP accepts only clients that publish a Client ID Metadata Document or were
    # reviewed by Vercel: ERI does neither), Contentful, Notion, PostHog and Netlify (their public
    # pages did not state the authentication on 2026-11-16).
    {"id": "linear", "group": "remote", "emoji": "📐", "name": "Linear", "slug": "linear", "type": "mcp",
     "transport": "streamable_http", "url": "https://mcp.linear.app/mcp", "offer_to_eri": False,
     "oauth": {"scopes": []},
     "description": {"it": "Issue, progetti e cicli di Linear. Accedi con il tuo account (OAuth); le "
                           "scritture chiedono conferma.",
                     "en": "Linear issues, projects and cycles. Sign in with your account (OAuth); writes "
                           "ask for approval."},
     "fields": list(OAUTH_FIELDS)},
    {"id": "sentry", "group": "remote", "emoji": "🛡️", "name": "Sentry", "slug": "sentry", "type": "mcp",
     "transport": "streamable_http", "url": "https://mcp.sentry.dev/mcp", "offer_to_eri": False,
     "oauth": {"scopes": []},
     "description": {"it": "Errori, problemi e rilasci di Sentry. Accedi con il tuo account (OAuth).",
                     "en": "Sentry errors, issues and releases. Sign in with your account (OAuth)."},
     "fields": list(OAUTH_FIELDS)},
    {"id": "amplitude", "group": "remote", "emoji": "📊", "name": "Amplitude", "slug": "amplitude",
     "type": "mcp", "transport": "streamable_http", "url": "{url}", "offer_to_eri": False,
     "oauth": {"scopes": []},
     "description": {"it": "Analytics di prodotto di Amplitude. Accedi con il tuo account (OAuth).",
                     "en": "Amplitude product analytics. Sign in with your account (OAuth)."},
     "fields": [_f("url", "url", {"it": "Indirizzo del server (regione)", "en": "Server address (region)"},
                   "https://mcp.amplitude.com/mcp", default="https://mcp.amplitude.com/mcp",
                   help={"it": "UE: https://mcp.eu.amplitude.com/mcp", "en": "EU: https://mcp.eu.amplitude.com/mcp"})]
               + list(OAUTH_FIELDS)},
    # ── anything else ──────────────────────────────────────────────────────
    {"id": "custom-mcp", "group": "custom", "emoji": "🔌", "name": "MCP", "slug": "",
     "type": "mcp", "transport": "auto", "url": "{url}", "offer_to_eri": False, "custom": True,
     "description": {"it": "Un qualunque server MCP (Streamable HTTP o SSE).",
                     "en": "Any MCP server (Streamable HTTP or SSE)."},
     "fields": [_f("url", "url", {"it": "URL del server MCP", "en": "MCP server URL"},
                   "https://example.org/mcp")]},
    {"id": "custom-openapi", "group": "custom", "emoji": "🧾", "name": "OpenAPI", "slug": "",
     "type": "openapi", "url": "{url}", "offer_to_eri": False, "custom": True,
     "description": {"it": "Un servizio con documento OpenAPI 3: ogni operazione diventa uno strumento.",
                     "en": "A service with an OpenAPI 3 document: each operation becomes a tool."},
     "fields": [_f("url", "url", {"it": "URL base delle API", "en": "API base URL"}, "https://example.org")]},
]

GROUPS = ("eri", "home", "remote", "custom")
_PH = re.compile(r"\{([a-z_]+)\}")


def load_extra(path: Optional[str] = None) -> int:
    """Add the templates of an optional bundle (a JSON list, or `{"templates": [...]}`), e.g.
    `bundles/tarot/mcp-template.json`. `MCP_EXTRA_TEMPLATES_FILE` names it at start-up. A template that is
    malformed, has an unknown group or reuses an id is skipped, never raised: a bad file must not stop the
    service. Returns how many were added."""
    path = (path if path is not None else os.environ.get("MCP_EXTRA_TEMPLATES_FILE", "")).strip()
    if not path:
        return 0
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError) as e:
        log.warning("MCP_EXTRA_TEMPLATES_FILE %s unreadable: %s", path, e)
        return 0
    added = 0
    for tp in (raw.get("templates") if isinstance(raw, dict) else raw) or []:
        ok = (isinstance(tp, dict) and all(tp.get(k) for k in ("id", "group", "name", "type", "url", "description"))
              and tp["group"] in GROUPS and isinstance(tp.get("fields"), list) and get(str(tp["id"])) is None)
        if ok:
            TEMPLATES.append(tp)
            added += 1
        else:
            log.warning("MCP_EXTRA_TEMPLATES_FILE %s: a template was skipped (malformed or duplicate id)", path)
    return added


def _l(d: Any, lang: str) -> Any:
    return d.get(lang) or d.get("en") if isinstance(d, dict) else d


def get(tid: str) -> Optional[Dict[str, Any]]:
    return next((t for t in TEMPLATES if t["id"] == tid), None)


def of_server(s: Dict[str, Any]) -> Optional[str]:
    """The template a server was added from: its `template` column, else (a
    server added before the column existed) the ERI agent template with the
    same fixed slug and kind. Other templates get free slugs: never guessed."""
    if s.get("template"):
        return s["template"]
    tp = next((t for t in TEMPLATES if t["group"] == "eri" and t.get("slug") == s.get("slug")
               and t["type"] == s.get("kind")), None)
    return tp["id"] if tp else None


def per_person(s: Dict[str, Any]) -> bool:
    """True when the server was made from a template flagged `per_person`: its backend takes the caller's
    identity (and personal connector tokens) on every request, so one shared server serves everybody without
    reading anyone else's data (SPEC §446). The flag on the template is the only source of truth; anything
    without it (unraid, server-ops, custom or remote servers) is never shared automatically."""
    tp = get(of_server(s) or "")
    return bool(tp and tp.get("per_person", False))


def public(tp: Dict[str, Any], lang: str) -> Dict[str, Any]:
    """What a client shows: no auth header format with a secret in it (there
    never is one), labels in the person's language."""
    return {"id": tp["id"], "group": tp["group"], "emoji": tp["emoji"], "name": tp["name"],
            "slug": tp.get("slug") or "", "type": tp["type"], "transport": tp.get("transport"),
            "url": tp["url"] if not _PH.search(tp["url"]) else None,
            "description": _l(tp["description"], lang), "custom": bool(tp.get("custom")),
            "auth_header": (tp.get("auth") or {}).get("header"),
            "auth_type": "oauth" if tp.get("oauth") else ("header" if tp.get("auth") else "none"),
            "oauth_scopes": list((tp.get("oauth") or {}).get("scopes") or []),
            "offer_to_eri": bool(tp.get("offer_to_eri")),
            "per_person": bool(tp.get("per_person", False)),
            "agent_preset": (tp.get("agent") or {}).get("preset"),
            "fields": [{"key": f["key"], "kind": f["kind"], "label": _l(f["label"], lang),
                        "placeholder": f["placeholder"], "required": f["required"],
                        "help": _l(f["help"], lang) or "", "default": f["default"]} for f in tp["fields"]]}


def _sub(text: str, values: Dict[str, str]) -> str:
    return _PH.sub(lambda m: values.get(m.group(1), ""), text)


def build(tp: Dict[str, Any], values: Dict[str, Any]) -> Dict[str, Any]:
    """A `ServerIn`-shaped body from the template and the person's values.
    Required fields must be present; a secret field left empty means no auth
    header at all."""
    vals: Dict[str, str] = {}
    for f in tp["fields"]:
        v = str((values or {}).get(f["key"]) or "").strip() or f["default"]
        if f["kind"] == "url":
            v = v.rstrip("/")
        if len(v) > (4096 if f["kind"] == "secret" else 2048):
            raise ApiError(422, "mcp.template_field", f"{f['key']}: too long")
        if f["required"] and not v:
            raise ApiError(422, "mcp.template_field", f"{f['key']}: required")
        vals[f["key"]] = v
    body: Dict[str, Any] = {"name": tp["name"], "type": tp["type"], "url": _sub(tp["url"], vals),
                            "offer_to_eri": bool(tp.get("offer_to_eri")),
                            "timeout_s": float(tp.get("timeout_s") or 15)}
    if tp["type"] == "mcp":
        body["transport"] = tp.get("transport") or "auto"
    if tp.get("spec_url"):
        body["spec_url"] = _sub(tp["spec_url"], vals)
    if tp.get("oauth"):
        # SPEC §247: the person signs in at the provider; the optional client
        # fields are for providers without automatic registration
        body["auth_type"] = "oauth"
        cfg: Dict[str, Any] = {}
        if tp["oauth"].get("scopes"):
            cfg["scopes"] = list(tp["oauth"]["scopes"])
        if vals.get("oauth_client_id"):
            cfg["client_id"] = vals["oauth_client_id"]
            if vals.get("oauth_client_secret"):
                cfg["client_secret"] = vals["oauth_client_secret"]
        if cfg:
            body["oauth"] = cfg
    auth = tp.get("auth")
    one_of = tp.get("auth_one_of")
    if one_of and not any(vals.get(k) for k in one_of):
        raise ApiError(422, "mcp.template_field", f"{one_of[0]} or {one_of[1]}: one is required")
    if auth and not tp.get("oauth"):
        keys = _PH.findall(auth["value"])
        ffield = tp.get("auth_file_field")
        if ffield and vals.get(ffield) and not vals.get("token"):
            # SPEC §891.4: the secret stays in a file on the server; only its name is stored
            prefix = auth["value"].split("{", 1)[0]
            body["auth"] = {"header": auth["header"], "file": vals[ffield], "prefix": prefix}
        elif all(vals.get(k) for k in keys):
            body["auth"] = {"header": auth["header"], "value": _sub(auth["value"], vals)}
    if tp.get("slug"):
        body["slug"] = tp["slug"]
    return body


# SPEC §447: servers that act on the administrator's own machine: never shared, whatever the request says.
NEVER_SHARED_SLUGS = frozenset({"unraid", "server-ops"})
SHARE_MODES = ("household", "admin_only")


def never_shareable(s: Dict[str, Any]) -> bool:
    """unraid, server-ops and any server marked `admin_only`: a hard refusal for every sharing path."""
    return str(s.get("slug") or "") in NEVER_SHARED_SLUGS or s.get("share_mode") == "admin_only"


load_extra()          # optional bundle (MCP_EXTRA_TEMPLATES_FILE); nothing is loaded by default
