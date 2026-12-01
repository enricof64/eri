# SPDX-License-Identifier: AGPL-3.0-only
"""LLM endpoint configuration and JSON extraction from model output."""

import json
import os
from .identity import registry

# ── Semantic knowledge graph (LLM entities + relations → Kuzu + snapshot) ─────
# The old /v1/graph/ builds a noisy regex co-occurrence graph live on every
# request. This replaces it with real, typed entity+relation extraction (LLM),
# cached per-memory in Postgres so rebuilds are cheap, mirrored into Kuzu, and
# served to the dashboard as a precomputed snapshot (no live recompute).

def llm_conf(purpose: str = "") -> tuple:
    """(base_url, api_key, model) of the generative model — registry, then environment.

    They used to be three constants read at import. Resolving them at every call is what
    makes the model configurable from the panel without restarting the container:
    `registry()` already has a 60-second cache, so the cost is a dictionary
    read and the maximum delay between saving and taking effect is one
    minute.

    `purpose` selects a specialized model ('distill', 'autotag') when
    configured, falling back to the general one: it serves to send the volume work to a
    cheaper model without changing the rest.

    The environment fallback is not transitional: an installation that prefers
    to keep everything in `.env` must never open the panel.
    """
    cfg = (registry().get("shared") or {}).get("llm") or {}
    base = (cfg.get("base_url") or os.getenv("LLM_BASE_URL", "")).rstrip("/")
    key = cfg.get("api_key") or os.getenv("LLM_API_KEY") or "dummy"
    model = ""
    if purpose:
        model = cfg.get(f"{purpose}_model") or os.getenv(f"{purpose.upper()}_MODEL", "")
    model = model or cfg.get("model") or os.getenv("LLM_MODEL", "")
    return base, key, model

def _extract_json(s: str) -> dict:
    if not s: return {}
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i: return {}
    try: return json.loads(s[i:j+1])
    except Exception: return {}
