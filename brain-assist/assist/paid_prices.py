# SPDX-License-Identifier: AGPL-3.0-only
"""Live prices of the paid models (SPEC §373).

The price a paid model is metered with (`paid_models.cost`) used to be typed once and never touched again: it
went stale (DeepSeek's output 4.6x too low, MiniMax / GLM obsolete) and every cap and budget was counted with it.
A worker now refreshes it from the providers' own figures, every `PAID_PRICES_REFRESH_S` (default 6 h).

**Sources — what is real and what is not, per provider**

| provider    | source                                                    | what it is                              |
|-------------|-----------------------------------------------------------|-----------------------------------------|
| OpenRouter  | `https://openrouter.ai/api/v1/models` (`pricing`)         | the provider's own public catalogue     |
| Anthropic   | LiteLLM's `model_prices_and_context_window.json` (GitHub) | a community-maintained file, NOT Anthropic's |
| Gemini      | the same LiteLLM file (`gemini/<model>`)                  | same: not Google's                       |
| Mistral     | the same LiteLLM file (`mistral/<model>`)                 | same: not Mistral's                      |
| OpenAI      | the same LiteLLM file                                     | same: not OpenAI's                       |

Anthropic and Google publish no price API. The LiteLLM file is the best public machine-readable source and is
updated within days of a price change; it can lag. Every price shows its source and date in the dashboard, and the
owner's manual price always wins (`price_manual`).

**Rules**
- A manual price is never overwritten (the source's figure is kept in `price_seen`, to show next to it).
- Sanity: a change of more than `PAID_PRICES_SANITY_X` (default 10x) in either direction, a zero against a non-zero
  price, or a non-positive figure is NOT applied: it waits in `price_pending` (log WARNING, chip in the dashboard)
  until the owner confirms or rejects it.
- Only USD providers are refreshed: the sources quote USD and no exchange rate is applied (a EUR provider keeps its
  typed prices and is flagged, `usd-only`).
- A model the source does not list keeps its stored price (never zero). The long-prompt tiers some providers have
  (OpenRouter `overrides`, e.g. Haiku above 100k tokens) are NOT applied: the base price is used, so a very long
  prompt is under-counted; the manual price can be set higher.
- The cache prices (read / write) come with the price when the source has them (OpenRouter `input_cache_read` /
  `input_cache_write`, LiteLLM `cache_read_input_token_cost` / `cache_creation_input_token_cost`, the 5 minute write).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional, Tuple

from . import http

log = logging.getLogger("brain-assist.paid_prices")

OPENROUTER_URL = "https://openrouter.ai/api/v1/models"
LITELLM_URL = "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
SOURCE_LABEL = {"openrouter": "openrouter", "litellm": "litellm-file", "manual": "manual", "confirmed": "confirmed"}
LOOP_TICK_S = 60.0           # the worker beats this often; it refreshes when `refresh_s` has passed
_state: Dict[str, Any] = {"task": None, "at": 0.0, "result": None}


def refresh_s() -> float:
    try:
        return max(600.0, float(os.getenv("PAID_PRICES_REFRESH_S", "") or 21600))
    except ValueError:
        return 21600.0


def sanity_x() -> float:
    try:
        return max(1.5, float(os.getenv("PAID_PRICES_SANITY_X", "") or 10))
    except ValueError:
        return 10.0


def enabled() -> bool:
    return (os.getenv("PAID_PRICES_AUTO", "on") or "on").strip().lower() not in ("0", "off", "false", "no")


def _mtok(v: Any) -> Optional[float]:
    """A per-token price (string or number) as per million tokens; None when absent or not a number."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return round(x * 1_000_000, 6) if x >= 0 else None


# ── sources ──────────────────────────────────────────────────────────────────

