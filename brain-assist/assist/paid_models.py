# SPDX-License-Identifier: MPL-2.0
"""Paid API models (Anthropic, OpenAI, Google Gemini, Mistral, OpenRouter) for ERI Chat and ERI Code.

SPEC §25.15. Local models stay the default; nothing paid is used unless the
person picks a paid model explicitly (chat selector, Code model picker), and
only the users of `MODEL_PAID_USERS` (default `CODE_OWNERS`) see them.

**Routing: through LiteLLM, not a direct provider path.** Why:
- every client already speaks to LiteLLM: the chat orchestrator, and ERI Code
  through the code-egress proxy, which has no other upstream and must not get
  one (the sandbox boundary stays "LLM via one proxy"); a direct path would
  need the provider key inside the egress container or a second proxy;
- LiteLLM translates the OpenAI request to each provider's own API (Anthropic
  is not OpenAI-compatible for tools/caching), tracks spend per request and
  enforces a **deployment budget** (`max_budget` + `budget_duration` in the
  model's `litellm_params`): a second, independent budget gate behind ours;
- the provider key lives in LiteLLM's database (encrypted with its salt key)
  and here (Fernet, MCP key) — never in a file, an env var or a response.

Flow: the owner adds a provider key in the dashboard (web identity only, like
forge tokens; the key is tested against the provider first), then adds models
from the provider's catalog with their price per Mtok. Each model is
registered in LiteLLM with `POST /model/new` (needs `LITELLM_ADMIN_KEY` and
LiteLLM's `STORE_MODEL_IN_DB=True`) under the id `<kind>/<upstream>`, and then
appears in the model registry (`model_registry.load()`) as a `paid` LiteLLM
model, for chat and/or Code.

Spend: each paid turn / Code run records its tokens and the cost estimated
from the registry price (`paid_usage`); before a paid turn or Code prompt the
month's spend of the provider is checked against its `monthly_budget`
(402 `models.budget_exceeded`).

**Bring your own key, per person and per space (SPEC §73).** Not only the
owner: with `MODEL_BYOK=all` (the default) every person may add their OWN
API keys (Anthropic, OpenAI, Google Gemini, Mistral, OpenRouter) and their own models.
API keys only: subscription / OAuth credentials are never accepted. A
provider and its models belong to the scope that created them — the person
in Personal, the work scope in a work space (`X-Brain-Space`, added by an
owner/admin of the space) — and only that scope sees and uses them: Alice
never runs on Bob's key, a work space never on a member's personal key.
Model ids are `<provider id>/<upstream>` so two people may add the same
upstream model (rows created before §73 keep `<kind>/<upstream>`).

Why LiteLLM deployments and not a key in each request: LiteLLM can take a
client-side `api_key`, but only for models configured to accept it, and the
key would then travel in every chat request and — worse — through the Code
egress proxy into the request path of the sandbox. A deployment per model
keeps the key in two encrypted stores and out of every request.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import sqlite3
import time
import uuid
import weakref
from typing import Any, Dict, List, Literal, Optional, Tuple

from brain_core import sqlite_migrate as _sqlite_migrate
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from . import http
from .auth import Principal, require_principal
from .config import settings
from .errors import ApiError

log = logging.getLogger("brain-assist.paid_models")
# LiteLLM access group every paid deployment joins and the chat key is granted (see «the chat key's access»)
ACCESS_GROUP = re.sub(r"[^A-Za-z0-9_.-]", "", os.getenv("PAID_ACCESS_GROUP", "eri-paid")) or "eri-paid"

KINDS: Dict[str, Dict[str, str]] = {
    "anthropic": {"label": "Anthropic", "env": "PAID_ANTHROPIC_API", "base": "https://api.anthropic.com",
                  "litellm": "anthropic/", "key_hint_url": "https://console.anthropic.com/settings/keys"},
    "openai": {"label": "OpenAI", "env": "PAID_OPENAI_API", "base": "https://api.openai.com",
               "litellm": "openai/", "key_hint_url": "https://platform.openai.com/api-keys"},
    "openrouter": {"label": "OpenRouter", "env": "PAID_OPENROUTER_API", "base": "https://openrouter.ai",
                   "litellm": "openrouter/", "key_hint_url": "https://openrouter.ai/settings/keys"},
    "gemini": {"label": "Google Gemini", "env": "PAID_GEMINI_API",
               "base": "https://generativelanguage.googleapis.com", "litellm": "gemini/",
               "key_hint_url": "https://aistudio.google.com/apikey"},
    # SPEC §773: La Plateforme. LiteLLM's `mistral/` prefix already points at https://api.mistral.ai
    "mistral": {"label": "Mistral", "env": "PAID_MISTRAL_API", "base": "https://api.mistral.ai",
                "litellm": "mistral/", "key_hint_url": "https://console.mistral.ai/api-keys"},
}
# Price hints (USD per million tokens) for the catalog of providers whose
# model list carries no price (Anthropic). Only a PREFILL of the form: the
# person checks and saves the price; nothing here is billed or enforced.
PRICE_HINTS: Dict[str, Tuple[float, float]] = {
    "claude-fable-5-1": (10.0, 50.0), "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50),
}
# Mistral's /v1/models carries no price either. Hints from docs.mistral.ai/inference/pricing, read 2026-11-30
# (standard tier, USD per million tokens: input, output). Keyed by the stable `-latest` aliases; the page names the
# models without their API ids, so the id mapping is a best guess: the person checks the figure before saving.
MISTRAL_PRICE_HINTS: Dict[str, Tuple[float, float]] = {
    "mistral-large-latest": (0.70, 2.10), "mistral-small-latest": (0.15, 0.60), "codestral-latest": (0.30, 0.90),
    "ministral-14b-latest": (0.20, 0.20), "ministral-8b-latest": (0.15, 0.15), "ministral-3b-latest": (0.10, 0.10),
}
# The models registered by themselves when a key is saved (the picker lists models, not keys: a
# key alone showed nothing). Only models whose price is known, so the cost note is real; the person
# adds or removes any other from the catalog. Never used without an explicit pick + confirmation.
SEED_MODELS: Dict[str, Tuple[str, ...]] = {
    "anthropic": ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"),
}
# OpenRouter (and any aggregator catalog with `created`): the vendors worth a look first and how many of each
# (the newest, text, tool-capable, priced, not a variant). A suggestion only — the person picks.
RECOMMEND_VENDORS: Dict[str, Tuple[Tuple[str, int], ...]] = {
    "openrouter": (("z-ai", 3), ("deepseek", 2), ("google", 2), ("moonshotai", 2), ("qwen", 2), ("mistralai", 2),
                   ("x-ai", 1), ("minimax", 1), ("anthropic", 2), ("openai", 2)),
}
# not a plain text model, or a routing/price variant of one: never recommended
_VARIANT = re.compile(r":(free|batch|extended|nitro|exacto|floor|online)$|"
                      r"(preview|experimental|image|audio|tts|embed|embedding|moderation|vision|search|lite)", re.I)
# Per scope (a person, or a work space): enough for real use, bounded so one
# account cannot flood the shared LiteLLM with deployments.
MAX_PROVIDERS = 8
MAX_MODELS_PER_PROVIDER = 80
CURRENCIES = ("USD", "EUR")
UPSTREAM_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,70}$")
USES = ("chat", "code")


def base_url(kind: str) -> str:
    k = KINDS[kind]
    return (os.getenv(k["env"], "") or k["base"]).rstrip("/")


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def litellm_admin() -> Tuple[str, str]:
    """(LiteLLM proxy root URL, admin key). The key may create/delete models:
    it is NOT the key the chat uses (`LITELLM_KEY`), which stays a plain one."""
    url = os.getenv("LITELLM_ADMIN_URL", "").rstrip("/")
    if not url:
        url = re.sub(r"/v1/?$", "", settings().litellm_base.rstrip("/"))
    key = _read(os.getenv("LITELLM_ADMIN_KEY_FILE", "")) or os.getenv("LITELLM_ADMIN_KEY", "")
    return url, key


# ── store ───────────────────────────────────────────────────────────────────

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS paid_providers (
      id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL, label TEXT, key_enc TEXT NOT NULL,
      key_hint TEXT, monthly_budget REAL NOT NULL, currency TEXT NOT NULL, created REAL NOT NULL,
      updated REAL NOT NULL, last_check REAL, last_error TEXT)""",
    """CREATE TABLE IF NOT EXISTS paid_models (
      id TEXT PRIMARY KEY, provider_id TEXT NOT NULL, owner TEXT NOT NULL, upstream TEXT NOT NULL,
      label TEXT, uses TEXT NOT NULL, code_roles TEXT NOT NULL, cost TEXT NOT NULL,
      context_window INTEGER NOT NULL, max_tokens INTEGER NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
      synced INTEGER NOT NULL DEFAULT 0, litellm_id TEXT, note TEXT, last_error TEXT, created REAL NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS paid_usage (
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, user_id TEXT NOT NULL, model TEXT NOT NULL,
      provider_id TEXT, source TEXT NOT NULL, ref TEXT, input INTEGER NOT NULL, output INTEGER NOT NULL,
      amount REAL NOT NULL, currency TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS paid_usage_ref ON paid_usage(ref)",
)
# Additive columns (SPEC §73): the work space a provider belongs to (NULL =
# a person's own) and who added it.
_COLUMNS = (("paid_providers", "space_id", "TEXT"), ("paid_providers", "added_by", "TEXT"),
            # SPEC §200: sharing a Personal key. `shared_with` NULL = private, else JSON `"all"` or a list
            # of user ids; `per_user_budget` NULL = no per-person cap (the provider's budget still binds)
            ("paid_providers", "shared_with", "TEXT"), ("paid_providers", "per_user_budget", "REAL"),
            # SPEC §73.9: the administrator extends a PERSONAL key to every project (work spaces included), for its
            # owner's own turns. NULL/0 = off (the §73.2 rule).
            ("paid_providers", "all_projects", "INTEGER"),
            # SPEC §286: the model can think (reasoning levels in the chat selector). NULL = not decided: the
            # name/catalogue guess; 0/1 = the owner's (or the catalogue's definite) answer
            ("paid_models", "reasoning", "INTEGER"),
            # SPEC §828: the owner's default reasoning for the model (`off` or a level; NULL = the class default,
            # `medium`) and whether it can run WITHOUT reasoning (NULL = what the provider's name tells, `always_reasons`)
            ("paid_models", "default_reasoning", "TEXT"), ("paid_models", "can_disable", "INTEGER"),
            # SPEC §842: the owner's edits of the model's sampling record (JSON: default_thinking, default_nothink,
            # adjustable), NULL = the provider rule of `model_sampling`
            ("paid_models", "sampling", "TEXT"),
            # SPEC §373: where the price comes from. `price_source` = the source of the stored price (NULL =
            # typed/prefilled at creation), `price_updated` = when a source last confirmed it, `price_manual` =
            # the owner set it by hand (the worker never overwrites it), `price_pending` = a change the sanity
            # check held back (JSON, waits for a confirmation), `price_seen` = what the source says now
            # (JSON; shown next to a manual price)
            ("paid_models", "price_source", "TEXT"), ("paid_models", "price_updated", "REAL"),
            ("paid_models", "price_manual", "INTEGER"), ("paid_models", "price_pending", "TEXT"),
            ("paid_models", "price_seen", "TEXT"))
_COLUMNS_B = (
            # SPEC §373: prompt caching switch of the key (NULL = on, 0 = off)
            ("paid_providers", "prompt_cache", "INTEGER"),
            # SPEC §374: OpenRouter routing preferences of the key (JSON, whitelisted keys; NULL = the env defaults)
            ("paid_providers", "provider_prefs", "TEXT"),
            # SPEC §373: the cached part of `input` (read: ~0.1x, write: ~1.25x on Anthropic)
            ("paid_usage", "cache_read", "INTEGER NOT NULL DEFAULT 0"),
            ("paid_usage", "cache_write", "INTEGER NOT NULL DEFAULT 0"))
_MIGRATIONS = [
    _sqlite_migrate.Migration(1, "base", sql=";\n".join(_SCHEMA)),
    _sqlite_migrate.Migration(2, "provider_and_model_columns", fn=lambda c: [
        _sqlite_migrate.add_column(c, t, col, typ) for t, col, typ in _COLUMNS]),
    _sqlite_migrate.Migration(3, "cache_and_routing_columns", fn=lambda c: [
        _sqlite_migrate.add_column(c, t, col, typ) for t, col, typ in _COLUMNS_B]),
    # SPEC §1007: the Usage page sums a person's spend over a time range
    _sqlite_migrate.Migration(4, "usage_by_person_time", sql="CREATE INDEX IF NOT EXISTS paid_usage_user_ts ON paid_usage(user_id, ts)"),
]
_EXPECT = {"paid_providers": ("id", "owner", "key_enc", "monthly_budget"),
           "paid_models": ("id", "provider_id", "upstream", "enabled"),
           "paid_usage": ("id", "ts", "user_id", "model", "amount")}
for _t, _col, _ in _COLUMNS + _COLUMNS_B:
    _EXPECT[_t] = _EXPECT[_t] + (_col,)
_VERSION = {"n": 0}


def store_path() -> str:
    return os.getenv("PAID_MODELS_STORE", "/data/paid_models.sqlite")


def _db() -> sqlite3.Connection:
    p = store_path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=5)
    c.row_factory = sqlite3.Row
    _sqlite_migrate.migrate(c, _MIGRATIONS, expect=_EXPECT)
    return c


def _q(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    c = _db()
    try:
        with c:
            out = [dict(r) for r in c.execute(sql, args).fetchall()]
        if not sql.lstrip().upper().startswith("SELECT"):
            _VERSION["n"] += 1
        return out
    finally:
        c.close()


def version() -> Tuple[Any, ...]:
    """Changes whenever the paid models change (registry cache key)."""
    p = store_path()
    try:
        mtime = os.stat(p).st_mtime_ns
    except OSError:
        mtime = None
    return (p, mtime, _VERSION["n"])


def providers(owner: Optional[str] = None) -> List[Dict[str, Any]]:
    if owner:
        return _q("SELECT * FROM paid_providers WHERE owner=? ORDER BY created", (owner,))
    return _q("SELECT * FROM paid_providers ORDER BY created")


def provider(pid: str) -> Optional[Dict[str, Any]]:
    r = _q("SELECT * FROM paid_providers WHERE id=?", (pid,))
    return r[0] if r else None


def models(owner: Optional[str] = None) -> List[Dict[str, Any]]:
    if owner:
        return _q("SELECT * FROM paid_models WHERE owner=? ORDER BY created", (owner,))
    return _q("SELECT * FROM paid_models ORDER BY created")


def model(mid: str) -> Optional[Dict[str, Any]]:
    r = _q("SELECT * FROM paid_models WHERE id=?", (mid,))
    return r[0] if r else None


def registry_rows() -> List[Dict[str, Any]]:
    """Paid models for `model_registry.load()` (store unavailable = none)."""
    if not os.path.exists(store_path()):
        return []
    try:
        provs = {p["id"]: p for p in providers()}
        out = []
        for m in models():
            p = provs.get(m["provider_id"])
            if p is None:
                continue
            out.append({**m, "kind": p["kind"], "currency": p["currency"], "space_id": p.get("space_id"),
                        "shared": shared_list(p),
                        "all_projects": bool(p.get("all_projects")) and not p.get("space_id")})
        return out
    except sqlite3.Error:
        log.exception("paid models store unreadable")
        return []


# ── reasoning (SPEC §286) ───────────────────────────────────────────────────
#
# A model that can think shows the chat's level selector (`reasoning_options`: off, low, medium, high). The level
# goes to LiteLLM as `reasoning_effort`, which LiteLLM maps per provider (docs.litellm.ai, read 2026-11-16):
#   Anthropic  claude 4.6/4.7: adaptive thinking + output_config.effort; older: budget_tokens 1024/2048/4096;
#              "none" or no parameter = off.            Gemini: thinking budget 1024/2048/4096, "disable" = 0.
#   OpenAI     o-series / gpt-5: effort low|medium|high (also none/minimal/xhigh on some models).
#   DeepSeek   any value except "none" enables thinking (no budget).    xAI: low|medium|high.
#   OpenRouter reasoning-capable models: effort pass-through (UNVERIFIED on the pinned LiteLLM).
# «off» sends nothing (the provider's default): a model that thinks by default (Gemini 2.5, gpt-5) keeps doing so,
# which is not verified to be switchable here. Thinking tokens are billed as OUTPUT tokens and counted in
# `usage.completion_tokens` (OpenAI shape, `completion_tokens_details.reasoning_tokens` is a subset), so
# `paid_usage` already includes them; never add the details on top.

REASONING_LEVELS = ("low", "medium", "high")
# a name that thinks (UNVERIFIED against each provider's current list: the owner can toggle it per model)
_THINKS = re.compile(
    r"(^|/)(claude-(3-7|(opus|sonnet|haiku)-[4-9]|[4-9])|o[1-9](-|$)|gpt-5|gpt-oss|gemini-(2\.5|[3-9])|"
    r"deepseek[-a-z]*(r1|reasoner|v[3-9]\.[1-9]|v[4-9])|qwen3|kimi-k2|grok-[3-9]|glm-4\.[5-9]|magistral)|"
    r"(thinking|reasoner|-r1)(:|$|-)", re.I)


def guess_reasoning(upstream: str, supported: Optional[List[str]] = None) -> bool:
    """Can this model think? The catalogue's `supported_parameters` when it lists them (OpenRouter), else its name."""
    if isinstance(supported, list) and supported:
        return "reasoning" in supported or "include_reasoning" in supported
    return bool(_THINKS.search(upstream))


