## 431. Outcome badge on history rows, and a real «unanswered question» signal in Serve a te (2026-11-22, branch `feat/agents-w0w1-fix`)

Closes two gaps left by §420 (W0) and §421 (W1). Both stay behind their flags (`AGENT_OUTCOME_CHECK=on`, `NEEDS_YOU_ENABLED`); with the flags off nothing changes.

### 431.1 Outcome check in the stored history event

Cause: §420 put `outcome_check` on the approval card and on `GET /v1/approvals/{id}`, but the compact outcome entry written into the conversation (`autoresume._event`, the record history returns as `event` / `approvals[]`) was built from the row without it, so a reload or a second device showed no badge. Fix: `_event` adds `outcome_check` for an `mcp` approval that is `executed` or `failed`, only when `outcome_check.visible()` says so (flag `on`, a stored verdict that is not `skipped`). It re-reads the row, because the verdict is stored right after the call. Older entries, `shadow`, other kinds and denied/expired rows carry no key. The clients already read `event.outcome_check` (web `outcomeRow`, shared `ApprovalOutcome.of`, drawn by `OutcomeCheckBadge` in Android and iOS) with the same look as the live badge, so no client change was needed; an entry without the key renders as before. Entries written before this change stay without a badge (the verdict is not back-filled).

### 431.2 Unanswered ask cards

Cause of the `degraded`/missing signal: the §421 collector read the 15 newest conversations one by one (no index), stopped at 24 h, listed a question the second it was asked (while the live card was still on screen) and gave a vague title with the wrong «since» (the conversation's `updated_at`).

Now `SqliteStore.unanswered_asks` is ONE read: the person's conversations (by owner and `updated_at`) joined to their current leaf message by primary key, keeping the leaves that are assistant messages with `meta.ask`. The collector keeps only those asked between `NEEDS_YOU_ASK_DAYS` ago (default 7, 1..30) and `NEEDS_YOU_ASK_GRACE_S` ago (default 900), applies the chat list's visibility (not archived, no other member's secretary chat), and emits one item per conversation, id `ak:<conversation>` (de-duplicated by the existing id merge), `since` = when the question was asked. The title says what, where and for how long: «ERI has been waiting for your answer in «Trip» for 3 h: Which month do you prefer?» (it, en, fr); the single action is opening that conversation, where the card is answerable. The item leaves when the person answers, because the branch then ends on her message. Personal space only, as before; secrets in the question are redacted by `clean`.

### 431.3 Tests, and what is NOT verified

`tests/test_outcome_check.py::test_history_event_carries_the_verdict_only_with_the_flag_on`; in `tests/test_needs_you.py` the ask card after the grace until answered, not-yet-waiting / too old / other person, two conversations oldest first, redaction. **Not verified:** a real server with the flags on, the badge on a reloaded history row in a browser or on a device, query time on a large production history.