def parse_openrouter(body: Any) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for m in (body or {}).get("data") or [] if isinstance(body, dict) else []:
        pr = m.get("pricing") if isinstance(m, dict) else None
        mid = str((m or {}).get("id") or "")
        if not mid or not isinstance(pr, dict):
            continue
        i, o = _mtok(pr.get("prompt")), _mtok(pr.get("completion"))
        if i is None or o is None:
            continue
        row: Dict[str, Any] = {"input_per_mtok": i, "output_per_mtok": o}
        rd, wr = _mtok(pr.get("input_cache_read")), _mtok(pr.get("input_cache_write"))
        if rd is not None:
            row["cache_read_per_mtok"] = rd
        if wr is not None:
            row["cache_write_per_mtok"] = wr
        out[mid] = row
    return out


def parse_litellm(body: Any) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for key, m in (body or {}).items() if isinstance(body, dict) else []:
        if not isinstance(m, dict) or m.get("mode") not in (None, "chat", "responses"):
            continue
        i, o = _mtok(m.get("input_cost_per_token")), _mtok(m.get("output_cost_per_token"))
        if i is None or o is None:
            continue
        row: Dict[str, Any] = {"input_per_mtok": i, "output_per_mtok": o}
        rd, wr = _mtok(m.get("cache_read_input_token_cost")), _mtok(m.get("cache_creation_input_token_cost"))
        if rd is not None:
            row["cache_read_per_mtok"] = rd
        if wr is not None:
            row["cache_write_per_mtok"] = wr
        out[str(key)] = row
    return out


async def _get_json(url: str) -> Any:
    r = await http.client().get(url, timeout=60, follow_redirects=True)
    if r.status_code >= 300:
        raise RuntimeError(f"HTTP {r.status_code}")
    return r.json()


async def fetch_sources(kinds: set) -> Tuple[Dict[str, Dict[str, Dict[str, Any]]], Dict[str, str]]:
    """({source: {key: price}}, {source: error}) for the sources the given provider kinds need."""
    srcs: Dict[str, Dict[str, Dict[str, Any]]] = {}
    errs: Dict[str, str] = {}
    plan = []
    if "openrouter" in kinds:
        plan.append(("openrouter", os.getenv("PAID_PRICES_OPENROUTER_URL", "") or OPENROUTER_URL, parse_openrouter))
    if kinds & {"anthropic", "gemini", "openai", "mistral"}:
        plan.append(("litellm", os.getenv("PAID_PRICES_LITELLM_URL", "") or LITELLM_URL, parse_litellm))
    for name, url, parse in plan:
        try:
            srcs[name] = parse(await _get_json(url))
            if not srcs[name]:
                raise RuntimeError("empty catalogue")
        except Exception as e:  # noqa: BLE001 - a source down is a log line, never a crash
            errs[name] = f"{type(e).__name__}: {e}"[:160]
            log.warning("paid prices: source %s unavailable (%s)", name, errs[name])
    return srcs, errs


def lookup(kind: str, upstream: str, srcs: Dict[str, Dict[str, Dict[str, Any]]]) -> Optional[Tuple[Dict[str, Any], str]]:
    """(price, source) of a model in the source its provider kind uses, or None (not listed: keep the stored price)."""
    if kind == "openrouter":
        row = (srcs.get("openrouter") or {}).get(upstream)
        return (row, "openrouter") if row else None
    prefixes = {"anthropic": ("", "anthropic/"), "gemini": ("gemini/", ""), "openai": ("", "openai/"), "mistral": ("mistral/", "")}.get(kind)
    if prefixes is None:
        return None
    table = srcs.get("litellm") or {}
    for pre in prefixes:
        row = table.get(pre + upstream)
        if row:
            return row, "litellm"
    return None


# ── decision (pure) ──────────────────────────────────────────────────────────

def _absurd(old: float, new: float, x: float) -> bool:
    if new <= 0 < old:
        return True                              # a free price against a paid one: never believed unconfirmed
    if old <= 0 or new <= 0:
        return False
    r = new / old
    return r > x or r < 1.0 / x


