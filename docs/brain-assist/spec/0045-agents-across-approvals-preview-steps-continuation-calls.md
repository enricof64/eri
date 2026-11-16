## 45. Agents across approvals: preview steps, continuation, calls written as text (2026-10-14, branch `fix/media-agent-approvals`)

A media agent on an OpenAPI tool server, in one conversation: the phone had to
approve a step that changes nothing, the continuation after the approval had no
tools, the outcome showed twice, a tool call reached the answer as raw markup,
and the last turn ended with «non sono riuscito a formulare una risposta».
None of it was specific to that agent; the fixes are generic.

### 45.1 Preview steps are `read`

Tool servers often split a destructive action in two: a *propose* step that
only describes it and returns a confirmation token, then a *confirm* step that
does it. The propose step is usually a POST, so the method rule made it a write.
`registry.is_preview(tool)` now makes it `read` (`risk_source: "preview"`) when:

- the name starts with `proponi_`, `propose_`, `preview_`, `anteprima_`,
  `dry_run_`/`dryrun_`, `simula_`/`simulate_`, or ends with `_preview`,
  `_anteprima`, `_dry_run`; **or**
- the summary (or the start of the description) begins with «PASSO 1», «Step 1»,
  «Fase 1», «Primo passo», «First step», «Dry run», «Anteprima», «Preview»;

and never when the name starts with `conferma_`/`confirm_`/`applica_`/`apply_`/
`esegui_`/`execute_`/`commit_`, the method is DELETE or `destructiveHint` is
true. Same rule for MCP tools without `readOnlyHint`. A server gains nothing it
could not already claim (`readOnlyHint`, a GET). The owner's per-tool `risk`
(`PATCH /v1/mcp/servers/{sid}/tools/{tool}`) always wins.

### 45.2 The continuation after an approval

- It **answers the outcome entry** (`kind: approval_outcome`, role `user`):
  `start_turn(regenerate_of=<entry id>)`, so no second user message with the
  same text. While another turn is streaming in the conversation the entry is
  added only when that turn ends, right before its answer.
- It keeps the conversation's **agent** and, besides `AUTORESUME_TOOLS`, the
  tools the agent names on its MCP/OpenAPI servers
  (`start_turn(agent_servers=True)`); still no `read_url`, no built-in writes.
- In that turn every tool-server call that is not `read` asks the phone, even
  a `trusted` one (`channel.auto_resume`): writes always have a person in them.

### 45.3 Tool calls written as text

The last step of a turn (after `MAX_STEPS`) offers no tools; the model could
still write a call, as Qwen markup (`<tool_call><function=…><parameter=…>`),
which nothing parsed. Now:

- the last step gets a transient line «limite di passaggi raggiunto: non
  chiamare altri strumenti…» (`LAST_STEP_NOTE`, never stored);
- `toolcall_text.MarkupFilter` keeps call markup out of `text_delta`;
- `toolcall_text.extract` removes it from the answer. A complete call to a tool
  offered in that step is **executed** like a parsed one (a server parser miss);
  otherwise it is dropped and, on the last step, the answer ends with «Mi sono
  fermato prima di usare <tool>: … Scrivimi «continua» e proseguo.»
  `timings.text_tool_calls` lists the names.

### 45.4 A step that only reasoned

A step cut by `max_tokens` with no text and no call (the whole budget went into
reasoning) is retried **once** with `max_tokens` at least doubled (at least
`LLM_MAX_TOKENS_RETRY_CAP`) and a transient «ragiona in breve e rispondi» line;
`timings.length_retry` holds the new budget. A second empty step ends the turn
as before.

### 45.5 What the phone shows for a tool-server approval

- **Title** `«<agent> chiede conferma»`; **body** one human sentence of what
  will happen, then `<server> · scade fra N min…`. The sentence is also the
  request's `label`, so the card, the outcome («Fatto: …») and the continuation
  say it too. The frozen parameters stay on the card (`params`, `params_text`).
- The sentence comes from `mcp_client/action_text.summarize`: one cheap model
  call (`APPROVAL_TEXT_MODEL`, default the title model) with the tool's title
  and description, the frozen arguments and the turn's last messages (so ids get
  their names), bounded by `APPROVAL_TEXT_TIMEOUT_S` (default 6; `0` = off),
  cached; an answer that looks like code, is empty or too long falls back to the
  tool title without step markers plus up to three arguments.
- Every request born in a conversation carries `open_link: brain://chat/<id>`
  (unless it has its own, e.g. ERI Code's session): the apps add **«Apri»** next
  to Approva/Nega. ERI Brain opens it through «Continua in chat» (unlock
  first); ERI Chat opens the conversation, where the card is.


