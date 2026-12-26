# SPDX-License-Identifier: MPL-2.0
"""What the sync engine checks again before it sends a triage reply (SPEC §1002.4, §1002.6).

The stored comment is only a copy of what the model's choice produced. Before anything goes to the forge the body is
REBUILT from the row's template id and parameters, compared with the stored comment, the summary is filtered again, the
mode is read again, and the token is a fresh one for the single repository with ``issues: write``. Any difference is a
final failure: nothing is sent."""
from __future__ import annotations

from typing import Any, Dict, Mapping, Optional

from . import config, sanitize, templates


def is_triage_row(row: Mapping[str, Any]) -> bool:
    return row.get("op") == "create_comment" and (row.get("fields") or {}).get("origin") == "triage"


def check(row: Mapping[str, Any], tr: Mapping[str, Any], repo_slug: str) -> Optional[str]:
    """None when the row may be sent, else a failure code. `(code, final)` is decided by :func:`is_final`."""
    f: Dict[str, Any] = dict(row.get("fields") or {})
    meta = tr.get("meta") or {}
    mode = config.mode_for(meta)
    if mode == "off":
        return "triage_off"
    if mode == "draft" and not f.get("published_by"):
        return "triage_draft"             # a held reply becomes pending only when a person publishes it
    c = row.get("comment") or {}
    params = dict(f.get("params") or {})
    body = templates.render(str(f.get("template") or ""), str(f.get("lang") or "en"), params)
    if body is None or body != c.get("body"):
        return "triage_mismatch"
    summary = str(params.get("summary") or "")
    if sanitize.clean_summary(summary, repo_slug=repo_slug, docs_hosts=config.docs_hosts()) is None:
        return "triage_filter"
    if str(c.get("author") or "") != "agent:eri":
        return "triage_author"
    return None


#: codes that retry later (the switch may come back); everything else fails for good
_RETRY = {"triage_off", "triage_draft"}


def is_final(code: str) -> bool:
    return code not in _RETRY