def plan(cost: Dict[str, Any], found: Dict[str, Any], manual: bool, x: float) -> Dict[str, Any]:
    """What to do with a source's price: `{action: skip|apply|pending, cost, changed, reason}`.
    `cost` = the stored price dict; `found` = the source's (input/output/cache per Mtok)."""
    if manual:
        return {"action": "skip", "reason": "manual"}
    for k in ("input_per_mtok", "output_per_mtok"):
        if _absurd(float(cost.get(k) or 0), float(found[k]), x):
            return {"action": "pending", "reason": f"{k}: {cost.get(k)} -> {found[k]} (more than {x:g}x)"}
    new = {**cost, "input_per_mtok": found["input_per_mtok"], "output_per_mtok": found["output_per_mtok"]}
    for k in ("cache_read_per_mtok", "cache_write_per_mtok"):
        if k in found:
            new[k] = found[k]
        else:
            new.pop(k, None)
    return {"action": "apply", "cost": new, "changed": new != cost}


# ── apply ────────────────────────────────────────────────────────────────────

async def push_litellm(m: Dict[str, Any], cost: Dict[str, Any]) -> bool:
    """The new price to LiteLLM's deployment: a PATCH of the price keys only (LiteLLM merges `litellm_params`,
    so the key stays). NOT a delete + add: that resets LiteLLM's per-deployment budget window. Best effort."""
    from . import paid_models as pm
    lid = m.get("litellm_id")
    if not lid or not pm.litellm_admin()[1]:
        return False
    params = {"input_cost_per_token": float(cost["input_per_mtok"]) / 1e6,
              "output_cost_per_token": float(cost["output_per_mtok"]) / 1e6, **pm.litellm_cache_costs(cost)}
    try:
        r = await pm._admin_call("PATCH", f"/model/{lid}/update", json={"litellm_params": params})
        if r.status_code < 300:
            return True
        log.warning("paid prices: LiteLLM refused the new price of %s (HTTP %s)", m["id"], r.status_code)
    except Exception as e:  # noqa: BLE001
        log.warning("paid prices: LiteLLM price of %s not updated (%s)", m["id"], type(e).__name__)
    return False


async def apply_one(m: Dict[str, Any], prov: Dict[str, Any], srcs: Dict[str, Dict[str, Dict[str, Any]]],
                    now: float, x: float) -> str:
    """Refresh one model; the outcome: updated | unchanged | pending | manual | skipped | not_listed."""
    from . import paid_models as pm
    cost = json.loads(m["cost"]) if isinstance(m["cost"], str) else dict(m["cost"])
    if (cost.get("currency") or prov.get("currency") or "USD") != "USD" or prov.get("currency") != "USD":
        return "skipped"                          # no exchange rate: the typed prices stand
    hit = lookup(prov["kind"], m["upstream"], srcs)
    if hit is None:
        return "not_listed"
    found, source = hit
    seen = json.dumps({"price": found, "source": SOURCE_LABEL[source], "at": now})
    d = plan(cost, found, bool(m.get("price_manual")), x)
    if d["action"] == "skip":
        pm._q("UPDATE paid_models SET price_seen=? WHERE id=?", (seen, m["id"]))
        return "manual"
    if d["action"] == "pending":
        pend = json.dumps({"price": found, "source": SOURCE_LABEL[source], "at": now, "reason": d["reason"]})
        if pend != (m.get("price_pending") or ""):
            log.warning("paid prices: %s held back, needs confirmation: %s (source %s)", m["id"], d["reason"],
                        SOURCE_LABEL[source])
        pm._q("UPDATE paid_models SET price_pending=?, price_seen=? WHERE id=?", (pend, seen, m["id"]))
        return "pending"
    new = d["cost"]
    pm._q("UPDATE paid_models SET cost=?, price_source=?, price_updated=?, price_pending=NULL, price_seen=? "
          "WHERE id=?", (json.dumps(new), SOURCE_LABEL[source], now, seen, m["id"]))
    if d["changed"]:
        log.info("paid prices: %s %s/%s -> %s/%s per Mtok (%s)", m["id"], cost.get("input_per_mtok"),
                 cost.get("output_per_mtok"), new["input_per_mtok"], new["output_per_mtok"], SOURCE_LABEL[source])
        await push_litellm(m, new)
        return "updated"
    return "unchanged"


