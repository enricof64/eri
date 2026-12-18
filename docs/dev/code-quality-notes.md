# Code-quality notes (audit of 2026-12-04)

What the audit found and was **not** fixed in code, and why, so the next person does not rediscover it.

## Import cycles

`brain-assist/assist` has one strongly connected component of 76 modules, held together by function-level imports.
`tests/test_import_cycles_ratchet.py` freezes the figures: they can shrink, never grow. Untangling it needs the hub symbols (config, store
handles, tool registry, event bus) moved to a leaf module; that is a multi-day refactor and was left for its own change.
Run `python tests/test_import_cycles_ratchet.py -v` to list the members.

## God functions

`orchestration/loop.py:_run` (the agent loop, 369 lines), `ws.py:dispatch` (260 lines), `eval/cases.py:score`,
`code-runner/session_pump.py:_pump`, `brain_api/graph.py:_build_graph` are far above any sensible size. They were **not** touched: they are the
hot path, every branch has behaviour a test or a client depends on, and a rewrite without a full-suite run on the target runtime is a risk
for no user-visible gain. When one is next changed, turn it into a table of phase functions with a shared state dataclass, and keep the
existing tests as the net.

## `{"ok": false}` with HTTP 200

About 155 sites return a failure as a 200 body: `code-runner` `session_forge` 40, `hostops` 34, `session_host` 16,
`session_secrets` 12, `hostd` 5, `workspace` 4, `pyexec` 4; `brain-assist` `work_hub` 9, `notify` 7, `apns` 7, `checkins` 4,
`webpush` 3; `eri-brain-api` `services` 6. Some are not HTTP endpoints at all (functions in `notify.py` and `hostops.py` that return a result
dict to a caller), or are *probe results* where "the check failed" is the answer, not an error (connection tests in
`brain_api/services.py`). The clients do read the field: `"ok"` appears in about 230 non-test places under `apps/` (Android, shared
Kotlin, iOS hosts) and in the dashboard, so changing a route to 4xx/5xx would break Ktor clients configured with `expectSuccess` and the
web UI that read the body. A per-route client audit is needed first, so **none were changed**. Rule for new code: a failure is a 4xx/5xx
with the standard error body; `ok: false` is only for a result *inside* a successful response (a batch, a probe).

## Default model names

`brain-assist/assist/config.py` still defaults `model_default` / `model_deep` to `eri-tastiera` / `eri-high`. Every deployment overrides them
(`LLM_MODEL`, `ASSIST_REASONING_MODEL`, mapped by the installer), the golden test files contain the literal, and changing the default would
change what a run without configuration asks LiteLLM for. Names starting with `eri` are reserved for the ERI Brain endpoint and the base model
alias is `local-*`: the default should move there in a change that also regenerates the goldens and is deployed with the env checked.

## Workflow identifiers

The CI workflows use Italian identifiers (`modo`, `rilevante`, `completo`, `piano`, `esegui`, `percorsi` in `images.json`). They are
referenced across reusable workflows, scripts and `images.json`, and a job id (or its `name:`) is the status-check name that branch
protection or a ruleset may wait for; the `main` ruleset (checked 2026-12-18) requires the checks `Checks result` and `Privacy guard`, whose names must therefore not change.
Comments and `ruff.toml` were translated; the identifiers were left until a change can rename them together with the protection rules.

## Edition hook

`brain-assist/assist/extensions.py` loads the modules named in `ERI_EXTENSIONS` (comma-separated, default none) and calls
`register(app)` on each, so an add-on package can add routers without editing `main.py`. Tools and migrations have no equivalent hook yet:
tools are registered by package side effects, and a reserved migration number range for add-ons is still to be decided.
