# Developer guides

These guides are task-oriented and written for people who fork ERI,
and for the AI coding agents they work with. Read [`AGENTS.md`](../../AGENTS.md)
first: it has the repo map, the exact CI commands and the hard rules. These
pages assume you have read it.

| Guide | Read it when you want to… |
|---|---|
| [getting-started.md](getting-started.md) | set up a development environment for the part you touch, and see how a pull request from a fork is checked |
| [good-first-issues.md](good-first-issues.md) | pick a small, well-bounded first job |
| [architecture.md](architecture.md) | understand how the services fit together, and follow one request through brain-assist |
| [connectors.md](connectors.md) | bring a new external service (bookmarks, notes, photos…) into the brain |
| [tool-servers.md](tool-servers.md) | build a new specialised agent backed by its own tool server, like `finance-agent` |
| [integration-contract.md](integration-contract.md) | know what a public integration must ship (native-interface connector, scoped token guide, tool catalogue, approval classes, fake server, conformance check, privacy), with Wealthfolio as the reference |
| [brain-assist-tools-and-agents.md](brain-assist-tools-and-agents.md) | add a built-in tool to the assistant, or ship an agent preset |
| [android.md](android.md) | change or add an Android app or a `core:*` module |
| [emulator-lab.md](emulator-lab.md) | smoke-test the Android apps on a throwaway emulator (no phone) |
| [eri-finance-app.md](eri-finance-app.md) | work on the ERI Finance mobile app: modules, demo mode, privacy, roadmap tied to the server slices |
| [ios-mac-verification.md](ios-mac-verification.md) | the first Mac session for the four iOS apps (checklist; script: `scripts/ios-verify-all.sh`) |
| [wiki-in-files.md](wiki-in-files.md) | move a wiki into ERI Files (per-wiki store record, the move tool and its rollback) and share it |
| [dashboard.md](dashboard.md) | change the web UI (tabs, chat, i18n) |
| [messages-web-app.md](messages-web-app.md) | see how an «app on its own address» is built (Mail, Finance, Files, Messages) and what the Messages page reuses |
| [ui-parity-web-vs-app.md](ui-parity-web-vs-app.md) | see what the web chat and agent screens have that the apps lack (and the reverse), with priorities |
| [eval.md](eval.md) | write or run an answer-quality eval case (fixtures, memories, writes, repetitions, smoke set) |
| [eval-ab.md](eval-ab.md) | compare two models or two prompts on a fixed synthetic set (`scripts/eval/run.py`, no ERI needed) |
| [manual-device-checklist.md](manual-device-checklist.md) | run the 15 by-hand checks on real devices after a release (30 minutes; also for contributors) |
| [ci-for-humans.md](ci-for-humans.md) | read the whole CI flow in ten lines and a red run in a minute |
| [ci-policy.md](ci-policy.md) | know what CI runs when, and what to run locally first (`scripts/precheck.sh`) |
| [smoke-test.md](smoke-test.md) | `scripts/smoke-files-share-search.sh`: Files, the share gateway and search as containers, upload to release |
| [ci.md](ci.md) | main built from two green PRs can still be red: the post-merge guard, merge queue and up-to-date options |
| [testing-and-ci.md](testing-and-ci.md) | write offline tests, read a red CI run, add a service to the image pipeline |
| [brain-assist-split.md](brain-assist-split.md) | plan to split brain-assist by area, with the measured boundaries and what stage 1 (import cycle) did |
| [code-quality-notes.md](code-quality-notes.md) | know what the 2026-12 code-quality audit left deliberately undone (cycles, god functions, status codes, hooks) |
| [developer-knobs.md](developer-knobs.md) | variables only tests and benchmarks read (golden files, benchmarks, test doubles), and the operator-chosen name patterns |
| [agent-ledger.md](agent-ledger.md) | understand or extend the shared per-project record of what agents tried (API, MCP tools, scope and trust rules, how to turn it on, the personal-memory extension) |
| [security.md](security.md) | touch identity, credentials, outbound HTTP or write operations |
| [privacy-guard.md](privacy-guard.md) | understand why a commit/push was blocked for personal data, or set the guard up on your machine |
| [deploy.md](deploy.md) | run your own instance |
| [demo-server.md](demo-server.md) | set up a public demo instance for store reviewers |
| [settings-smoke.md](settings-smoke.md) | run or extend the headless Settings smoke test |
| [queri-plugin-registry.md](queri-plugin-registry.md) | add a QuERI (`eri`) command or feature without touching shared files |
| [graphify-update.md](graphify-update.md) | run the bounded nightly code-graph update |
| [ios-build-ci.md](ios-build-ci.md) | build-check the iOS apps in CI and release them to TestFlight from GitHub |
| [testflight.md](testflight.md) | archive and upload an iOS app from the Mac (the fallback path) |
| [apple-ids-needed.md](apple-ids-needed.md) | the Apple identifiers and profiles an account holder creates once |
| [go-public-checklist.md](go-public-checklist.md), [going-public.md](going-public.md) | the GitHub settings the workflows depend on, and the runbook of the switch to public (done) |
| [pinning.md](pinning.md) | add or bump a dependency, a base image or an action (everything is pinned) |
| [third-party.md](third-party.md) | register of vendored, patched and pinned third-party components, the periodic review and the Pi compat gate |
| [toolchains.md](toolchains.md) | the shared offline toolchain cache of the sandboxes: manifest, weekly update, Swift/xtool, the iOS SDK step, the agent catalog |
| [rust.md](rust.md) | add or change Rust code: the `rust/` workspace, toolchain, dependencies and licences, golden files, logs, CI jobs, images |
| [eri-search-gaps.md](eri-search-gaps.md) | what exists and what is missing of ERI Search (the web-search gateway), with the order of the remaining work |
| [eri-files-pdf-engines.md](eri-files-pdf-engines.md) | the PDF engines compared for the Files app (platform renderer, PDFium, MuPDF): sizes and licences, nothing decided |
| [eri-files-web-versions.md](eri-files-web-versions.md) | the web page of ERI Files: the Versions dialog of a file and the restore |
| [eri-files-wopi.md](eri-files-wopi.md) | the WOPI host of ERI Files: edit sessions, tokens, proof, locks, saves as versions, blank documents; off by default |
| [eri-files-web.md](eri-files-web.md) | ERI Files in the web dashboard: the menu entry and the screens of `files.html`, which route each one uses |
| [eri-files-folder-sharing.md](eri-files-folder-sharing.md) | plan (not built): sharing one folder with a person, on the server; before S5 of the Files app |
| [eri-files-web-sharing.md](eri-files-web-sharing.md) | the web page of ERI Files: the Shared section (offers, shared with me and by me, devices) and the Share with people dialog |
| [rag-api-freeze.md](rag-api-freeze.md) | change the Python `eri-rag-api` while the Rust data plane (D3, D4) is ported: what is frozen, the exceptions, the dates |
| [eri-files.md](eri-files.md) | run or change ERI Files (F1): volumes, the commit path, the WebDAV roots, auth, the pipeline, the href test, the commands |
| [eri-files-web-admin.md](eri-files-web-admin.md) | the web page of ERI Files: the Admin section (counters, anomalies, public-link settings) and Read again |
| [eri-pim.md](eri-pim.md) | native contacts and calendar (P0): architecture, schema `pim`, codecs, plain-file mirror, invitations only through a gate, never from data movement |
| [eri-pim-contract.md](eri-pim-contract.md) | what `/v1/crm` and `/v1/calendar` must keep giving, consumer by consumer, with the golden files in `shared/pim-golden/` |
| [native-vs-connectors.md](native-vs-connectors.md) | check that choosing the native module is a choice: per module, the selector, the states, the defaults, and the test that proves the external path still works |
| [eri-export.md](eri-export.md) | export every module as plain files with a manifest: the exporter kinds, `verify`, the restore hook contract |
| [eri-pim-twoway-sync.md](eri-pim-twoway-sync.md) | two-way sync of the native calendar with external calendars (CalDAV, Google Calendar API, Microsoft Graph): engine contract, write grant, conflict policy, invitation safeguards, adapter interface |
| [eri-pim-roadmap.md](eri-pim-roadmap.md) | the people side of Contacts: relationships and a family tree, interactions and commitments, proactive proposals, the photo link, approved outbound messaging; with the data model that is ready for the first of them |
| [eri-contacts-c5-outbound.md](eri-contacts-c5-outbound.md) | approved outbound WhatsApp messages (Contacts C5): the approval-card contract, the rules, consent notes and the manual checklist; off and unreachable until a reviewed wiring PR |
| [eri-pim-push.md](eri-pim-push.md) | WebDAV Push for the native PIM: the requirements and tests first (idempotent registration, owner-only delete, SSRF-safe push addresses, expiry ceiling, nothing announced that is not sent); not built |
| [eri-pim-dav-devices.md](eri-pim-dav-devices.md) | check the CardDAV listener on real phones and Macs: accounts, what to look for, what to record, with invented data |
| [eri-finance-plan.md](eri-finance-plan.md) | ERI Finance: what is built, decisions taken, remaining slices with acceptance criteria, open questions |
| [eri-finance-cashflow.md](eri-finance-cashflow.md) | ERI Finance cash flow (design, nothing built): spendable, reserves for annual costs, forecast with bands, year view and trend alerts, inside the Budget zone |
| [eri-files-scanner.md](eri-files-scanner.md) | the document scanner of ERI Files: engine decision (pure Kotlin + CameraX, no Play services), editing, PDF, quality check |
| [eri-files-scan-print.md](eri-files-scan-print.md) | network scanners (eSCL) and printers (IPP, system print) in ERI Files: protocols, platform limits, security, what is built |
| [eri-files-share-links.md](eri-files-share-links.md) | ERI Share: public links to files (and, later, to reports of other modules): threat model, the separate gateway, the owner API, the runbook |
| [eri-files-web-held-links.md](eri-files-web-held-links.md) | the web page of ERI Files: release a held public link and read its access report |
| [share-sources.md](share-sources.md) | Sharing with a link things that are not in ERI Files (an artifact, a Brain document, later mail, photos, exports): copy into the person's Files, then share; the adapter contract |
| [share-gaps.md](share-gaps.md) | ERI Share audit: the binding decisions, what is done with its evidence, and the gaps still open |
| [public-exposure.md](public-exposure.md) | put any ERI service on the Internet safely: the threat model, the publication profile every public service must meet, the blast-radius table and the checklist for a new one |
| [gradle-dependency-verification.md](gradle-dependency-verification.md) | sha256 of every Gradle/Android/iOS dependency, how to regenerate it, what it does not cover |

The sources of truth these guides point to:

- [`docs/brain-assist/SPEC.md`](../brain-assist/SPEC.md): the contract between brain-assist and its clients, in numbered sections (§), one file each in `docs/brain-assist/spec/`.
- [`docs/adr/`](../adr/): architecture decision records.
- [`packages/brain_core/connectors/CONTRIBUTING.md`](../../packages/brain_core/connectors/CONTRIBUTING.md): the connector template.
- [`docs/i18n.md`](../i18n.md): dashboard translations.
- [`docs/translating.md`](../translating.md) and [`i18n/README.md`](../../i18n/README.md): add a language, central i18n source; [`weblate/README.md`](../../weblate/README.md): Weblate setup (hosted Weblate, libre-hosting approval pending).
- [`apps/brain-android/README.md`](../../apps/brain-android/README.md): the Android build in depth.
- [`docs/deploy/`](../deploy/README.md): reverse proxy, OIDC, backups.
