# SPDX-License-Identifier: MPL-2.0
"""Server-side tools (SPEC 1.5) and registry.

The registry, `ServerTool` and `ToolContext` live in `assist/tool_core.py` (a leaf module, so tool modules do not close
an import cycle through this package); they are re-exported here, so `from assist.tools import ServerTool` keeps
working. This file only adds `enabled()` and imports every tool module, for the side effect of registering its tools.
"""
from __future__ import annotations

import os
import time

from typing import Any, Dict, List, Optional, Tuple

from ..auth import Principal
from .. import instance as _inst
from ..tool_core import *  # noqa: F401,F403
from ..tool_core import _REPORT  # noqa: F401
from ..tool_core import REGISTRY, ServerTool, register, schemas, clip, MAX_RESULT_CHARS  # noqa: F401


# N17: the last good answer of a live availability check, so a hiccup of eri-brain-api / Home Assistant does not rewrite the
# tool block of the prompt (a full cache miss, 5-14k tokens) for the one turn it lasts
LAST_GOOD_TTL_S = float(os.getenv("TOOLS_LAST_GOOD_TTL_S", "900") or 900)
_LAST_GOOD: Dict[Tuple[str, str], Tuple[float, Any]] = {}


async def enabled(names: List[str], principal: Optional[Principal]) -> List[str]:
    """Removes the tools of a feature not linked in this installation
    or for this profile (no SearXNG, no Home Assistant): they are not offered.
    Each feature is checked once per call; the set stays
    fixed per profile, so the prompt prefix stays in cache."""
    from ..config import settings
    from .. import websearch
    s = settings()
    checks: Dict[str, bool] = {}

    async def _on(feature: str) -> bool:
        if feature not in checks:
            if feature == "web":
                checks[feature] = websearch.configured(s)
            elif feature == "research":
                checks[feature] = bool(websearch.configured(s) or s.firecrawl_active())
            elif feature == "weather":
                checks[feature] = bool(s.weather_enabled)
            elif feature == "kiwix":
                checks[feature] = bool(s.kiwix_url)
            elif feature == "wiki":
                checks[feature] = str(_inst.getenv("WIKI_ENABLED", "")).strip().lower() in ("1", "true", "yes", "on")
            elif feature == "projects":
                from .project_tools import available as _projects_available      # spaces on (SPEC 1008)
                checks[feature] = _projects_available()
            elif feature == "booking":
                from ..booking import settings as booking_settings      # the operator published a booking address (SPEC 952)
                checks[feature] = bool(booking_settings.public_base_url())
            elif feature == "valhalla":
                checks[feature] = bool(s.valhalla_url)
            elif feature == "python":
                from .python_tool import available
                checks[feature] = available()
            elif feature == "code_mode":
                from .code_mode import available as _cm_available
                checks[feature] = _cm_available(principal)
            elif feature == "image_gen":
                from .image_gen import available
                checks[feature] = available()
            elif feature == "home":
                from .home import available_checked
                got = await available_checked(principal)
                key = principal.user_id if principal is not None else ""
                now = time.monotonic()
                if got is None:
                    # N17: the registry did not answer: keep the last answer that did (for LAST_GOOD_TTL_S) instead of
                    # dropping every `home_*` tool, which changes the prompt prefix and costs a full prefill
                    old = _LAST_GOOD.get(("home", key))
                    got = old[1] if old and now - old[0] < LAST_GOOD_TTL_S else False
                else:
                    _LAST_GOOD[("home", key)] = (now, got)
                checks[feature] = got
            else:
                checks[feature] = True
        return checks[feature]

    out: List[str] = []
    for n in names:
        t = REGISTRY.get(n)
        if t is None or not t.feature or await _on(t.feature):
            out.append(n)
    return out


