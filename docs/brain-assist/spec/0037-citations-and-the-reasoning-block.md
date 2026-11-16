## 37. Citations and the reasoning block (2026-10-13, branch `feat/citations-thinking`)

ERI Chat (web and Android) shows, like the Claude app, **numbered inline citations** that
link to the sources a tool actually returned, and a collapsible **«Ragionamento»** block with
the model's thought. Server modules: `assist/sources.py`, `assist/thinking.py`,
`assist/chat_prefs.py`.

### 37.1 Sources of a turn

Only for chat clients (`CITE_CLIENTS`, default `chat`; the voice Assist, WhatsApp and the
OpenAI-compatible API get no markers). The turn keeps a numbered list of sources
(`ToolContext.sources`, a `sources.TurnSources`), filled **only from tool results**:

| Tool | Source |
|---|---|
| `web_search` | each result `{url, title}` (kind `web`, `read: false`) |
| `read_url` | the page read (kind `web`, `read: true`, title from `<title>`) |
| `ask_brain` | `document` and `knowledge` results with a `doc_id` (kind `brain`); memories, journal, tasks… are not numbered |

The tool result shows the number to the model (`[3] Title — https://…`). The system prompt
(chat clients only, constant → the prompt cache is unaffected) says: cite with `[n]` right
after the claim, only numbers shown in tool results, never write URLs a tool did not return,
no source list at the end (the app shows it).

At the end of the turn `sources.finalize(text, ts)`:
- `[n]`, `[n, m]`, `[n][m]` and `[n](url)` are recognised outside code (fenced and inline);
- unknown numbers are removed (with the space before them), known ones are **renumbered**
  1…k in order of first use and written as `[1][2]`;
- the answer's `sources` = the cited ones (`n` = the number in the text). When the answer
  cites nothing, the pages read and the Brain documents used (or, failing those, the first
  search results) are listed, at most 5, without markers in the text;
- at most 20 sources; a URL is always one a tool returned (http/https, no credentials).

Wire (`sources`, a list, absent when empty) — on `done`, on the REST `/v1/assist` answer and on
the stored assistant message (`meta.sources` → `messages[].sources`):

```json
{"n": 1, "kind": "web", "title": "…", "url": "https://…", "domain": "example.org"}
{"n": 2, "kind": "brain", "title": "…", "doc_id": "paperless:12", "source": "paperless",
 "link": "https://paperless…/documents/12/details", "user_id": "alice"}
```

`text_done` carries the renumbered text (authoritative, it replaces the streamed one).

**Rendering.** `[n]` with a source `n` becomes a small superscript chip (the number); tap →
the source. Under the answer a compact «Fonti» row: one chip per source with a letter badge
of the domain (no third-party favicon service: the web CSP forbids it and it would leak the
domain), domain + title. Web sources open the URL in the browser; Brain sources open the
document in the app (`GET /v1/app/document?doc_id=…&user_id=…` → `{title, chunks[].text}`; the id
is in the query because a Nextcloud id starts with `/`)
and offer `link` when present. Old messages have none.

**Deep Search** (§29): the report cites `[n]` against the numbered evidence; the conversation
note (`background_task`) gets `meta.sources` (same shape, all consulted sources, `read`
flag) and its text loses the «Fonti consultate» bibliography (clients show the chips). The
job result read by `research_status` keeps the numbered bibliography for the model.

### 37.2 Reasoning

Local models (qwen3.x via LiteLLM / llama-swap) send their thought as `reasoning_content`
(or `reasoning`) **or** inline as `<think>…</think>` in `content`. `thinking.ThinkSplitter`
parses the stream (tags split across chunks, a leading `<think>` or an orphan `</think>`
when the template opened the tag itself); the thought never reaches `text_delta`, the final
text, the history `content`, the model's later context, the memory extraction (§14) or the
condensation (§34). `thinking.strip_think` does the same for non-streamed answers.