def _catalog_reasoning(row: Dict[str, Any]) -> Optional[bool]:
    return row.get("reasoning") if row.get("reasoning_source") == "catalog" else None


def reasoning_of(m: Dict[str, Any]) -> bool:
    v = m.get("reasoning")
    return guess_reasoning(m.get("upstream") or "") if v is None else bool(v)


# models that think whatever the request says (o-series, gpt-oss, R1, «-thinking»): there is no «off» to offer
_ALWAYS = re.compile(r"(^|/)(o[1-9](-|$)|gpt-oss|deepseek[-a-z]*(r1|reasoner))|-thinking", re.I)


def always_reasons(upstream: str) -> bool:
    return bool(_ALWAYS.search(upstream or ""))


def thinking_config(model_id: str, upstream: str = "", can_disable: Optional[bool] = None) -> Dict[str, Any]:
    """The `thinking` params form of a reasoning model (SPEC §37.3.2): a level sends `reasoning_effort`.
    A model that always thinks has levels only (no «off»: it would still think and bill the thought).
    The class default level is `medium`; the owner's own default is applied on top (`model_registry.apply_default`).
    `can_disable` (SPEC §828): the owner's / the catalogue's answer, None = `always_reasons(upstream)` (the name table)."""
    cfg: Dict[str, Any] = {"model": model_id, "levels": {n: {"reasoning_effort": n} for n in REASONING_LEVELS},
                           "default_level": "medium"}
    always = always_reasons(upstream or model_id) if can_disable is None else not can_disable
    if "deepseek" in (upstream or model_id).lower() and not always_reasons(upstream or model_id):
        # DeepSeek has no budget: any effort but «none» turns thinking on, so the selector is on/off, not levels
        cfg = {"model": model_id, "on": {"reasoning_effort": "medium"}}
    if always:
        cfg["always_on"] = True
    else:
        cfg["off"] = {}
    return cfg


# ── sharing (SPEC §200) ─────────────────────────────────────────────────────

ALL = "*"


def shared_list(p: Dict[str, Any]) -> Tuple[str, ...]:
    """Who a provider is shared with: `("*",)` = every person, else the user ids; `()` = private."""
    raw = p.get("shared_with")
    if not raw:
        return ()
    try:
        v = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return ()                                   # unreadable = private (the safe side)
    if v == "all":
        return (ALL,)
    return tuple(sorted({str(x).strip().lower() for x in v if str(x).strip()})) if isinstance(v, list) else ()


def shared_with_person(p: Dict[str, Any], person: str) -> bool:
    """Is this PERSONAL provider shared with `person` (never the owner's own scope, never a work space's)?"""
    if p.get("space_id") or (person or "").lower() == p.get("owner"):
        return False
    sh = shared_list(p)
    who = (person or "").lower()
    if not sh:
        return False
    if who in sh:
        return True
    if ALL in sh:
        # «everybody» means people: a shared account or an agent the registry knows is not one (an unknown id,
        # e.g. on a cold cache, is let through rather than locking everybody out)
        from . import authz
        kind = str(((authz._users(None).get(who)) or {}).get("kind") or "human")
        return kind == "human"
    return False


def spent_by(provider_id: str, person: str) -> float:
    r = _q("SELECT COALESCE(SUM(amount), 0) AS s FROM paid_usage WHERE provider_id=? AND user_id=? AND ts>=?",
           (provider_id, person, month_start()))
    return round(float(r[0]["s"]), 6) if r else 0.0


def spent_by_person(provider_id: str) -> List[Dict[str, Any]]:
    rows = _q("SELECT user_id, SUM(amount) AS s FROM paid_usage WHERE provider_id=? AND ts>=? "
              "GROUP BY user_id ORDER BY s DESC", (provider_id, month_start()))
    return [{"user": r["user_id"], "amount": round(float(r["s"] or 0), 6)} for r in rows]


def shared_with_me(person: str) -> List[Dict[str, Any]]:
    """Personal providers of other people shared with `person`, as the member sees them: no key, no hint."""
    out = []
    for p in providers():
        if not shared_with_person(p, person):
            continue
        ms = [m for m in models(p["owner"]) if m["provider_id"] == p["id"]]
        out.append({"id": p["id"], "kind": p["kind"], "label": p["label"], "owner": p["owner"],
                    "currency": p["currency"], "per_user_monthly_budget": p.get("per_user_budget"),
                    "spent_month": spent_by(p["id"], person),
                    "models": [{"id": m["id"], "label": m["label"] or m["upstream"], "uses": json.loads(m["uses"]),
                                "enabled": bool(m["enabled"])} for m in ms]})
    return out


# ── keys ────────────────────────────────────────────────────────────────────

def key_hint(key: str) -> str:
    return "…" + key[-4:] if len(key) >= 12 else "…"


def key_of(p: Dict[str, Any]) -> str:
    from .mcp_client import crypto
    try:
        k = crypto.decrypt(p.get("key_enc"))
    except crypto.SecretError as e:
        raise ApiError(503, "models.secret", str(e))
    if not k:
        raise ApiError(503, "models.secret", "stored key missing")
    return k


def _auth_headers(kind: str, key: str) -> Dict[str, str]:
    if kind == "anthropic":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if kind == "gemini":
        # a header, never `?key=` (secrets stay out of URLs and access logs)
        return {"x-goog-api-key": key}
    return {"Authorization": f"Bearer {key}"}


async def check_key(kind: str, key: str) -> Dict[str, Any]:
    """Does the provider accept the key? Never returns or logs the key."""
    path = {"anthropic": "/v1/models?limit=1", "openai": "/v1/models", "openrouter": "/api/v1/key",
            "gemini": "/v1beta/models?pageSize=1", "mistral": "/v1/models"}[kind]
    try:
        r = await http.client().get(base_url(kind) + path, headers=_auth_headers(kind, key), timeout=15,
                                    follow_redirects=False)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"unreachable ({type(e).__name__})", "checked": time.time()}
    if r.status_code in (401, 403):
        return {"ok": False, "error": "key rejected by the provider", "checked": time.time()}
    if r.status_code >= 300:
        return {"ok": False, "error": f"HTTP {r.status_code}", "checked": time.time()}
    return {"ok": True, "checked": time.time()}