# Import for side effect: each module registers its own tools.
from . import brain_tools, web, home, camera, weather, background, mail, location, ops, files, wa_contact  # noqa: E402,F401
from . import ops_azione  # noqa: E402,F401  (dopo ops: ne usa i controlli)
from . import agenda  # noqa: E402,F401  (ERI Agenda, SPEC §35)
from . import booking  # noqa: E402,F401  (ERI Booking, SPEC 952)
from . import places  # noqa: E402,F401  (nearby_places, SPEC §40)
from . import terapia  # noqa: E402,F401  (ERI Health: therapy reminders, outside CANONICAL)
from ..channels import secretary_tools  # noqa: E402,F401  (secretary tools, outside CANONICAL)
from ..artifacts import tool as _artifact_tool  # noqa: E402,F401  (SPEC §18, chat clients only)
from .. import ask_user as _ask_user  # noqa: E402,F401  (SPEC §22, chat clients only)
from .. import timers as _timers  # noqa: E402,F401  (SPEC §33, chat clients and WhatsApp)
from ..skills import tool as _skills_tool  # noqa: E402,F401  (load_skill, SPEC §42)
from ..skills import learn_tool as _learn_tool  # noqa: E402,F401  (save_skill, SPEC §159)
from .. import openui as _openui  # noqa: E402,F401  (mostra_ui, #354, OPENUI_ENABLED)
from ..tickets import tools as _ticket_tools  # noqa: E402,F401  (work spaces only, SPEC §59)
from . import github as _github_tools  # noqa: E402,F401  (who connected GitHub, SPEC §89.6)
from . import code_arch  # noqa: E402,F401  (ticket #10: architettura del codice)
from . import code_diagram  # noqa: E402,F401  (SPEC §181.17: diagrammi Archify su richiesta)
from . import kiwix  # noqa: E402,F401  (offline knowledge, Kiwix)
from . import valhalla  # noqa: E402,F401  (offline routing, Valhalla)
from . import github_repo  # noqa: E402,F401  (repository reads, SPEC §110)
from . import extract_tool  # noqa: E402,F401  (estrai_da_documenti, SPEC §120)
from ..agents import consult as _consult  # noqa: E402,F401  (consult_agent, SPEC §117)
from . import code_task  # noqa: E402,F401  (ERI Code from the chat, SPEC §144)
from ..browser import tools as _browser_tools  # noqa: E402,F401  (ERI's browser, agents only, SPEC §157)
from ..browser import credentials as _browser_credentials  # noqa: E402,F401  (SPEC §228, behind CREDENTIAL_HANDOFF)
from . import python_tool  # noqa: E402,F401  (python, SPEC §158)
from . import ephemeral_confirm  # noqa: E402,F401  (confirm_action, temporary chat, SPEC §713.7)
from . import image_gen  # noqa: E402,F401  (generate_image, SPEC §711)
from . import doc_read  # noqa: E402,F401  (leggi_documento, SPEC §163)
from . import server_files  # noqa: E402,F401  (find/read files in the server folders without a project link)
from . import wiki as _wiki_tools  # noqa: E402,F401  (the native wiki, SPEC §806; the `wiki` pack, outside CANONICAL)
from . import packs as _packs  # noqa: E402,F401  (load_tools/use_tool, SPEC §180; outside CANONICAL)
from . import project_tools as _project_tools  # noqa: E402,F401  (project_*: create, faces, file this chat, link; the `projects` pack, SPEC 1008)
from . import code_mode  # noqa: E402,F401  (run_code, SPEC §997: off by default, only in the `code_mode` pack)

# SPEC §114: `artifact`'s ability line, set here rather than in artifacts/tool.py
# (kept unchanged by this change); it belongs there on its next edit.
if "artifact" in REGISTRY and not REGISTRY["artifact"].ability:
    REGISTRY["artifact"].ability = "documents in the side panel"
from . import architect as _architect_tools  # noqa: E402,F401  (ERI Architect, SPEC §811; owner only, outside CANONICAL)
from . import agent_notes  # noqa: E402,F401  (agent_notes_rewrite, SPEC §422: offered only by `offer()`)
from . import secret_card_tool as _secret_card_tool  # noqa: E402,F401  (flag SECRET_CARD)
from .. import finance as _finance  # noqa: E402  (the area's public API; Settings chat only, SPEC §937)
_finance.register_setup_tools()
from . import history_tools as _history_tools  # noqa: E402  (a leaf module, SPEC §851)
for _name, _desc, _params, _fn in _history_tools.SPECS:
    register(ServerTool(_name, _desc, _params, getattr(_history_tools, _fn), source="history", idempotency="natural",
                        timeout_s=10, read_only=True))
