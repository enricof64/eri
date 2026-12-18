# Built-in tools and agent presets in brain-assist

There are two ways to add an ability to the assistant:

- A **built-in tool**: Python inside `brain-assist/assist/tools/`, which runs
  in-process. Use it for small, general abilities that need the caller's
  principal and brain-assist's own clients (Brain, CalDAV, Home Assistant,
  mail).
- A **tool server**: a separate service. Use it for a whole domain with its own
  upstream, its own data or heavy dependencies. See
  [tool-servers.md](tool-servers.md).

An **agent preset** is a named persona: instructions, starters, and an
allowlist of tools. It can combine both kinds of tool.

## Built-in tools

### The registry

`brain-assist/assist/tools/__init__.py` contains:

- `ToolContext`: what a handler receives, including `principal`, `session`,
  `user_text`, `turn_id`, `channel` and `confirm`.
- `ServerTool(name, description, parameters, handler, timeout_s=None, source="", owner_only=False, allow=None)`.
- `REGISTRY`: name → `ServerTool`. It is filled by `register()`, called at the
  import of each tools module.
- `CANONICAL`: the order in which tools enter the prompt. The tool block sits
  *before* the system prompt in the model's template, so a stable order keeps
  the prefix cached. **Always append new names at the end.**
- `report(source=, results=, err=)`: feeds the one-line tool log
  (`assist/toollog.py`).
- `clip(text)`: caps a result at 4000 characters.

### Skeleton

Create `brain-assist/assist/tools/pantry.py`:

```python
"""Pantry lookups for the caller (SPEC §38)."""
from __future__ import annotations

from typing import Any, Dict

from .. import http
from ..config import settings
from . import ServerTool, ToolContext, clip, register, report


async def _pantry_search(ctx: ToolContext, args: Dict[str, Any]) -> str:
    uid = ctx.principal.user_id          # act for the caller; any other target must pass principal.ensure(target)
    q = (args.get("query") or "").strip()
    r = await http.client().get(f"{settings().pantry_url}/items",   # shared AsyncClient: tests swap its transport
                                params={"owner": uid, "q": q}, timeout=5)
    r.raise_for_status()
    items = r.json()
    report(source="pantry", results=len(items))
    if not items:
        return "Nothing found."
    return clip("\n".join(f"- {i['name']} ({i['qty']})" for i in items))


register(ServerTool(
    "pantry_search",
    "Search the caller's pantry. Use it for 'do I have…', 'what expires…'. "
    "Empty query = items expiring soonest.",
    {"type": "object", "properties": {
        "query": {"type": "string", "description": "free text; empty = expiring soonest"}}},
    _pantry_search, source="pantry", timeout_s=8))
```

Then do the following:

1. **Import the module** for its side effect, at the bottom of
   `tools/__init__.py`:
   `from . import pantry  # noqa: E402,F401  (SPEC §38)`.
2. **Offer it.** Append `"pantry_search"` at the **end** of `CANONICAL`. Tools
   outside `CANONICAL` are not offered to an ordinary turn. If you leave it out
   and expect an agent to reach it, read the caveat below first.
3. *(Optional)* add a keyword rule in `assist/router.py` (`RULES`) when the
   tool needs a prefetch or a `groups` entry. Every turn is offered every
   canonical tool; there is no per-turn tool selection.
4. **Configuration.** Add the setting to `assist/config.py` (`settings()`
   reads env), to `.env.example` and, if needed, to brain-assist's environment
   in `docker-compose.yml`.
5. **Per-person credentials.** If the tool needs the caller's credentials for
   an external service, resolve them through the connector registry:
   - `assist/caller.py` (whose credentials, SPEC §31.3);
   - `assist/docstores.py`;
   - `assist/mcp_client/userconn.py`.

   Never use one installation-wide token for everybody.