def _per_mtok(v: Any) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x * 1_000_000, 6) if x >= 0 else None


async def catalog(p: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The provider's model list; OpenRouter also gives prices."""
    kind, key = p["kind"], key_of(p)
    path = {"anthropic": "/v1/models?limit=100", "openai": "/v1/models", "openrouter": "/api/v1/models",
            "gemini": "/v1beta/models?pageSize=1000", "mistral": "/v1/models"}[kind]
    try:
        r = await http.client().get(base_url(kind) + path, headers=_auth_headers(kind, key), timeout=20,
                                    follow_redirects=False)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "models.provider_down", f"provider unreachable ({type(e).__name__})")
    if r.status_code >= 300:
        raise ApiError(502, "models.provider_error", f"provider HTTP {r.status_code}")
    out = []
    body = r.json() or {}
    if kind == "mistral":
        rows = _mistral_rows(body)
    else:
        rows = body.get("data") or _gemini_rows(body.get("models"))
    for m in rows:
        mid = str(m.get("id") or "")
        if not UPSTREAM_RX.match(mid):
            continue
        from .model_registry import display_name
        row: Dict[str, Any] = {"upstream": mid, "label": display_name(str(m.get("display_name") or m.get("name") or mid), True)[:60]}
        window = m.get("context_length") or m.get("max_input_tokens")
        if isinstance(window, int) and window > 0:
            row["context_window"] = window
        pr = m.get("pricing") or {}
        cin, cout = _per_mtok(pr.get("prompt")), _per_mtok(pr.get("completion"))
        if cin is not None and cout is not None:
            row["cost"] = {"input_per_mtok": cin, "output_per_mtok": cout, "currency": "USD"}
        elif kind == "anthropic" and mid in PRICE_HINTS:
            hi, ho = PRICE_HINTS[mid]
            row["cost"] = {"input_per_mtok": hi, "output_per_mtok": ho, "currency": "USD", "hint": True}
        elif kind == "mistral" and mid in MISTRAL_PRICE_HINTS:
            hi, ho = MISTRAL_PRICE_HINTS[mid]
            row["cost"] = {"input_per_mtok": hi, "output_per_mtok": ho, "currency": "USD", "hint": True}
        # what a picker needs to choose well (SPEC §194): who makes it, how new, tools, free
        if "/" in mid:
            row["vendor"] = mid.split("/", 1)[0].lower()
        if isinstance(m.get("created"), (int, float)) and m["created"] > 0:
            row["created"] = int(m["created"])
        sp = m.get("supported_parameters")
        if isinstance(sp, list):
            row["tools"] = "tools" in sp
        if kind == "mistral":
            row["tools"] = bool(m.get("function_calling"))
            sp = ["reasoning"] if m.get("reasoning") else ["tools"]     # a definite answer from the catalogue
        think = guess_reasoning(mid, sp if isinstance(sp, list) else None)
        if isinstance(sp, list) and sp:
            row["reasoning"], row["reasoning_source"] = think, "catalog"     # definite: stored with the model
        elif think:
            row["reasoning"] = True                   # a name guess: shown, never stored as the model's answer
        cst = row.get("cost") or {}
        if cst and cst.get("input_per_mtok") == 0 and cst.get("output_per_mtok") == 0:
            row["free"] = True
        out.append(row)
    if kind == "openai":
        out = [x for x in out if re.match(r"^(gpt|o\d|chatgpt)", x["upstream"])]
    # the WHOLE catalog (an aggregator lists 400+; cutting it at 300 in alphabetical order hid z-ai and x-ai)
    out = sorted(out, key=lambda x: x["upstream"])[:2000]
    want = recommended_upstreams(kind, out)
    for x in out:
        if x["upstream"] in want:
            x["recommended"] = True
    return out


def recommended_upstreams(kind: str, rows: List[Dict[str, Any]]) -> set:
    """The models worth ticking first (SPEC §194): the seeded ones of a direct provider, and for an aggregator
    the newest few of each favoured vendor — text, tool-capable (ERI Code needs tools), priced, not free, not a
    variant (`:free`, `-preview`, `-image`…)."""
    out = set(SEED_MODELS.get(kind, ()))
    for vendor, n in RECOMMEND_VENDORS.get(kind, ()):
        cands = [r for r in rows
                 if r.get("vendor") == vendor and r.get("cost") and not r.get("free") and r.get("tools") is not False
                 and not _VARIANT.search(r["upstream"].split("/", 1)[-1]) and int(r.get("context_window") or 0) >= 32000]
        cands.sort(key=lambda r: r.get("created") or 0, reverse=True)
        out.update(r["upstream"] for r in cands[:n])
    return out


def _mistral_rows(body: Any) -> List[Dict[str, Any]]:
    """Mistral's model list (`{"object": "list", "data": [...]}`, or a bare list) in the shape of the other
    catalogs: chat models only (no embeddings, OCR, moderation, audio), no fine-tunes.
    `capabilities.function_calling` / `.reasoning` are the catalogue's own answers (SPEC §773)."""
    items = body if isinstance(body, list) else (body.get("data") if isinstance(body, dict) else None)
    out = []
    for m in items or []:
        if not isinstance(m, dict):
            continue
        caps = m.get("capabilities") or {}
        if not caps.get("completion_chat") or str(m.get("type") or m.get("TYPE") or "base").lower() != "base":
            continue
        if m.get("archived"):
            continue
        out.append({"id": m.get("id"), "display_name": m.get("name"), "max_input_tokens": m.get("max_context_length"),
                    "function_calling": bool(caps.get("function_calling")), "reasoning": bool(caps.get("reasoning"))})
    return out


def _gemini_rows(models: Any) -> List[Dict[str, Any]]:
    """Gemini's `models[]` ({name: "models/x", displayName, inputTokenLimit,
    supportedGenerationMethods}) in the shape of the other catalogs: only the
    models that generate text (no embeddings, no AQA)."""
    out = []
    for m in models or []:
        if not isinstance(m, dict) or "generateContent" not in (m.get("supportedGenerationMethods") or []):
            continue
        name = str(m.get("name") or "")
        out.append({"id": name[len("models/"):] if name.startswith("models/") else name,
                    "display_name": m.get("displayName"), "max_input_tokens": m.get("inputTokenLimit")})
    return out


# ── LiteLLM ─────────────────────────────────────────────────────────────────

def litellm_status() -> Dict[str, Any]:
    url, key = litellm_admin()
    if not key:
        return {"manageable": False, "problem": "LITELLM_ADMIN_KEY not configured"}
    return {"manageable": True, "problem": None}


def litellm_cache_costs(cost: Dict[str, Any]) -> Dict[str, float]:
    """LiteLLM's names for the cache prices (only the ones the price carries)."""
    out: Dict[str, float] = {}
    if cost.get("cache_read_per_mtok") is not None:
        out["cache_read_input_token_cost"] = float(cost["cache_read_per_mtok"]) / 1e6
    if cost.get("cache_write_per_mtok") is not None:
        out["cache_creation_input_token_cost"] = float(cost["cache_write_per_mtok"]) / 1e6
    return out


async def litellm_add(m: Dict[str, Any], p: Dict[str, Any]) -> str:
    """Register the model in LiteLLM; its deployment id."""
    url, admin = litellm_admin()
    if not admin:
        raise ApiError(503, "models.litellm", "LITELLM_ADMIN_KEY not configured")
    cost = json.loads(m["cost"]) if isinstance(m["cost"], str) else m["cost"]
    lid = m.get("litellm_id") or uuid.uuid4().hex
    body = {"model_name": m["id"],
            "litellm_params": {"model": KINDS[p["kind"]]["litellm"] + m["upstream"], "api_key": key_of(p),
                               # LiteLLM's own budget gate (per deployment, rolling 30 days)
                               "max_budget": float(p["monthly_budget"]), "budget_duration": "30d",
                               "input_cost_per_token": float(cost["input_per_mtok"]) / 1e6,
                               "output_cost_per_token": float(cost["output_per_mtok"]) / 1e6,
                               **litellm_cache_costs(cost)},
            # the access group is what lets brain-assist's own key use the model without listing each id
            "model_info": {"id": lid, "eri_paid": True, "eri_provider": p["id"],
                           "access_groups": [ACCESS_GROUP]}}
    try:
        r = await http.client().post(f"{url}/model/new", json=body, timeout=20,
                                     headers={"Authorization": f"Bearer {admin}"})
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "models.litellm", f"LiteLLM unreachable ({type(e).__name__})")
    if r.status_code in (401, 403):
        raise ApiError(502, "models.litellm_admin",
                       "LiteLLM rejected the admin key (LITELLM_ADMIN_KEY): the model was not registered")
    if r.status_code >= 300:
        try:
            msg = str((r.json().get("error") or {}).get("message") or r.json().get("detail") or "")
        except ValueError:
            msg = ""
        raise ApiError(502, "models.litellm", f"LiteLLM refused the model (HTTP {r.status_code}) {msg[:200]}"
                       .strip())
    return lid


async def litellm_delete(lid: Optional[str]) -> bool:
    url, admin = litellm_admin()
    if not lid or not admin:
        return False
    try:
        r = await http.client().post(f"{url}/model/delete", json={"id": lid}, timeout=20,
                                     headers={"Authorization": f"Bearer {admin}"})
        return r.status_code < 300
    except Exception:  # noqa: BLE001
        return False


# ── the chat key's access (a 403 «not available for this API key», 2026-11-16) ─
#
# brain-assist calls LiteLLM with ONE virtual key (`LITELLM_KEY`). LiteLLM answers 403 to a model that is
# not in that key's `models`, and `/model/new` does not touch the key: every paid model added from the
# dashboard was registered and unusable. Fix with the least privilege that survives restarts and needs no
# per-model edit: each deployment carries `model_info.access_groups = [ACCESS_GROUP]` (stored in LiteLLM's
# database), and the key is granted the GROUP once. Nothing here ever replaces the key's list: it only
# appends the group, never writes an empty list (empty = every model in LiteLLM), never drops an entry.
# The per-person gate stays ours: `model_registry.may_use` + `ensure_budget` on every path.

_ACCESS_DOC = ("LiteLLM model access groups: model_info.access_groups on /model/new, the group name in a "
               "key's `models` (docs.litellm.ai/docs/proxy/model_access_groups)")
_locks: "weakref.WeakKeyDictionary" = weakref.WeakKeyDictionary()
_state: Dict[str, Any] = {"task": None, "last": 0.0, "result": None}
_call_errors: Dict[str, Dict[str, Any]] = {}


def _lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    if loop not in _locks:
        _locks[loop] = asyncio.Lock()
    return _locks[loop]


def note_call_error(model: Optional[str], status: int) -> None:
    """A chat call of `model` was refused by LiteLLM (HTTP `status`): kept in memory for the health view."""
    if not model:
        return
    if len(_call_errors) > 200:
        _call_errors.pop(next(iter(_call_errors)))
    _call_errors[model] = {"status": int(status), "ts": time.time()}


async def _admin_call(method: str, path: str, **kw: Any):
    url, admin = litellm_admin()
    if not admin:
        raise ApiError(503, "models.litellm", "LITELLM_ADMIN_KEY not configured")
    try:
        r = await http.client().request(method, f"{url}{path}", timeout=20,
                                        headers={"Authorization": f"Bearer {admin}"}, **kw)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "models.litellm", f"LiteLLM unreachable ({type(e).__name__})")
    if r.status_code in (401, 403):
        raise ApiError(502, "models.litellm_admin", "LiteLLM rejected the admin key (LITELLM_ADMIN_KEY)")
    return r


