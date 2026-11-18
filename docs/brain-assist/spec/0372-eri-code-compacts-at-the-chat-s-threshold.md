## 372. ERI Code compacts at the chat's threshold (2026-11-18, branch `feat/code-compaction-threshold`)

ERI Chat condenses its history at the share of the window set in the web settings (`GET/PATCH /v1/settings/context`,
dashboard Sistema > Modelli «Finestra di contesto», default 80%, §34). ERI Code does not go through
`assist/context.py`: its engine (Pi, inside the `code-runner`) compacts by itself. Owner decision: ERI Code keeps taking
the **window** from the model's provider (registry `context_window`, §141), but the **threshold** of the automatic
compaction is the same setting, so chat and ERI Code behave alike and the context ring shows the same number.

**How Pi decides.** It compacts when `context tokens > contextWindow - reserveTokens` (`settings.json`
`compaction.reserveTokens`, default 16384, `keepRecentTokens` untouched). The `contextWindow` is the one in
`models.json`: the provider's window minus the safety margin (§141).

**Contract (additive and backward compatible).**

- brain-assist sends `context_policy = {condense_at, margin_local, margin_cloud}` (fractions; `condense_at` from
  `context.cfg()`, margins from `context.margin(cloud)`, i.e. the web setting over the environment): in the session's
  `meta.context_policy` at creation, in the body of `POST /sessions/{id}/message` and of `POST /sessions/{id}/model`.
  Each message refreshes it (the settings worker keeps the values within a minute), so a change in the dashboard
  reaches the next run of an existing session.
- A model entry of the runner may carry `cloud: true` (paid models). The runner gives a model entry the margin of its
  kind (`margin_cloud`, default 0: a paid API's window is real; `margin_local`, 15%). The local margin is therefore the
  chat's, not a second one: `CODE_CONTEXT_MARGIN` stays only as the fallback when no policy was sent.
- The runner writes `compaction.reserveTokens = window - floor(window × condense_at)` (never below 1024) into the
  run's `settings.json`, for the model the run starts on. `condense_at` is clamped to 30-95%, margins to 0-50%.
- **Nothing sent (older brain-assist, invalid values) = as before:** `CODE_CONTEXT_MARGIN` and Pi's 16384 reserve.
- `context_usage` keeps `window`, `percent`, `threshold` (tokens, where Pi compacts) and gains `threshold_percent`
  (`threshold / window`, ≈ the setting). The apps read `threshold`, so the ring needs no change.

**Rollout.** brain-assist and code-runner are deployed together; either side alone is harmless (brain-assist's extra
fields are ignored by an older runner; an older brain-assist sends none).

Tests: `code-runner/tests/test_context.py` (reserve from the share, no policy = previous behaviour, window from the
model, cloud without margin, clamps, ring threshold), `brain-assist/tests/test_code_context_policy.py` (default 80%,
web settings, policy at start / message / model change, provider window, `cloud` flag).