- **Live**: the `reasoning` step (§23) arrives `running`, then
  `{"type":"reasoning_delta","turn_id","id":"r1","delta":"…"}` events (coalesced, ~every
  150 ms) append to the step with that `id`; the final step (`status: ok`, `ms`, `text`)
  replaces it. On `attach` the running step is replayed with the text so far.
- **Stored**: in `steps` (`kind: reasoning`, `text` ≤ 8000 chars, `ms`). Not in `content`.
- **Shown** as a block above the answer (one per reasoning step, before the tool rows of that
  step): collapsed by default, «Sta ragionando…» with the latest line while running (expand →
  the streaming text), «Ha ragionato per N s ›» when done; light monospace text.

### 37.3 Per-user preference

`GET /v1/app/chat/prefs` → `{"show_thinking": true}`; `PUT /v1/app/chat/prefs
{"show_thinking": false}` → the same view. Stored in `CHAT_PREFS_STORE`
(default `/data/chat_prefs.json`). With `show_thinking: false` clients hide the reasoning
block entirely (the server still stores it). Web: a toggle in the chat's ⋯ menu; Android:
a switch in the chat settings.

`ironic_tone` (default `false`, 2026-10-27): «Tono ironico». `PUT` accepts either field
alone; an omitted field is unchanged. When `true` the server appends ONE constant line to
the system prompt (`prompt.IRONY_RULE`: dry, light irony, at most one short joke, never on
health, money, errors, grief or other serious topics) in typed ERI Chat turns only — session
client `chat`, text input, no channel, plain assistant prompt. Never in voice turns, channels
(WhatsApp, mail), notifications, briefings, jobs or ERI Code. Constant per person, so the
cached prefix stays the same. Android: a «Tono ironico» switch in ERI Chat → Impostazioni,
hidden with an older server (no `ironic_tone` in the GET).