def _group_of(group: Any) -> List[str]:
    return [str(x) for x in group] if isinstance(group, list) else []


async def ensure_key_group() -> str:
    """The chat key may use the paid access group. `ok` (it already sees the paid models, or has the group),
    `granted` (added now) or `all_models` (the key has no list: it reaches everything, left alone).
    Serialized: read-merge-write. The key is read with ITSELF (`/key/info` without `key` answers for the
    caller): the secret never travels in a URL."""
    chat_key = settings().litellm_key
    if not chat_key:
        raise ApiError(503, "models.litellm", "LITELLM_KEY not configured")
    async with _lock():
        wanted = {m["id"] for m in _q("SELECT id FROM paid_models WHERE enabled=1")}
        sees = await _chat_key_sees()
        if wanted and sees is not None and wanted <= sees:
            return "ok"                              # already usable (master key, no list, a team key…)
        try:
            r = await http.client().get(f"{litellm_admin()[0]}/key/info", timeout=20,
                                        headers={"Authorization": f"Bearer {chat_key}"})
        except Exception as e:  # noqa: BLE001
            raise ApiError(502, "models.litellm", f"LiteLLM unreachable ({type(e).__name__})")
        if r.status_code >= 300:
            raise ApiError(502, "models.litellm", f"LiteLLM refused the key lookup (HTTP {r.status_code})")
        try:
            info = r.json().get("info") or {}
        except ValueError:
            info = {}
        have = _group_of(info.get("models"))
        if ACCESS_GROUP in have:
            return "ok"
        if not have:
            return "all_models"                 # [] on a LiteLLM key means «every model»: never write it
        u = await _admin_call("POST", "/key/update", json={"key": chat_key, "models": have + [ACCESS_GROUP]})
        if u.status_code >= 300:
            raise ApiError(502, "models.litellm", f"LiteLLM refused the key update (HTTP {u.status_code})")
        return "granted"


async def _deployments() -> List[Dict[str, Any]]:
    r = await _admin_call("GET", "/model/info")
    if r.status_code >= 300:
        raise ApiError(502, "models.litellm", f"LiteLLM refused the model list (HTTP {r.status_code})")
    try:
        return [x for x in (r.json().get("data") or []) if isinstance(x, dict)]
    except ValueError:
        return []


_regrouped: set = set()          # deployments re-registered by this process: at most once each


async def ensure_deployments_grouped() -> Dict[str, int]:
    """Deployments registered before the group existed get it. First a PATCH of their model_info (exactly
    what `litellm_add` sets, so a replacing PATCH loses nothing); if LiteLLM refuses it, a re-registration
    from our store, NEW FIRST then the old one deleted (a failure loses nothing) and at most once per
    deployment per process: a new deployment id may reset LiteLLM's per-deployment budget window, and a
    LiteLLM that does not keep `access_groups` must not make us recreate every deployment every hour.
    Counts only."""
    out = {"checked": 0, "fixed": 0, "failed": 0, "not_kept": 0}
    for d in await _deployments():
        info = d.get("model_info") or {}
        if not info.get("eri_paid"):
            continue
        out["checked"] += 1
        groups = _group_of(info.get("access_groups"))
        if ACCESS_GROUP in groups:
            continue
        lid = str(info.get("id") or "")
        body = {"model_info": {"id": lid, "eri_paid": True, "eri_provider": info.get("eri_provider"),
                               "access_groups": groups + [ACCESS_GROUP]}}
        r = await _admin_call("PATCH", f"/model/{lid}/update", json=body)
        if r.status_code < 300:
            out["fixed"] += 1
            continue
        row = next((x for x in _q("SELECT * FROM paid_models WHERE litellm_id=?", (lid,))), None)
        prov = provider(row["provider_id"]) if row else None
        if not row or not prov or lid in _regrouped:
            out["failed"] += 1
            continue
        _regrouped.add(lid)
        try:
            new = await litellm_add({**row, "litellm_id": None}, prov)
        except ApiError as e:
            _q("UPDATE paid_models SET synced=0, last_error=? WHERE id=?", (f"re-register: {e.message}"[:200], row["id"]))
            out["failed"] += 1
            continue
        _q("UPDATE paid_models SET litellm_id=?, synced=1, last_error=NULL WHERE id=?", (new, row["id"]))
        _regrouped.add(new)
        await litellm_delete(lid)
        kept = next((x for x in await _deployments() if (x.get("model_info") or {}).get("id") == new), None)
        if kept and ACCESS_GROUP in _group_of((kept.get("model_info") or {}).get("access_groups")):
            out["fixed"] += 1
        else:
            out["not_kept"] += 1                 # this LiteLLM drops access_groups: do not loop on it
    return out


async def reconcile() -> Dict[str, Any]:
    """Make the registry's paid models usable by the chat key (idempotent; logs counts, never keys). The two
    steps are independent: the key grant is the one that unblocks people. Failures stay in `_state` and the
    health view; a model row gets an error only where its own grant was refused (`_register_model`)."""
    res: Dict[str, Any] = {"ok": True, "key": None, "deployments": None, "error": None}
    for name, step in (("key", ensure_key_group), ("deployments", ensure_deployments_grouped)):
        try:
            res[name] = await step()
        except ApiError as e:
            res["ok"], res["error"] = False, e.message
        except sqlite3.Error:
            res["ok"], res["error"] = False, "store unreadable"
            log.exception("paid models store unreadable during reconcile")
    dep = res["deployments"] or {}
    if dep.get("failed") or dep.get("not_kept"):
        res["ok"] = False
        res["error"] = res["error"] or "LiteLLM did not keep access_groups on some deployments"
    if res["ok"]:
        try:
            _q("UPDATE paid_models SET last_error=NULL WHERE last_error LIKE 'key access:%'")
        except sqlite3.Error:
            pass
    _state["last"], _state["result"] = time.time(), res
    log.info("paid models access: key=%s deployments=%s%s", res["key"], res["deployments"],
             f" error={res['error']}" if res["error"] else "")
    return res


def kick() -> None:
    """Reconcile in the background, at most once a minute (the models page load)."""
    if not litellm_admin()[1] or time.time() - float(_state["last"]) < 60:
        return
    _state["last"] = time.time()
    try:
        _state["kick"] = asyncio.get_running_loop().create_task(reconcile())     # kept: not collected mid-run
    except RuntimeError:
        pass


async def _loop() -> None:
    await asyncio.sleep(20)                       # LiteLLM may still be starting
    while True:
        try:
            if litellm_admin()[1] and os.path.exists(store_path()):
                await reconcile()
        except Exception:  # noqa: BLE001
            log.exception("paid models reconcile failed")
        await asyncio.sleep(3600)


def start() -> None:
    if _state.get("task") is None:
        _state["task"] = asyncio.get_event_loop().create_task(_loop())
    from . import paid_prices
    try:
        paid_prices.start()                       # SPEC §373: live prices, every PAID_PRICES_REFRESH_S
    except RuntimeError:
        pass


async def _chat_key_sees() -> Optional[set]:
    """The model ids LiteLLM lists for the CHAT key (the admin key sees all: it cannot tell a 403)."""
    url, _admin = litellm_admin()
    key = settings().litellm_key
    try:
        r = await http.client().get(f"{url}/v1/models", headers={"Authorization": f"Bearer {key}"} if key else {},
                                    timeout=15)
        if r.status_code != 200:
            return None
        return {str(m.get("id")) for m in (r.json().get("data") or [])}
    except Exception:  # noqa: BLE001
        return None


async def health(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Per paid model: registered in LiteLLM / the chat key may use it / last error. No keys, no URLs."""
    out: Dict[str, Any] = {"group": ACCESS_GROUP, "admin": bool(litellm_admin()[1]), "litellm": None,
                           "last_reconcile": _state["result"] and {k: v for k, v in _state["result"].items()
                                                                   if k != "deployments"} or None,
                           "models": []}
    registered: Optional[set] = None
    problem = None
    if out["admin"]:
        try:
            registered = {str(d.get("model_name")) for d in await _deployments()}
        except ApiError as e:
            problem = e.message
    sees = await _chat_key_sees()
    out["litellm"] = {"reachable": sees is not None or registered is not None, "problem": problem}
    for m in rows:
        ce = _call_errors.get(m["id"])
        out["models"].append({
            "id": m["id"], "label": m.get("label") or m["upstream"], "enabled": bool(m["enabled"]),
            "registered": None if registered is None else m["id"] in registered,
            "key_allowed": None if sees is None else m["id"] in sees,
            "last_error": m.get("last_error"),
            "last_call_error": ce and {"status": ce["status"], "ts": ce["ts"]},
            "cache": cache_stats().get(m["id"])})
    return out


# ── spend ───────────────────────────────────────────────────────────────────

def month_start(now: Optional[float] = None) -> float:
    t = time.localtime(now or time.time())
    return time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))


# Providers whose caching needs a marker from us (Anthropic; OpenRouter only for its `anthropic/` models). The
# others cache by themselves (Gemini direct, OpenAI, Mistral (cached input is billed lower, no marker), DeepSeek/Google/xAI on OpenRouter): nothing to send, and
# nothing to switch. Env kill switch for the whole feature: PAID_PROMPT_CACHE=off.
CACHE_KINDS = ("anthropic", "openrouter")


def prompt_cache_on(p: Dict[str, Any]) -> bool:
    """The key's switch (default on) AND the global switch."""
    if (os.getenv("PAID_PROMPT_CACHE", "on") or "on").strip().lower() in ("0", "off", "false", "no"):
        return False
    return p.get("prompt_cache") is None or bool(p.get("prompt_cache"))


def cache_markers_for(model_id: Optional[str]) -> bool:
    """Should `cache_control` be sent for this model? Only a paid model of a provider that needs it, whose key has
    caching on; OpenRouter only for the Anthropic models (LiteLLM strips the flag from the others anyway)."""
    if not model_id:
        return False
    m = model(model_id)
    if m is None:
        return False
    p = provider(m["provider_id"])
    if p is None or p["kind"] not in CACHE_KINDS or not prompt_cache_on(p):
        return False
    return p["kind"] == "anthropic" or str(m["upstream"]).lower().startswith("anthropic/")


# ── OpenRouter privacy / routing preferences (SPEC §374) ───────────────────────────────────────────────────
# Sent as the top-level `provider` object of the chat request (what the OpenAI SDK's `extra_body={"provider": …}`
# produces), per request: LiteLLM forwards it to OpenRouter as is. NOT a deployment setting, so changing it never
# re-registers a LiteLLM deployment (that would reset its budget window, §373.3).
# To add a preference later: put its key in `PROVIDER_PREF_KEYS` with a validator (returns the cleaned value or
# raises ValueError). Keys outside the table are dropped, never forwarded.
def _pref_bool(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    raise ValueError("bool expected")


def _pref_choice(*allowed: str):
    def check(v: Any) -> str:
        if isinstance(v, str) and v.strip().lower() in allowed:
            return v.strip().lower()
        raise ValueError("not allowed")
    return check


def _pref_slugs(v: Any) -> List[str]:
    if isinstance(v, list) and 0 < len(v) <= 20 and all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9._/:-]{1,64}", x)
                                                        for x in v):
        return list(v)
    raise ValueError("list of provider slugs expected")


PROVIDER_PREF_KEYS = {
    "data_collection": _pref_choice("deny", "allow"),   # deny = only providers that neither store nor train on prompts
    "zdr": _pref_bool,                                  # only zero-data-retention endpoints (fewer providers)
    "only": _pref_slugs,                                # future UI: restrict to these providers (e.g. a region)
    "ignore": _pref_slugs,
    "order": _pref_slugs,
    "allow_fallbacks": _pref_bool,
}