6. **SPEC.** Document the tool (name, parameters, behaviour) in
   `docs/brain-assist/spec/` under a new section (`python3 scripts/spec-new.py "slug"`)
   or an existing one (the file `spec/NNNN-*.md`; `scripts/spec-sections.py --find N`).

### Rules for handlers

- **Return text the model can read.** Use short lines or a markdown table,
  never raw JSON, and keep within `clip()`. An empty result says so in words.
- **The description is a prompt.** Say *when* to use the tool and what empty
  parameters mean. If there is a two-step protocol, spell it out. Every tool
  description is in English, like all model-facing text (prompts, agent
  instructions); the model still replies in the user's language (Italian by
  default, see `LANGUAGE` in `assist/prompt.py`). Italian words the model must
  recognise or write verbatim (a parameter name such as `farmaco`, an example
  value) stay as quoted examples. CI rejects Italian system prompts
  (`.github/scripts/prompt-language-check.py`).
- **Act for the caller only.** Use `ctx.principal`. Never accept a user id
  from `args`. To restrict a tool to owners or certain tokens, use
  `owner_only=True` or `allow=lambda p: …`; `visible()` then hides it from
  everyone else. Role checks (administrator, owner of a feature, primary
  user) go through `assist/authz.py` only, never a new env list or a
  registry lookup of your own (SPEC §39.5). A token with scope `all` is a
  service, not a person.
- **External content is data.** Whatever comes from outside the conversation
  (web, mail, calendars, documents, other services, other people) reaches the
  model through `untrusted.wrap_untrusted(source, text)`. Declare
  `ServerTool(untrusted="<source label>")` and the orchestrator wraps your
  whole result; if part of the result is yours (a citation hint, a URL),
  wrap only the external part yourself and leave `untrusted` empty. Every
  result is capped centrally (`TOOL_OUTPUT_MAX_CHARS`); ask for more room with
  `max_chars` only when the tool needs it (SPEC §39).
- **Writes are drafts.** A built-in tool that writes follows the two-step
  flow in `assist/tools/agenda.py` (`_draft`, `_take`):
  1. The first call stores a draft (10-minute TTL) and sets `ctx.confirm`. The
     app shows it as a Yes/No card, and the tool returns "draft, not written
     yet".
  2. The second call carries `confirm_id`. It is accepted only in a *later*
     turn whose user text is a confirmation (`mail_rules.is_confirmation`).

  Destructive server-side actions use the phone approval flow instead
  (`assist/approvals.py`, `register_executor`/`create_custom`).
- **Declare what a re-sent turn does (SPEC §218).** A turn the phone re-sends
  after a restart starts from scratch, so a tool that writes outside ERI could
  run twice. Every `ServerTool` MUST say how it behaves (CI fails on an empty
  `idempotency` and on a name missing from `tests/test_idempotency_declarations.py`):
  - `idempotency="natural"`: read-only, or doing it again leaves the same state.
  - `idempotency="key"`: an effect outside ERI that is harmful twice (mail, a
    message, a calendar or task write, a job, a reminder, an approval request).
    The dispatcher (`orchestrator._exec_tool`, once, not per tool) claims an
    idempotency key before your handler runs; a repeat of the same call is
    answered «already done, not repeated» without running it, and a call whose
    outcome is unknown (timeout, restart in the middle) is never run again.
    Add `idem_fields=("to", "subject")` for the arguments that IDENTIFY the effect (not
    the body the model rewords), `idem_when=idempotency.unconfirmed` for a
    two-step tool (only the call that is not the `confirm_id` follow-up is a
    direct effect; a draft is released), and `idem_ok=lambda out: ...` when your refusals
    do not look like «NOT created», «Missing…», «Nothing was started» (those are recognised by default and released
    for a retry instead of being remembered as done).
  - `idempotency="none"`: not guarded here because another mechanism owns it;
    say which in a comment.
  Report a refusal as a soft error with `report(err=...)` or raise; never return
  «done»-looking text for something you did not do. An undeclared tool is guarded
  like `key`, the safe default. MCP/OpenAPI tools are `key` unless the server says
  `readOnlyHint` or `idempotentHint`. A new phone action needs a row in
  `idempotency.DEVICE`. Nothing of the call is stored beyond a key hash and a status.
