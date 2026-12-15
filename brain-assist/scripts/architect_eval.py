#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Eval of ERI Architect's drafting on a real model (SPEC §814.6).

For each realistic «create this agent» request the model gets the Architect's own instructions and the blueprint
schema and must answer ONE JSON object (the arguments of `agent_create`). The result is checked with the real
`architect.check_draft` (schema, routing, deny-list, secrets). Reports valid / total; nothing is written anywhere.

    LITELLM_KEY=... LITELLM_BASE=http://litellm.example:8083/v1 EVAL_MODEL=local python3 scripts/architect_eval.py

Run only when the server is idle (load < 20, no other eval). The key is read from the environment and never printed.
"""
import asyncio
import json
import os
import re
import sys
import tempfile
import urllib.request

here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(here), os.path.join(os.path.dirname(os.path.dirname(here)), "packages")]
tmp = tempfile.mkdtemp(prefix="architect-eval-")
os.environ.update({"AGENTS_STORE": tmp + "/agents.sqlite", "MCP_STORE": tmp + "/mcp.sqlite", "BUILDER_STORE": tmp + "/b.sqlite",
                   "ERI_BRAIN_API_URL": "http://127.0.0.1:9", "ARCHITECT_ENABLED": "1", "MCP_OWNERS": "alice",
                   "INSTANCE_SETTINGS_SYNC": "0"})

import assist.tools  # noqa: E402,F401  (first: the tools package imports the architect module)
from assist import architect as A  # noqa: E402
from assist.agents import service as svc  # noqa: E402
from assist.auth import Principal  # noqa: E402
from assist.tools import CANONICAL  # noqa: E402

P = Principal(user_id="alice", scopes=("alice",), token_name="web:alice", declared_scope="alice", identity_source="oidc")
TOOLS = sorted(set(CANONICAL) - set(A.TOOL_NAMES))
svc.known_tools = lambda p: set(TOOLS)            # the real catalogue needs the live registry; names are the same

REQUESTS = [
    "An agent that tracks my recipes and plans weekly meals.",
    "A reading-list agent: saves books I want to read and reminds me of them.",
    "An agent that prepares my morning briefing from calendar and tasks, nothing else.",
    "A travel planner that searches the web and keeps trip notes in my brain.",
    "An agent that explains my paperless documents and answers questions about them, read only.",
    "A fitness log agent: I tell it workouts, it stores them and shows weekly totals.",
    "A language tutor for French that quizzes me and remembers my mistakes.",
    "An agent that watches my tasks and suggests what to do today. It must not create or delete tasks.",
    "A gift ideas agent: remembers what people like and suggests presents, no web access.",
    "A research assistant for cooking science that only reads the web and cites sources.",
]
SYSTEM = ("You design an agent for ERI. Answer with ONE JSON object and nothing else: the arguments of agent_create: "
          "name (<=60 chars), summary (one line: what it is for AND what not, <=200), description, keywords (3 to 8 short "
          "routing words), instructions (>=200 chars: method, data, limits), tools (explicit list taken ONLY from the list "
          "below, smallest that works), starters (2 to 4 example questions). Never use dangerous tools. No secrets.\n"
          "Allowed tool names: " + ", ".join(TOOLS))


def ask(req: str) -> str:
    if os.environ.get("EVAL_DRY"):          # wiring check without a model
        return json.dumps({"name": req[:20], "summary": "Does the thing. Not for other things.", "keywords": ["alpha", "beta", "gamma"], "instructions": "Method. " * 30, "tools": TOOLS[:2], "starters": ["q?"]})
    body = json.dumps({"model": os.environ.get("EVAL_MODEL", "local"), "temperature": 0.2, "max_tokens": 2500,
                       "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": req}]}).encode()
    r = urllib.request.Request(os.environ.get("LITELLM_BASE", "http://litellm:8083/v1") + "/chat/completions", body,
                               {"Content-Type": "application/json", "Authorization": "Bearer " + os.environ["LITELLM_KEY"]})
    with urllib.request.urlopen(r, timeout=300) as f:
        return json.load(f)["choices"][0]["message"].get("content") or ""


def main() -> int:
    ok = 0
    for i, req in enumerate(REQUESTS, 1):
        try:
            txt = ask(req)
            m = re.search(r"\{.*\}", txt, re.S)
            fields = json.loads(m.group(0)) if m else {}
            chk = A.check_draft(P, {k: v for k, v in fields.items() if k in A.DRAFT_FIELDS})
            good = chk["ok"]
            note = "; ".join(chk["errors"])[:160]
        except Exception as e:  # noqa: BLE001
            good, note = False, type(e).__name__
        ok += bool(good)
        print(f"{i:2d} {'OK  ' if good else 'FAIL'} {req[:60]}  {note}")
    print(f"valid {ok}/{len(REQUESTS)}")
    return 0 if ok >= len(REQUESTS) - 2 else 1


if __name__ == "__main__":
    sys.exit(main())
