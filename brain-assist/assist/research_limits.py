# SPDX-License-Identifier: AGPL-3.0-only
"""Limits of one web research (SPEC §29/§76, v2 2026-10-25): presets + env overrides."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, fields
from typing import Mapping, Optional

log = logging.getLogger("brain-assist.research")


@dataclass(frozen=True)
class Limits:
    rounds: int              # search rounds (1 = plan only, then gap-driven re-plans)
    queries_per_round: int   # new queries accepted per round
    max_queries: int         # total queries of the research
    max_sources: int         # sources kept (read or snippet-only)
    read_per_query: int      # pages actually read per query, at most
    try_per_query: int       # candidates tried per query to get them
    page_chars: int          # characters kept per page (relevant sections, not truncation)
    search_results: int      # results asked of the search engine per query
    per_domain: int          # sources kept from the same registrable domain
    min_read: int            # below this, a wider round (forums, news) is tried
    extract: bool            # cheap-model notes per long page
    extract_min_chars: int   # pages shorter than this go to the report as they are
    note_chars: int          # characters per page in the report's evidence
    budget_s: float          # wall-clock budget of the whole research
    report_chars: int        # length cap of the report


PRESETS = {
    "standard": Limits(
        rounds=2,
        queries_per_round=3,
        max_queries=8,
        max_sources=8,
        read_per_query=2,
        try_per_query=4,
        page_chars=4000,
        search_results=8,
        per_domain=3,
        min_read=2,
        extract=False,
        extract_min_chars=2500,
        note_chars=4000,
        budget_s=600,
        report_chars=3000,
    ),
    "deep": Limits(
        rounds=3,
        queries_per_round=8,
        max_queries=24,
        max_sources=30,
        read_per_query=4,
        try_per_query=8,
        page_chars=12000,
        search_results=20,
        per_domain=2,
        min_read=2,
        extract=True,
        extract_min_chars=2500,
        note_chars=1200,
        budget_s=1200,
        report_chars=6000,
    ),
}

CLAMP = {
    "rounds": (1, 6),
    "queries_per_round": (1, 20),
    "max_queries": (1, 60),
    "max_sources": (1, 60),
    "read_per_query": (1, 10),
    "try_per_query": (1, 20),
    "page_chars": (1000, 50000),
    "search_results": (1, 50),
    "per_domain": (1, 10),
    "min_read": (0, 20),
    "extract_min_chars": (0, 50000),
    "note_chars": (200, 50000),
    "budget_s": (60, 3600),
    "report_chars": (1000, 20000),
}


def limits(env: Optional[Mapping[str, str]] = None) -> Limits:
    """Load research limits from environment variables, with presets and clamping.

    Args:
        env: Environment mapping (defaults to os.environ).

    Returns:
        Limits object with values from env, or presets with clamping applied.
    """
    if env is None:
        env = os.environ

    # Get preset name from RESEARCH_PRESET
    preset_name = env.get("RESEARCH_PRESET", "deep").strip().lower()
    if preset_name not in PRESETS:
        log.warning("research limits unknown_preset=%s", preset_name[:20])
        preset_name = "deep"

    base = PRESETS[preset_name]
    overrides = {}

    # Process environment overrides for each field
    for field_obj in fields(Limits):
        field_name = field_obj.name
        env_var = f"RESEARCH_{field_name.upper()}"
        env_value = env.get(env_var, "").strip()

        if not env_value:
            # No override, use preset value
            continue

        # Parse the value based on field type (with __future__ annotations, type is string)
        type_str = field_obj.type
        if type_str == "bool":
            # Parse boolean
            if env_value.lower() in ("0", "false", "no", "off"):
                overrides[field_name] = False
            elif env_value.lower() in ("1", "true", "yes", "on"):
                overrides[field_name] = True
            else:
                log.warning("research limits invalid %s", env_var)
                continue
        elif type_str == "int":
            # Parse integer
            try:
                value = int(env_value)
                overrides[field_name] = value
            except ValueError:
                log.warning("research limits invalid %s", env_var)
                continue
        elif type_str == "float":
            # Parse float
            try:
                value = float(env_value)
                overrides[field_name] = value
            except ValueError:
                log.warning("research limits invalid %s", env_var)
                continue

    # Apply overrides
    result_dict = {
        field.name: overrides.get(field.name, getattr(base, field.name))
        for field in fields(Limits)
    }

    # Clamp values
    for field_name, (lo, hi) in CLAMP.items():
        value = result_dict[field_name]
        if isinstance(value, (int, float)):
            result_dict[field_name] = max(lo, min(hi, value))

    # Ensure try_per_query >= read_per_query
    if result_dict["try_per_query"] < result_dict["read_per_query"]:
        result_dict["try_per_query"] = result_dict["read_per_query"]

    return Limits(**result_dict)


def extract_model(env: Optional[Mapping[str, str]] = None) -> str:
    """Get the model for cheap extraction of long pages.

    Args:
        env: Environment mapping (defaults to os.environ).

    Returns:
        Model name from RESEARCH_EXTRACT_MODEL, or settings().model_default.
    """
    if env is None:
        env = os.environ

    env_value = env.get("RESEARCH_EXTRACT_MODEL", "").strip()
    if env_value:
        return env_value

    # Lazy import to avoid circular imports
    from .config import settings
    return settings().model_default