- **Declare how reversible it is (SPEC §235).** A new tool needs a row in
  `undo_log.REVERSIBILITY` (CI fails otherwise): `reversible` (an exact inverse
  exists), `compensable` (it would need a before-image), `irreversible`, or `NO_EFFECT`
  if it only reads. A tool that writes is NOT `NO_EFFECT` even if its idempotency is
  `natural`. Name the inverse and, if its arguments are ids you already receive, list
  them in `ids=`: never a title, a body or a name. With `UNDO_LOG=1` the dispatcher
  records a counts-only row per call; nothing is ever undone in phase 0.
- **Errors.** Raise or return a short sentence. The orchestrator turns
  exceptions into text for the model, and the step timeline shows them. Do not
  log arguments that may hold secrets; `toollog` already filters by key name.
- **Timeouts.** Set `timeout_s` when the default (`TOOL_TIMEOUT_S`, 8 s) is
  wrong. Do not block the event loop: use `httpx` async, or run blocking work
  in a thread.

### Tests

The conftest is `brain-assist/tests/conftest.py`. Its `Fake` routes every
`httpx` call through `httpx.MockTransport`:

- `fake.routes["GET host/path"] = lambda req: httpx.Response(...)`
- `fake.llm_reply(...)` queues LLM answers.
- `fake.add_token(...)` adds tokens.

Hosts are fake (`http://mem0`, `http://llm/v1`…), so nothing leaves the
process.

```python
import asyncio, httpx
from assist.auth import Principal
from assist.tools import REGISTRY, ToolContext

P = Principal("alice", ("alice",), "t", "alice")

def run(name, args, p=P):
    return asyncio.run(REGISTRY[name].handler(ToolContext(principal=p), args))

def test_pantry_search_lists_items(fake):
    fake.routes["GET pantry/items"] = lambda req: httpx.Response(200, json=[{"name": "rice", "qty": "1 kg"}])
    assert "rice" in run("pantry_search", {"query": "rice"})
```

For an end-to-end test through the model loop (from `tests/test_assist.py`):

```python
from conftest import bearer

def test_turn_uses_pantry(fake, client):
    fake.add_token("sbmcp_alice", "alice", ["alice"])           # token, user_scope, allowed scopes
    fake.routes["GET pantry/items"] = lambda req: httpx.Response(200, json=[])
    fake.llm_reply("", [("pantry_search", {"query": ""})])       # the model calls the tool
    fake.llm_reply("Your pantry is empty.")                      # then answers
    d = client.post("/v1/assist", json={"text": "what is in my pantry?"},
                    headers=bearer("sbmcp_alice")).json()
    assert d["timings"]["tools"][0]["name"] == "pantry_search"
```

Run it with `cd brain-assist && python -m pytest tests -q`. The fake user
registry in `conftest.py` (`/v1/users/`) knows a fixed set of fixture users.
If your test needs another fictional person, add them there. Add a test where
a **second person** calls the tool and cannot see the first person's data.

## Agent presets

Custom agents (SPEC §17) are stored in brain-assist's SQLite (`AGENTS_STORE`)
and managed through `/v1/agents`. A **preset** is a JSON file in the repo that a
script creates or updates through that API. brain-assist never applies presets
by itself, but the image ships them (`/app/presets`, `AGENT_PRESETS_DIR`) so the
Agent Studio (SPEC §17.7) can show them on its «Preset» shelf, where each person
installs a private copy (`POST /v1/agents/presets/{id}/install`). The Studio's
export/import uses the same JSON, so a preset and an agent someone built and
exported are interchangeable. A new `<x>-agent/agent/*.json` must also be added
to the `COPY` line of `brain-assist/Dockerfile` and to brain-assist's paths in
`.github/workflows/images.yml`.

