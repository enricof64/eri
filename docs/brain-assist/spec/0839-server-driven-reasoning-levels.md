## 839. Server-driven reasoning levels, Qwen4 profile (2026-12-04, branch `feat/server-driven-thinking-levels`)

The reasoning selector (off / levels) is owned by the SERVER. Each model has a thinking record that says which
options it offers, in which order, with which wording, which one is «off», which one is the default, and which
template kwargs each option maps to. Apps and web render what the server sends and send the chosen id back verbatim,
so levels can be changed by updating the server alone, with no app release. This replaces the family rules of §828
(`limit_levels`, «Qwen has no xhigh») and the nearest-level mapping.

### 839.1 Contract

- **The record.** A model's `thinking` is a preset or a params object (§37.3.2/§37.3.3). It declares `off` (kwargs),
  `levels` (id -> kwargs, in display order), `default_level`, and optionally `labels` (`{option id: {lang: text}}`).
  The kwargs per id are server-only and never leave the server.
- **The wire (additive).** `GET /v1/models/registry` keeps every existing field (`reasoning_levels`,
  `reasoning_options`, `default_reasoning*`, `can_disable_thinking`, ...) and adds `reasoning_options_detail`:
  `[{id, label: {lang: text}, off: bool, default: bool}]` in display order. The same list is on `auto`, on
  `default_model`, and on the local/paid model settings rows. Released apps keep working with the old fields.
- **One rule for any id the model lacks.** A level id that the current model does not offer (a stale stored
  preference, `medium` from an older client, an unknown string) resolves to that model's default level. It is never
  forwarded to the model and never an HTTP error. No mapping table, no ranking: `model_registry.clamp_option`,
  `level_or_default`, `resolve_thinking(_kwargs)`, `/v1/chat/completions` `reasoning_effort`, ERI Code create and
  `set_model` all use it.
- **Last gate.** `llm._payload` passes `chat_template_kwargs` through `thinking_presets.legal_kwargs`: thinking off
  and an effort never travel together (`{enable_thinking:false}` alone wins).
- **Clients.** No level names, rank lists, label tables or model-family checks. Wording comes from `label` (page
  language, else English, else the first sent, else the id). The strings the apps still carry are an OLDER-SERVER
  fallback only (a server with no `reasoning_options_detail`). Single intentional client-side exception: the
  on-device models (Android/iOS, offline) have no server, see 839.3.
- **Qwen3.8 is unchanged.** Options `off, low, medium, high`, default `high`, `high` sends `reasoning_effort: xhigh`,
  off sends `enable_thinking: false`.
- **Qwen4 preset (`qwen4`).** Options `off, high, xhigh`, default `high`. `high` -> `{reasoning_effort: "high"}`,
  `xhigh` -> `{reasoning_effort: "xhigh"}`, `off` -> `{enable_thinking: false}` alone. Template facts: it accepts
  `xhigh|high|low|off`; `medium` is an HTTP 500; `enable_thinking:false` with an effort other than `off` (or `true`
  with `off`) is a 500 «Conflicting thinking settings»; llama.cpp injects `enable_thinking=true`, so levels send the
  effort alone.
- **Per-model records.** Two drivers (Qwen3.8, Qwen4) coexist as two registry models, each with its own `thinking`;
  «Automatico» keeps `ASSIST_REASONING_PARAMS` (it accepts `{"preset": "qwen4"}`) for backward compatibility.

### 839.2 Operator note: change a model's levels, server side only

Edit the model's `thinking` in the registry (or `ASSIST_REASONING_PARAMS` for «Automatico») and restart
brain-assist: add/remove ids under `levels` (the object order is the display order), set `default_level`, put the
exact template kwargs per id, and optionally `labels` for wording. Apps and web pick the change up at the next model
list load; nothing is released. Example: `{"preset":"qwen4"}`, or
`{"model":"m","off":{"enable_thinking":false},"levels":{"fast":{"reasoning_effort":"low"},"deep":{"reasoning_effort":"xhigh"}},"default_level":"fast","labels":{"fast":{"en":"Fast","it":"Veloce"}}}`.

### 839.3 On-device models (intentional exception)

The offline models on the phone have no server to describe them and keep their client-side handling untouched
(Android: `androidApp/.../assist/local/*`; shared: `core/assist/.../shared/assist/local/*` (`LocalFirst.thinkingToggle`,
`TierRouter`, `RoutingHelp`) and the `ChatModels.PHONE` / `localModel` entry; iOS reuses them through the KMP module,
and the Swift apps hold no level code of their own).

### 839.4 Tests and what is verified

`brain-assist/tests/test_thinking_server_levels.py` (Qwen3.8 golden, Qwen4 options and kwargs, junk ids, the
payload gate, a fake record with ids `a/b/c`), `mem0-dashboard/tests/reasoning.test.mjs`, `ComposerRulesTest.kt`.
Not verified: the Android/iOS build and tests run only in CI (no JDK on the authoring host).

### 839.5 Attachment limits in the chat registry

`GET /v1/models/registry?use=chat` also carries `attachments: {max_files, max_bytes}` (the operator's `FILE_MAX_COUNT` and
`FILE_MAX_BYTES`). The clients read it with the registry and check a pick of files before they copy or send it; an older
server that sends none keeps the client constants (5 files, 50 MB). The registry cached for an offline start carries it too.