def clean_provider_prefs(raw: Any) -> Dict[str, Any]:
    """The whitelisted, valid part of a `provider_prefs` dict (JSON text accepted); the rest is discarded."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return {}
    out: Dict[str, Any] = {}
    for k, v in (raw.items() if isinstance(raw, dict) else ()):
        check = PROVIDER_PREF_KEYS.get(k)
        if check is None:
            continue
        try:
            out[k] = check(v)
        except ValueError:
            continue
    return out


def _env_flag(name: str, default: str, on: tuple) -> bool:
    return (os.getenv(name, default) or default).strip().lower() in on


def openrouter_prefs(p: Dict[str, Any]) -> Dict[str, Any]:
    """The `provider` object to send for an OpenRouter key: env defaults (`PAID_OPENROUTER_DATA_COLLECTION`
    deny|allow, default deny; `PAID_OPENROUTER_ZDR` off|on, default off), overridden by the key's stored prefs.
    `data_collection: allow` is OpenRouter's own default, so it is simply not sent."""
    eff: Dict[str, Any] = {}
    if (os.getenv("PAID_OPENROUTER_DATA_COLLECTION", "deny") or "deny").strip().lower() != "allow":
        eff["data_collection"] = "deny"
    if _env_flag("PAID_OPENROUTER_ZDR", "off", ("1", "on", "true", "yes")):
        eff["zdr"] = True
    eff.update(clean_provider_prefs(p.get("provider_prefs")))
    if eff.get("data_collection") == "allow":
        del eff["data_collection"]
    if eff.get("zdr") is False:
        del eff["zdr"]
    return eff


def provider_prefs_for(model_id: Optional[str]) -> Dict[str, Any]:
    """`{}` for anything that is not a paid OpenRouter model (local, Anthropic, OpenAI, Gemini: unchanged)."""
    if not model_id:
        return {}
    m = model(model_id)
    p = provider(m["provider_id"]) if m else None
    if p is None or p["kind"] != "openrouter":
        return {}
    return openrouter_prefs(p)


# A model whose last call was refused for the data policy (404 «No endpoints found matching your data policy»):
# the dashboard says «not available with ZDR» from it. Memory only, cleared by the next successful call and when
# the key's switches change. No probe calls: they cost money.
_policy_blocked: Dict[str, float] = {}
NO_ENDPOINT = re.compile(r"no endpoints found matching your data policy", re.I)


def note_policy_block(model_id: Optional[str], body: str) -> bool:
    """True when `body` is OpenRouter's data-policy refusal; remembers it when the zero-retention switch is on."""
    if not NO_ENDPOINT.search(body or ""):
        return False
    if model_id and provider_prefs_for(model_id).get("zdr"):
        if len(_policy_blocked) > 200:
            _policy_blocked.pop(next(iter(_policy_blocked)))
        _policy_blocked[model_id] = time.time()
    return True


def zdr_blocked(model_id: str) -> bool:
    return model_id in _policy_blocked and bool(provider_prefs_for(model_id).get("zdr"))


def note_served_by(model_id: Optional[str], name: Any) -> None:
    """OpenRouter names the upstream host in the response's `provider` field (when LiteLLM passes it through)."""
    if isinstance(name, str) and name.strip():
        log.info("paid model %s served by provider %s", model_id, name.strip()[:60])


def cache_prices(cost: Dict[str, Any]) -> Tuple[float, float]:
    """(read, write) USD/currency per million tokens of the prompt cache. The provider's own figures when the
    price carries them; otherwise a deliberate upper bound: a read costs as much as plain input (the price of
    no cache) and a write 1.25x input (the dearest write of the providers with an explicit cache)."""
    inp = float(cost.get("input_per_mtok") or 0)
    rd, wr = cost.get("cache_read_per_mtok"), cost.get("cache_write_per_mtok")
    return (float(rd) if rd is not None else inp, float(wr) if wr is not None else inp * 1.25)


def cost_of(cost: Dict[str, Any], input_tokens: int, output_tokens: int,
            cache_read: int = 0, cache_write: int = 0) -> float:
    """Cost from the model's price. `input_tokens` is the WHOLE prompt (what LiteLLM's `prompt_tokens`
    reports: it includes the cached tokens); `cache_read`/`cache_write` are the cached part of it, billed at
    the cache prices (`cache_prices`). No cache tokens = the plain formula, as before."""
    total = max(0, int(input_tokens))
    rd = min(max(0, int(cache_read)), total)
    wr = min(max(0, int(cache_write)), total - rd)
    pr, pw = cache_prices(cost)
    return round(((total - rd - wr) * float(cost.get("input_per_mtok") or 0) + rd * pr + wr * pw
                  + max(0, output_tokens) * float(cost.get("output_per_mtok") or 0)) / 1e6, 6)


def split_usage(u: Any) -> Dict[str, int]:
    """The usage object of an answer (LiteLLM, OpenAI shape; Anthropic and OpenRouter through it) as
    `{input, output, cache_read, cache_write}` where `input` is the whole prompt. LiteLLM adds the cache
    tokens of Anthropic to `prompt_tokens` (verified in 1.104 `llms/anthropic/chat/transformation.py`), and
    OpenRouter's `prompt_tokens` includes them too; the cached part is in `prompt_tokens_details`
    (`cached_tokens` = read, `cache_creation_tokens` / `cache_write_tokens` = write) or in the top-level
    `cache_read_input_tokens` / `cache_creation_input_tokens`."""
    u = u if isinstance(u, dict) else {}

    def n(v: Any) -> int:
        try:
            return max(0, int(v or 0))
        except (TypeError, ValueError):
            return 0
    det = u.get("prompt_tokens_details") if isinstance(u.get("prompt_tokens_details"), dict) else {}
    rd = max(n(det.get("cached_tokens")), n(u.get("cache_read_input_tokens")))
    wr = max(n(det.get("cache_creation_tokens")), n(det.get("cache_write_tokens")),
             n(u.get("cache_creation_input_tokens")))
    tin = n(u.get("prompt_tokens") if u.get("prompt_tokens") is not None else u.get("input_tokens"))
    return {"input": max(tin, rd + wr), "output": n(u.get("completion_tokens") if u.get("completion_tokens")
                                                    is not None else u.get("output_tokens")),
            "cache_read": rd, "cache_write": wr}


def spent_month(provider_id: str) -> float:
    r = _q("SELECT COALESCE(SUM(amount), 0) AS s FROM paid_usage WHERE provider_id=? AND ts>=?",
           (provider_id, month_start()))
    return round(float(r[0]["s"]), 6) if r else 0.0


def day_start(now: Optional[float] = None) -> float:
    t = time.localtime(now or time.time())
    return time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))


def spent_today(provider_id: str, person: str) -> float:
    r = _q("SELECT COALESCE(SUM(amount), 0) AS s FROM paid_usage WHERE provider_id=? AND user_id=? AND ts>=?",
           (provider_id, person, day_start()))
    return round(float(r[0]["s"]), 6) if r else 0.0


def budget_status(person: str, provider_ids: List[str]) -> Dict[str, Any]:
    """What a person has spent on the keys they can use and what stops them (SPEC §480), for a client's
    status line. Only the SERVER's ledger and caps: nothing here is a price computed by the client.

    Per provider: `today` and `month` are the PERSON's spend on it; `used`/`limit` are the binding cap — the
    key's monthly budget (all its users together), or, for a key shared with the person (SPEC §200), their own
    share when that is the closer one. `summary` is the provider closest to its cap (a mix of currencies is
    never added up)."""
    rows: List[Dict[str, Any]] = []
    for pid in dict.fromkeys(provider_ids):
        p = provider(pid)
        if p is None:
            continue
        caps = [(spent_month(pid), float(p["monthly_budget"]))]
        cap = p.get("per_user_budget")
        if cap is not None and shared_with_person(p, person):
            caps.append((spent_by(pid, person), float(cap)))
        used, limit = max(caps, key=lambda c: (c[0] / c[1]) if c[1] > 0 else 1.0)
        rows.append({"id": pid, "label": p.get("label") or p.get("kind"), "currency": p.get("currency") or "USD",
                     "today": spent_today(pid, person), "month": spent_by(pid, person),
                     "used": round(used, 6), "limit": limit})
    if not rows:
        return {"paid": False, "providers": [], "summary": None}
    top = max(rows, key=lambda r: (r["used"] / r["limit"]) if r["limit"] > 0 else 1.0)
    same = [r for r in rows if r["currency"] == top["currency"]]
    return {"paid": True, "providers": rows,
            "summary": {"currency": top["currency"], "today": round(sum(r["today"] for r in same), 6),
                        "month": round(sum(r["month"] for r in same), 6),
                        "used": top["used"], "limit": top["limit"], "label": top["label"]}}


def ensure_budget(model_id: str, person: Optional[str]) -> None:
    """402 `models.budget_exceeded` when the provider of a paid model has used up its monthly budget, or —
    for a Personal key SHARED with `person` (SPEC §200) — when that person used up their own share.
    `person` is the id `record()` writes for the same call (the speaker, never the shared group): pass it
    at every call site (a test greps for a one-argument call). The key's owner has no per-person cap."""
    m = model(model_id)
    if m is None:
        return
    p = provider(m["provider_id"])
    if p is None:
        raise ApiError(422, "models.unavailable", "the provider of this model was removed")
    if spent_month(p["id"]) >= float(p["monthly_budget"]):
        raise ApiError(402, "models.budget_exceeded",
                       f"monthly budget of {p['label'] or p['kind']} used up "
                       f"({p['monthly_budget']} {p['currency']})")
    cap = p.get("per_user_budget")
    if cap is not None and person and shared_with_person(p, person) and spent_by(p["id"], person) >= float(cap):
        raise ApiError(402, "models.budget_exceeded",
                       f"your monthly budget on {p['label'] or p['kind']} used up ({cap} {p['currency']})")


def record(user_id: str, model_id: str, source: str, ref: Optional[str], input_tokens: int,
           output_tokens: int, cache_read: int = 0, cache_write: int = 0) -> Optional[Dict[str, Any]]:
    """Store the usage of a paid model; {model, input, output, cache_read, cache_write, cost, currency} or
    None. `input_tokens` is the whole prompt, the cache tokens are part of it (see `cost_of`)."""
    m = model(model_id)
    if m is None:
        return None
    p = provider(m["provider_id"]) or {}
    cost = json.loads(m["cost"])
    amount = cost_of(cost, input_tokens, output_tokens, cache_read, cache_write)
    cur = cost.get("currency") or p.get("currency") or "USD"
    total = max(int(input_tokens), int(cache_read) + int(cache_write))
    _q("INSERT INTO paid_usage (ts, user_id, model, provider_id, source, ref, input, output, amount, currency,"
       " cache_read, cache_write) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
       (time.time(), user_id, model_id, m["provider_id"], source, ref, int(input_tokens), int(output_tokens),
        amount, cur, max(0, int(cache_read)), max(0, int(cache_write))))
    _note_cache(model_id, total, int(cache_read), int(cache_write))
    _policy_blocked.pop(model_id, None)
    return {"model": model_id, "input": int(input_tokens), "output": int(output_tokens),
            "cache_read": max(0, int(cache_read)), "cache_write": max(0, int(cache_write)), "cost": amount,
            "currency": cur, "estimated": True}


# Cache-hit rate of this process, per model (metric only: the ledger has the real figures). Logged on every call.
_CACHE_STATS: Dict[str, Dict[str, int]] = {}


