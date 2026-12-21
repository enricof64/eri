# SPDX-License-Identifier: MPL-2.0
"""SUPERSEDE: a new fact that contradicts an old one RETIRES the old one, it never deletes it (product rule, 21/12).

The row is stamped exactly the way `memories._supersede_by_fact_key` stamps its losers, so history, beliefs and the
fact-key tools read it unchanged: `tags += "superseded"`, `superseded_by` (the new row), `superseded_at` (today), plus
`superseded_rule: "extract"` to tell it from a fact-key retirement. Search and `ask` already hide that tag.

The same provenance shield as the fact-key rule applies: a document-derived new row may NOT retire a row the person stated
or confirmed (the two then sit side by side and the review queue shows the conflict)."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from . import memory_sql

log = logging.getLogger("brain_api.supersede")
RULE = "extract"


def _payload(item: Dict[str, Any]) -> Dict[str, Any]:
    return dict(item.get("metadata") or {}, created_at=item.get("created_at"))


def _default_shield(items, retire) -> set:
    from .memories import _shielded            # the one definition of the rule; imported late (memories imports the app)
    return _shielded(items, retire)


def retire(old_id: str, new_id: str, shield: Optional[Callable[..., set]] = None) -> str:
    """Stamp `old_id` as superseded by `new_id`. Returns "retired", "shielded", "already" or "gone"; never raises for a
    missing row (the old one may have been deleted by the person in the meantime)."""
    old, new = memory_sql.get(old_id), memory_sql.get(new_id)
    if not old or not new:
        return "gone"
    tags = list((old.get("metadata") or {}).get("tags") or [])
    if "superseded" in tags:
        return "already"
    if str(old_id) in (shield or _default_shield)([(str(old_id), _payload(old)), (str(new_id), _payload(new))], [(str(old_id), str(new_id))]):
        log.info("supersede: refused, the old value was stated or confirmed by the person and the new one came from a document")
        return "shielded"
    memory_sql.update(old_id, metadata={"tags": tags + ["superseded"], "superseded_by": str(new_id), "superseded_rule": RULE,
                                        "superseded_at": datetime.now(timezone.utc).date().isoformat()})
    return "retired"
