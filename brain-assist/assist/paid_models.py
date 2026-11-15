"""Paid API models (Anthropic, OpenAI, OpenRouter) for ERI Chat and ERI Code.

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
API keys (Anthropic, OpenAI, Google Gemini, OpenRouter) and their own models.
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

import json
import logging
import os
import re
import sqlite3
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from . import http
from .auth import Principal, require_principal
from .config import settings
from .errors import ApiError

log = logging.getLogger("brain-assist.paid_models")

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
}
# Price hints (USD per million tokens) for the catalog of providers whose
# model list carries no price (Anthropic). Only a PREFILL of the form: the
# person checks and saves the price; nothing here is billed or enforced.
PRICE_HINTS: Dict[str, Tuple[float, float]] = {
    "claude-fable-5-1": (10.0, 50.0), "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50),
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
_COLUMNS = (("paid_providers", "space_id", "TEXT"), ("paid_providers", "added_by", "TEXT"))
_VERSION = {"n": 0}


def store_path() -> str:
    return os.getenv("PAID_MODELS_STORE", "/data/paid_models.sqlite")


def _db() -> sqlite3.Connection:
    p = store_path()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    c = sqlite3.connect(p, timeout=5)
    c.row_factory = sqlite3.Row
    for s in _SCHEMA:
        c.execute(s)
    for table, col, typ in _COLUMNS:
        have = {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
        if col not in have:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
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
            out.append({**m, "kind": p["kind"], "currency": p["currency"]})
        return out
    except sqlite3.Error:
        log.exception("paid models store unreadable")
        return []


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
            "gemini": "/v1beta/models?pageSize=1"}[kind]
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
            "gemini": "/v1beta/models?pageSize=1000"}[kind]
    try:
        r = await http.client().get(base_url(kind) + path, headers=_auth_headers(kind, key), timeout=20,
                                    follow_redirects=False)
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "models.provider_down", f"provider unreachable ({type(e).__name__})")
    if r.status_code >= 300:
        raise ApiError(502, "models.provider_error", f"provider HTTP {r.status_code}")
    out = []
    body = r.json() or {}
    for m in body.get("data") or _gemini_rows(body.get("models")):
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
        # what a picker needs to choose well (SPEC §194): who makes it, how new, tools, free
        if "/" in mid:
            row["vendor"] = mid.split("/", 1)[0].lower()
        if isinstance(m.get("created"), (int, float)) and m["created"] > 0:
            row["created"] = int(m["created"])
        sp = m.get("supported_parameters")
        if isinstance(sp, list):
            row["tools"] = "tools" in sp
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
                               "output_cost_per_token": float(cost["output_per_mtok"]) / 1e6},
            "model_info": {"id": lid, "eri_paid": True, "eri_provider": p["id"]}}
    try:
        r = await http.client().post(f"{url}/model/new", json=body, timeout=20,
                                     headers={"Authorization": f"Bearer {admin}"})
    except Exception as e:  # noqa: BLE001
        raise ApiError(502, "models.litellm", f"LiteLLM unreachable ({type(e).__name__})")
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


# ── spend ───────────────────────────────────────────────────────────────────

def month_start(now: Optional[float] = None) -> float:
    t = time.localtime(now or time.time())
    return time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))


def cost_of(cost: Dict[str, Any], input_tokens: int, output_tokens: int) -> float:
    """Estimated cost from the registry price (cache discounts ignored: an upper bound)."""
    return round((max(0, input_tokens) * float(cost.get("input_per_mtok") or 0)
                  + max(0, output_tokens) * float(cost.get("output_per_mtok") or 0)) / 1e6, 6)


def spent_month(provider_id: str) -> float:
    r = _q("SELECT COALESCE(SUM(amount), 0) AS s FROM paid_usage WHERE provider_id=? AND ts>=?",
           (provider_id, month_start()))
    return round(float(r[0]["s"]), 6) if r else 0.0


def ensure_budget(model_id: str) -> None:
    """402 when the provider of a paid model has used up its monthly budget."""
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


def record(user_id: str, model_id: str, source: str, ref: Optional[str], input_tokens: int,
           output_tokens: int) -> Optional[Dict[str, Any]]:
    """Store the usage of a paid model; {model, input, output, cost, currency} or None."""
    m = model(model_id)
    if m is None:
        return None
    p = provider(m["provider_id"]) or {}
    cost = json.loads(m["cost"])
    amount = cost_of(cost, input_tokens, output_tokens)
    cur = cost.get("currency") or p.get("currency") or "USD"
    _q("INSERT INTO paid_usage (ts, user_id, model, provider_id, source, ref, input, output, amount, currency) "
       "VALUES (?,?,?,?,?,?,?,?,?,?)", (time.time(), user_id, model_id, m["provider_id"], source, ref,
                                         int(input_tokens), int(output_tokens), amount, cur))
    return {"model": model_id, "input": int(input_tokens), "output": int(output_tokens), "cost": amount,
            "currency": cur, "estimated": True}


def recorded(source: str, ref: str) -> bool:
    """A usage row of this source and ref exists (a job recorded once, SPEC §181)."""
    return bool(_q("SELECT 1 FROM paid_usage WHERE source=? AND ref=? LIMIT 1", (source, ref)))


def is_paid(model_id: Optional[str]) -> bool:
    return bool(model_id) and model(model_id) is not None


def usage(owner: str, ref: Optional[str] = None, days: int = 30) -> Dict[str, Any]:
    since = time.time() - days * 86400
    if ref:
        rows = _q("SELECT model, SUM(input) i, SUM(output) o, SUM(amount) a, MAX(currency) c FROM paid_usage "
                  "WHERE user_id=? AND ref=? GROUP BY model", (owner, ref))
    else:
        rows = _q("SELECT model, SUM(input) i, SUM(output) o, SUM(amount) a, MAX(currency) c FROM paid_usage "
                  "WHERE user_id=? AND ts>=? GROUP BY model", (owner, since))
    cur = next((r["c"] for r in rows if r["c"]), "USD")
    month = _q("SELECT COALESCE(SUM(amount),0) s FROM paid_usage WHERE user_id=? AND ts>=?",
               (owner, month_start()))
    return {"total": {"amount": round(sum(r["a"] or 0 for r in rows), 6), "currency": cur},
            "by_model": [{"model": r["model"], "input": r["i"], "output": r["o"], "amount": round(r["a"] or 0, 6)}
                         for r in rows],
            "month": {"amount": round(float(month[0]["s"]) if month else 0.0, 6), "currency": cur}}


# ── public rows ─────────────────────────────────────────────────────────────

def public_provider(p: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: p.get(k) for k in ("id", "kind", "label", "key_hint", "monthly_budget", "currency", "created",
                                 "last_check", "last_error", "space_id")}
    out["spent_month"] = spent_month(p["id"])
    return out


def public_model(m: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: m.get(k) for k in ("id", "provider_id", "upstream", "label", "context_window", "max_tokens",
                                 "note", "last_error")}
    out.update(uses=json.loads(m["uses"]), code_roles=json.loads(m["code_roles"]), cost=json.loads(m["cost"]),
               enabled=bool(m["enabled"]), synced=bool(m["synced"]))
    return out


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
    _require_paid(p)
    sp = p.space
    # owner = the scope: the person in Personal, the work scope in a space
    return {"providers": [public_provider(x) for x in providers(p.user_id)],
            "models": [public_model(x) for x in models(p.user_id)],
            "kinds": [{"kind": k, "label": v["label"], "key_hint_url": v["key_hint_url"], "base_url": base_url(k)}
                      for k, v in KINDS.items()],
            "space": {"id": sp.id, "name": sp.name or sp.id} if sp is not None else None,
            "limits": {"providers": MAX_PROVIDERS, "models_per_provider": MAX_MODELS_PER_PROVIDER},
            "can_manage": _can_manage(p), "litellm": litellm_status()}


class ProviderIn(BaseModel):
    kind: str = Field(pattern=r"^(anthropic|openai|openrouter|gemini)$")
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
                    int(r.get("context_window") or 128000), 16384)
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
    return public_model(await _register_model(
        prov, p.user_id, mid, req.upstream, req.label.strip() or req.upstream, req.uses, req.code_roles,
        req.cost.model_dump(), req.context_window, req.max_tokens, req.note.strip()))


async def _register_model(prov: Dict[str, Any], owner: str, mid: str, upstream: str, label: str,
                          uses: List[str], code_roles: List[str], cost_in: Dict[str, Any],
                          context_window: int, max_tokens: int, note: str = "") -> Dict[str, Any]:
    """Register one model in LiteLLM, then store it (nothing is stored when LiteLLM refuses)."""
    cost = {**cost_in, "currency": prov["currency"]}
    lid = await litellm_add({"id": mid, "upstream": upstream, "cost": cost}, prov)   # raises
    _q("INSERT INTO paid_models (id, provider_id, owner, upstream, label, uses, code_roles, cost, context_window,"
       " max_tokens, enabled, synced, litellm_id, note, created) VALUES (?,?,?,?,?,?,?,?,?,?,1,1,?,?,?)",
       (mid, prov["id"], owner, upstream, label, json.dumps(uses),
        json.dumps(code_roles if "code" in uses else []), json.dumps(cost), context_window,
        max_tokens, lid, note, time.time()))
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
                int(row.get("context_window") or 128000), 16384))
        except ApiError as e:
            log.warning("paid provider %s: seed of %s failed (%s)", prov["id"], up, e.message)
    return out


class ModelPatch(BaseModel):
    enabled: Optional[bool] = None
    label: Optional[str] = Field(None, max_length=60)
    cost: Optional[CostIn] = None


@router.patch("/models/{mid:path}")
async def patch_model(mid: str, req: ModelPatch, p: Principal = Depends(require_principal)):
    if req.label is None and req.cost is None and req.enabled is not None and not _is_web(p):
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
    if req.cost is not None:
        cost = {**req.cost.model_dump(), "currency": prov["currency"]}
        # the price is also LiteLLM's: re-register the deployment with it
        await litellm_delete(m.get("litellm_id"))
        try:
            lid = await litellm_add({**m, "cost": cost, "litellm_id": None}, prov)
            _q("UPDATE paid_models SET cost=?, litellm_id=?, synced=1, last_error=NULL WHERE id=?",
               (json.dumps(cost), lid, mid))
        except ApiError as e:
            _q("UPDATE paid_models SET cost=?, synced=0, last_error=? WHERE id=?", (json.dumps(cost), e.message, mid))
            raise
    return public_model(model(mid) or {})


@router.delete("/models/{mid:path}")
async def delete_model(mid: str, p: Principal = Depends(require_principal)):
    _web_only(p)
    m = _own_model(p, mid)
    await litellm_delete(m.get("litellm_id"))
    _q("DELETE FROM paid_models WHERE id=?", (mid,))
    return {"deleted": True}


@router.get("/usage")
async def get_usage(ref: Optional[str] = Query(None, max_length=64), days: int = Query(30, ge=1, le=366),
                    p: Principal = Depends(require_principal)):
    _require_paid(p)
    from . import spaces
    return usage(spaces.person(p), ref, days)          # spend is recorded per person
