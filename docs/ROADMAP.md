# Roadmap

**State on 2026-11-30, with the later changes marked.** Some «in flight» items below have since merged: `git log` is the authority. What is in `main`, what is in flight, what is parked, what is decided. Every line points to the SPEC section (`docs/brain-assist/SPEC.md`), the design record (`docs/design/`) or the pull request it comes from, so you can check it. «In main» means merged; it does not mean «rolled out on every install»: many features are behind a flag that is **off by default** and say so. The design record is the long form; this page is the short one.

## In main

**Apps**
- **Android**: ERI Brain, Chat, Note, Task, Message and Telefono, one release per app, tagged `<app>-v1.1.N` (for example `chat-v1.1.24`), signed, with a stable and a dev (pre-release) channel; install with [Obtainium](guide/obtainium.md). Chat and Brain are the core, Note and Task light companions, Message and Telefono optional personal extras. Work is not an app: it is the projects and tickets view (see [ERI Chat](guide/eri-chat.md#eri-work)).
- **iOS**: ERI Brain, Chat, Note and Task, written in the shared Kotlin core with Swift hosts. They run on the simulator and, since 2026-12-03, in internal TestFlight testing on physical devices; not on the App Store yet (`docs/dev/ios-mac-verification.md`); one sign-in for the four apps through a shared Keychain group (SPEC 770), push through APNs (`docs/operate/apns-setup.md`), App Shortcuts, widgets, TestFlight tooling (`docs/dev/testflight.md`). No App Store release is recorded in the repository; the TestFlight upload script refuses to run without the owner's explicit go for each build.
- **Desktop** (Tauri): Chat, Brain, Note and Task (`0.3.2`), a GitHub **pre-release**. Native notifications, automatic updates, Keychain / Credential Manager, an offline read-only copy, Handoff and Spotlight, the computer-control channel with approvals and a STOP button (SPEC 761-766, 673-680; today it carries one tool, `computer.device_info`, files / commands / screen are a later phase). Developer ID signing and notarization are secret-driven (SPEC 762): without the secrets the build is unsigned.
- **ERI Message** (messaging, Matrix based) with calendar, task and contact cards, Instagram as a source, and a generic bridge proxy (SPEC 362, 706-708, 719-721).
- **Notifications**: one owner app per event, one exit, private lock screen (SPEC 769); deduplication, synced dismiss and a digest (SPEC 775).

**Assistant and memory**
- **Temporary chat** that saves nothing, on Android, iOS and web, with agents, Deep Search, phone tools and a five-minute reconnection (SPEC 713).
- **Image generation**, off by default (SPEC 711, 712, 717, 718).
- **Tool packs** and agents that declare only their own tools (SPEC 692, 745, 751); a thinking budget for the local model (SPEC 696).
- **Memories from documents**: classify, extract per fact, verify against the text, a review queue and a daily «is it still true?» (SPEC 729-733, `docs/operate/memories-from-documents.md`).
- **Answer quality**: the in-ERI eval with a smoke set and a registry coverage test (SPEC 162, 742, `docs/dev/eval.md`), shadow verification of answers (SPEC 698). The model-level A/B eval is in flight (below).
- **Pocket pack**: `GET /v1/app/offline-pack`, one versioned JSON (person, main contacts, pinned and recent memories, open tasks, 30 days of calendar, key documents) with a cursor for incremental pulls; the server side only, the apps do not download it yet (SPEC 898).
- **Cloud models**: bring-your-own-key providers, Mistral as the fifth (SPEC 773).

**Coding**
- **ERI Code** in the apps and web; **QuERI**, the `eri` command line (`0.5.0`): sub-agents in separate git worktrees, models by role, ACP for editors, hooks with folder trust, local-model and own-key sources that need no ERI server (SPEC 668-670, 675, 776, 777, 780, 782, 786).
- **Remote control of a QuERI session**: the server side and the CLI side are merged (SPEC 771, phases 1a and 1b); off by default (`CODE_CLI_REMOTE`).
- **Kanban**: the project board on work tickets in ERI Brain's Progetti and ERI Task (SPEC 778).

**Project**
- **Conversational setup** (SPEC 838): the Settings chat with a closed toolset and no transcript, the secure secret card on web, QuERI `/secret` and project secrets in ERI Code, the discovery file and typed host changes (8 of 12 kinds). The installer ships a local model (`--with-models`, tiers by hardware). Status on 2026-12-12: server, web, CLI and Code are in `main`; `SECRET_CARD` is on in production, `SETUP_HOST_CHANGES` is off. The card is in the Android and iOS apps since 2026-12-12 (SPEC §838.12; not yet verified on a device). **Not built:** 4 host-change kinds, the §3.6 «key pasted in a normal chat» guard, `probe_summary` for connectors other than Paperless. Phase-by-phase table: `docs/design/2026-11-17-conversational-setup.md` §20.
- **Modular install** (December 2026): the `memory`, `essential` and `full` profiles, memory alone in two containers, the core image with roles ([Modular install](operate/modular-core.md)). **Admin settings in the dashboard**: module toggles, modes, mailboxes and retention, with the environment winning and locking a field (SPEC 837.8). **Agents' mailboxes**: a read-only view of what each agent did with each mail (SPEC 941.5F).
- CI: light checks on every push, `scripts/precheck.sh`, fail-fast.
- Licence moved to MPL-2.0 with no DCO and no CLA (ADR 0011, supersedes ADR 0010).
- English by default for the server, the web catalog and the prompts (`5f37d9c87`); AGPL-3.0-only with DCO (#341, since replaced by MPL-2.0).
- A public-launch runbook and scripts (`docs/dev/going-public.md`). The repository is public (MPL-2.0).

## In flight (open pull requests on 2026-11-30)

- **QuERI remote, the last clients**: drive a session from the web (`6a689dec4`) and from ERI Chat (`c9a084df4`), SPEC 771 phases 1c and 1d.
- **Session board**, the agent's own Kanban, off by default (#910, SPEC 779).
- **Standard providers, ERI without Nextcloud**: CardDAV and DAV discovery, per-person contact sync (#911, SPEC 784).
- **Secure defaults when the install is exposed** (#912, SPEC 788).
- **ERI Writing Tools**, block 1: a text-transform endpoint and Mac Quick Actions (`24c91e8b5`).
- **Desktop apps with a model of this computer and own API keys** (SPEC 789): implemented in the desktop app (`apps/eri-desktop/README.md`, `local_model/`); remaining work is tracked in the spec.
- **Offline docs search for the local coding model** (#900, SPEC 781); **hands-free voice in the temporary chat** (#901, SPEC 713.17).
- **English docs**: English twins of the Italian docs and a language ratchet (`331f63c78`).
- **Model-level A/B eval**: a fixed synthetic set to compare two models or two prompts (#915, SPEC 790).

## Parked (decided, not started)

- **Credential hand-off** (let the assistant log in to a site with an item chosen from the person's password manager, the model never seeing the secret). Design: `docs/design/2026-11-16-credential-handoff.md`. Done: the server half, flag off (SPEC 232), and the Vaultwarden-client spike (GO with conditions). Parked on 2026-11-16 because the rest takes too many resources for now (shared Rust core, then Android, iOS, desktop and web clients, about 55 person-days in all). Decisions already taken: unlock by the person (biometrics or the device passcode) on their own device, exact-host origin matching, mobile + desktop + web, a 4-digit app PIN only as a fallback for devices with no lock of their own and only with hardware-counted attempts, banks and payments excluded.
- **Local DAG planning**: the first benchmark was negative and v1 is **not built** (`docs/design/2026-11-15-local-dag-planning.md`, §7). The second benchmark (history padded to 14-40k tokens, tasks of 30+ steps) is the only thing that would reopen it.

## Next, when there is room

- **Crews: Experimental to Beta** only after a proof on the real ERI Code runner (`docs/operate/crews-real-runner-check.md`).
- **A cost cap for scheduled Crews.** Today a scheduled Crew run records no tokens or steps and is not bound by the per-run caps of agent autonomy (8 steps, 600 s, 60 000 tokens).
- **Quiet hours for cron jobs and Crews.** The 22:30 to 07:30 default applies to event triggers only.
- **Event funnel**: turn on the mail shadow mode for 14 days, then decide on the promotion path (`docs/design/2026-11-15-event-funnel-triage.md`).
- **Undo log**: `UNDO_LOG` is off by default; turn it on for a week, then apply the decision rule in `docs/design/2026-11-15-action-undo-log.md`.
- **A first real baseline of the model eval** on the model that serves the install, and again before any model or prompt change (`docs/dev/eval-ab.md`). It needs the GPU free, so it is a scheduled night, not a CI job.
- **iOS**: a TestFlight round on real devices, then the store; Live Activity and controls are not done (widgets and App Shortcuts are).
- **Editions** (decided 2026-12-03): ERI Brain stays a standalone product; a Team edition comes later as a separate product, not a toggle. The work/personal fence in the apps is being removed.
- **Licensing follow-ups** (`docs/legal/licensing-notes.md`, §5): REUSE coverage of non-source files (SPDX headers on source files are done), the Gradle licence report before the first store release.

## Open items in the code

The few places where the code says "not yet" carry `TODO(roadmap: <id>)`; each id is below.

**Release and CI**
- `go-public-release-env`: `android-release.yml` now uses the `release` environment (secrets moved); still open: the required reviewer (after the switch to public) and `desktop-release.yml` (move the `APPLE_*`/`TAURI_SIGNING_*` secrets, then add `environment: release`) (`.github/workflows/android-release.yml`, `.github/workflows/desktop-release.yml`, `docs/dev/go-public-checklist.md`).
- `smoke-spazi`: the settings smoke test skips the `spazi` section behind its flag; add a fixture for `/v1/spaces` and turn the flag on (`eri-brain-dashboard/tests/smoke/settings_smoke.py`, `docs/dev/good-first-issues.md`).

**Apps**
- `messaggi-call-buttons`: the call, video and menu buttons of the chat header are no-ops; ERI Message is a bridge, not a dialer (`apps/brain-android/app-messaggi/.../ui/ConversationScreen.kt`).

**Assistant**
- `news-spoken-audio`: the spoken news script is generated, but nothing turns it into audio (`docs/brain-assist/spec/0096-eri-news-the-filtered-stream-and-the-morning-evening.md`).

## Decided

- **Licence**: MPL-2.0, no DCO, no CLA (ADR 0011; before it AGPL-3.0-only with DCO, #341).
- **Going public** (done: the repository is public): with the full history, so that pull requests, releases and download URLs keep working; a squashed copy was rejected (`docs/dev/going-public.md`, decision A).
- **No DAG planner v1**, and the lazy-escalation nudge stays off, on the evidence of the benchmark (`docs/design/2026-11-15-local-dag-planning.md`, §7.2).
- **Remote control of QuERI** trusts the VPN and the owner's own devices only; approvals stay, according to the permission mode the owner chose (SPEC 771).
- **Merging**: one feature, one pull request, merged one at a time with the classic CI (`docs/dev/ci-policy.md`).
