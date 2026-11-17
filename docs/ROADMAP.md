# Roadmap

What is parked or next, in rough order. Dated entries say who decided and why. This is a short list on purpose: the design record lives in `docs/design/` and `docs/brain-assist/SPEC.md`.

## Parked (decided, not started)

- **Credential hand-off** (let the assistant log in to a site with an item chosen from the person's password manager, the model never seeing the secret). Design: `docs/design/2026-11-16-credential-handoff.md`. Done: the server half, flag off (SPEC §232), and the Vaultwarden-client spike (GO with conditions). Parked on 2026-11-16 because the rest takes too many resources for now (shared Rust core ~10 days, browser-agent side done, Android ~10-12, iOS ~8-10, desktop ~6-8, web ~7-9, review ~3-5). Decisions already taken: unlock by the person (biometrics or the device passcode) on their own device, exact-host origin matching, mobile + desktop + web, a 4-digit app PIN only as a fallback for devices with no lock of their own and only with hardware-counted attempts, banks and payments excluded.

## Next, when there is room

- **Conversational setup** (the installer only sets up the base stack and a local model; everything else is configured in a Settings chat that saves no transcript, with pasted API keys captured server-side before the model sees them). Design: `docs/design/2026-11-17-conversational-setup.md`. Proposed 2026-11-17, not started: phase 0 is a benchmark of the local model on tool calls, then the ephemeral chat with 3-4 connectors, the installer's local-model profile, model providers, diagnostics, invites. Open questions for the owner are in §6.4.
- **Local DAG planning, second benchmark**: the first result was negative (`docs/design/2026-11-15-local-dag-planning.md`, §7). Repeat with a history filled to 14-40k tokens and tasks of 30+ steps; build «arm D» (prune old tool results) only if the plain loop degrades there and D recovers it.
- **Event funnel**: turn on the mail shadow mode for 14 days, then decide on the promotion path (`docs/design/2026-11-15-event-funnel-triage.md`).
- **Undo log**: turn on `UNDO_LOG` for a week, then apply the decision rule in `docs/design/2026-11-15-action-undo-log.md`.
- **iOS**: verify the four apps on a Mac (`docs/dev/ios-mac-verification.md`), then push (pull-first, then APNs) and the Assist equivalents (App Shortcuts, controls, Live Activity).
- **Licensing follow-ups**: a source-offer link for the AGPL network clause, an SPDX/REUSE header sweep, the full Gradle licence report before the first store release (`docs/legal/licensing-notes.md`).
