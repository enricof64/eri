## 1007. Usage: what the assistant used, per day, model and agent (2026-12-29, branch `feat/usage-aggregate`)

One read-only route folds what is already stored into a usage view, so a Usage page (web, apps) needs no new data source.
Code: `assist/usage.py`. It adds no instrumentation to the router and no table.

### 1007.1 Contract

`GET /v1/usage?days=30&group=day|model|agent&scope=me|system&tz=<IANA zone>`

- `days` 1..90 (default 30), `group` default `day`, `tz` default the home zone (the day boundary; the offset is the one in force now).
- Answer: `{days, group, scope, can_system, tz_offset_s, generated_at, rows: [...], total: {...}, note}`. A row (and `total`):
  `key`, `label`, `messages` (assistant answers), `llm_seconds` (model time), `local_in`/`local_out`/`local_cached` (tokens of
  local answers), `measured` / `unmeasured` (local answers with / without stored token counts), `paid_in`, `paid_out`,
  `paid_calls`, `paid_cost` (`{currency: amount}`, exact). The `agent` view adds `month_tokens` and `runs_today` (the agent's
  counters) where the agent still exists. `day` rows are oldest first, the others biggest first.
- **Never zero for unknown.** Token counts of a local answer are stored in `meta.timings.tokens` (`{in, out, cached}`, summed over
  the turn's LLM calls) from this section on; older answers have none and count in `unmeasured`. A client shows «not measured»
  when `measured` is 0, not «0 tokens».
- A paid answer's tokens and money come only from `paid_usage` (every source: chat, Code, agent runs), never from the answer, so
  nothing is counted twice. In the `agent` view a chat's paid rows go to the conversation's agent, an agent run to that agent,
  anything else to `source:<name>` (for instance `source:code`); a chat bound to no agent is `eri`.
- Scope: `me` (default) is the caller's own use, always, personal space only. `scope=system` is the whole installation and is
  answered only to an active human administrator (403 `usage.admin_only` otherwise). A service token or a shared-chat speaker
  is not a person: 403 `usage.person_only`. It counts the chats of this assistant, not every client of the model router.
- Cache: 60 s per (scope, view, days, zone), in memory, at most 256 entries. Kill switch `USAGE_PAGE=off` (route answers 404).
- Cost: one grouped SQL over the answers of the window plus one over `paid_usage`. Two indexes keep them range scans: history
  migration 21 `ix_msg_assistant_created` (partial, assistant answers by time) and paid-models migration 4 `paid_usage_user_ts`.

### 1007.2 Tests and what is verified

`tests/test_usage.py`: token summing, the three views, unmeasured never zero, the window and its limits, exact paid spend without
double counting, person scope and the admin-only system view, the off switch, the recorder storing tokens.
**Not verified:** the cost on the live (large) history database; the number of old answers without tokens in production; the
per-agent split of local runs of unattended agents (their local tokens are only in the agent's month counter).
**Not done, on purpose:** tagging router requests with agent or person (a privacy and cardinality decision, phase 2).

### 1007.3 Screens (web, Android, iOS)

One calm page, the same on every surface: a plain sentence first (answers, tokens, paid spend over the period), three numbers, then
**one view at a time** chosen with large buttons: period (7 / 30 / 90 days), by day / model / agent, tokens or answers, and for an
administrator «Mine / Whole server». The day view is a bar chart with the busiest day marked in a second colour and its number
written out, followed on the web by the same numbers as a table; model and agent views are bars with the numbers written beside
them. Colour is never the only signal; no motion. «Not measured» replaces any token figure of answers stored before §1007.
- Web: Settings → Usage (`?settings=usage`, card `usage` of the Chat page), `js/settings/usage.js` + `usage-model.js`; the route rides
  the small `artifact-share` location of `nginx.conf` (the main allowlist is at nginx's parameter limit).
- Android (ERI Chat): a row «Usage» in Settings (`ChatSettingsSlots.usage`); iOS (ERI Chat): a section at the end of Settings. Both draw
  `chat/usage/UsageContent.kt` from `UsageModel`; `CodeApi.usage()` answers null on a 404 and the screen says the page is not available.
**Not verified:** any of the three on a device or in a browser (unit tests of the pure rules, the state model and the request only);
the iOS build (no macOS here); screen-reader order and contrast.