def _note_cache(model_id: str, total: int, rd: int, wr: int) -> None:
    st = _CACHE_STATS.setdefault(model_id, {"calls": 0, "input": 0, "read": 0, "write": 0})
    st["calls"] += 1
    st["input"] += total
    st["read"] += max(0, rd)
    st["write"] += max(0, wr)
    if rd or wr:
        log.info("prompt cache %s: read=%d write=%d of %d input tokens (hit %.0f%%; process total %.0f%%)",
                 model_id, rd, wr, total, 100.0 * rd / max(1, total), 100.0 * st["read"] / max(1, st["input"]))


def cache_stats() -> Dict[str, Dict[str, Any]]:
    """Per model, since the process started: calls, input, cache read/write tokens and the hit rate."""
    return {m: {**v, "hit_rate": round(v["read"] / v["input"], 4) if v["input"] else 0.0}
            for m, v in _CACHE_STATS.items()}


def recorded(source: str, ref: str) -> bool:
    """A usage row of this source and ref exists (a job recorded once, SPEC §181)."""
    return bool(_q("SELECT 1 FROM paid_usage WHERE source=? AND ref=? LIMIT 1", (source, ref)))


def is_paid(model_id: Optional[str]) -> bool:
    return bool(model_id) and model(model_id) is not None


def usage(owner: str, ref: Optional[str] = None, days: int = 30) -> Dict[str, Any]:
    since = time.time() - days * 86400
    if ref:
        rows = _q("SELECT model, SUM(input) i, SUM(output) o, SUM(amount) a, MAX(currency) c, SUM(cache_read) cr, "
                  "SUM(cache_write) cw FROM paid_usage WHERE user_id=? AND ref=? GROUP BY model", (owner, ref))
    else:
        rows = _q("SELECT model, SUM(input) i, SUM(output) o, SUM(amount) a, MAX(currency) c, SUM(cache_read) cr, "
                  "SUM(cache_write) cw FROM paid_usage WHERE user_id=? AND ts>=? GROUP BY model", (owner, since))
    cur = next((r["c"] for r in rows if r["c"]), "USD")
    month = _q("SELECT COALESCE(SUM(amount),0) s FROM paid_usage WHERE user_id=? AND ts>=?",
               (owner, month_start()))
    return {"total": {"amount": round(sum(r["a"] or 0 for r in rows), 6), "currency": cur},
            "by_model": [{"model": r["model"], "input": r["i"], "output": r["o"], "amount": round(r["a"] or 0, 6),
                          "cache_read": r["cr"] or 0, "cache_write": r["cw"] or 0}
                         for r in rows],
            "month": {"amount": round(float(month[0]["s"]) if month else 0.0, 6), "currency": cur}}


# ── public rows ─────────────────────────────────────────────────────────────

def public_provider(p: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: p.get(k) for k in ("id", "kind", "label", "key_hint", "monthly_budget", "currency", "created",
                                 "last_check", "last_error", "space_id")}
    out["spent_month"] = spent_month(p["id"])
    sh = shared_list(p)
    out["shared_with"] = "all" if ALL in sh else list(sh)
    out["per_user_monthly_budget"] = p.get("per_user_budget")
    out["all_projects"] = bool(p.get("all_projects")) and not p.get("space_id")     # SPEC §73.9
    out["prompt_cache"] = prompt_cache_on(p)
    out["prompt_cache_supported"] = p["kind"] in CACHE_KINDS
    if p["kind"] == "openrouter":                       # SPEC §374
        eff = openrouter_prefs(p)
        out["privacy"] = {"deny": eff.get("data_collection") == "deny", "zdr": bool(eff.get("zdr"))}
    out["spent_by_person"] = spent_by_person(p["id"]) if sh or p.get("per_user_budget") is not None else []
    return out


def public_model(m: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: m.get(k) for k in ("id", "provider_id", "upstream", "label", "context_window", "max_tokens",
                                 "note", "last_error")}
    from . import paid_prices
    out.update(uses=json.loads(m["uses"]), code_roles=json.loads(m["code_roles"]), cost=json.loads(m["cost"]),
               enabled=bool(m["enabled"]), synced=bool(m["synced"]), reasoning=reasoning_of(m),
               reasoning_decided=m.get("reasoning") is not None, price=paid_prices.public(m))
    if m.get("id") and zdr_blocked(m["id"]):             # SPEC §374
        out["zdr_blocked"] = True
    out.update(reasoning_settings(m))
    out["sampling"] = _sampling_view(m)
    return out


def _sampling_view(m: Dict[str, Any]) -> Dict[str, Any]:
    """SPEC §842: the model's temperature record for its settings page (vendor's figure next to ours, range, adjustable)."""
    from . import model_sampling
    try:
        return model_sampling.settings_view(m.get("id"))
    except Exception:  # noqa: BLE001 - an unreadable registry: the page shows no section
        return {}


def reasoning_settings(m: Dict[str, Any]) -> Dict[str, Any]:
    """SPEC §828: what the model's page shows and sets: the levels it offers (`reasoning_options`), its default
    (`default_reasoning_level`: what the owner saved, '' = the class default; `effective_reasoning_level`: what applies) and whether it can run without
    reasoning (`can_disable_thinking`: the owner's answer, else the name table `always_reasons`)."""
    from . import model_registry as mr
    if not reasoning_of(m):
        return {"reasoning_options": [], "default_reasoning_level": "", "effective_reasoning_level": None,
                "can_disable_thinking": False, "can_disable_decided": False}
    can = None if m.get("can_disable") is None else bool(m["can_disable"])
    th = mr.apply_default(mr.parse_thinking(thinking_config(m.get("id") or "", m.get("upstream") or "", can),
                                            "reasoning_settings", m.get("id") or ""), m.get("default_reasoning"))
    c = mr.caps(th)
    return {"reasoning_options": c["reasoning_options"], "default_reasoning_level": m.get("default_reasoning") or "",
            "effective_reasoning_level": c["default_reasoning_option"],
            "reasoning_options_detail": c["reasoning_options_detail"],
            "can_disable_thinking": c["can_disable_thinking"], "can_disable_decided": can is not None}


def cost_note(m: Dict[str, Any], currency: str) -> str:
    c = json.loads(m["cost"]) if isinstance(m["cost"], str) else m["cost"]
    note = (f"Paid API model: about {c.get('input_per_mtok')} {currency} per million input tokens and "
            f"{c.get('output_per_mtok')} {currency} per million output tokens, billed by the provider.")
    return (m.get("note") + " " + note).strip() if m.get("note") else note


# ── API ─────────────────────────────────────────────────────────────────────

router = APIRouter(prefix="/v1/models/paid")


def _require_paid(p: Principal) -> None:
    from . import model_registry, spaces
    if p.unrestricted or not model_registry.byok_allowed(spaces.person(p)):
        raise ApiError(403, "models.forbidden", "API models are not enabled for this account")
    if p.space is None and p.speaker:
        # a shared account's principal: keys belong to a person or a space
        raise ApiError(403, "models.forbidden", "API models are not enabled for this account")


def _is_web(p: Principal) -> bool:
    from . import spaces
    return not p.unrestricted and p.token_name == f"web:{spaces.person(p)}"


def _can_manage(p: Principal) -> bool:
    """The dashboard identity; in a work space, an owner/admin of the space."""
    from . import spaces
    return _is_web(p) and (p.space is None or spaces.manager(p))


def _web_only(p: Principal) -> None:
    _require_paid(p)
    if not _is_web(p):
        raise ApiError(403, "models.web_only", "API keys are managed from the dashboard only")
    if not _can_manage(p):
        raise ApiError(403, "models.space_manager", "only an owner or admin of the space manages its keys")


def _own_provider(p: Principal, pid: str) -> Dict[str, Any]:
    r = provider(pid)
    if r is None or r["owner"] != p.user_id:
        raise ApiError(404, "models.not_found", "no such provider")
    return r


def _own_model(p: Principal, mid: str) -> Dict[str, Any]:
    r = model(mid)
    if r is None or r["owner"] != p.user_id:
        raise ApiError(404, "models.not_found", "no such model")
    return r


@router.get("")
async def list_paid(p: Principal = Depends(require_principal)):
    from . import model_registry, spaces
    kinds = [{"kind": k, "label": v["label"], "key_hint_url": v["key_hint_url"], "base_url": base_url(k)}
             for k, v in KINDS.items()]
    person = spaces.person(p)
    # keys shared WITH the person (SPEC §200): readable even where the person may not add keys of their own
    mine = shared_with_me(person) if (not p.unrestricted and p.space is None and not p.speaker
                                       and model_registry.byok_mode() != "off") else []
    if p.unrestricted or not model_registry.byok_allowed(person) or (p.space is None and p.speaker):
        if not mine:
            _require_paid(p)                        # the usual 403
        return {"providers": [], "models": [], "kinds": kinds, "space": None, "shared_with_me": mine,
                "limits": {"providers": MAX_PROVIDERS, "models_per_provider": MAX_MODELS_PER_PROVIDER},
                "can_manage": False, "can_share": False, "people": [], "litellm": litellm_status()}
    sp = p.space
    can_share = await _can_share(p)
    if _can_manage(p):
        kick()                                          # heals a key that lost the group (reset, restore)
    # owner = the scope: the person in Personal, the work scope in a space
    return {"providers": [public_provider(x) for x in providers(p.user_id)],
            "models": [public_model(x) for x in models(p.user_id)],
            "kinds": kinds, "shared_with_me": mine,
            "space": {"id": sp.id, "name": sp.name or sp.id} if sp is not None else None,
            "limits": {"providers": MAX_PROVIDERS, "models_per_provider": MAX_MODELS_PER_PROVIDER},
            "can_manage": _can_manage(p), "can_share": can_share,
            "people": await _people(p) if can_share else [], "litellm": litellm_status()}


async def _can_share(p: Principal) -> bool:
    """Sharing a key: an administrator, from the dashboard, with a PERSONAL key (a work space's key stays
    the space's: §73 says a space never runs on a personal key, and the reverse holds too)."""
    from . import authz
    return p.space is None and _is_web(p) and not p.speaker and await authz.is_admin(p)


async def _people(p: Principal) -> List[Dict[str, str]]:
    """Who a key can be shared with: the active human users of the registry, except the owner."""
    from . import brain
    reg = await brain.registry()
    out = []
    for uid, u in sorted((reg.get("users") or {}).items()):
        uid = str(uid).strip().lower()
        if uid == p.user_id or (u or {}).get("active", True) is False or (u or {}).get("kind", "human") != "human":
            continue
        out.append({"id": uid, "name": str((u or {}).get("display_name") or uid)})
    return out


class ProviderIn(BaseModel):
    kind: str = Field(pattern=r"^(anthropic|openai|openrouter|gemini|mistral)$")
    label: str = Field("", max_length=60)
    api_key: str = Field(min_length=8, max_length=400, repr=False)
    monthly_budget: float = Field(gt=0, le=100000)
    currency: str = Field("USD", pattern=r"^(USD|EUR)$")


@router.post("/providers")
async def add_provider(req: ProviderIn, p: Principal = Depends(require_principal)):
    _web_only(p)
    from .mcp_client import crypto
    if not crypto.available():
        raise ApiError(503, "models.secret", "MCP_SECRET_KEY not configured: keys cannot be stored")
    if len(providers(p.user_id)) >= MAX_PROVIDERS:
        raise ApiError(409, "models.too_many", f"at most {MAX_PROVIDERS} keys")
    key = req.api_key.strip()
    chk = await check_key(req.kind, key)
    if not chk["ok"]:
        raise ApiError(422, "models.key_invalid", chk.get("error") or "key rejected")
    now = time.time()
    pid = "p" + uuid.uuid4().hex[:15]
    from . import spaces
    _q("INSERT INTO paid_providers (id, owner, kind, label, key_enc, key_hint, monthly_budget, currency, created,"
       " updated, last_check, space_id, added_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
       (pid, p.user_id, req.kind, req.label.strip() or KINDS[req.kind]["label"], crypto.encrypt(key),
        key_hint(key), float(req.monthly_budget), req.currency, now, now, chk["checked"], spaces.space_id(p),
        spaces.person(p)))
    log.info("paid provider %s (%s) added", pid, req.kind)
    seeded = await seed_models(provider(pid) or {})
    return {**public_provider(provider(pid) or {}), "seeded": [public_model(m) for m in seeded]}