Where presets live:

- `brain-assist/presets/eri-agenda.json`: built-in tools only. Registered by
  `brain-assist/scripts/register_agenda.py`.
- `<x>-agent/agent/eri-<x>.json`: an agent backed by a tool server. Registered
  by that server's `scripts/register.py`.
- `brain-assist/bundles/<name>/`: an optional example bundle (not in the image, not loaded by default), e.g.
  `bundles/tarot`: an agent backed by an MCP server that lives in another project. Its README says how to
  switch each piece on: `AGENT_PRESETS_DIR` for the preset, `MCP_EXTRA_TEMPLATES_FILE` for the «Sorgenti di
  strumenti» template, `TOOL_SUBPACKS_FILE` for the sub-packs. Its tools are patterns only, so an install made
  before the server exists keeps them (SPEC §43).

The fields are validated by `AgentIn` in `assist/agents/routes.py`:

| Field | Meaning |
|---|---|
| `name` | Unique per owner. Registration scripts match on it, so re-running them updates instead of duplicating. |
| `description`, `emoji`, `color` (`#rrggbb`) | Gallery card |
| `instructions` | System prompt of the agent. Tell it to act only for the caller and to ask before writing. |
| `model` | `null` means the installation default. Do not hard-code a model name that only your install has. |
| `tools` | `null` means every tool of the caller's role; `[]` means none. Otherwise list fnmatch patterns over: built-in names (`calendar_add`), phone actions (`device:set_timer`), OpenAPI operations (`oapi__chef__*`, `oapi__chef__menu*`) and MCP tools (`mcp__<slug>__<tool>`). `artifact`, `ask_user`, `load_skill`, `timer` and `follow_up` are allowed to every agent (`agents.ALWAYS`; still offered by client only). |
| `starters` | Up to 8 suggested first messages |
| `visibility` | `private` (the owner only) or `everyone` (every person of the install, with each one's own data) |
| `knowledge` | Optional documents for the agent (RAG) |

How an agent changes a turn:

- The **offered** tool block stays the role's own, to keep the prompt cache.
- The agent's `tools` allowlist is enforced when tools are executed
  (`AgentTurn.allows`), and the model is told which tools it may use.
- MCP/OpenAPI tools matching the allowlist are added at the end of the block.

> **Caveat — built-in tools outside `CANONICAL`.** Some built-in tools are
> registered on purpose outside `CANONICAL`, so that plain ERI never sees them.
> Examples are `terapia_pianifica`, `aderenza_terapia` and `terapia_annulla`,
> meant for ERI Health. They appear in the agent editor's catalogue. In the
> orchestrator, however, a non-canonical built-in tool is added to the offered
> set only when a channel passes `allowed_tools` (`orchestrator.start_turn`).
> If you build an agent-only built-in tool, write an end-to-end test showing
> that the agent's turn actually offers it before you rely on it.

A registration script follows `register_agenda.py`:

- standard library only;
- `ERI_URL` and `ERI_TOKEN_FILE` hold the `sbmcp_` token of the person who will
  **own** the agent;
- dry run unless `--commit`;
- `GET /v1/agents?scope=mine`, then either `PATCH /v1/agents/{id}` or
  `POST /v1/agents`.

## Checklist

- [ ] The handler acts for `ctx.principal` only, and a test with a second person proves it.
- [ ] It returns text through `clip()`. The description says when to use the tool.
- [ ] The tool is appended at the **end** of `CANONICAL`, or the non-canonical choice is tested end to end.
- [ ] Writes are drafts with `confirm_id`, or phone approvals.
- [ ] Configuration is in `config.py`, `.env.example` and compose. Nothing person- or host-specific is in code or presets.
- [ ] SPEC is updated, and the preset JSON is valid and registered by an idempotent script.
