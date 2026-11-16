## 114. The system prompt follows the client and the configuration (2026-10-29, branch `feat/prompt-chat-style`)

An audit of the prompt on main found it written for the phone's voice assistant and applied everywhere: ERI
Chat got «one to three sentences, no lists, no tables», a hand-kept list of 10 abilities (of 43 tools) ending in
«Non promettere altro», a tool result pointing at a tool never offered, and Italian rules next to English tool
descriptions. What changes (`assist/prompt.py`, the tool modules):

### 114.1 Language

All model-facing text is **English**: identity, style, rules, abilities, clarify, sources, tone, skills headers,
the context block's labels, every native tool's description and parameter descriptions, the agent block and the
tool results addressed to the model. One explicit rule (`prompt.LANGUAGE`): reply in the user's language,
**Italian by default**; user-visible text the model writes (ask_user questions, artifact content, «Richieste
coperte», «Rimosso (da approvare)») stays Italian. Not translated: user-facing strings (cards, pushes, approval
and confirmation texts, notes stored in the chat), user-authored content (persona, agent instructions, skills),
Italian phrases the user says or sees quoted «…» in descriptions, parameter values the code accepts, tool and
parameter names, the `<dati_esterni>` tag.

### 114.2 Style by client

`system_prompt(client=…)` picks one constant block: `STYLE_VOICE` (default: replies read aloud, no Markdown) or
`STYLE_CHAT` for the clients in `CHAT_STYLE_CLIENTS` (default `chat`: concise, light Markdown — short paragraphs,
numbered steps, small tables when useful —, long only for documents and plans, in an artifact). The phone rules
(phone tools run on the phone; `call` never replaced by an SMS) appear only when the client offers phone tools,
the `call` line only with `call`. WhatsApp and the OpenAI API keep the voice block plus their channel note.

### 114.3 Abilities generated from what is offered

`ServerTool` carries `ability` (a short phrase) and `hint` (one usage sentence), next to the tool's definition.
`abilities_block` builds «What you can do here: …» and «Tool notes» from the tools **this turn offers** (the
orchestrator passes the offered list, the MCP tools and the phone tools; jobs fall back to the role's block),
deduplicated, in a fixed order (CANONICAL, then by name; MCP by exposed name). An MCP server offered to ERI
adds «tools of «name»». The connectors that feed the Brain (`/v1/internal/integrations`, the §107 states)
add «Sources indexed in the Brain (ask_brain): …», sorted by connector key, for a person's own prompt only:
`connected`, `provided_by_server` and a failed last import (the data is there) count; `needs_action` for missing
fields, `off` and `unavailable` add nothing — a state that flips on a transient error must not rewrite the
cached prompt, and the tool or the Settings page tells the person what to fix. The states are cached 10 minutes
(`brain.integrations_status`, the last good answer kept on errors). Same configuration → byte-identical block;
switching a tool, server or connector on or off adds or removes exactly its line. «Not connected on this
install» (home, cameras, web search) stays. The location hint (`tools.HERE_HINT`) and the Brain hint moved from
the identity to `weather`/`nearby_places`/`location` and `ask_brain`: they are in the prompt only with those
tools.

### 114.4 Order and persona

Tools still come before the system prompt. The system prompt is: identity + language, style, rules (+ phone
rules), scope, abilities and tool notes, clarify (§111), skills (§42), sources (§37.1), tone (§37.3), and **the
persona last** (regenerated at night: it invalidates only the end of the cached prefix). The persona is cut at
`PERSONA_CHARS` on a sentence boundary, else a word boundary with «…» (`clip_persona`), never mid-word. The
orchestrator passes `cite`/`irony` instead of appending them, and the prewarm builds the same prompt.

### 114.5 Confirmations and tools

- One confirmation rule: a clear small request → act; one essential detail missing → ONE question; a big request
  with an unclear direction → «Big requests» (CLARIFY_RULE, only where ask_user is offered); two-step tools
  (draft, then the user's yes) keep their step; risky phone actions are confirmed by the phone.
- `background_task_status` is in CANONICAL right after `delegate_task` (whose result tells the model to use it).
- `deep_research`, `delegate_task`, `piano_lavoro`, `follow_up`: each description ends with when to use it and
  which of the others to use instead. No tool removed or merged.
- Agents (§17): `piano_lavoro` (its steps are turns of the same agent, with its allowlist) and `mostra_ui` join
  `ALWAYS`.
- On-request skills (§42): the header says to load one only when the request clearly is what it is for, and
  that words like «must» in a description oblige to nothing; shouted imperatives (MUST, ALWAYS…) are lowered in
  the listing (`skills.listed_description`). The skill text itself is unchanged.
- `stato_server`: Hermes, decommissioned on 2026-10-08, stays in the broker's lists (still checkable); its
  description and every result that names it say it is **stopped by design** (`ops.STOPPED_BY_DESIGN`), so a
  down state is not reported as a fault.

### 114.6 Size

Measured with the model's own tokenizer (llama-swap `/upstream/qwen38-27b/tokenize`) on the golden world of
§53.4 (REST turn of an admin with two skills; tool block as JSON): see the PR. The goldens
(`golden_personal_prompts.json`, `golden_personal_stores.json`) are regenerated with
`REGEN_GOLDEN=1 python -m pytest tests/test_spaces_turns.py tests/test_spaces_stores.py -k identical_to_main`.

### 114.7 Tests

`tests/test_prompt_style.py` (style per client, phone rules, abilities from the offered list and their order,
shared hint once, MCP line, Brain sources on/off/failed/unreachable, persona boundary and position, skill
shouting, agent channels, `background_task_status`), `test_abilities.py`, `test_ops.py` (stopped by design), the
goldens.