class SelectionIn(BaseModel):
    upstreams: List[str] = Field(default_factory=list, max_length=300)


async def apply_selection(prov: Dict[str, Any], wanted: List[str]) -> Dict[str, Any]:
    """Make the provider's models EXACTLY `wanted` (catalog ids): register the missing ones with the catalog's
    price, drop the unticked ones. Idempotent. A model the catalog does not list or does not price is skipped
    with its reason (the person adds those by hand, with a price). A model without tool support is chat-only."""
    from .model_registry import ID_RX
    want: List[str] = []
    for u in wanted:
        if u and u not in want:
            want.append(u)
    if len(want) > MAX_MODELS_PER_PROVIDER:
        raise ApiError(409, "models.too_many", f"at most {MAX_MODELS_PER_PROVIDER} models per key")
    rows = {r["upstream"]: r for r in await catalog(prov)}
    have = {m["upstream"]: m for m in _q("SELECT * FROM paid_models WHERE provider_id=?", (prov["id"],))}
    removed: List[str] = []
    for up, m in have.items():
        if up not in want:
            await litellm_delete(m.get("litellm_id"))
            _q("DELETE FROM paid_models WHERE id=?", (m["id"],))
            removed.append(up)
    added: List[Dict[str, Any]] = []
    skipped: List[Dict[str, str]] = []
    for up in want:
        if up in have:
            continue
        r = rows.get(up)
        mid = f"{prov['id']}/{up}".lower()
        if r is None:
            skipped.append({"upstream": up, "reason": "not_in_catalog"})
        elif not r.get("cost"):
            skipped.append({"upstream": up, "reason": "no_price"})
        elif not ID_RX.match(mid):
            skipped.append({"upstream": up, "reason": "bad_id"})
        else:
            code = r.get("tools") is not False
            try:
                m = await _register_model(
                    prov, prov["owner"], mid, up, str(r.get("label") or up)[:60],
                    ["chat", "code"] if code else ["chat"], ["executor", "planner"] if code else [],
                    {k: r["cost"][k] for k in ("input_per_mtok", "output_per_mtok")},
                    int(r.get("context_window") or 128000), 16384, reasoning=_catalog_reasoning(r))
                added.append(public_model(m))
            except ApiError as e:
                skipped.append({"upstream": up, "reason": e.code})
    mine = [public_model(m) for m in _q("SELECT * FROM paid_models WHERE provider_id=? ORDER BY created", (prov["id"],))]
    return {"added": added, "removed": removed, "skipped": skipped, "models": mine}


@router.post("/providers/{pid}/selection")
async def set_selection(pid: str, req: SelectionIn, p: Principal = Depends(require_principal)):
    """SPEC §194: the picker's «Salva» — the provider's models become exactly the ticked ones."""
    _web_only(p)
    return await apply_selection(_own_provider(p, pid), req.upstreams)


@router.post("/providers/{pid}/seed")
async def seed_provider(pid: str, p: Principal = Depends(require_principal)):
    """Register the recommended models of a key saved before the seed existed (idempotent)."""
    _web_only(p)
    seeded = await seed_models(_own_provider(p, pid))
    return {"seeded": [public_model(m) for m in seeded]}


class SharingIn(BaseModel):
    shared_with: Any = Field(None, description="null/[] = private, \"all\", or a list of user ids")
    per_user_monthly_budget: Optional[float] = Field(None, gt=0, le=100000)


@router.put("/providers/{pid}/sharing")
async def set_sharing(pid: str, req: SharingIn, p: Principal = Depends(require_principal)):
    """SPEC §200: an administrator shares a Personal key with everybody or with chosen people, and caps
    what each person may spend per month. Explicit opt-in: a key is private until this is called."""
    _web_only(p)
    if not await _can_share(p):
        raise ApiError(403, "models.share_admin_only", "only an administrator shares a key, from the dashboard")
    prov = _own_provider(p, pid)
    if prov.get("space_id"):
        raise ApiError(422, "models.share_personal_only", "a work space's key cannot be shared")
    v = req.shared_with
    if v in (None, "", []):
        value = None
    elif v == "all":
        value = json.dumps("all")
    elif isinstance(v, list) and all(isinstance(x, str) for x in v):
        known = {x["id"] for x in await _people(p)}
        ids = sorted({x.strip().lower() for x in v if x.strip()})
        bad = [x for x in ids if x not in known]
        if bad or len(ids) > 50:
            raise ApiError(422, "models.share_unknown_person", "shared_with: only active people of this server")
        value = json.dumps(ids) if ids else None
    else:
        raise ApiError(422, "models.share_invalid", "shared_with: null, \"all\" or a list of people")
    _q("UPDATE paid_providers SET shared_with=?, per_user_budget=?, updated=? WHERE id=?",
       (value, req.per_user_monthly_budget if value else None, time.time(), pid))
    log.info("paid provider %s sharing: %s", pid, "private" if value is None else value[:60])
    return public_provider(provider(pid) or {})


class AllProjectsIn(BaseModel):
    enabled: bool


def _set_all_projects(p: Principal, pids: List[str], enabled: bool) -> None:
    if pids:
        _q(f"UPDATE paid_providers SET all_projects=?, updated=? WHERE id IN ({','.join('?' * len(pids))})",
           (1 if enabled else 0, time.time(), *pids))
    # an audit line per change: who, which keys, which way (never a key, never a hint)
    log.info("paid provider all-projects %s by %s: %s", "ON" if enabled else "off", p.user_id, ",".join(pids) or "-")


async def _all_projects_gate(p: Principal) -> None:
    _web_only(p)
    if not await _can_share(p):
        raise ApiError(403, "models.all_projects_admin_only",
                       "only an administrator extends a key to every project, from the dashboard")


@router.put("/all-projects")
async def set_all_projects_bulk(req: AllProjectsIn, p: Principal = Depends(require_principal)):
    """SPEC §73.9, bulk: extend (or withdraw) every Personal key of the caller to every project."""
    await _all_projects_gate(p)
    rows = [x for x in providers(p.user_id) if not x.get("space_id")]
    _set_all_projects(p, [x["id"] for x in rows], req.enabled)
    return {"providers": [public_provider(provider(x["id"]) or {}) for x in rows]}


@router.put("/providers/{pid}/all-projects")
async def set_all_projects(pid: str, req: AllProjectsIn, p: Principal = Depends(require_principal)):
    """SPEC §73.9: «Usa in tutti i progetti» on one Personal key. Administrator only; the key stays its owner's
    (budget, confirmation, limits), only the scope rule of `model_registry.may_use` widens."""
    await _all_projects_gate(p)
    prov = _own_provider(p, pid)
    if prov.get("space_id"):
        raise ApiError(422, "models.all_projects_personal_only", "a work space's key is already the space's")
    _set_all_projects(p, [pid], req.enabled)
    return public_provider(provider(pid) or {})


@router.delete("/providers/{pid}")
async def delete_provider(pid: str, p: Principal = Depends(require_principal)):
    _web_only(p)
    _own_provider(p, pid)
    for m in _q("SELECT * FROM paid_models WHERE provider_id=?", (pid,)):
        await litellm_delete(m.get("litellm_id"))
    _q("DELETE FROM paid_models WHERE provider_id=?", (pid,))
    _q("DELETE FROM paid_providers WHERE id=?", (pid,))
    return {"deleted": True}


@router.get("/providers/{pid}/catalog")
async def provider_catalog(pid: str, p: Principal = Depends(require_principal)):
    _web_only(p)
    return {"results": await catalog(_own_provider(p, pid))}


class CostIn(BaseModel):
    input_per_mtok: float = Field(ge=0, le=10000)
    output_per_mtok: float = Field(ge=0, le=10000)
    # SPEC §373: optional; absent = the upper bound of `cache_prices` (read = input, write = 1.25x input)
    cache_read_per_mtok: Optional[float] = Field(None, ge=0, le=10000)
    cache_write_per_mtok: Optional[float] = Field(None, ge=0, le=10000)


class ModelIn(BaseModel):
    provider_id: str = Field(min_length=1, max_length=40)
    upstream: str = Field(min_length=1, max_length=72)
    label: str = Field("", max_length=60)
    uses: List[str] = Field(default_factory=lambda: ["chat", "code"], min_length=1, max_length=2)
    code_roles: List[str] = Field(default_factory=lambda: ["executor", "planner"], max_length=2)
    cost: Optional[CostIn] = None
    context_window: int = Field(128000, ge=1024, le=2_000_000)
    max_tokens: int = Field(16384, ge=256, le=200_000)
    note: str = Field("", max_length=300)
    reasoning: Optional[bool] = None            # SPEC §286: None = the catalogue / name guess
    default_reasoning_level: Optional[str] = Field(None, max_length=8, pattern=r"^(|off|minimal|low|medium|high|xhigh|max)$")
    can_disable_thinking: Optional[bool] = None


@router.post("/models")
async def add_model(req: ModelIn, p: Principal = Depends(require_principal)):
    _web_only(p)
    prov = _own_provider(p, req.provider_id)
    if not UPSTREAM_RX.match(req.upstream):
        raise ApiError(422, "models.upstream", "invalid model name")
    if req.cost is None:
        raise ApiError(422, "models.cost_required", "a paid model needs its price per million tokens")
    if any(u not in USES for u in req.uses) or any(r not in ("executor", "planner") for r in req.code_roles):
        raise ApiError(422, "models.uses", "uses ⊆ chat, code; code_roles ⊆ executor, planner")
    # per provider, so that two people (or a person and a space) may add the
    # same upstream model, each on their own key
    mid = f"{prov['id']}/{req.upstream}".lower()
    from .model_registry import ID_RX
    if not ID_RX.match(mid):
        raise ApiError(422, "models.upstream", "model id too long or invalid")
    if model(mid) is not None:
        raise ApiError(409, "models.exists", "this model is already configured")
    if len(_q("SELECT id FROM paid_models WHERE provider_id=?", (prov["id"],))) >= MAX_MODELS_PER_PROVIDER:
        raise ApiError(409, "models.too_many", f"at most {MAX_MODELS_PER_PROVIDER} models per key")
    created = await _register_model(
        prov, p.user_id, mid, req.upstream, req.label.strip() or req.upstream, req.uses, req.code_roles,
        req.cost.model_dump(exclude_none=True), req.context_window, req.max_tokens, req.note.strip(), req.reasoning)
    if req.default_reasoning_level or req.can_disable_thinking is not None:      # SPEC §828: chosen where it is added
        _q("UPDATE paid_models SET default_reasoning=?, can_disable=? WHERE id=?",
           (req.default_reasoning_level or None, None if req.can_disable_thinking is None else int(req.can_disable_thinking), mid))
        created = model(mid) or created
    return public_model(created)


