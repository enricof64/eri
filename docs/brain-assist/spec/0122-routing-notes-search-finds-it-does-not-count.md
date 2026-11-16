## 122. Routing notes: search finds, it does not count (2026-10-29, branch `feat/brain-routing-hints`)

Semantic search returns the most relevant items, never all of them, and the model used to answer «how many
appointments in November» or «how much did I spend on fuel» by counting or adding up `ask_brain` hits. Four
tool notes (`ServerTool.hint`, «Tool notes» of the system prompt, SPEC §114: present only when the tool is
offered, constant per configuration) send each kind of question to the tool that can answer it. Code:
`brain-assist/assist/tools/brain_tools.py`, `brain-assist/assist/agents/consult.py`.

| Tool | Note |
|---|---|
| `ask_brain` | (unchanged first sentence) + «ask_brain finds by relevance: it cannot count, total or list everything. Never derive a count or a total from its hits; if that is all you have, say the result is partial.» |
| `calendar_list` | «Events in a period («how many appointments in November», «what do I have next week»): calendar_list on that range, not ask_brain.» |
| `contact_info` | «A person's phone, email, birthday or relations: contact_info first, ask_brain only for what the address book lacks.» |
| `consult_agent` (§117) | «Money (spending, totals, balances, budgets, «how much did I spend on X in Y»): consult the finance agent of the list with consult_agent; never total or count from ask_brain hits.» |

No finance tool is added to ERI: money questions go to the Finance agent through `consult_agent`, which is only
offered when the person has agents, so the money note appears only then. Document counts and lists are routed
by the note of `elenca_documenti` / `conta_documenti` (§118) and `/v1/ask` adds its own partial notice (§121).
The notes add about 120 tokens, stable: the prompt cache holds. Goldens change by these sentences only.

Tests: `brain-assist/tests/test_routing_hints.py` (each note present only when its tool is offered). The
plan's acceptance — 10 real-shaped questions (2 per kind + controls), at least 9/10 routed right against fewer
than 5/10 before — needs the live model: to measure on the server before and after the deploy.

