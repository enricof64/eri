# ERI Mail M6 (AI): gap list and delivery plan

Source: the roadmap (`docs/design/2026-12-eri-mail-roadmap.md`, row M6 and section 6), SPEC section 941, `docs/dev/eri-mail-ai-api.md`.
Merged before this plan: the core seam, the sealed vault, summaries, triage, screening, reply drafting and style learning, the agents page and
Explain, and the attachment text index (off). All of it proposes; nothing sends, moves, deletes or marks mail.

## What is dry-run only or missing

| Item of M6 | State today | Gap |
|---|---|---|
| Smart inbox live | `assist/mail_triage.py` is a separate, read-only IMAP job (`MAIL_TRIAGE_MODE` is `off` or `dry_run`, no live mode, a test pins `mailbox_write=False`). The M6 triage (`mailclient/ai/triage.py`) gives verdicts on request only. | No triage after sync, no labels or priorities, no rollback, no rule that can use a verdict. **PR 1.** The old job stays as it is: its replacement is the M6 layer. |
| Screener | Suggestions and ready rules exist (`suggest_screens`, agents page). | Relationship signals (contact, replied before) are not wired: every suggestion is previewed before it runs. Waits for the core contract; not in this slice. |
| Thread summaries | Done, cached, sealed. | Nothing for M6. |
| Reply from a prompt | Done, with the no-invented-commitment guard. `port.context` returns `[]` in-process. | Brain, CRM and calendar context are not wired; cloud use is per mailbox (`audience.ai_cloud`), not per feature. **PR 2.** |
| Smart replies | Missing. | Short suggestions (2-3 one-line replies) per message. **PR 2.** |
| Extraction proposals | `extraction` is a setting; nothing extracts. | Dates, tasks and commitments as proposals. **PR 3.** |
| Opt-in semantic index | `mailclient/semantic.py` exists; no per-mailbox opt-in over the AI vault. | **PR 4.** |
| Daily brief section | Missing. | **PR 4.** |
| Agent reads from the store | Agents read through the existing agent routes. | Covered by PR 4 (brief) and the vault; no new write path. |

## Decisions

- The existing defaults (`enabled`, `triage: on`, `summaries: auto`) are merged contract for on-demand features and stay. Live work is a new
  operator flag plus a new per-mailbox setting, both off.
- Labels and priorities are local tags (`ai:<label>`, `prio:high|low`) in the mailbox's own store, in a namespace the AI owns, so a rollback
  removes exactly what it added. No provider write exists in this layer.
- Auto-apply is only through the rules engine (condition `ai_label`), whose gates (created disabled, preview before enable) are reused.
- Each PR keeps its switch off by default, uses the local model, logs only counts and durations, and ends in a person's approval.

## Order

1. **Triage live** (this PR): flag, setting, after-sync scan of new mail, proposals, accept and dismiss, rollback, rule condition, bench gate.
2. **Smart replies and reply from a prompt with context**: the context reads (Brain, CRM, calendar) behind `port.context`; a per-feature cloud
   setting (BYOK), local by default; guard tests.
3. **Extraction proposals**: calendar, task and CRM commitment proposals; created in the other modules only after the person approves.
4. **Daily brief section and the opt-in semantic index**: local embeddings, per mailbox, sealed like bodies.