async def _register_model(prov: Dict[str, Any], owner: str, mid: str, upstream: str, label: str,
                          uses: List[str], code_roles: List[str], cost_in: Dict[str, Any],
                          context_window: int, max_tokens: int, note: str = "",
                          reasoning: Optional[bool] = None) -> Dict[str, Any]:
    """Register one model in LiteLLM, then store it (nothing is stored when LiteLLM refuses)."""
    cost = {**cost_in, "currency": prov["currency"]}
    lid = await litellm_add({"id": mid, "upstream": upstream, "cost": cost}, prov)   # raises
    _q("INSERT INTO paid_models (id, provider_id, owner, upstream, label, uses, code_roles, cost, context_window,"
       " max_tokens, enabled, synced, litellm_id, note, created, reasoning) VALUES (?,?,?,?,?,?,?,?,?,?,1,1,?,?,?,?)",
       (mid, prov["id"], owner, upstream, label, json.dumps(uses),
        json.dumps(code_roles if "code" in uses else []), json.dumps(cost), context_window,
        max_tokens, lid, note, time.time(), None if reasoning is None else int(bool(reasoning))))
    try:
        await ensure_key_group()                       # the chat key must be able to use what was just added
    except ApiError as e:
        log.warning("paid model %s registered but the chat key could not be granted its group: %s", mid, e.message)
        _q("UPDATE paid_models SET last_error=? WHERE id=?", (f"key access: {e.message}"[:200], mid))
    return model(mid) or {}


async def seed_models(prov: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Register the provider's SEED_MODELS that its catalog lists and prices (idempotent: a model already
    configured is skipped). Best effort: a failure on one model never blocks the others or the key."""
    wanted = SEED_MODELS.get(prov["kind"], ())
    if not wanted:
        return []
    from .model_registry import ID_RX
    try:
        by_up = {r["upstream"]: r for r in await catalog(prov)}
    except ApiError as e:
        log.warning("paid provider %s: catalog unavailable for the seed (%s)", prov["id"], e.message)
        return []
    out: List[Dict[str, Any]] = []
    for up in wanted:
        row = by_up.get(up)
        mid = f"{prov['id']}/{up}".lower()
        if not row or not row.get("cost") or not ID_RX.match(mid) or model(mid) is not None:
            continue
        try:
            out.append(await _register_model(
                prov, prov["owner"], mid, up, str(row.get("label") or up)[:60], ["chat", "code"],
                ["executor", "planner"],
                {k: row["cost"][k] for k in ("input_per_mtok", "output_per_mtok")},
                int(row.get("context_window") or 128000), 16384, reasoning=_catalog_reasoning(row)))
        except ApiError as e:
            log.warning("paid provider %s: seed of %s failed (%s)", prov["id"], up, e.message)
    return out


class ModelPatch(BaseModel):
    enabled: Optional[bool] = None
    reasoning: Optional[bool] = None            # SPEC §286: the owner says the model can (not) think
    # SPEC §828: the model's default reasoning (`off` or a level; "" = back to the class default) and whether it can
    # run without reasoning (false hides «off»)
    default_reasoning_level: Optional[str] = Field(None, max_length=8, pattern=r"^(|off|minimal|low|medium|high|xhigh|max)$")
    can_disable_thinking: Optional[bool] = None
    # SPEC §842: the model's temperature record (default_thinking, default_nothink, adjustable) and its reset
    sampling: Optional[Dict[str, Any]] = None
    sampling_reset: Optional[Literal["vendor", "default"]] = None
    label: Optional[str] = Field(None, max_length=60)
    cost: Optional[CostIn] = None
    # SPEC §373: `auto` = back to the live price (drops the manual one); `confirm` / `reject` = the answer to a
    # price change the sanity check held back
    price_action: Optional[Literal["auto", "confirm", "reject"]] = None


def _patch_sampling(m: Dict[str, Any], req: "ModelPatch") -> None:
    """SPEC §842: store the owner's edits of an API model's temperature record (clamped to what the provider accepts)."""
    from . import model_registry as mr, model_sampling
    mid = m["id"]
    cur = mr._json_dict(m.get("sampling"))
    new: Dict[str, Any] = {} if req.sampling_reset == "default" else dict(cur)
    try:
        new.update(model_sampling.clean_patch({k: v for k, v in (req.sampling or {}).items()
                                               if k in ("default_thinking", "default_nothink", "adjustable")}))
        unknown = set(req.sampling or {}) - set(model_sampling.FIELDS)
        if unknown:
            raise ValueError(f"unknown sampling field {sorted(unknown)[0]!r}")
    except ValueError as e:
        raise ApiError(422, "models.sampling", str(e))
    if req.sampling_reset == "vendor":
        mr.reset()
        mod = mr.load().models.get(mid)
        rec = (model_sampling.record(mid) if mod is not None else {}).get("vendor_recommended")
        if not rec:
            raise ApiError(422, "models.sampling", "this provider has no recommended temperature to go back to")
        new.update(default_thinking=float(rec["thinking"]), default_nothink=float(rec["nothink"]))
    _q("UPDATE paid_models SET sampling=? WHERE id=?", (json.dumps(new, sort_keys=True) if new else None, mid))
    mr.reset()


@router.patch("/models/{mid:path}")
async def patch_model(mid: str, req: ModelPatch, p: Principal = Depends(require_principal)):
    if (req.label is None and req.cost is None and req.reasoning is None and req.default_reasoning_level is None
            and req.can_disable_thinking is None and req.sampling is None and req.sampling_reset is None
            and req.enabled is not None and not _is_web(p)):
        # SPEC §188.3: the apps may switch a model on/off (no key, no price, no label)
        _require_paid(p)
        from . import spaces
        if p.space is not None and not spaces.manager(p):
            raise ApiError(403, "models.space_manager", "only an owner or admin of the space manages its models")
    else:
        _web_only(p)
    m = _own_model(p, mid)
    prov = _own_provider(p, m["provider_id"])
    if req.label is not None:
        _q("UPDATE paid_models SET label=? WHERE id=?", (req.label.strip() or m["upstream"], mid))
    if req.enabled is not None:
        _q("UPDATE paid_models SET enabled=? WHERE id=?", (1 if req.enabled else 0, mid))
    if req.reasoning is not None:
        _q("UPDATE paid_models SET reasoning=? WHERE id=?", (1 if req.reasoning else 0, mid))
    if req.can_disable_thinking is not None:
        _q("UPDATE paid_models SET can_disable=? WHERE id=?", (1 if req.can_disable_thinking else 0, mid))
    if req.default_reasoning_level is not None:
        _q("UPDATE paid_models SET default_reasoning=? WHERE id=?", (req.default_reasoning_level or None, mid))
    if req.sampling is not None or req.sampling_reset is not None:
        _patch_sampling(m, req)
    if req.cost is not None:
        cost = {**req.cost.model_dump(exclude_none=True), "currency": prov["currency"]}
        # SPEC §373: the owner's price wins over the live one until `price_action: auto`
        _q("UPDATE paid_models SET price_manual=1, price_source='manual', price_updated=?, price_pending=NULL "
           "WHERE id=?", (time.time(), mid))
        # the price is also LiteLLM's: re-register the deployment with it
        await litellm_delete(m.get("litellm_id"))
        try:
            lid = await litellm_add({**m, "cost": cost, "litellm_id": None}, prov)
            _q("UPDATE paid_models SET cost=?, litellm_id=?, synced=1, last_error=NULL WHERE id=?",
               (json.dumps(cost), lid, mid))
        except ApiError as e:
            _q("UPDATE paid_models SET cost=?, synced=0, last_error=? WHERE id=?", (json.dumps(cost), e.message, mid))
            raise
    if req.price_action is not None and req.cost is None:
        from . import paid_prices
        if req.price_action == "auto":
            _q("UPDATE paid_models SET price_manual=0, price_source=NULL WHERE id=?", (mid,))
            await paid_prices.refresh(only=mid, trusted=True)
        else:
            new = paid_prices.confirm_pending(model(mid) or m, req.price_action == "confirm")
            if new is not None:
                await paid_prices.push_litellm(model(mid) or m, new)
    return public_model(model(mid) or {})


class CacheIn(BaseModel):
    prompt_cache: bool


@router.patch("/providers/{pid}/cache")
async def set_prompt_cache(pid: str, req: CacheIn, p: Principal = Depends(require_principal)):
    """SPEC §373: the prompt-cache switch of one key (owner / space manager, web only)."""
    _web_only(p)
    prov = _own_provider(p, pid)
    _q("UPDATE paid_providers SET prompt_cache=? WHERE id=?", (1 if req.prompt_cache else 0, prov["id"]))
    return public_provider(provider(pid) or prov)


class PrivacyIn(BaseModel):
    deny: Optional[bool] = None       # exclude providers that keep or train on the data
    zdr: Optional[bool] = None        # only zero-data-retention endpoints


@router.patch("/providers/{pid}/privacy")
async def set_privacy(pid: str, req: PrivacyIn, p: Principal = Depends(require_principal)):
    """SPEC §374: the OpenRouter privacy switches of one key (owner / space manager, web only). Stored in
    `paid_providers.provider_prefs`; the other whitelisted keys already stored are kept."""
    _web_only(p)
    prov = _own_provider(p, pid)
    if prov["kind"] != "openrouter":
        raise ApiError(422, "models.privacy_unsupported", "privacy routing exists for OpenRouter keys only")
    prefs = clean_provider_prefs(prov.get("provider_prefs"))
    if req.deny is not None:
        prefs["data_collection"] = "deny" if req.deny else "allow"
    if req.zdr is not None:
        prefs["zdr"] = bool(req.zdr)
    _q("UPDATE paid_providers SET provider_prefs=? WHERE id=?", (json.dumps(prefs), prov["id"]))
    for m in models():
        if m["provider_id"] == prov["id"]:
            _policy_blocked.pop(m["id"], None)
    return public_provider(provider(pid) or prov)


@router.post("/prices/refresh")
async def refresh_prices(p: Principal = Depends(require_principal)):
    """SPEC §373: refresh the live prices now (the worker does it every `PAID_PRICES_REFRESH_S`)."""
    _web_only(p)
    from . import paid_prices
    res = await paid_prices.refresh()
    return {"counts": res["counts"], "errors": res["errors"]}


@router.delete("/models/{mid:path}")
async def delete_model(mid: str, p: Principal = Depends(require_principal)):
    _web_only(p)
    m = _own_model(p, mid)
    await litellm_delete(m.get("litellm_id"))
    _q("DELETE FROM paid_models WHERE id=?", (mid,))
    return {"deleted": True}


@router.get("/health")
async def paid_health(p: Principal = Depends(require_principal)):
    """Owner/manager: per model of the scope, registered in LiteLLM / allowed for the chat key / last error."""
    _web_only(p)
    return await health(models(p.user_id))


@router.post("/reconcile")
async def paid_reconcile(p: Principal = Depends(require_principal)):
    """Re-check the chat key's access now (at most once a minute: the last answer otherwise)."""
    _web_only(p)
    if _state["result"] is None or time.time() - float(_state["last"]) >= 60:
        await reconcile()
    r = _state["result"] or {}
    return {k: r.get(k) for k in ("ok", "key", "error")}


@router.get("/usage")
async def get_usage(ref: Optional[str] = Query(None, max_length=64), days: int = Query(30, ge=1, le=366),
                    p: Principal = Depends(require_principal)):
    from . import model_registry, spaces
    person = spaces.person(p)
    if p.unrestricted or not (model_registry.byok_allowed(person) or shared_with_me(person)):
        _require_paid(p)
    out = usage(person, ref, days)                     # spend is recorded per person
    # SPEC §200: the month on each shared key of someone else (my own share) ...
    out["shared_with_me"] = [{"provider_id": x["id"], "label": x["label"], "currency": x["currency"],
                              "spent_month": x["spent_month"], "budget": x["per_user_monthly_budget"]}
                             for x in (shared_with_me(person) if p.space is None and not p.speaker else [])]
    # ... and, for the owner of shared keys, each person's month on them
    out["by_person"] = [{"provider_id": x["id"], "label": x["label"], "currency": x["currency"],
                         "budget": x.get("per_user_budget"), "people": spent_by_person(x["id"])}
                        for x in (providers(p.user_id) if p.space is None and not p.speaker else [])
                        if shared_list(x)]
    return out
