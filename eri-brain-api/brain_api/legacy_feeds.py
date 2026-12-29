# SPDX-License-Identifier: MPL-2.0
"""The legacy core feeds for finance (Wealthfolio) and health (Open-Wearables).

Net worth and wearable scores are data of the finance and health add-ons, reached through
brain-assist. Older installations also read them through this API (`/v1/finance/overview`,
`/v1/health/wearables` and the finance layer of `/v1/ask`), and brain-assist's Finance and Health
screens, the briefing's sleep line and `ask_brain` still call those routes. They are therefore kept,
behind one switch, until each consumer reads the add-on instead.

    ERI_LEGACY_FEEDS = auto | on | off      (default auto)

  auto  a feed is served only if the old environment variables of THAT feed are set in this
        process (finance: WEALTHFOLIO_URL, WEALTHFOLIO_PASSWORD, WEALTHFOLIO_PASSWORD_FILE;
        health: WEARABLES_URL, WEARABLES_TOKEN). Nothing is derived from a user name any more.
  on    both feeds are served (an installation that configured the connector in the registry
        and set no variable).
  off   neither is served.

`FINANCE_WEALTHFOLIO_ENABLED=0` (the same switch as the finance service) turns the finance feed off whatever the mode says:
the wrapper source is switched off, so no route and no layer of this process calls it. The finance layer of `/v1/ask` then
reads ERI Finance (brain-assist's `/v1/internal/finance/brief`) and nothing else.

A feed that is off answers 404 `feeds.legacy_off` (brain-assist already maps 404 to "not configured"),
builds no upstream client, and the finance layer of `/v1/ask` comes back empty. Location is not
affected: it is the generic `where_am_i` feed.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional

from fastapi import HTTPException

SWITCH = "ERI_LEGACY_FEEDS"
SIGNALS = {
    "finance": ("WEALTHFOLIO_URL", "WEALTHFOLIO_PASSWORD", "WEALTHFOLIO_PASSWORD_FILE"),
    "health": ("WEARABLES_URL", "WEARABLES_TOKEN"),
}


def mode(environ: Optional[Mapping[str, str]] = None) -> str:
    env = os.environ if environ is None else environ
    v = (env.get(SWITCH) or "auto").strip().lower()
    if v in ("1", "true", "yes"):
        return "on"
    if v in ("0", "false", "no"):
        return "off"
    return v if v in ("auto", "on", "off") else "auto"


def enabled(kind: str, environ: Optional[Mapping[str, str]] = None) -> bool:
    """Is the legacy `kind` feed ("finance" | "health") served by this process?"""
    env = os.environ if environ is None else environ
    if kind == "finance" and (env.get("FINANCE_WEALTHFOLIO_ENABLED") or "").strip().lower() in ("0", "false", "no", "off"):
        return False
    m = mode(env)
    if m != "auto":
        return m == "on"
    return any((env.get(name) or "").strip() for name in SIGNALS[kind])


def require(kind: str) -> None:
    """First line of every legacy route: 404 before anything is read or called."""
    if not enabled(kind):
        raise HTTPException(
            404, f"the {kind} feed is not served by the core API: use the {kind} add-on "
                 f"(or set {SWITCH}=on, see docs/operate/legacy-core-feeds.md)",
            headers={"X-Error-Code": "feeds.legacy_off"})