**Reasoning defaults** (2026-10-27): `reasoning_default` (bool, default `false`), `reasoning_level`
(str|null, default `null`), and `default_model` (str|null, default `null`). When `reasoning_default`
is `true`, the «Pensiero» toggle starts ON in new chats (existing chats keep their state).
`reasoning_level` sets the default reasoning level (null = the model's default); `default_model`
picks the default chat model (null = automatic/server default). Clients apply these to NEW chats
only; the composer can still change them for the open conversation. Web: editable in Impostazioni
→ Chat, alongside `show_thinking` and `ironic_tone`. Android: in ERI Chat → Impostazioni → Chat.
**Migration**: if a phone had a reasoning level stored per conversation and the server now has
none, the phone pushes its most-used level once to `reasoning_level` on sync. Both `reasoning_level`
and `default_model` are cleared by sending an empty string `""` in a PUT request; `null` in the
body leaves them unchanged.

### 37.3.1 Thinking controls (2026-10-27)

The chat's «Ragiona» toggle and reasoning level, model-agnostic: the server says which
model supports what, and maps the choice to backend aliases.

- **Turn fields** (optional, on WS `text` / `audio_end`, `POST /v1/assist` and
  `POST /v1/history/conversations/{id}/regenerate`): `thinking` (bool) and
  `reasoning_level` (string, `^[a-z][a-z0-9_-]{0,15}$`). Absent = the old behaviour: an
  explicit `model` (e.g. the old toggle's `eri-high`) is still honoured, «/pensa» and the
  «ragiona» keyword still pick `ASSIST_MODEL_DEEP`.
- **Mapping**: base = the explicit `model` if allowed, else «Automatico». `thinking:false`
  → the base's `off` alias; `true` → `levels[reasoning_level]`, or `on` for a missing or
  unknown level. An explicit `false` beats the «ragiona» keyword heuristic; a leading
  «/pensa» forces `true`. A base without thinking support ignores both fields.
- **Configuration**: registry model field `thinking: {off, on?, levels?: {name: model},
  default_level?}` (`on` defaults to the default level's model; `default_level` to the level
  whose model is `on`, else `medium`, else the first). «Automatico»: `off` =
  `ASSIST_MODEL`, `on` = `ASSIST_MODEL_DEEP`, levels from `ASSIST_REASONING_LEVELS`
  (`low=eri-low,medium=eri-medium,high=eri-high`; default empty = toggle only, no levels),
  `ASSIST_REASONING_DEFAULT_LEVEL` (ignored if not a level). Same `off` and `on` and no
  levels = no thinking support. A registry entry for `ASSIST_MODEL` with its own `thinking`
  wins over the env. Alternatively, reasoning can be configured as request parameters (§37.3.2).
  The aliases must be reachable with brain-assist's LiteLLM key.
- **Listing**: `GET /v1/models/registry?use=chat` rows add `supports_thinking`,
  `reasoning_levels`, `default_reasoning_level`; the response adds `auto` (the same three
  keys, for «Automatico»). The «Automatico» model itself and every thinking variant are not
  listed for chat (they are what the toggle and the level pick); they are still accepted
  when sent explicitly. `use=code` is unchanged.
- **Why aliases**: the backend applies `enable_thinking` / `reasoning_effort`
  (`chat_template_kwargs`) per LiteLLM alias. This was the first form of configuration (via
  registry `thinking` field with off/on/levels). An alternative params-based form now exists
  (§37.3.2) for per-request control. A level changes the system prompt prefix (on Qwen3.8
  `reasoning_effort` injects a sentence; `medium` injects none), so the cached prefix is lost
  on a change: clients keep the level per conversation (Android: on the device, per
  conversation, like the toggle).
- **Android**: the «Ragiona» chip shows only if the selected model (or «Automatico»)
  `supports_thinking`; a level chip next to it (Basso / Medio / Alto, other names as sent)
  only while «Ragiona» is on and the model has `reasoning_levels`. With an older server
  (no `auto`) the app keeps the legacy toggle (`model = REASONING_MODEL`).
  Since §123 the toggle and the level chip are one selector, driven by `reasoning_options`.

### 37.3.2 Reasoning as request parameters (2026-10-27)

One model name, the reasoning choice sent with each LLM call instead of one LiteLLM alias
per level.

- **Params form** of the registry `thinking` field (recognised by the `model` key):
  `{"model": "qwen3.8-27b", "off": {"enable_thinking": false}, "on"?: {...},
  "levels"?: {"low": {"reasoning_effort": "low"}, "medium": {"reasoning_effort": "medium"},
  "high": {"reasoning_effort": "xhigh"}}, "default_level"?: "high"}`. `off` is required;
  every value is an object of `chat_template_kwargs` (keys `^[a-z_][a-z0-9_]{0,39}$`,
  values string / number / bool, nothing nested). `on` and `default_level` default as in the
  alias form (`on` = the default level's parameters). It normalises to the alias-form keys
  (every variant is `model`) plus `kwargs: {off, on, levels}`, so listing and capabilities
  are unchanged. The alias form keeps working as before.
- **«Automatico»**: `ASSIST_REASONING_PARAMS` = the same JSON object. Precedence: a registry
  entry for `ASSIST_MODEL` with `thinking` > `ASSIST_REASONING_PARAMS` > the alias env
  (§37.3.1). Invalid JSON, no `model` or a schema error logs a warning and falls back to the
  alias env. If the JSON has no `default_level`, `ASSIST_REASONING_DEFAULT_LEVEL` applies.
  Empty (default) = today's behaviour.
- **On the wire**: the chosen object goes as top-level `chat_template_kwargs` in the request
  to LiteLLM (what the OpenAI SDK sends for `extra_body`). Verified on LiteLLM 2026-10-27:
  the request's object **replaces** the alias's configured `chat_template_kwargs` (no merge),
  so brain-assist always sends the complete object. Only the turn's main LLM calls carry it;
  automatic continuations (`auto_resume`) use `ASSIST_MODEL` without it. The model must be
  allowed for brain-assist's LiteLLM key.
- **OpenAI-compatible API** (`POST /v1/chat/completions`, the `eri` agent): optional
  `reasoning_effort` (`none` | `minimal` → off; `low` | `medium` | `high` → on with that
  level) and `thinking` (bool; `false` wins over any effort, `true` alone = the default
  level). Other values → 422 `request.invalid` (this endpoint's validation style). With
  either field, `model: "eri-high"` no longer forces `ASSIST_MODEL_DEEP`: the fields decide.
  Neither field = unchanged behaviour. The mapping is the one of §37.3.1 (unknown level →
  `on`; a base without thinking support ignores the fields), whichever config form is used.
- **Prompt cache**: unchanged — the level stays fixed per conversation on the client; a
  change of level changes the prompt prefix (§37.3.1).

### 37.3.3 Thinking presets and inline reasoning (2026-10-27)

- **Preset**: a `thinking` config may be `{"preset": "<family>", ...overrides}`
  (`assist/thinking_presets.py`); it expands to the params form (§37.3.2) with `model` = the
  registry model's id (or the override, or `ASSIST_MODEL` in `ASSIST_REASONING_PARAMS`).
  Any params-form key overrides the preset (`off`, `on`, `levels`, `default_level`, `model`).
  Unknown preset = registry error.

  | preset | switch | levels | inline format | verified |
  |---|---|---|---|---|
  | `qwen3` | kwarg `enable_thinking` | — | `<think>` | from model docs |
  | `qwen3.8` | `enable_thinking` + `reasoning_effort` | low / medium / high (= `xhigh`), default high | `<think>` | yes (2026-10-27: off → 0 reasoning chars; low/xhigh add 28/40 prompt tokens) |
  | `gemma4` | kwarg `enable_thinking` | — | `<\|channel>thought … <channel\|>` | from model docs (live test not possible: model not loadable) |
  | `gpt-oss` | none, always on | native `reasoning_effort` low / medium / high, default medium | harmony `<\|channel\|>analysis<\|message\|> … <\|end\|>` | from model docs |
  | `deepseek-r1` | none, always on | — (no toggle) | `<think>`, opening tag from the template | from model docs |
  | `glm4.5`, `glm4.6` | kwarg `enable_thinking` | — | `<think>` | from model docs |
  | `magistral` | system prompt asking for `[THINK]` | — | `[THINK] … [/THINK]` | from model docs |
  | `nemotron` | system line `detailed thinking on/off` | — | `<think>` | from model docs |

- **Always on** (`always_on: true`): `off` is not required; turning thinking off sends the
  default level's parameters. Capabilities add `thinking_toggle: false` (the app shows the
  level chip without «Ragiona»). Always on without levels = no Think controls.
- **System-line switch**: the reserved kwarg key `_system_line` is not sent as
  `chat_template_kwargs`; `llm._payload` writes it as the first line of the system message
  (a new one if missing). It changes the prompt prefix, like a level change.
- **Inline reasoning reader** (`assist/thinking.py`): when the backend does not split the
  thought into `reasoning_content`, `ThinkSplitter` separates every format of the table from
  `content`, streaming-safe (a tag split across chunks is held back), including a closing tag
  without its opening one at the start of the answer; harmony's `final` channel markers are
  dropped. The thought goes where `reasoning_content` goes (the step timeline's reasoning,
  §23); the answer stays clean.

### 37.4 Limits

- A link the model writes in the prose (`[text](url)`) is not checked against the tool
  results; only the «Fonti» list and the `[n]` chips are guaranteed tool-sourced.
- Sources are per turn: a `[n]` from a previous answer kept in the context is not reused.
- Project-folder citations (§21.4, `citations`) stay as they are, a separate row.

