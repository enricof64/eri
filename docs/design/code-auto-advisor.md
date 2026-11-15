# ERI Code «auto advisor»: the right second opinion for the right question

Status: design (2026-11-15). Builds on SPEC §193 (the advisor of ERI Code) and §194 (the model picker).
Owner request: in ERI Code, a mode where, depending on the task and on what it has to ask, the agent knows which
of the person's API models is the most suitable to consult for what — a kind of «full auto advisor».

## What exists today

- One advisor per session: the person picks ONE API model; Pi's `advisor` tool (vendored pi-advisor) consults it
  at the agent's discretion (`initial`, `recovery`, `final-check`), at most 3 times per run.
- The person's API models are known, priced and can be many (§194: a key brings its whole catalog; the picker
  chooses which are usable). Nothing says what each model is GOOD at.

## The idea

`advisor mode`: `off` | `single` (today) | `auto`. In `auto` the session has a **pool** of the person's API models and
a **router** that picks, per consultation, the model best suited to the *question* within the *budget left*.

```
agent calls advisor({stage, topic?})
   │
   ▼
router(question kind, stage, context size, images?, budget left, pool) ─▶ one model
   │
   ▼
the same consultation as today (egress → LiteLLM), tagged with the model chosen
```

### 1. Capabilities of a model (data, not code)

Each registered API model gets a few **strength tags**, editable in the picker (§194) and defaulted from the catalog:

| tag | meaning | default from |
|---|---|---|
| `plan` | architecture, decomposition, trade-offs | flagship reasoning models |
| `review` | final check: find what is missing or wrong | flagship reasoning models |
| `debug` | root cause from logs and traces | reasoning models with tools |
| `code` | write/refactor a well-specified piece | coder-tuned models (name patterns) |
| `long` | read a very large context (whole repo, long log) | `context_window ≥ 500k` |
| `vision` | screenshots, diagrams, UI | catalog input modalities |
| `cheap` | fine for a quick sanity check | price per million tokens in the lowest tier |

The catalog already gives context, price and (OpenRouter) modalities and `supported_parameters`; names give the family.
A small table of **family priors** (e.g. «Anthropic Opus = plan/review; GLM, DeepSeek, Kimi = code/debug at a low price;
Gemini = long/vision») is a starting point the person can override per model. The priors live in one file and are
reviewed when a new model family appears; they are never trusted for security, only for ordering.

### 2. The router (small, deterministic first)

Inputs: the stage Pi already detects, a **topic** the executor may pass (`plan | debug | review | vision | long | quick`),
the size of the context to send, whether images are in it, the session's budget left.

1. Topic from the executor if given; else from the stage (`initial → plan`, `recovery → debug`, `final-check → review`).
2. Filter the pool: has the tag; context fits; `vision` only if images; within the per-consultation cost cap.
3. Order by: tag match strength, then price (cheaper first unless the stage is `final-check` or `plan`, where
   quality wins), then the model the person used last (a stable choice avoids flip-flopping).
4. Never the executor's own model; never two consultations of the same model in a row on the same question
   (the second one asks a different model: that is the point of a second opinion).

No LLM is needed to route. A later step may let the executor model propose the topic more precisely; the router stays the gate.

### 3. Guard rails

- **Budget**: one cap per consultation and one per session (default: a few percent of the key's monthly budget),
  checked before the call; the paid-usage accounting of §193 already records every call per model.
- **Transparency**: each consultation shows WHICH model was asked and why («Opus 5.5 – final check»), in the
  timeline, with its cost. The person can switch the mode off in one tap.
- **Privacy**: the transcript leaves the server to the chosen provider, as today; the pool is only the models the
  person ticked in the picker. A work space uses its own keys.
- **Limits**: at most N consultations per run (already 3), at most M per session.

### 4. Where it lands

- `paid_models`: `strengths` column (JSON list) per model + the family priors; picker shows and edits the tags.
- `code_sessions`: `advisor_mode` (`off|single|auto`) next to `advisor_model`; `POST …/advisor` takes `mode` and an
  optional `pool` (default: every API model of the person usable for Code).
- code-runner: `advisor.json` gets `pool` and the router runs in the runner (`POST` of the topic → chosen model →
  the vendored extension is pointed at it). The extension itself stays unchanged: it already takes `model` from its config;
  the runner rewrites it per consultation from a tiny local endpoint, or a second thin wrapper tool `advisor_auto`
  is registered next to it that picks the model and calls the same code path.
- Clients: the advisor chip gets a third state «Auto».

### 5. How we know it is better

Reuse the P0 eval runner: a set of recorded sessions (plan / debug / review / vision / long-context cases) replayed with
(a) one fixed advisor, (b) the auto router; measure verdict usefulness (does it change the outcome), cost per
session and rate of consultations. Ship `auto` only if it beats `single` on cost at equal usefulness.

### Phases

1. Tags + priors + picker editing (no behaviour change).
2. `advisor_mode` + the router in the runner, `auto` behind a flag, off by default; timeline shows the model chosen.
3. Eval, tune the priors, then offer `auto` in the clients.