async def refresh(only: Optional[str] = None, trusted: bool = False) -> Dict[str, Any]:
    """One pass over the paid models (all, or the one `only`). Idempotent: safe from several processes.
    `trusted` = the owner just asked for this model's live price (back from a manual one): no sanity hold."""
    from . import paid_models as pm
    res: Dict[str, Any] = {"at": time.time(), "counts": {}, "errors": {}}
    if not os.path.exists(pm.store_path()):
        return res
    provs = {p["id"]: p for p in pm.providers()}
    rows = [m for m in pm.models() if m["provider_id"] in provs and (only is None or m["id"] == only)]
    if not rows:
        return res
    srcs, res["errors"] = await fetch_sources({provs[m["provider_id"]]["kind"] for m in rows})
    x = float("inf") if trusted else sanity_x()
    for m in rows:
        try:
            out = await apply_one(m, provs[m["provider_id"]], srcs, res["at"], x)
        except Exception:  # noqa: BLE001 - one model never stops the others
            log.exception("paid prices: %s not refreshed", m["id"])
            out = "error"
        res["counts"][out] = res["counts"].get(out, 0) + 1
    _state["at"], _state["result"] = res["at"], res
    log.info("paid prices refreshed: %s%s", res["counts"], f" errors={res['errors']}" if res["errors"] else "")
    return res


def confirm_pending(m: Dict[str, Any], accept: bool) -> Optional[Dict[str, Any]]:
    """The owner's answer to a held-back change: the new price (accept) or the old one stays (reject).
    Returns the new cost when accepted (the caller pushes it to LiteLLM), else None."""
    from . import paid_models as pm
    pend = json.loads(m["price_pending"]) if m.get("price_pending") else None
    if not pend:
        return None
    if not accept:
        pm._q("UPDATE paid_models SET price_pending=NULL, price_updated=? WHERE id=?", (time.time(), m["id"]))
        return None
    cost = json.loads(m["cost"])
    new = {**cost, **{k: v for k, v in pend["price"].items()}}
    pm._q("UPDATE paid_models SET cost=?, price_source=?, price_updated=?, price_pending=NULL WHERE id=?",
          (json.dumps(new), pend.get("source") or "confirmed", time.time(), m["id"]))
    return new


def public(m: Dict[str, Any]) -> Dict[str, Any]:
    """What the dashboard shows of a price: where it comes from, when, and what waits."""
    def load(v: Any) -> Any:
        try:
            return json.loads(v) if v else None
        except ValueError:
            return None
    pend, seen = load(m.get("price_pending")), load(m.get("price_seen"))
    return {"source": "manual" if m.get("price_manual") else (m.get("price_source") or None),
            "manual": bool(m.get("price_manual")), "updated": m.get("price_updated"),
            "pending": ({"price": pend.get("price"), "source": pend.get("source"), "reason": pend.get("reason")}
                        if pend else None),
            "seen": ({"price": seen.get("price"), "source": seen.get("source"), "at": seen.get("at")}
                     if seen and m.get("price_manual") else None)}


# ── worker ───────────────────────────────────────────────────────────────────

async def _loop() -> None:
    """Beats every minute (the supervisor's stale check) and refreshes once `refresh_s()` has passed."""
    from . import workers
    await asyncio.sleep(45)                       # the models page and LiteLLM come first
    while True:
        workers.beat("paid_prices")
        try:
            if enabled() and time.time() - float(_state["at"]) >= refresh_s():
                await refresh()
                _state["at"] = time.time()        # also after a failed pass: the next try in refresh_s
        except Exception:  # noqa: BLE001
            _state["at"] = time.time()
            log.exception("paid prices refresh failed")
        await asyncio.sleep(LOOP_TICK_S)


def start() -> None:
    t = _state.get("task")
    if t is None or t.done():
        from . import workers
        _state["task"] = workers.supervise("paid_prices", _loop, stale_after=LOOP_TICK_S * 3 + 600, critical=False)
