# Operating ERI

Day-two documentation for a running instance: how to change its version, what
to do when something breaks, and what every setting means. For exposing the
stack safely (reverse proxy, OIDC, backups) read [`../deploy/README.md`](../deploy/README.md) first.

| Document | What it answers |
|---|---|
| [upgrade.md](upgrade.md) | Pinning `SB_TAG`, backing up, upgrading, how migrations run, rolling back. |
| [troubleshooting.md](troubleshooting.md) | Symptom, cause and fix for the problems the repo documents, plus how to read the logs. |
| [configuration.md](configuration.md) | What the common variables do, by section. The complete list of every variable is generated on demand, not stored in git: [how](configuration.md#complete-variable-list-generated). |
| [service-health.md](service-health.md) | The health card and pill: how the list builds itself from the configuration, states, how to add a service, scheduled-job freshness. |
| [env/README.md](env/README.md) | Every other environment variable, by area (brain-assist, ingest, APIs, integrations, ERI Code, host scripts, compose and tests): default and what it does. A new variable is documented there in the same PR. |
| [llm-context-telemetry.md](llm-context-telemetry.md) | Optional size-only row per model call (system, tools, messages, tool results, tokens, cache ratio), the bounded Prometheus counters and the dashboard file. Off by default. |
| [hardening.md](hardening.md) | Before ERI is reachable from anything but your own computer: what is safe by default, reverse proxy with TLS, VPN, firewall (Docker bypasses ufw), rotating every secret, what never to expose (ERI Code, hostd, docker-proxy), and a checklist with commands. |
| [providers.md](providers.md) | What is behind the calendar, tasks, notes and contacts (Nextcloud is one provider among others), how to choose per person, what turns off without Nextcloud, moving notes, an 8 GB install without it. |
| [update-signing.md](update-signing.md) | How `eri update` verifies who built the CLI (pinned Ed25519 key, mandatory signature), where the signing key lives, and how to rotate it. |
| [mailbox-connect.md](mailbox-connect.md) | Each person connecting their own mailbox (Gmail first), what is stored, revoking, what an administrator can and cannot do. |
| [mail-profiles.md](mail-profiles.md) | Several assistant addresses, each with a profile: prompt, read-only tools, reply mode, trusted/blocked lists, triage actions, project scope. |
| [mail-text.md](mail-text.md) | Readable mail text: links unwrapped, trackers and pixels removed, `MAIL_TEXT_CLEAN` switch and `raw` read. |
| [urgent-call.md](urgent-call.md) | The assistant rings a person for something urgent: turning it on, who may trigger it, quiet hours and limits, Do Not Disturb, the audit rows, the kill switch. |
| [video-calls.md](video-calls.md) | Video-call links for a guest: the LiveKit media server, turning it on, the link and its end-to-end key, password and waiting room, ports and Tailscale-only mode, limits, the kill switch, the user guide. |
| [mail-intake.md](mail-intake.md) | Owners forward documents (filed in Paperless) and broker orders (a Wealthfolio transaction after phone approval) to the assistant mailbox; verification recipe and rollback. |
| [mail-secretary-switch-on.md](mail-secretary-switch-on.md) | Checklist to hand an assistant mailbox to the stranger-facing secretary: server header check, aliases, per-call dry run, ceilings, baseline, 14-day watch, rollback. |
| [finance-orders-by-mail.md](finance-orders-by-mail.md) | Checklist for the first real trial of orders by e-mail: dry run, live, what to see, how to roll back an order. |
| [mcp-tokens.md](mcp-tokens.md) | A dedicated, least-privilege credential for each exposed MCP server instead of the shared service token: mint with `scripts/eri-admin`, set in `.env`, rotate with two slots, roll back. |
| [rag-purge-source.md](rag-purge-source.md) | Purge one switched-off source from the document index: dry run first, confirm with the exact name, what is not removed (the Markdown mirror, tombstones, backups). |
| [rag-relink-source.md](rag-relink-source.md) | Move indexed documents to their new identity in place (no re-embedding): mapping file, dry run with counts per person, apply with a backup, revert, what is not covered. |
| [calendar-repoint.md](calendar-repoint.md) | Switch every consumer of the old calendar server to the native calendar: the list, the flags, the order, the rollback. |
| [second-factor.md](second-factor.md) | Second factor: enrol with an authenticator app, the `off/admins/all` policy and its grace period, letting ERI see the provider's own factor, recovery and the host break-glass. |
| [finance-container-hardening.md](finance-container-hardening.md) | Read-only root, tmpfs, dropped capabilities, memory and process limits for the finance-agent container. |
| [archive-obtainium.md](archive-obtainium.md) | Installing ERI Archive (Android file manager) from its GitHub release with Obtainium: filters, permissions and what leaves the phone. |
| [notes-on-files.md](notes-on-files.md) | Notes and wiki on ERI Files: preparing the spaces, the migration, the settings, a check. |
| [eri-share.md](eri-share.md) | ERI Share in one page: the parts, the settings you decide, abuse and holds, checks, rollback. |
| [office-editor.md](office-editor.md) | Editing office documents in ERI Files through a separate editor service (WOPI): the flow, the network layout, the settings, an example compose file, turning it on and off. |
| [share-links.md](share-links.md) | Public download links on your own Pingvin Share X: service account, environment, security notes, check. |
| [demo-server.md](demo-server.md) | The demo server for store review: an isolated stack with invented data, one door, no egress, the review account, the nightly reset, a generic VPS runbook. |
| [share-gateway.md](share-gateway.md) | ERI Share: the public gateway for links to files, with a password and an expiry: compose, edge block, isolation, first test. |
| [share-abuse.md](share-abuse.md) | ERI Share: what stands behind the abuse address (fixed reply, owner copy, notify-only agent). |
| [booking.md](booking.md) | The public booking link: what a person sets up, reaching the page behind Caddy or a Cloudflare tunnel (base URL, trusted client-address header, dedicated host), anti-bot, visitor mail and its caps, retention, rollback. |
| [mail-client.md](mail-client.md) | ERI Mail, the mail client in ERI Brain (design stub, SPEC §941): per-mailbox `live`/`index`/`full` storage, where the store lives, the key file, what is never allowed. |
| [mail-web-client.md](mail-web-client.md) | The new ERI Mail web client: embedded in the Brain's Posta section or on its own tailnet-only host (Caddy and nginx blocks with an example host), what it keeps in the URL and the browser, remote content and links, the demo mode, rollback. |
| [google-gmail.md](google-gmail.md) | Letting ERI read a person's Gmail (read only) through «Connect Google»: the Google Cloud steps, the 7-day Testing trap, restricted scope and the 100-user limit, rollback. |
| [microsoft-mail.md](microsoft-mail.md) | ERI Mail on Outlook.com and Microsoft 365: OAuth only (no passwords), browser and device code sign-in, scopes, sealed tokens, what disconnect can and cannot revoke, the variables. |
| [google-drive.md](google-drive.md) | Letting ERI read a person's Google Drive folders (read only) through «Connect Google»: the Google Cloud steps (Drive API, `drive.readonly`), restricted-scope notes, what the person does. |
| [apns-setup.md](apns-setup.md) | Push notifications on iPhone: creating the Apple `.p8` key, where it goes on the server, the three variables, a sandbox test, TestFlight and production. |
| [notifications.md](notifications.md) | Which app shows which notification, what the lock screen shows, the three switches and how to roll each back, what to check on a phone. |
| [host-scripts.md](host-scripts.md) | The host cron scripts (`scripts/`, `scripts/graphify/`): the one local configuration file, what to put in it, how the drift check works. |
| [publish-eri-cli.md](publish-eri-cli.md) | Publishing a new `eri` CLI release on your server: build, copy the tarball, update `latest.json`, rollback. |
| [voices.md](voices.md) | How ERI speaks, giving it a voice of your own (reference audio, cloning profiles), and building and shipping the voice-cue pack («Good morning.», «One moment.») to the phones in any language; what the design cannot do yet. |
| [image-generation.md](image-generation.md) | Turning on `generate_image`: variables, who gets it, limits, costs, serving Qwen-Image-2.1 locally (stable-diffusion.cpp + llama-swap) or a cloud API. |
| [eri-architect.md](eri-architect.md) | Turning on ERI Architect: what it can and cannot do, the approval cards, secrets, the deny-list, rollback. |
| [temporary-chat.md](temporary-chat.md) | What a temporary chat keeps, what it turns off, and what ERI cannot promise (LiteLLM, the model's RAM cache, web search). |
| [map.md](map.md) | The Map tab's basemap: your own server's tiles by default, plugging an external provider, privacy, attribution, building the PMTiles extract. |
| [post-quantum.md](post-quantum.md) | Post-quantum status: what is hybrid (TLS, SSH, VPN), what is not and why, sealed-secret format and crypto-agility, how to verify. |
| [memories-from-documents.md](memories-from-documents.md) | How documents become memories, the proposals queue, and keeping a folder or a course out of the distiller (`nodistill`). |
| [modular-core.md](modular-core.md) | The three classes (core, assistant, add-ons), `ERI_MODULES`, `/v1/capabilities`, module toggles in Settings, the `eri-core` image and `ERI_ROLES`, topologies and container counts, one MCP image and how to split it. |
| [legacy-core-feeds.md](legacy-core-feeds.md) | `ERI_LEGACY_FEEDS`: the finance and health routes of the core API, kept behind one switch; ingest sources from connectors. |
| [browser-crawler-cdp.md](browser-crawler-cdp.md) | The optional, off-by-default Chromium for an external crawler that speaks CDP: isolated from ERI's browser, egress through `browser-egress`, token, networks, limits, rollback. |
| [model-names.md](model-names.md) | Connecting an LLM endpoint and choosing the models. |
| [privacy.md](privacy.md) | Where your private data goes. |
| [finance-native.md](finance-native.md) | ERI Finance in native mode (and the service's [log policy](finance-native.md#logs-no-query-string-no-body): no query string in any access line), with [portfolio](finance-portfolio.md), [portfolio store](finance-portfolio-store.md), [plan](finance-plan.md), [books](finance-books.md), [market data](finance-market-data.md), [host jobs](finance-cron.md), [history import](finance-history-import.md) and [cutover](finance-cutover.md). |
| [finance-weekly-brief.md](finance-weekly-brief.md) | The weekly portfolio brief (`finance-weekly` job): figures from the finance view, risks, ranked news, a page in the Brain and one notification. Off by default. |
| [finance-app-login.md](finance-app-login.md) | Signing in from the ERI Finance phone app: the one redirect address to add at the identity provider, deploy order, check, failures, rollback. |
| [google-calendar-mirror.md](google-calendar-mirror.md) | The Google calendar mirror: operator guide. |
| [vikunja-migration.md](vikunja-migration.md) | Migrating tasks from Vikunja to CalDAV (optional). |
| [web-messages.md](web-messages.md) | Web Messages (Matrix): host steps. |
| [messages-web-client.md](messages-web-client.md) | ERI Messages on its own address: sign-in proxy, Caddy block, redirect URI, CORS and the `MESSAGES_WEB_URL` setting (generic example host). |
| [tool-display.md](tool-display.md) | Showing progress from an external tool (`display`). |
| [crews-real-runner-check.md](crews-real-runner-check.md) | Checking a crew's coding slot on the real ERI Code runner. |
| [voice-test-recordings.md](voice-test-recordings.md) | Test recordings: ERI's voice in noise. |
| [rename-rag-table.md](rename-rag-table.md) | Renaming the RAG table: rollout and host checklist. |

Related:

- [`retention.md`](retention.md): tiered retention of raw data and keeping it out of backups.
- [`../deploy/README.md`](../deploy/README.md): reverse proxy, OIDC, backup and restore, pinning third-party services.
- [`../install/quickstart.md`](../install/quickstart.md): the first installation.
- [`../../.env.example`](../../.env.example): the source of truth for variables.
