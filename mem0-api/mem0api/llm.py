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
    # The model comes from the BATCH ROLE (brain_core.model_roles: BATCH_MODEL, else FAST_MODEL, else the generic
    # LLM_MODEL), never from a name written here. An explicit panel choice outranks it.
    model = model or cfg.get("model") or batch_role().name
    return base, key, model


def job_choice(job: str):
    """The model and thinking the owner chose for a background job (Settings > Models > Background jobs, SPEC 840):
    `.model` is '' while nothing was chosen, and then the job keeps its own model and parameters. Apply it with
    `choice.body(request_body)`. Cached ~60 s; any failure is «nothing chosen»."""
    from brain_core import job_models
    return job_models.fetch(job)


def assert_private_ok(model: str, choice=None) -> None:
    """Privacy policy (SPEC 826.7) for jobs that read personal text: raises PermissionError (ModelNotAllowed) with the fix
    when `model` is not local and PRIVATE_DATA_MODELS is not allow_cloud."""
    if choice is not None and choice.model and choice.model == model:
        return                      # brain-assist validated the owner's choice against the same policy when it was saved
    from brain_core import instance as _inst, model_roles as _mr
    _mr.assert_model_allowed("batch", "private", _inst.resolve({}, os.environ), os.environ, model=model)


def batch_role():
    """The resolved BATCH role of this service (name, thinking, local). A name-less role returns an empty name and logs
    why, so the failure is loud and actionable instead of a request to a model called ''."""
    from brain_core import instance as _inst, model_roles as _mr
    try:
        return _mr.resolve_role("batch", _inst.resolve({}, os.environ), os.environ)
    except _mr.RoleNotConfigured as e:
        import logging
        logging.getLogger("mem0api.llm").error("%s", e)
        return _mr.RoleModel("batch", "", "off", True, "unset")

def _extract_json(s: str) -> dict:
    if not s: return {}
    i, j = s.find("{"), s.rfind("}")
    if i < 0 or j <= i: return {}
    try: return json.loads(s[i:j+1])
    except Exception: return {}
