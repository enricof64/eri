# SPDX-License-Identifier: MPL-2.0
"""The memory category list of one install: ONE setting, read everywhere.

Until now the list `personal|finance|health|homelab|work|travel|coding` was
written out in eight places (the ingest auto-tagger prompt, the MCP guide, the
assistant's extraction prompt and tool schema, the CLI window, the API's
conventions text and the dashboard's form). Two of the seven words describe one
person's life, not a household's.

`ERI_CATEGORIES` is a comma-separated list of lowercase words. Unset (or empty,
or nothing valid in it) = the five generic buckets below. Every reader resolves
it the same way, so a fork or an install with its own taxonomy sets the variable
once, in its own environment, and the prompts, the validation and the
dashboard's form follow.

A category is a *bucket*, not a constraint on what is stored: memories written
before the list changed, or by another client, keep their category. Display and
filtering must therefore derive their chips from the data (the dashboard does) and
treat the configured list only as «what the writer is offered».

Services that do not ship `brain_core` (eri-brain-ingest, eri-brain-mcp) carry a
copy of `parse()` with the same rules; `tests/test_categories_parity.py` keeps the
copies identical.
"""
from __future__ import annotations

import os
import re
from typing import List, Mapping, Optional

#: five generic buckets; free-form tags carry everything finer.
DEFAULT_CATEGORIES = ("personal", "work", "health", "finance", "travel")

ENV = "ERI_CATEGORIES"
_WORD = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
MAX_CATEGORIES = 24
#: the bucket used when a writer names one that is not in the list.
FALLBACK = "personal"


def parse(raw: Optional[str]) -> List[str]:
    """`"a, B ,a,c"` -> `["a", "b", "c"]`: lowercase, deduplicated, in order; invalid words dropped."""
    out: List[str] = []
    for part in (raw or "").replace(";", ",").split(","):
        w = part.strip().lower()
        if w and _WORD.match(w) and w not in out:
            out.append(w)
        if len(out) >= MAX_CATEGORIES:
            break
    return out


def categories(env: Optional[Mapping[str, str]] = None) -> List[str]:
    """The configured list, or the default one."""
    e = os.environ if env is None else env
    return parse(e.get(ENV)) or list(DEFAULT_CATEGORIES)


def fallback(env: Optional[Mapping[str, str]] = None) -> str:
    """Where an unknown category lands: `personal` when listed, else the first configured one."""
    cats = categories(env)
    return FALLBACK if FALLBACK in cats else cats[0]


def is_configured(env: Optional[Mapping[str, str]] = None) -> bool:
    e = os.environ if env is None else env
    return bool(parse(e.get(ENV)))


def pipe(env: Optional[Mapping[str, str]] = None) -> str:
    """`personal|work|...` for prompts and docstrings."""
    return "|".join(categories(env))


def normalize(value: Optional[str], env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """A configured category, lowercased, or None when `value` is empty or not in the list."""
    v = (value or "").strip().lower()
    return v if v and v in categories(env) else None


def pattern(env: Optional[Mapping[str, str]] = None) -> str:
    """A regex for pydantic `pattern=` (evaluated at import: the list is fixed per process)."""
    return "^(" + "|".join(re.escape(c) for c in categories(env)) + ")$"
