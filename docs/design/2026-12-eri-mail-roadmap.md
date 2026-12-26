# ERI Mail roadmap: from a beta tab to a first-class mail product (2026-12-22)

Status: **roadmap and design direction only; nothing here is built by this change.** It builds on SPEC §941
(`docs/brain-assist/spec/0941-eri-mail-native-web-mail-client-over-any-provider.md`, «ERI Mail») and does not restate it:
this document says **what changes** in light of the owner's wider vision (a dedicated web client, phone apps, offline mail on the
device, Microsoft accounts, Google-grade AI), **what the outside world allows** (Google and Microsoft rules, checked on
2026-12-22 with sources) and **in which order** to build it. Where this document and §941 disagree, this document records the
newer direction and §941 must be updated in the PR that implements the slice.

All names and figures are generic. No real host, address or account appears here; `alice` and `bob` are the repository's
placeholder people.

## 1. Where ERI Mail is today (read on `origin/main`, 2026-12-22)

**Built (behind `MAIL_CLIENT_ENABLED`, off by default).** §941 slices 1, 2, 3 and 5 are merged; the read-only agents' mailbox view
(§941.5F) too.

| Layer | What exists | Where |
|---|---|---|
| Contract and adapters | `MailBackend` (folders, list, thread, message, attachment, search, changes, estimate) with a **Gmail API** adapter and a generic **IMAP** adapter; a write contract (`MailWriter`: read/unread, star, archive, trash/restore, spam, move, labels; **no permanent delete, no send**) | `brain-assist/assist/mailclient/` (~6.5k lines of Python, 30 modules) |
| Store | per-mailbox encrypted SQLite (AES-GCM under a per-mailbox key, key file on the host), `live` / `index` / `full` copy modes, backfill job with lease, pause, throttle, retry, mbox/NDJSON export, crypto-shred on delete | `mailclient/store.py`, `crypto.py`, `jobs.py`, `backfill.py`, `manage.py` |
| Rules | ERI-side rules engine with preview-before-enable, compilers to Sieve and to Gmail filter objects (display only, not installed) | `mailclient/rules*.py` |
| Writing assistant | draft, polish, translate, shorten, lengthen, three options, summary, «who is waiting for my answer»; proposals only, local model by default, cloud only per-mailbox opt-in | `mailclient/assist.py` |
| Web UI | «Posta» tab in the Brain dashboard: three panes, smart views from triage, search syntax, cleaned text, sandboxed formatted view, attachments through the gate, Storage and Rules screens, keyboard shortcuts | `eri-brain-dashboard/js/mail/` (~1.7k lines, vanilla JS) |
| Compose and send | the **e-mail card** (§263): ERI prepares, the person presses Send inside a 10-second undo window; IMAP/SMTP send; card also in ERI Chat Android/iOS (§281) | `assist/mail_card.py`, `:core:chatui` `mailcard` |
| Connect | per-person mailboxes in the connector registry (secrets sealed with the connector key, §32/§311), provider catalog, safe connection tester; Google sign-in with per-feature consent (`gmail_readonly`, `gmail_modify`, `gmail_compose`, `gmail_send`, `gmail_settings`), refresh token sealed in the Brain API, short-lived access token per call (§824) | `packages/brain_core/mail_*.py`, `eri-brain-api/brain_api/google_*.py` |
| Agent side | tools `mail_accounts`, `mail_search`, `mail_read`, `mail_show`, `mail_triage`, `mail_send` (card only for a person's mailbox), attachment tools through the sandbox (§844); triage noise filter (§820); assistant mailbox profiles and auto-reply (§845); owner intake that files forwarded documents and proposes portfolio transactions (§858); scheduled mail delivery (§899) | `brain-assist/assist/mail_*.py`, `tools/mail*.py` |
| Tests | 30 Python test files (~10k lines, ~620 test functions), golden files for rule compilers, node tests for the UI models | `brain-assist/tests/test_mail_*`, `eri-brain-dashboard/tests/` |

**Not built.** Sending from a Gmail-API mailbox; Microsoft sign-in; JMAP; (IMAP IDLE / CONDSTORE / QRESYNC: adapter built, M3 slice 1, wired to a watcher in slice 3); a server-sent event
stream and push for new mail; a cross-mailbox unified inbox (the store is one per mailbox); full-text search over bodies; mail in
the Brain RAG; calendar invites; CRM autocomplete; installing rules at a provider; the phone apps (§941 slice 4); a dedicated web
host.

**Not verified.** §941 is explicit: **nothing has been tested against a real Gmail, IMAP or JMAP server.** Everything above runs
against fakes. A reference install can have the tab switched on without a store directory or key file, which makes every mailbox
`live` (no index, no copy) and keeps all writes off: the code is there, the product is not yet real.

**The UI is the weakest layer.** It is functionally broad but was built as a dashboard tab, in the dashboard's generic style,
without a design pass; it has no unified inbox, no command palette, no AI side panel and no mobile counterpart. It is redesigned
in this roadmap (§6), not polished.

## 2. Vision and principles

ERI Mail becomes a product of the ERI suite, like ERI Files and ERI Finance: **one server-side engine, three clients** (a dedicated
web client also embedded in ERI Brain, an Android app, an iOS app), the person's mailboxes connected **once** in ERI and found
everywhere.

1. **The server holds the canonical copy.** Sync with providers happens only on the person's own ERI server. Phones and browsers
   never talk to Google, Microsoft or an IMAP server: they sync from ERI. «Connect once in Brain, find it on the phone» is a
   consequence, not a feature.
2. **Clients are thin and offline-capable.** Each client keeps an encrypted, bounded local copy synced from the server's change
   cursor; reading, searching recent mail, triaging and composing work offline and are reconciled on reconnect.
3. **Provider-independent.** Gmail, Microsoft, iCloud, Yahoo, any IMAP server and any JMAP server (including a person's own
   domain) are first-class. No mail server is required (§941.1 goal 1, unchanged).
4. **Private by default.** AI runs on the person's own server with local models. Mail text reaches a cloud model only when the person
   switches it on for that mailbox with their own key (BYOK), and every AI answer says which model wrote it (§941.5E, unchanged).
5. **Per-person isolation, explicit sharing.** A mailbox belongs to one person; a shared mailbox is an explicit object with members,
   roles and an audit (new, §5.11). No merged inbox across people.
6. **The person sends; ERI proposes.** The agent never sends from a person's mailbox and never deletes. Writes are person actions with
   an undo; sending is the person's click with an undo window (§263, unchanged).
7. **Mail content is untrusted data.** It never becomes an instruction, never loads remote content by default, and attachments go
   through the sandbox gate (§844).
8. **Honest status.** Every screen shows where the data comes from (stored copy or provider), how fresh it is, and what is not
   synced.

## 3. External constraints (checked 2026-12-22)

Pages without a visible date are marked «no date». «Not verified» means no primary page was read for that claim.

### 3.1 Google accounts

| Fact | Source | Status |
|---|---|---|
| Gmail scope classes: **restricted** `gmail.readonly`, `gmail.modify`, `gmail.compose`, `gmail.metadata`, `gmail.insert`, `gmail.settings.basic` and the full `https://mail.google.com/`; **sensitive** `gmail.send`; non-sensitive `gmail.labels` | https://developers.google.com/workspace/gmail/api/auth/scopes (no date) | verified |
| *Testing* status: at most 100 test users; authorisations and refresh tokens **expire after 7 days** (except name/e-mail/profile only) | https://support.google.com/cloud/answer/15549945 (no date); https://developers.google.com/identity/protocols/oauth2 | verified |
| *In production, unverified*: the «unverified app» warning, and a cap of **100 new users over the project's lifetime** for sensitive or restricted scopes; verification is the way to lift it | https://support.google.com/cloud/answer/15549945, https://support.google.com/cloud/answer/7454865 (no date) | verified |
| *Personal* mode (External apps, one-time choice): only the creator's own Google account can authorise; no verification, no cap, no 7-day expiry | https://support.google.com/cloud/answer/15549945 (no date) | verified |
| Restricted-scope verification ends with a **security assessment** (level AL1 or AL2), revalidated **every year**; the cost is set by the assessor and is not published by Google | https://support.google.com/cloud/answer/13465431 (no date) | verified (cost: not published) |
| IMAP, POP and SMTP accept OAuth via **SASL XOAUTH2**; OAuth IMAP sessions last about as long as the access token (~1 h); sending limits 500/day (personal), 2 000/day (paid Workspace) | https://developers.google.com/workspace/gmail/imap/imap-smtp (no date) | verified |
| XOAUTH2 for Gmail IMAP needs the full `https://mail.google.com/` scope (restricted) | Google's IMAP OAuth guide | not verified on a page read today (well established) |
| **App passwords** still exist for personal accounts with 2-Step Verification; not for organisation accounts, security-key-only 2SV or Advanced Protection; revoked on password change; Google calls them «not recommended»; no deprecation notice | https://support.google.com/accounts/answer/185833 (no date) | verified |
| Push: `users.watch` needs Cloud Pub/Sub; a **pull** subscription works (no public endpoint); renew at least every 7 days; at most 1 notification per second per user | https://developers.google.com/workspace/gmail/api/guides/push (no date) | verified |
| Quotas: 6 000 units per minute per user, 1 200 000 per minute per project; `messages.get` 20 units (**60 for full/raw**), `messages.list` 5, `history.list` 2, `messages.send` 100; Standard Tier limits and billing buckets take effect **2027-04-01**; Standard Tier never produces charges | https://developers.google.com/workspace/gmail/api/reference/quota (no date; states quotas updated 2026-05-01) | verified |
| «External AI agents or similar access tools calling Google Workspace data must use Google Workspace MCP servers or gwscli»; internal agentic use may use REST; **enforcement starts 2027-02-01**; «external» is not defined; MCP servers capped at 5 000 no-cost requests per day per project | same page | verified (definition missing) |

**What it means for ERI.**

- A household can keep its **own OAuth client in production, unverified**: the warning screen once per person, under 100 people
  for the life of the project, tokens that do not expire weekly. This is what the operator guide already asks for
  (`docs/operate/google-gmail.md`). It cannot be offered as a shared client to the public without verification and a yearly
  assessment: unchanged policy, every operator brings their own client.
- **Personal mode** fits a single-person install but not a family: each person would need their own Cloud project.
- **IMAP + XOAUTH2 is not cheaper than the API** for Google: it needs the full-access restricted scope. The real alternatives are
  the Gmail API (restricted scopes, own client) and **IMAP with an app password** (no Google project at all, but «not
  recommended» by Google and unavailable to Workspace and Advanced Protection accounts).
- **The 2027-02-01 agent rule is the largest open risk.** ERI Mail's sync is the person's own mail application, not an agent;
  the agent reads through ERI's store. The roadmap therefore (a) moves all agent mail reads onto **ERI's store** instead of
  calling Google per tool call, (b) uses a **separate OAuth client** for the mail client, without the «AI-powered agent» flag,
  and (c) keeps the app-password IMAP path as the fallback if Google classifies the client otherwise. Re-check the page before
  2027-02-01 and before 2027-04-01.
- **Backfill cost.** A full copy uses `format=raw` (60 units). At 6 000 units per minute per user that is about 100 messages per
  minute per person: a 100 000-message mailbox takes about 17 hours of throttled work. The `index` mode (metadata, 20 units) is
  three times cheaper. The backfill must budget units, not requests.
- **Real time without a public endpoint:** poll `history.list` (2 units) every 30-60 seconds while a client is active and every
  few minutes otherwise; optional Pub/Sub **pull** later, which needs the operator's Cloud project but no inbound port.

### 3.2 Microsoft accounts

| Fact | Source | Status |
|---|---|---|
| Outlook.com personal accounts: basic authentication (passwords, and in practice app passwords) **no longer works** for IMAP/POP/SMTP since 2024-09-16 | https://support.microsoft.com/en-us/topic/c5d65390-9676-4763-b41f-d7986499a90d (2024-06-10) | verified (app passwords: community reports only) |
| Exchange Online: basic auth disabled in all tenants; **SMTP AUTH basic** off by default for existing tenants from the end of December 2026 (admins can re-enable), unavailable for new tenants, final removal announced for the second half of 2027 | https://learn.microsoft.com/en-us/exchange/clients-and-mobile-in-exchange-online/deprecation-of-basic-authentication-exchange-online (2026-07-16); https://techcommunity.microsoft.com/blog/exchange/updated-exchange-online-smtp-auth-basic-authentication-deprecation-timeline/4489835 (2026-01-27) | verified |
| OAuth for IMAP/POP/SMTP works for **Microsoft 365 and Outlook.com**; scopes `https://outlook.office.com/IMAP.AccessAsUser.All`, `…/SMTP.Send`, `offline_access`; authorization-code or **device-code** flow; token sent as SASL XOAUTH2 | https://learn.microsoft.com/en-us/exchange/client-developer/legacy-protocols/how-to-authenticate-an-imap-pop-smtp-application-by-using-oauth (2025-10-17); https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-device-code (2026-12-05) | verified |
| Refresh tokens: 90 days for non-SPA clients, replaced on each use; 24 h for SPA redirect URIs; access tokens about 1 h | https://learn.microsoft.com/en-us/entra/identity-platform/refresh-tokens (2026-12-10) | verified |
| Multitenant apps registered after 2020-11-08 without **publisher verification** cannot get user consent in tenants with risk-based step-up consent; verification needs a partner-program account and an app registered with a work account | https://learn.microsoft.com/en-us/entra/identity-platform/publisher-verification-overview (2026-12-05) | verified |
| Graph change notifications: webhook (public HTTPS endpoint with a validation handshake), Event Hubs or Event Grid; Outlook message subscriptions last under 7 days (under 1 day with resource data) | https://learn.microsoft.com/en-us/graph/change-notifications-overview (2026-04-07); https://learn.microsoft.com/en-us/graph/outlook-change-notifications-overview (2026-08-11) | verified |
| Graph throttling: 10 000 requests per 10 minutes and 4 concurrent requests per app and mailbox | https://learn.microsoft.com/en-us/graph/throttling-limits (2026-11-19) | verified |
| Graph `Mail.*` delegated permissions and delta queries on personal accounts | Graph permissions reference | not verified today |

**What it means for ERI.** Microsoft is **OAuth only**, but the protocol path is simple: the existing IMAP adapter plus an
`oauth2_microsoft` credential strategy (XOAUTH2), with SMTP XOAUTH2 for sending. Each operator registers their own app (no secret
needed for a public client with device code or PKCE). **Personal Outlook.com accounts connect well**; **work or school accounts
depend on their tenant**: an unverified app may be blocked or need an administrator's consent, and an app registered with a
personal Microsoft account can never be publisher-verified. Graph push needs a public endpoint, which a Tailscale-only install does
not have, so Graph (when added) uses **delta queries** on a timer; IMAP IDLE is the real-time path.

### 3.3 Other providers and protocols

- **iCloud Mail**: IMAP `993` and SMTP `587` with an **app-specific password** (https://support.apple.com/en-us/102525, 2026-02-03; verified).
- **Yahoo Mail**: app passwords exist but **not for every account** (https://help.yahoo.com/kb/SLN15241.html, no date; verified); OAuth
  for third-party clients not verified.
- **JMAP**: RFC 8621 (JMAP Mail, Proposed Standard, 2019) requires servers to support push
  (https://datatracker.ietf.org/doc/html/rfc8621; verified). Some hosted providers issue JMAP bearer tokens; which plans include them
  was not verified. RFC 8620 (core), RFC 8887 (WebSocket), RFC 7162 (CONDSTORE/QRESYNC) and RFC 9051 (IMAP4rev2) are cited from
  knowledge, not re-read today.
- **Canonical protocol for ERI's engine.** There is no single one: the engine's internal model is ERI's own (`MailBackend` +
  the store's change counter), and each provider is reached through the best available protocol: **Gmail API** for Google, **IMAP
  (+ CONDSTORE/QRESYNC/IDLE where offered)** for everyone else, **JMAP** where a server offers it (own domain, some hosted
  providers). Clients only ever speak ERI's HTTP API (§941.8), which is itself JMAP-shaped (state strings, `changes`, batched
  reads): that is what makes the phone sync cheap.

### 3.4 What mature open-source clients teach (ideas only, no code taken)

Studied without copying code; licences were checked so that nothing incompatible is ever pulled in (ERI is AGPL-3.0-only; GPL-3.0
and Apache-2.0 work could be combined, but this roadmap takes **ideas only**).

- **A local relational store with a change journal** on every client, and a sync engine that is a separate long-lived process, not
  the UI process (ERI: the worker, §941 `MAIL_WORKER=external`).
- **IMAP done right**: per-folder `UIDVALIDITY`/`UIDNEXT`/`HIGHESTMODSEQ`, CONDSTORE for flag changes, QRESYNC `VANISHED` for
  expunges, IDLE on the inbox only with a reconnect under 29 minutes, a bounded number of connections per account.
- **Two-phase sync**: headers first for the newest window, bodies on demand or in a background backfill newest-first.
- **Optimistic local actions with an outbox**: an action is applied to the local copy at once, queued, retried, and rolled back
  with a visible message when the provider refuses. ERI today is provider-first; the outbox is needed for offline phones (§5.8).
- **Full-text search on the device** for the local window, the server for the rest, one search box for both.
- **Separate «screener» for first-time senders**, digests for bulk mail, and keyboard-first triage with a command palette.

## 4. Account strategy (recommended)

| Account type | Path | Why | Fallback |
|---|---|---|---|
| **Personal Gmail** of household members | Gmail API through the operator's **own OAuth client, In production, unverified**, a client **dedicated to ERI Mail** (no agent flag); scopes asked incrementally: `gmail.readonly` to read, `gmail.modify` to organise, `gmail.send` to reply | Labels and thread ids, `history` changes, raw bodies, no IMAP bandwidth cap; tokens do not expire weekly; a household stays far under 100 users | **IMAP + app password** (and SMTP with it): no Google project, works with any personal account with 2SV; Google may tighten it later |
| Gmail with Advanced Protection / security keys only / Workspace with app passwords disabled | Gmail API (own client); for Workspace the domain admin may need to allow the client | App passwords are not available there | none: the API path is mandatory |
| **Outlook.com / Hotmail** | IMAP + SMTP with **XOAUTH2** (operator's own Entra app, device-code or auth-code + PKCE, `offline_access`) | Simple, works for personal accounts, reuses the IMAP adapter | none: passwords are retired |
| **Microsoft 365 work/school** | same as above; marked `work` by default (`live`, no AI until consent, §941.5.2) | Tenant policy decides; expect to ask the tenant admin | Graph adapter later only if a tenant blocks IMAP |
| iCloud, Yahoo, generic IMAP | IMAP + SMTP with an app-specific password | The only path these providers document | — |
| Own domain | JMAP when the server offers it, else IMAP | Push and cheap changes | IMAP |

**Should personal Gmail move to the own domain?** Not as a requirement: ERI Mail is provider-independent. A person who wants to stop
depending on Google can forward new mail to their own domain and backfill history once; ERI then simply sees two mailboxes. That is a
personal migration choice (decision 1), not a technical prerequisite.

## 5. Target architecture

```
 providers                           ERI server (canonical)                                       clients
 ─────────                           ──────────────────────                                       ───────
 Gmail API ─┐                   ┌───────────────────────────────────┐
 IMAP(+XOAUTH2, IDLE) ──┤  sync │ mail worker (same image as        │        ERI Mail HTTP API (/v1/mail)
 JMAP (+push) ──────────┤◄─────►│ brain-assist, separate process)   │──────► state strings, changes, batch reads,
 Graph (delta, later) ──┘       │  adapters → MailBackend           │        actions with idempotency + undo,
                                │  per-mailbox encrypted SQLite     │        SSE /events
 OAuth tokens: Brain API        │  FTS5 + optional semantic index   │            │          │            │
 (sealed refresh token,         │  outbox (writes, sends, schedule) │            ▼          ▼            ▼
  short-lived access token)     │  rules · triage · AI services     │      web client   Android app   iOS app
                                └──────────┬────────────────────────┘      (dedicated   (:core:mail   (same
 attachment gate (quarantine,              │ notify() → UnifiedPush / APNs   host + Brain  + :core:mailui KMP core,
 AV, sandbox) ◄── bytes                    └──────────────────────────────► tab)          encrypted    SwiftUI host)
                                                                                           cache)
```

### 5.1 Where the engine lives and in which language

**Keep it in Python, in the brain-assist image, run as a separate worker process** (§941 decision 1, reaffirmed). Reasons: ~6.5k lines
and ~620 tests already exist and pass against fakes; the card, the gate, triage, the principal rules and the undo log are in the same
image; the bottleneck is provider latency and quota, not CPU. The worker becomes a **compose service by default** (not inline in the
chat process) as soon as IDLE connections exist (§7, M3). A Rust rewrite is not planned; it is reconsidered only if measurements on
real mailboxes show the worker as a resource problem, consistent with the project's Rust decisions (measure first).

### 5.2 Provider adapters

| Adapter | State | Next |
|---|---|---|
| Gmail API | read built; writes built (modify/trash); send missing | `send` through the card's authority; history reconciliation; unit budget; separate OAuth client |
| IMAP | read and writes built; no IDLE, CONDSTORE, QRESYNC | IDLE worker, CONDSTORE/QRESYNC, `XOAUTH2` credential strategy (Microsoft, and Google if ever wanted), SPECIAL-USE everywhere |
| JMAP | read adapter built (`adapters/jmap.py`: mailboxes, `Email/query`+`get`, `Email/changes`, `Thread/get`, identities, EventSource push) and the Rust submission sender (`eri-mail-send` `jmap.rs`), the adapter also runs the shared suite against a real Stalwart container (`mail-jmap-real.yml`, not a required check yet), the sender is fake-tested only; **no flag turns it on, nothing builds it for a mailbox yet** | mailbox config switch, `Email/set` (flags, moves), `host` depth; the sender never run against a real server |
| Graph | not designed in detail | only if a real tenant blocks IMAP: delta queries per folder, `$value` for raw MIME, no webhooks |

### 5.3 Canonical store: SQLite per mailbox (kept), not Postgres

The store stays **one encrypted SQLite file per mailbox** under `MAIL_STORE_DIR`, as built. Arguments:

- **Isolation and erasure are physical.** Deleting a mailbox is deleting a directory and its key (crypto-shred), which Postgres
  cannot offer row by row; export is a file operation.
- **The Finance raw ledger uses the same pattern** (key file on the host, part of the backup set): one model for the operator.
- **FTS5 is local to the data** and does not grow the shared database that other services depend on.
- **Write load is per mailbox** (one sync writer each), which is SQLite's sweet spot with WAL.

What Postgres keeps: the **cross-mailbox index needed by the unified inbox** is *not* a new table; it is a read-time merge
(§5.11). Account rows and OAuth secrets stay where they are (connector registry, Brain API).

### 5.4 Search

- **Lexical**: FTS5 over subject, sender, snippet and attachment names today; **bodies** for `full` mailboxes (M3). The index is the
  only clear-text part of the store (documented; volume encryption advised; `search_index=off` per mailbox).
- **Semantic**: opt-in per mailbox, through the Brain RAG with source `mail`, chunks expiring with the copy mode, never for `work`
  mailboxes without consent. The agent answers «what did the plumber say about the quote?» from the store and the RAG, not by
  calling the provider.
- **On the device**: FTS over the cached window; the same query goes to the server for the rest; results are merged and marked.

### 5.5 Attachment pipeline

Unchanged principles (§844, §941.6.4): bytes never go straight from the provider to a browser or a model; the person's path is
quarantine + antivirus + the isolated previewers; the agent's path is the sandbox extract. Additions: attachments of `full`
mailboxes are scanned **once at backfill** and the verdict is stored; «Save to Files» targets ERI Files (the native files service)
as well as the existing destinations; on the phone an attachment is downloaded from ERI (scanned), never from the provider.

### 5.6 AI services (server-side, local models by default)

| Service | What the person sees | Rules |
|---|---|---|
| **Smart inbox** | Important / People / Needs reply / Updates / Newsletters / Promotions, from §820 triage (rules first, model last) | deterministic layers first; per-sender feedback trains layer 0; never moves mail at the provider unless a rule says so |
| **Screener** | first-time senders wait in «New senders» until the person says yes or no; a «no» becomes a rule | proposal + rule; nothing deleted |
| **Thread summary** | 2-3 lines on top of long threads; «what changed since I last read» | cached per thread state; local model |
| **Reply from a prompt** | «say yes but not before Tuesday, friendly» → a draft in the composer, on web and phone (text or voice) | context from the thread, the person's calendar availability, CRM facts about the correspondent, past replies to them; **no invented commitments**: dates, amounts and promises not present in the prompt, the thread or the calendar are flagged in the draft for the person to confirm; drafting uses the reasoning model, not the fast one |
| **Smart replies** | 2-3 one-tap short replies under a message | generated lazily when the thread is opened; opening the composer is required to send |
| **Extraction** | «add to calendar», «create task», «file the invoice», «record the order» chips | always proposals to the existing flows (calendar, tasks, documents, finance intake §858); never silent writes |
| **Daily brief** | what needs an answer, what is due, what arrived from people that matter | through the existing briefing; no new channel |
| **Ask about my mail** | the Brain agent answers from the store and the RAG | the audience per mailbox (§941.5D) decides whether the agent may see it |

All prompts wrap mail as untrusted data; model outputs cannot contain remote images or links that encode data; every answer names
its model. An **evaluation set** of synthetic mail (triage labels, summaries, drafts with planted traps such as an instruction in the
mail, a date that must not be invented) gates each AI feature before it is switched on by default.

### 5.7 Events and push

A server-sent event stream `/v1/mail/events` (`new_mail`, `changed`, `job`, `needs_reauth`) for open clients; for closed apps the
existing single exit `notify()` delivers through **UnifiedPush** (Android) and **APNs** (iOS), with per-mailbox notification settings
and quiet hours. A notification carries **no subject or sender** by default (privacy on the lock screen); the app fetches the
content after it wakes. Real-time sources: IMAP IDLE, JMAP EventSource, Gmail `history` polling (optional Pub/Sub pull).

### 5.8 Clients

**Web.** One code base, two entry points: the **«Posta» tab of ERI Brain** and a **dedicated ERI Mail web host** (Tailscale-only,
like the other ERI web apps, on a name distinct from the domain's MX host), served from the same static bundle with the same
session. The current `js/mail/` modules are re-cut into a model layer (kept: reducers, client, rules model, already node-tested) and a
new view layer following the design tokens shared with Finance and Files. Installable as a PWA; the offline copy on the web is the
server's (the browser caches the shell and the last views only).

**Android and iOS.** Same structure as ERI Files and ERI Finance: a KMP **`:core:mail`** (models, API client, sync engine, encrypted
cache, outbox) and **`:core:mailui`** (Compose Multiplatform screens), hosted by an **ERI Mail** app on Android and on iOS, and
embedded as a section of ERI Brain. The e-mail card of `:core:chatui` is reused as the composer.

**Offline on the device (resolves §941 slice 4).** The phone never runs a provider backfill; it **syncs from ERI**:
`GET /mailboxes/{id}/changes?since=<state>` into an encrypted SQLite cache (key in the platform keystore, app lock like Finance),
bounded by a per-device setting: *recent* (default: last 30 days of headers + bodies of the last 500 conversations), *a window*
(3-12 months), or *everything stored on the server* (as far as storage allows; attachments on demand or Wi-Fi only). Actions done
offline go to an **outbox** with idempotency keys; a send queued offline is sent by the server only after the device reconnects and
the person's undo window has elapsed.

### 5.9 Calendar and contacts

- **Invites**: a `text/calendar` part becomes a card with Accept / Tentative / Decline and «add to calendar» as a proposal; the reply is
  a card the person sends (§941.5C).
- **Contacts**: recipient autocomplete from the CRM and recent correspondents (local, per person); sender header shows the CRM card
  (last interaction, notes); a «log this exchange» action writes a CRM note on the person's click.

### 5.10 Send path

| Item | Design |
|---|---|
| Transport | Gmail API `messages.send` (with `threadId`), SMTP (+XOAUTH2 for Microsoft), JMAP `EmailSubmission/set`; always through the card's `SendAuthority` |
| Identities | From list from the mailbox (Gmail `sendAs`, JMAP identities, configured aliases); reply from the address the mail was sent to |
| Signatures | per identity, plain text first, HTML later through the sanitiser |
| Undo send | the existing 10-second window, configurable 5-30 s |
| Schedule send | stored in the server outbox with an explicit time; requires a durable scheduler that survives restarts and a threat review (§263.8's fail-closed restart rule is the reason it was deferred) |
| Limits | provider daily caps respected (Gmail 500/day personal); a per-person rate limit on top |

### 5.11 Organisation features

- **Unified inbox**: a read-time merge of the person's mailboxes (fan-out, newest first, composite cursor of per-mailbox cursors),
  with a colour chip per account; works for any subset («Personal», «Work»).
- **Labels and folders** shown in the provider's own model (labels for Gmail, folders elsewhere), with ERI-side labels on top.
- **Snooze, pin, mute thread, bulk actions, saved searches, templates, unsubscribe assistant** (§941.5C list, ordered in §7).
- **Rules**: ERI-side engine as built; installing at the provider (ManageSieve, JMAP Sieve, Gmail filters) later.
- **Shared mailboxes**: a mailbox owned by a household or project with members and roles (read, organise, send-as); every action
  audited with the acting person; the agent sees it only if the audience says so.

### 5.12 Security

- OAuth refresh tokens sealed in the Brain API, never in brain-assist or on a device; access tokens per call, memory only.
- Phishing signals shown, not hidden: authentication results (SPF/DKIM/DMARC from `Authentication-Results`), display-name vs address
  mismatch, look-alike domains, first-time sender, link text vs real host, reply-to differing from from.
- Remote content blocked by default; optional remote-image proxy on the server (fetch without cookies, strip trackers) per sender.
- Links: shown with their real host, opened in a new context, never pre-fetched by the agent.
- Device: encrypted cache, app lock, remote wipe of the cache when a device token is revoked.
- Audit: every write and send has an audit row with person, device and mailbox; no mail content in logs (planted-marker tests, as
  §941.9).

### 5.13 Reliability and observability

Backfill and sync already have a state machine, lease, throttling and retry. Add: a **unit budget** per Google account, `Retry-After`
handling for Microsoft, reconnect with jitter for IMAP IDLE, a **resync** path for stale cursors (`UIDVALIDITY` change, Gmail
history gone, JMAP `cannotCalculateChanges`) that never re-downloads stored bodies, and metrics (sync lag per mailbox, errors by
code, queue depth, outbox age, push delivery) on the existing metrics stack. A **health page** per mailbox tells the person in words
what is happening («waiting for Google's quota», «reconnect needed»).

### 5.14 Migration of what exists

Nothing is thrown away: the contract, adapters, store, jobs, rules, compilers, assistant and card are the base. The **view layer** of
the web tab is replaced (models kept). The agent's mail tools move from per-call provider reads (`himalaya`, Gmail per call) to the
store when the mailbox is `index` or `full`, keeping provider calls for `live`. The assistant mailbox, its profiles and the intake
keep running unchanged and appear in the client as agent mailboxes (§941.5F).

## 6. UI and UX direction

The current tab is redesigned, not restyled. **Process: design first**, as for ERI Finance: an interactive mockup with invented
data (web at 1440 px and phone at 390 px, light and dark), reviewed by the owner before any view code is written.

**Screens.** Inbox (unified or per account) with the smart-inbox sections; conversation; composer (full screen on phone, docked
on web); search with results grouped by conversation; New senders (screener); Attachments; Snoozed; Agent mailboxes; Settings
(accounts, copy mode and storage, notifications, signatures, rules, AI and privacy, devices); first-run (connect an account, choose
what is stored, what the AI may see).

**Interaction model.**

- **Web: keyboard first.** `j`/`k`, `e` archive, `r` reply, `c` compose, `/` search, `g i` go to inbox, `?` help, and a **command
  palette** (`Ctrl/Cmd+K`) for every action, account and label. Three panes on wide screens, two on medium, one on narrow.
- **AI side panel.** Collapsible right panel on web, bottom sheet on phone: summary of the open thread, suggested replies, «reply
  with a prompt», extracted proposals, «ask ERI about this». The panel always says which model answered.
- **Phone: gestures.** Swipe right archive, swipe left snooze (configurable), long-press to select, pull to refresh; every
  destructive-looking action has an Undo snackbar.
- **Calm by default.** No unread count anxiety: the inbox shows what needs the person (People + Needs reply) first, the rest
  grouped; status is written in words; no remote images until asked.
- **Accessibility.** Screen-reader labels, focus order, 44 px targets, reduced motion, contrast checked in both themes.

## 7. Phases and slices

Effort is in **agent hours** (one implementation agent of the project's usual model, tests included), **estimated** from the size
of the merged §941 work (6-9k lines including tests per batch, merged within days of the spec, all against fakes); this is not a
timed measurement. Real-provider work is slower and is costed separately. «Owner» means a step that needs the owner (a decision,
an account, a device, the Mac).

| # | Phase / slice | Delivers | Acceptance (summary) | Depends on | Hours | Owner / device | Parallel with |
|---|---|---|---|---|---|---|---|
| **M0** | **Make it real** | the store switched on in the reference install (`index`), the built code checked against **real** mailboxes: one Gmail through the API, one Gmail through an app password, one own-domain IMAP mailbox; fixes for what breaks | each of the three lists, opens threads, searches, syncs new mail within a minute; no mail content in logs; a recorded «verified» row per provider in §941.10 | — | 10-16 | owner: store directory + key file in the backup set, presence for the first real reads | M1 |
| **M1** | **Design-first mockup** | interactive mockup (web + phone, light + dark) of §6, invented data | owner approves screens and interaction model | — | 5-8 | owner review | M0 |
| **M2** | **Unified inbox, new web client** | cross-mailbox list endpoint (fan-out, composite cursor), new view layer for the Brain tab, the **dedicated web host** (same bundle, Tailscale-only), command palette, AI side panel shell with the existing assistant | unified list of all the person's mailboxes ordered by date, paging stable under new mail; keyboard and palette tested; existing model tests still green; visual check in a real browser on desktop and phone width | M0, M1 | 24-34 | owner: host name, Caddy route | M3 server part |
| **M3** | **Real time and sync quality** | mail worker as a default compose service; IMAP IDLE + CONDSTORE/QRESYNC; Gmail history reconciliation + unit budget; `/events` SSE; `new_mail` through `notify()`; FTS over bodies for `full`; resync paths | new mail visible in under 10 s (IMAP/JMAP) or 60 s (Gmail); flags changed elsewhere appear; stale cursors resync without re-downloading; 10k-message real mailbox backfill measured and published | M0 | 24-34 | owner: one real backfill run | M2, M5 |
| **M4** | **Phones: read and triage** | `:core:mail` + `:core:mailui`, ERI Mail app on Android and iOS (and the section in ERI Brain), device sync from `changes` into an encrypted cache with the size setting, app lock, push, read/archive/flag/snooze offline through the outbox, AI panel (summary, reply from a prompt with voice dictation) | the same mailboxes appear on the phone without any login to a provider; airplane-mode read and triage, reconciled on reconnect; screenshots on device and simulator; parity list web vs app | M2 (API shape), M3 (push) | 44-60 | owner: Android device, the Mac for iOS, TestFlight | M5, M6 |
| **M5** | **Write and send for real** | a second Google OAuth client in the Brain API (dedicated to ERI Mail); Gmail `send` through the card authority + incremental consent; organise switched on for the owner's mailboxes; identities, signatures; drafts synced; snooze with provider label; bulk actions; schedule send with a durable scheduler | the §263.2 send matrix extended and green; first writes on the owner's own mailbox with undo; reply keeps the thread on Gmail and IMAP; scheduled mail survives a restart and is cancellable | M0 | 30-44 | owner: release Gmail write features, enable writes per mailbox | M3, M4 |
| **M6** | **AI, Google-grade** | smart inbox live (triage from dry run to live), screener, thread summaries, reply from a prompt with Brain/CRM/calendar context and the no-invented-commitment guard, smart replies, extraction proposals, opt-in semantic index, daily brief section, agent reads from the store | evaluation set passes (labels, summaries, drafts with planted traps); latency budget on local models measured; nothing leaves the server unless the mailbox allows cloud AI | M0, M3 | 32-46 | owner: judge a sample of real drafts on his own mail | M4, M7 |
| **M7** | **Microsoft accounts** | `oauth2_microsoft` strategy (device code and auth code + PKCE), token sealing in the Brain API like Google's, IMAP/SMTP XOAUTH2, catalog entry turned on | a real Outlook.com account connects, syncs, sends from the card; a work tenant either works or shows the admin-consent message in words | M0 | 16-24 | owner: register the Entra app, a test Outlook.com account | M6, M8 |
| **M8** | **JMAP and the own domain** | JMAP adapter with EventSource push, identities, submission; own-domain mailboxes switched to JMAP; `host` depth (aliases, identities, rules on the own server) as a separate optional PR | the shared conformance suite green on JMAP; a JMAP server container in CI; push latency under 5 s | M3 | 22-32 | — | M6, M7 |
| **M9** | **Complete client** | rules installed at providers (ManageSieve, JMAP Sieve, Gmail filters), unsubscribe assistant, calendar invites, CRM autocomplete and sender card, templates, saved searches, shared mailboxes with roles, remote-image proxy, phishing signals panel | each item with its own tests; shared mailbox actions audited per person | M5, M8 | 36-52 | owner: which shared mailboxes exist | — |
| **M10** | **Later** | Graph adapter (only if a tenant needs it), PGP/S/MIME reading, desktop app shell, Gmail Pub/Sub pull | per item | — | 30-50 | — | — |

**Total M0-M9: about 245-350 agent hours**, plus owner time for decisions, accounts and device checks. Real-provider verification is
inside M0, M3, M5 and M7 and is where estimates are least certain.

**Risks to watch.** Google's 2027-02-01 agent rule and 2027-04-01 tiers (§3.1); tenant policies for Microsoft work accounts; the
first writes into a real mailbox (owner's own mailbox first, behind a switch); disk growth of `full` mailboxes; offline send
semantics on phones (never send without the undo window having passed on the device); the UI redesign slipping into scope creep
(the mockup fixes the scope).

## 8. Recommended order and the first slice

1. **M0 and M1 together (days 1-3).** Switch the store on, verify on real mailboxes, fix; meanwhile the mockup.
2. **First visible slice: M2-lite (days 3-6).** The **unified inbox, read-only, in the new web design**, inside ERI Brain and on the
   dedicated host: all connected mailboxes in one list, conversation view, search, the AI summary in the side panel. No writes yet.
   This is value the owner sees within a week, on mail that is already connected.
3. **M3 and M5 in parallel**, then **M4 (phones)** as soon as push exists, **M6 (AI)** right after M3, **M7 (Microsoft)** whenever
   the Entra app is registered, **M8** in parallel, **M9** last.

## 9. Decisions for the owner

| # | Decision | Recommendation | Consequence |
|---|---|---|---|
| 1 | **Personal Gmail: Gmail API with the household's own unverified client, app password, or move to the own domain?** | Gmail API with a **dedicated ERI Mail OAuth client in production (unverified)**; app password as the per-person fallback; moving to the own domain stays a personal choice | one warning screen per person; ≤100 people for the life of the project (a second client in the same project does not change the cap); no weekly reconnects; the Brain API supports one Google client today, so a dedicated client is new work (M5, about 4-8 h) and **existing Gmail grants must be redone** on it; re-check Google's agent rule before 2027-02-01 (its «internal agentic use» wording may cover an operator serving their own household, not verified) |
| 2 | Switch on the server-side store (`index`) for the connected mailboxes now | **Yes**, with the key file in the backup set | metadata and snippets stored encrypted on the server; the FTS vocabulary is in clear (volume encryption advised) |
| 3 | Release Gmail writes (organise, then send) on the owner's mailbox | **Yes, after M0**, organise first, send with M5 | first writes into a real mailbox, each with undo; nobody else's mailbox changes until they switch it on |
| 4 | Microsoft accounts | **IMAP/SMTP XOAUTH2 first**, own Entra app registered by the operator; Graph only if a tenant needs it | personal Outlook.com works; work tenants may need their admin |
| 5 | Product shape: dedicated host **and** a separate ERI Mail app, plus the section in ERI Brain | **Yes to all three, one code base** | one more app to release; consistent with Files and Finance |
| 6 | Default offline copy on phones | **Recent (30 days + last 500 conversations)**, adjustable per device up to everything stored | a few hundred MB per phone by default; more only by choice |
| 7 | Cloud AI for mail | **Off by default, per mailbox, only with the person's own key** | AI quality limited to local models unless a person opts in for a mailbox |
| 8 | Own-domain server: JMAP as its primary path, and the role of any third-party webmail already installed | **JMAP primary (M8); keep the third-party webmail as an admin fallback until M9, then retire it** | one client for everything; a fallback for server administration remains until parity |

## 10. Not verified, said plainly

Not read on a primary page today: the exact scope required for Gmail XOAUTH2, Gmail IMAP bandwidth and connection limits, Pub/Sub
pricing, Graph `Mail.*` permissions and delta queries on personal accounts, Yahoo OAuth for third parties, which hosted plans issue
JMAP tokens, the cost of Google's security assessment, and whether Google will treat a self-hosted assistant's mail client as an
«external AI agent». No real mailbox was read for this document.
