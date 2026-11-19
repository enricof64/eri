## 420. Outcome check: what ran against what the person approved (2026-11-19, branch `feat/agents-w0-outcome-check`)

W0 of `docs/design/2026-11-19-agents-proactive-contracts.md`. §394/§395 fixed what an approval card SAYS; this checks what the confirm step DID. Incident of 2026-11-18: the card named one film, the confirm step deleted another.

### 420.1 Flag
`AGENT_OUTCOME_CHECK=off|shadow|on` (default `off`, read at call time, anything else is `off`). `shadow` computes, stores and counts (log + `outcome_check.COUNTERS`), shows and pushes nothing. `on` shows it and pushes a mismatch. `AGENT_OUTCOME_CHECK_PUSH=0` keeps the badge, drops the push. Off: no `target` in the payload, nothing stored, outcome unchanged.

### 420.2 Data
- When a two-step confirm card is created (flag not off), `payload.preview.target = {to_confirm, effect, label}` (the clipped strings of the preview). The row is the source of truth: a restart between preview and confirm loses `_PREVIEWS`, not the target. Old rows have no `target`: `unknown`.
- After execution the verdict `{verdict, expected, found, field}` (strings clipped to 120, token values scrubbed, never the full result) is kept under `outcome_check` in the row's JSON payload (not in `result`, which stays the raw tool text). No migration. The row `status` stays `executed`.
- Clients: `outcome_check` is in the card / `GET /v1/app/approvals[/{id}]` only with the flag `on`; `GET /v1/app/approvals/{id}/outcome-check` returns it (404 when none or not `on`). Old clients ignore the field.

### 420.3 Algorithm (`outcome_check.py`, deterministic, no model, never raises)
1. Only `kind: mcp` confirm steps that ran (`ok`) and whose payload has `preview`. Failed call or no preview: `skipped`. Preview without `target`, or an empty target: `unknown`.
2. The server's target is read from structured result fields first (`da_confermare to_confirm oggetto item titolo title nome name`, top level and nested one level, also in lists; secret-keyed fields skipped). Structured fields decide: free text never turns a mismatch into a match.
3. `to_confirm` is a NAME compared whole (case, accents, spacing, a trailing `(year)` ignored; a 120-char clip compares on the clip). Equal: `match`. One name inside the other (`Alien` / `Alien 3`): `unknown` (amber: never green, never red). Different: `mismatch`.
4. No structured field: quoted names in the text («», "", “”) are compared the same way; unquoted text only matches when it contains the target, never mismatches (capitalised words are not names). Nothing to compare: `unknown`.
5. `mismatch` with `on`: the outcome title becomes «you approved X, the server acted on Y» (en/it/fr in `mcp_client/texts.py`), and the outcome push, which replaces the normal one (one push per approval, claimed once), bypasses the batch and chat-open suppressions (the push path has no quiet hours). The action is not reverted: no inverse is known. The undo log already records an approved MCP write as class `unknown` (§235), so nothing is claimed reversible. The model sees the same result text and history note as before.

Limit: a server that echoes the REQUESTED target while acting on another cannot be caught without its cooperation.

### 420.4 F1 residuals (approval policy; only matter while the policy is on)
- `apply()` refuses `auto`/`auto_after_first` (422 `approval_policy.not_read_only`) for a class whose tool the caller's own registry knows and which does not declare `readOnlyHint`; unknown server/tool is still allowed.
- F4: `""` is no longer an interactive channel. A turn that names no channel asks. Consequence: today's chat and REST turns carry no `channel` key, so with the policy on they ask until an entry point names its channel; `auto` is never widened by this change.
- `suspended` records keep the `auto_resume`/`eval`/`long_job` markers (`channel_markers`); `rebuild` restores them. Nothing else of the channel is stored; old records have no field.

### 420.5 Clients and tests
Web: `js/chat/outcome-badge.js` (green check / amber «not verifiable» / red text) in the outcome row. Compose: nullable `outcome_check` on the approval model, not drawn yet. Tests: `tests/test_outcome_check.py` (incident fixture, flat/nested, unknown, old row, hostile text, redaction, restart, one push, flag off, F1/F4), `mem0-dashboard/tests/outcome-badge.test.mjs`. Not verified: a live two-step flow on the server; the shadow run over a recorded day.
