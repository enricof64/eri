# Business projects in ERI Brain (and later Team)

Status: design, approved with the changes below (2026-12-05), reviewed adversarially
2026-12-06 (section 12 lists what that review changed). The phases marked done in
section 8 are implemented as stacked PRs; everything else is a plan.

Idea in one line: a project keeps its model (`pr_<ulid>` plus links). It gains a set
of **faces**, declarative templates, a business-oriented Home, pinned documents,
external resources as links (Google Drive first) and agent features on top of what
exists. Base reading: ADR 0008, SPEC project sections (§51, §61, §105-§106, §812,
§834, §838), `brain_core/scopes/spaces.py`, `brain_core/connectors/*`.

## 1. Where we start (summary)

- Tables: `brain_projects`, `brain_project_links` (kinds repo, code_path, graph_repo,
  chat_folder, journal_slug, siyuan_doc, nextcloud_folder, calendar, agent_scope,
  tracker, note_folder), `brain_project_docs` (decisions and docs), goals, tickets,
  members with roles owner/admin/member/guest_readonly.
- `project_capabilities(links)` derives code/architecture/maps/tickets/board from
  links only. Nothing says "this is a launch" or offers documents/sheets/KPIs.
- Project folders: up to 5 Nextcloud folders, read-only `project_files` tool, RAG
  restricted by doc-id prefix.
- Connectors: one file per service in `brain_core/connectors`, the sync cycle in
  `mem0-ingest/ingest_core/sources`; Google is an OAuth "feature" per account with the
  refresh token sealed in mem0-api.
- Gaps: no project type, no pinned documents, no generic resources (URL, Drive, CRM
  contact), no milestones or KPIs, no communication planning.

## 2. Revision 2026-12-05: decisions

1. **A project is several things at once** (code, business plan, launch event, ...).
   No single `kind` column. A project has a **set of faces**; templates are
   declarative and composable; capabilities are derived per face and merged with the
   link-derived ones.
2. **All planned connectors** (Google Drive, OneDrive, Notion, Dropbox, Excel via
   Nextcloud, URL, CRM) and **Google Drive also for writing**. Read and write are
   separate scopes. Read is the default; write is enabled explicitly per project and
   folder, every write needs user approval, never from untrusted content.
3. **Think big: a "Launch and communication" module** with an editorial calendar,
   post drafts per channel, a launch checklist, and social connectors that
   **collect statistics** (views, reactions, clicks, followers) through OAuth with a
   dashboard inside the project. Publishing is off by default (drafts only) and only
   happens after explicit approval.

## 3. Multi-face data model

Tables (migration `0029_project_faces`, additive, idempotent, no ALTER, no backfill):

```
brain_project_faces(project_id, face, added_by, created_at)        PK (project_id, face)
brain_project_template_runs(project_id, face, applied_by, created, created_at)  PK (project_id, face)
```

- Both tables reference `brain_projects(id)` with `ON DELETE CASCADE`: they are
  bookkeeping, not user content, so they never block deleting a project (a plain FK
  would turn `DELETE` into an HTTP 500). The documents and goals a template created are
  ordinary rows with their own rules.
- No rows means a general project; old clients ignore the tables. A project that
  already links a code base reads as having the `code` face without a backfill
  (`face_of_legacy`).
- The face name is a slug in SQL and a closed vocabulary in
  `brain_core.scopes.project_templates` (`code, product, business_plan, client,
  research, launch, comms, event`), so a new face needs no migration.
- `brain_project_template_runs` makes applying idempotent: a face template is applied
  once per project; adding a face later applies only that face's template;
  re-sending the same set is a no-op. `created` lists the ids of what was created,
  so an application can be undone (delete those rows).
- A template (`Template`) declares: Home sections, starter documents (outlines
  only), goals, milestones (relative to an anchor date), routines, suggested link
  kinds (never created automatically) and capability flags.
- `compose(faces, anchor)` is the ordered union in canonical face order: base
  sections first, seeds de-duplicated by key (first face wins), goals capped at the
  existing limit of 5.
- `project_capabilities(links, faces=None)`: without faces the result is exactly
  today's; with faces the face capabilities (pinned, files, people, milestones, kpi,
  launch_checklist, editorial_calendar, drafts, social_stats) are merged in. Faces
  never remove what a link grants; the `code` face grants the code capabilities.
- Later phases (unchanged from the base proposal, now face-agnostic): pins table
  (max 8), link kinds `url`, `drive_folder`, `drive_file`, `crm_contact`, `rag_tag`,
  milestones table, KPI tables (manual or read from a sheet cell, never computed by
  the model), per-project Home layout.

## 4. Connectors and Google Drive

Adding a connector keeps the existing pattern: a complete `connectors/<service>.py`
(metadata, `list`/`fetch`, version = ETag/mtime) plus the cycle in
`ingest_core/sources/<service>.py`, modelled on `local_folder`, not on the stubs.
No new dependencies, no secrets in logs, offline tests.

Drive is a feature of Google Connect (same account, incremental consent, per-feature
kill switch, revoke, `needs_reauth`). Sync uses `changes.list` with a page token
(full rescan when the token is invalid), tree membership resolved by parent walk,
Docs and Slides exported as text, Sheets via xlsx and the existing extractor with a
per-sheet summary (large tables are summarised, not embedded whole), `modifiedTime`
plus checksum as version, `gdrive:<account>/<fileId>` as stable id.

Order of value: Drive, Excel/sheets via Nextcloud (read-only tool for a range), URL
resources, CRM contacts as project people, Notion import (export upload first), then
OneDrive (Graph delta, admin consent for tenant-wide scopes) and Dropbox (cursors).

### 4.1 Google Drive scopes and write design

Scopes (Google documentation): `drive.file` is non-sensitive and limited to files the
user opens or creates with the app; `drive.readonly` and `drive.metadata.readonly`
are restricted (verification and third-party security assessment for public apps; in
Testing mode refresh tokens expire after 7 days).

Three separate features, each its own consent and kill switch:

| Feature | Scope | Default | Used for |
|---|---|---|---|
| `drive_read` | one of `drive.readonly`, `drive.file` plus Picker, or `drive`, chosen by the installation admin (section 10.3) | on once connected | list, read, index linked folders |
| `drive_write_files` | `drive.file` | **off** | create or update files that ERI created, or that the user picked |
| `drive_write_folder` | `drive` limited by our own allow-list | **off, per folder** | modify existing files inside designated folders |

Write rules (all enforced server side, none by the prompt):

1. **Per project and per folder.** Enabled explicitly on a linked folder (link meta
   `write: true`, owner or admin only). A write outside a designated folder is
   refused before any Google call. No write to the Drive root or to shared drives
   unless the folder is designated.
2. **Approval for every write.** Same two-step draft and `confirm_id` flow as the
   other sensitive tools; a "yes" in chat is not an approval; non-owner members need
   the owner's approval. **Google Drive caps at `write_approved`** (section 10.3): no
   `trusted` or `write_auto` shortcut for Drive, whatever the installation allows for
   other connectors.
3. **Preview and diff.** The approval card shows target path, operation (create,
   update, rename, move, trash) and, for text, a diff against the current revision;
   for sheets, the changed cells. The card carries the file's `headRevisionId`: if
   the file changed since the preview the write is refused (no blind overwrite).
4. **Never from untrusted content.** A turn that read content from Drive, mail, the
   web or a shared document is tainted: it may *propose* a write (as a draft the
   person can open) but cannot reach the approval step with content derived from
   that source unless the person re-confirms the exact text. File content is always
   wrapped as untrusted data.
5. **Audit log.** Every attempted and executed write is recorded (who, project,
   file id, operation, revision before and after, approval id), without content,
   visible in the project activity. Revisions are kept by Drive, so undo = restore
   the previous revision (`action-undo-log` design).
6. **Limits.** Size caps, rate cap per project per hour, no permission or sharing
   changes, no deletion (trash only, and only for files ERI created), no executable
   or script file types.
7. Disconnecting or disabling a feature stops writes immediately; the Google token
   never reaches brain-assist (only short-lived access tokens with the minimal scope).

Brain versus Team: in Team a service account or a shared drive with explicit
members replaces a personal token; admins approve write-enabled folders.

## 5. Launch and communication module (face `comms`, with `launch`)

### 5.1 What it contains

- **Editorial calendar:** dated items per channel with status
  `idea -> draft -> needs_approval -> scheduled -> published -> measured`.
- **Post drafts** per channel (Reddit, LinkedIn, Instagram, Facebook, X, Mastodon,
  Hacker News, Product Hunt), adapted to channel rules (length, links, tone) from the
  voice notes document. Drafts are plain project documents; nothing leaves ERI.
- **Launch checklist** from the `launch` template (T-30, T-7, launch day, T+7) with
  owners and dates, tied to milestones.
- **Statistics dashboard:** per post and per channel, a time series of views,
  reactions, comments, clicks and follower counts, collected by a scheduled job
  (routine) from connected accounts; cards in the project Home and a weekly digest.
- **Publishing:** default is draft. Auto-publish is a per-channel opt-in, runs only
  for an item in `scheduled` that a person approved with the exact final text and
  time, and re-checks the approval at publish time. Channels without a safe API
  (Hacker News, Product Hunt, and Reddit for most apps) stay "copy to clipboard and
  mark as published by hand".

### 5.2 Data (later phases, additive)

`brain_social_accounts` (owner, provider, external id, sealed tokens in the same
store as Google, feature scopes `stats_read`, `publish`), `brain_project_social_links`
(project, account), `brain_post_items` (project, channel, status, text document id,
scheduled_at, external id and url once published, approval id),
`brain_post_metrics` (item, taken_at, metric, value, source). Metrics are facts read
from the platform, never estimated by the model.

### 5.3 Feasibility of the platform APIs

Verified on 2026-12-05 against the official pages named in the last column; where the
fetch did not return the policy text, the cell says so. Re-verify before building:
terms and pricing of these APIs change often.

| Platform | Publish (write) | Statistics (read) | Approval, cost, limits | Feasible now? | Source |
|---|---|---|---|---|---|
| **LinkedIn** | Posts API: `w_member_social` (own profile, self-serve product) or `w_organization_social` (company page, admin role) | Organization posts: `r_organization_social`. Own-profile posts: `r_member_social` is **restricted, approved users only**; analytics permission `r_member_postAnalytics` listed under the Community Management API (API versions from 202506), approval required | Community Management API is by application; permissions granted after approval. Versioned headers (`Linkedin-Version`), 429 on limits | Draft: yes. Publish to own profile: yes, self-serve. Company-page publish and stats: needs Community Management approval. Own-profile stats: needs approval, uncertain | Posts API page (Microsoft Learn); Increasing Access page (search result) |
| **Reddit** | Submit via OAuth API exists | Score and comment counts on own posts readable | Since Nov 2025 new API access and **new OAuth tokens need approval** under the Responsible Builder Policy; reviews reported as manual and sometimes denied without reason. Official page fetch returned 403; the details come from the r/redditdev announcement thread | Draft: yes. Publish and stats: **not now**, depends on approval; do not rely on it. Manual "mark as published" plus pasted URL for stats | Search results (r/redditdev, Nov 2025); not confirmed on Reddit's own help page |
| **Instagram** | Content publishing: professional (business/creator) account only; permissions `instagram_business_basic` + `instagram_business_content_publish` (Instagram Login) or `instagram_basic` + `instagram_content_publish` (Facebook Login); documented limit of 100 API-published posts per 24 h (the carousel section says 50; the page does not reconcile them) | Insights API: `instagram_business_manage_insights` (or `instagram_manage_insights` + `pages_read_engagement`); metrics include `views` and `reach` (`video_views` deprecated) | Standard Access for accounts you own and manage; Advanced Access (app review) for other users. Page Publishing Authorization may be required | Own accounts in Standard Access: yes for stats and publish, with a professional account. Multi-user release: needs app review | Instagram Platform docs (content publishing, insights) |
| **Facebook Pages** | Pages API (`pages_manage_posts`) | Page and post insights (`read_insights`) | Same Meta app review model; not fetched in detail in this pass | Probably yes for pages you manage; **not verified** here | not fetched |
| **X** | Create post, pay-per-use: $0.015 per request, $0.20 with a URL | Reads $0.005 per post resource returned; whether impressions and non-public metrics are included or billed separately was **not stated** on the pricing page | Credits bought upfront, no subscription, 3 M post reads per month cap on pay-per-usage; rate limits not on the page | Technically yes, with a running cost; statistics for a handful of posts are cheap (cents). Enable only on request, with a spending cap | X pricing page |
| **Mastodon** | `POST /api/v1/statuses`, scope `write:statuses`, `Idempotency-Key` supported, `scheduled_at` supported | `favourites_count`, `reblogs_count`, `replies_count` on the status; **no view count** | Per-instance rate limits (separate page, not read); the user registers an app on their own instance, no central approval | **Yes, now** (simplest and cheapest) | Mastodon docs (statuses) |
| **YouTube** | Data API upload requires app verification/audit for public apps (not fetched) | Analytics API: scope `yt-analytics.readonly` (views, likes and so on), revenue needs `yt-analytics-monetary.readonly`; quota and verification pages not fetched | OAuth consent; sensitive scopes need verification for public apps (general knowledge, not confirmed in this pass) | Stats for the owner's channel: yes (own project). Upload: out of scope | YouTube Analytics reference |
| **Hacker News** | no API to submit | read-only public API for item score and comment count | none | Stats only, by pasted URL; no publishing | general knowledge |
| **Product Hunt** | API v2 exists (GraphQL), write access is limited | vote counts readable | OAuth app, terms restrict commercial use (not fetched) | Stats maybe; publishing no | general knowledge, **not verified** |

Reading of the table: **feasible now with no external approval** are Mastodon
(publish and reactions), YouTube stats for the owner's own channel, Instagram and
LinkedIn in the single-owner setting (own accounts, Standard Access, self-serve
`w_member_social`), X if the owner accepts the metered cost. **Needs a platform
approval**: LinkedIn company page and own-profile stats, Reddit in any form, Meta
Advanced Access for multi-user. **Not possible by API**: Hacker News and Product Hunt
publishing. ERI is open source and installed by many people: it ships no OAuth client for any
provider. Each installation registers its own apps (section 10.1). The table above
describes the platforms, not any one installation.

### 5.4 Safety rules for the module

- Account linking is OAuth, started only from an interactive session of the person
  (not from an agent token), tokens sealed like Google's, never in the model's reach.
- Scopes are separate: `stats_read` is the default; `publish` is a second, explicit
  consent per account and per project.
- Publishing goes through approval with the exact final text, channel, account and
  time shown; scheduled posts are re-validated at send time; any edit after approval
  invalidates it. Posts generated from untrusted content (a web page, a mail) are drafts
  only.
- Kill switch per account and per project; every publish and every metrics pull is
  in the audit log; follower and engagement numbers are stored as platform facts.
- Respect each platform's automation rules (rate limits, disclosure of automated or
  AI-assisted content where required); a per-channel daily cap.

## 6. Home and agent features

Unchanged from the base proposal: a Home that answers "where are we, what do I do,
where is the material" in ten seconds, sections chosen by faces and capabilities with
empty states that offer an action; agent features (multi-source status, proposed
next steps, assisted decision log, briefing, project-restricted questions, guided
creation from templates, health checks) all behind approval, with file content always
untrusted. New cards from this revision: editorial calendar, post statistics,
launch checklist.

## 7. Brain versus Team

Same model and code in `brain_core` and mem0-api; Team differs in roles, quotas,
audit, shared service accounts and federation. A personal token must never become
shared access de facto; Drive write in Team needs admin-approved designated folders.

## 8. Phases

| # | Content | Status |
|---|---|---|
| 1 | Faces, templates, `0029` migration (cascade, startup ensure), capability merge, tests | **done** (PR 1) |
| 2 | API: set faces on create/patch, apply templates (idempotent); pins and `url` links not yet | **done** for faces and apply (PR 2) |
| 3 | Web Home with face-driven sections, i18n | **done, minimal** (PR 5) |
| 4 | Android Home (read-only cards) | |
| 5 | Milestones, people (CRM link), multi-source status | |
| 6 | Drive read (feature, picker, tool), then ingest | |
| 7 | Sheets: range tool and per-sheet summary | |
| 8 | Drive write (section 4.1), after the audit log and approval card exist | |
| 9 | `comms`: calendar, drafts, checklist (no platform access needed) | |
| 10 | Social stats connectors in this order: Mastodon, YouTube, Instagram, LinkedIn, X | |
| 11 | Publishing with approval, per channel opt-in | |
| 12 | OneDrive, Notion import, Dropbox, Team replication | |

## 9. Open questions

1. Should the admin console show an estimated monthly cost per metered provider
   before enabling it?
2. Where should community connector plugins live: in-tree under `connectors/` with a
   review checklist, or loaded from a directory the admin mounts?

## 10. Open-source installation model (revision, same day)

ERI is MPL-2.0 and installed by many people and teams, so nothing above is tied to one
person's accounts. The rules below apply to every connector in this design.

### 10.1 Each installation brings its own app credentials

- No OAuth client id or secret for any provider is committed or shipped (Google,
  Microsoft, Meta, LinkedIn, Reddit, X, Notion, Dropbox, ...). The admin enters them in
  the admin console (or `*_FILE` env mounts documented in `.env.example`); they are
  stored sealed like other connector secrets and never reach the model.
- One guide page per provider in `docs/connectors/<provider>.md`, same template:
  what you get, the minimal scopes, the redirect URI to register
  (`<public-base-url>/v1/connectors/<provider>/callback`), cost, whether the platform
  reviews the app and how long that takes, known limits, and the **manual fallback**.
  The admin console links to the guide and shows the exact redirect URI to copy.
- A provider without credentials is simply "not configured": its card shows the guide
  and the manual fallback, never an error.

### 10.2 Accounts: many per provider, chosen per project

- A person can link several accounts per provider (personal profile, a company page, a
  second workspace). Pages and organisations are accounts of their own with a role
  (admin, editor, analyst) read from the platform when linked.
- A project selects which linked account(s) it uses, per connector and per purpose
  (read, stats, publish). A member can only attach accounts they own; a project owner
  can enable an account for a project, never see its token.
- Revocation is one action per account ("Disconnect": revokes at the provider when it
  supports it, deletes the sealed token, stops every job that used it, keeps the
  already collected data unless the person also asks to delete it) and per project
  ("Stop using this account here").
- Team installations can add admin-owned shared accounts (service accounts, brand
  pages) with explicit project grants and audit.

### 10.3 Permission levels per connector

Every connector declares which levels it supports; the admin sets the ceiling for the
installation, the project owner chooses within it.

| Level | Meaning | Default |
|---|---|---|
| `read` | list, read, index, collect statistics | **default** |
| `draft` | read plus prepare drafts and proposals inside ERI (nothing leaves) | allowed |
| `write_approved` | write to the provider after a per-action approval with preview | admin must allow |
| `write_auto` | the existing **owner-marked `trusted`** mechanism of MCP/OpenAPI tools (AGENTS.md hard rule 6: the owner, not the model or the admin, opts one tool in), per connector and per designated target, with caps and audit | **off, never the default**; a connector may decline to offer it (Google Drive does) |

Review note (2026-12-06): an earlier draft let "the admin enable auto-writes", which
contradicts hard rule 6 ("never auto-approve"). `write_auto` is now only a name for the
owner's explicit `trusted` mark, and **this work does not implement it**: the level is in
the vocabulary (so manifests and the admin ceiling can already name it) and the code
refuses it everywhere (`brain_core.connectors.plugin.refuses_write`). It never applies to
content derived from untrusted sources, to deletion, or to sharing and permission changes.

Google Drive, admin choice of scope for the installation, each with its consequence:

| Choice | Access | What it implies |
|---|---|---|
| `drive.readonly` | read every file the account can read | Restricted scope. For a self-registered app in Testing mode refresh tokens expire after 7 days; moving to "In production" shows the unverified-app warning to users (and a user cap) unless Google verification and a security assessment are completed. Fine for a private install; a public service must complete verification |
| `drive.file` + Picker | only files the user picks or the app creates | Non-sensitive, no verification burden. Cannot see a folder's other or later files unless picked (folder behaviour with this scope is not documented in the sources read: test first) |
| `drive` (full) | read and write everything | Restricted scope, same verification story, plus the largest blast radius. Offer only with `write_approved` or stricter, and only for installations that accept that risk |

### 10.4 Providers are plugins

One interface, implemented per provider in `brain_core/connectors/<key>.py` (existing
pattern: metadata, `fields`, `reuses`) and loaded by key, so the community can add
providers. A provider implements any subset of four capabilities; the catalogue
shows only what it implements:

```
auth      begin(redirect_uri) / complete(code) / refresh / revoke -> sealed account record
sync      list(account, scope) / fetch(ref) / changes(cursor)      -> documents for the RAG
stats     collect(account, items, since) -> [(item, metric, value, taken_at)]
publish   preview(draft) / send(approved_draft) / delete(ref)      -> external id and url
```

Contract points: every capability states its permission level (10.3); `publish`
receives only an approved, frozen draft; all network calls go through the SSRF guard
and an allow-list of the provider's hosts; secrets only via the broker; tests offline
with `httpx.MockTransport`; a conformance test suite every plugin must pass; a
declared cost model (`free`, `metered`, `paid_plan`) shown to the admin.

### 10.5 Provider catalogue and priorities

Feasibility is "API available to a self-registered app" as far as known. Entries marked
(v) were checked in the sources used for section 5.3; the rest is general knowledge
and must be re-verified when the connector is built. Priority: P1 first wave, P2 next,
P3 community or later. "Manual" means the manual fallback of 10.7 always works.

| Provider | Capabilities | API feasibility | Cost | Approval needed | Prio |
|---|---|---|---|---|---|
| Google Drive / Docs / Sheets | auth, sync, write | yes (v) | free | restricted scopes: verification for public apps | P1 |
| Nextcloud (files, Excel) | sync, write | yes, WebDAV, already in ERI | free | none | P1 |
| URL / web page | sync | fetch with SSRF guard | free | none | P1 |
| CRM (Monica, already in ERI) | sync | yes | free | none | P1 |
| Mastodon | auth, stats, publish | yes (v), no view counts | free | none (own instance app) | P1 |
| Bluesky | auth, stats, publish | open AT protocol, app passwords/OAuth (general knowledge) | free | none | P1 |
| YouTube | auth, stats | Analytics API (v) | free (quota) | verification for public apps | P1 |
| Instagram | auth, stats, publish | professional accounts (v) | free | Standard Access own accounts; app review for others | P2 |
| Facebook Pages | auth, stats, publish | Pages API, not verified | free | Meta app review | P2 |
| Threads | auth, stats, publish | Threads API exists (not verified) | free | Meta review | P2 |
| LinkedIn | auth, stats, publish | yes (v) | free | member posting self-serve; pages and stats need Community Management approval | P2 |
| X | auth, stats, publish | yes (v) | metered (v) | none, pay-per-use | P2, admin cap required |
| Reddit | auth, stats, publish | access approval required since Nov 2025 | free | yes, manual review | P3, manual first |
| OneDrive / SharePoint | auth, sync, write | Microsoft Graph delta | free | tenant admin consent for broad scopes | P2 |
| Dropbox | auth, sync, write | yes, cursors | free | app review for production | P3 |
| Box | auth, sync | yes | free tier | app approval for enterprise | P3 |
| Notion | auth, sync | public API, per-page grants | free | none | P2 |
| Confluence | auth, sync | REST API | plan-dependent | none | P3 |
| Airtable | auth, sync | REST API | free tier | none | P3 |
| GitHub / GitLab | sync, stats | already in ERI (tickets, repo) | free | none | P1 (existing) |
| Jira / Linear / Asana | sync | REST/GraphQL APIs | plan-dependent | none | P3 |
| Slack / Teams / Discord | sync, publish | bot APIs | free | workspace admin install | P3 |
| TikTok | auth, stats, publish | Content Posting and Display APIs, audit required (not verified) | free | app audit | P3 |
| Pinterest | auth, stats, publish | API v5 (not verified) | free | app approval | P3 |
| Product Hunt | stats | GraphQL API, limited write (not verified) | free | OAuth app | P3 |
| Hacker News | stats | public read-only API; no submit | free | none | P2 (stats by URL) |
| Medium | publish | legacy API, not maintained (not verified) | free | none | P3, manual |
| Substack | publish | no public API | n/a | n/a | manual only |
| WordPress | publish, stats | REST API | free | none | P2 |
| Ghost | publish, stats | Admin and Content API | free | none | P2 |
| Mailchimp | stats, drafts | Marketing API | plan-dependent | none | P3 |
| Buttondown | stats, drafts | REST API | plan-dependent | none | P3 |
| Google Analytics | stats | GA4 Data API | free | OAuth verification for public apps | P2 |
| Plausible / Umami | stats | HTTP APIs, self-hostable | free (self-hosted) | none | P1 (self-host friendly) |
| Stripe / Lemon Squeezy | stats (revenue KPI) | REST APIs, read-only keys | free | none | P3 |
| App stores (Apple, Google Play) | stats | App Store Connect API, Play reporting | free | developer account | P3 |
| RSS / Atom feeds | sync, stats-by-URL | trivial | free | none | P1 |
| Email (IMAP) | sync | already in ERI | free | none | existing |

### 10.6 Draft visibility and permissions

Decision (2026-12-05): in **ERI Brain** drafts are visible to **all members of the
project** (`draft_visibility = all_members`, the default). Publishing approval is its
own permission, separate from edit; by default the owner and admins approve.
`guest_readonly` members see drafts like any other project content they can read.

In **ERI Team** visibility becomes a setting chosen by the admin and per project
(`author | role:<role> | all_members`) in the settings; its default is to be decided
when Team is designed. Team also adds organisation roles, per-channel approvers,
retention and an exportable audit log. The storage field is the same
`draft_visibility` in both editions, so Brain data carries over unchanged.

### 10.7 Works without any external provider

Everything has a manual path, and nothing depends on a paid service:

- Resources: any URL as a link, files in Nextcloud or a local folder, notes.
- Documents: write and pin inside ERI; no Drive needed.
- Communication: calendar, drafts and checklist are plain project data; "mark as
  published" with a pasted URL records the post.
- Statistics: add a post's numbers by hand, **import a CSV** (platform exports,
  analytics exports), or attach a screenshot that ERI reads with the vision model and
  proposes values for the person to confirm; every number keeps its `source`
  (`api`, `csv`, `screenshot`, `manual`) and is never invented by the model.
- Costs: metered providers (X) are off until the admin enables them with a monthly
  spending cap; ERI stops collecting or publishing when the cap is reached and says so.

## 11. Project agents (design only, nothing implemented)

Idea: every project has an agent centred on the project's data (plus the speaker's own memories in interactive chat, see 11.3), reachable from
inside the project (web dashboard and ERI Chat on mobile). A project can have several
agents with different prompts and several email addresses, each address with its own
prompt. Project agents live only inside the project.

### 11.1 What already exists (verified in the repo)

- **Agent definitions** (SPEC §17, `assist/agents/store.py`, API `POST/PATCH /v1/agents`):
  a named persona with instructions, starters, `summary`, and an allowlist of tools
  that can include agent-only MCP/OpenAPI servers. §692 (`AGENT_TOOLS_MODE=scoped`):
  an agent turn declares only the tools the agent lists, still enforced at execution.
  §745 and §751: tool packs for scoped agents (big connectors load on demand, with a
  safety net so a request that needs a tool never ends in "I have no tool").
- **"Studio agents"**: the Studio is the web/desktop/mobile place where agents and
  tool sources are created and edited (SPEC §444-§448, §465 for iOS; ERI Architect
  builds agents from a chat). A project agent can therefore be **derived from a
  Studio agent**: a copy of its definition with a different scope.
- **Consulting specialists** (SPEC §117, `assist/agents/consult.py`): ERI keeps a
  generated roster of the agents the caller may use (`consultable`) and `consult_agent`
  runs a sub-turn of the chosen agent; in a work space only that space's agents are
  consultable and a project-scoped member gets none.
- **Project chats** (SPEC §98; `brain_project_id` on the chat folder, `project_id` on
  conversations; moving and merging chats into projects, §98.8-§98.10, `project_move.py`):
  each project already has exactly one managed chat folder. So project chats exist,
  and the project agent is **the default agent of those chats**.
- **Project data**: links, docs, decisions, tickets, project memories tagged with the
  project, project folders (§21) with RAG restricted by prefix, and the project hub.
- **Mail**: the mailbox auto-reply and rules (`mail_autoreply.py`, `mail_rules.py`);
  mail profiles are old PR 1105 (not merged; this design depends on its `project_id`
  being nullable, see 11.6).

### 11.2 Model: virtual default, rows only when customised

Since every folder is a project, **no agent row is created per project**.

- **Default project agent (virtual).** Resolved at turn time from the project: same
  harness as any agent turn, scope = the project, prompt composed from the project's
  instructions plus the **faces** (section 3: a `launch` project adds launch
  guidance, a `code` project code guidance), tools = the project toolset (11.3).
  It has no id of its own beyond `project:<id>:default`; it needs no storage.
- **Persisted only when customised or bound to an email address**: a stored row that
  overrides the composed prompt, the tool list or the model, or carries an address.
- **Extra agents** are copies of existing agent definitions (including Studio agents)
  with a new field `scope = "project:<id>"` (null = global, as today). A copy is
  detached from its source (editing the source does not change the copy), keeps the
  source id in `meta.derived_from` for "update from source", and counts against a
  per-project cap.
- No migration for the virtual agent. Stored agents need only the `scope` column or
  meta field, nullable, so existing agents are unchanged.

### 11.3 Reading permissions and personal memories

Memories are what makes ERI useful, so the rule is about **who is speaking, through
which channel, and who can read the result**, not a blanket ban. Six rules:

1. **Interactive means an authenticated principal, structurally.** A turn is
   interactive only when its `Principal` came from an OIDC session or a paired device
   (the same bar as `google.web_only`). A WhatsApp number, an e-mail `From` header, a
   webhook, a routine or an agent/MCP token is **never** interactive, even when it
   matches a member's number or address. There is no "calling person" to borrow a
   memory scope from outside this case.
2. **Interactive and private to the speaker: project data plus the speaker's own
   memories.** In a project conversation that only the speaker can read, the project
   agent reads the project's linked data (docs, decisions, tickets, links, linked
   folders and files, project memories tagged with the project, indexed Drive/Nextcloud
   content under linked prefixes) **plus that person's own memories**: their scope and
   `family`, exactly as the rest of ERI resolves them.
3. **A conversation other members can read gets no memories at all.** Project chats
   live in the project's chat folder (SPEC §98) and may be shared with the members.
   Rules 2 and 4 cannot both hold in a conversation another member can open: memories
   resolved into it would sit in a place Bob reads. So the memory scope is resolved only
   when the conversation is private to the speaker; otherwise the turn is project-data
   only (memory tools not declared). The same applies to `family` memories: a project
   can have members outside the family, so `family` follows the personal rule.
4. **Never the personal memories of other members**, in any channel, and none of a
   member's memories placed in anything another member can read (project chats,
   summaries, drafts, documents, output of routines).
5. **External or non-interactive channels read only project data**: e-mail to a
   project address, WhatsApp from third parties, unknown senders, automatic jobs
   (routines, digests, briefings, statistics). The memory tools are not declared and
   the memory scope is not resolved. The personal mail, calendar and contacts of any
   member are outside project turns in every channel (closed tool list, as
   `SHARED_FOLDER_TOOLS`).
6. **ERI Team**: the memory policy is a setting per project or organisation with a
   **more restrictive default (project data only)**; an admin can allow rules 2-3 per
   project, subject to project roles; a `guest_readonly` member never gets personal
   memories.

**Enforcement is structural.** One pure function decides, from (principal kind,
channel, conversation visibility, membership role, installation policy), the tool
list to declare and the memory scopes the memory tools may resolve
(`brain-assist/assist/project_agents/policy.py`). It is enforced at the memory tool's
**scope resolution** (the tool refuses at execution even if a stale declaration
exists), not only at declaration (§692); the prompt is never the control.

**Exfiltration through writes.** Another member can plant instructions in project docs
or drafts, and a turn that resolved the speaker's memories could then be talked into
copying them into project-visible storage. So: project content written by others is
always wrapped as untrusted data; and **every write into project-visible storage made
in a turn that resolved memories goes through the approval preview with the exact text
shown**. That preview, not the prompt, is what enforces rule 4 on writes. A project
agent writes only through the usual approved tools (tickets, docs, drafts; sections 4.1
and 5.4), under the calling person's rights, never the agent's own.

**Agent ids are capabilities, not secrets.** Every endpoint or tool that accepts an
agent id such as `project:<pid>:default` re-checks `projects.read` on `<pid>` for the
caller **at execution time**, not only when the roster is built; a non-member gets 404
(not 403, so ids do not leak existence). A roster entry is a convenience, never an
authorisation.

The earlier FAQ reference (item Q22) is not in this checkout; if it states an absolute
ban it needs the same amendment.

**Non-leak tests shipped with the implementation** (offline, fictional members `alice`
and `bob`, fixtures per AGENTS.md):

- `alice` stores a personal memory; a project-agent turn as `bob` in the same project
  never resolves it (scope resolution and prompt both checked); a private turn as
  `alice` does.
- The same turn as `alice` in a conversation `bob` can read resolves **no** personal
  scope (rule 3), and `family` follows the same rule.
- A turn on the e-mail or WhatsApp channel, one with an unknown sender, and a routine or
  job turn declare no memory tools and resolve no scope, even if the sender claims to
  be `alice` or matches her address or number.
- A consult from the general ERI chat as `bob` into the project agent does not widen to
  `alice`'s memories; a non-member consulting the id gets 404.
- Team: with the default policy an interactive turn reads project data only; with the
  per-project setting enabled it reads the caller's own memories and still not another
  member's; a `guest_readonly` member never gets personal memories.
- The prompt and tool list of an external-channel turn contain no text taken from any
  member's personal memory.

### 11.4 Where project agents appear (and where they do not)

- **Not** in the global agent selector of ERI Chat, not in the global agent list of
  the Studio (the scope filter excludes `project:*`; the default agent is virtual and
  has no row to list).
- **Inside the project**: web dashboard project page (an "Agents" area and the
  project chat) and ERI Chat on mobile (entering the project folder shows its agent
  and extra agents). The project chat is "like ERI Chat but inside the project":
  same component (shared Chat/Code components rule), the folder's chats use the
  project agent by default.
- **Consulting from the main ERI**: `consultable()` gains project agents of projects
  the caller can read, so "how is project X going?" from the general chat works:
  ERI consults X's agent, which runs a sub-turn with the project toolset and returns
  the answer. The roster stays generated and bounded: project agents are listed by
  project name, only the default agents of projects named or recently used are
  offered (a lookup tool for the rest), never one roster line per project.

### 11.5 Prompt composition

Order, stable for cache reasons (the text before the tool block is shared): base
agent rules, project instructions (the existing field), face guidance snippets (by
canonical face order, English keys translated per locale), per-agent extra prompt.
Changing faces changes only the face part. Untrusted project content (files, Drive,
web) is always wrapped as data, never merged into the prompt.

### 11.6 Email addresses

A project can have several addresses, each mapped to one agent (virtual default or an
extra) and its own prompt override. This builds on mail profiles: a profile
(address plus rules and auto-reply behaviour) gets a **nullable `project_id`** and
nullable `agent_id`; a null project is today's behaviour. Incoming mail on a
project address runs a turn of that agent with the project toolset and the
installation's mail auto-reply safeguards (fail-closed auth, draft-or-reply mode per
profile, discard log, rate caps). Replies from an address inherit the permission
level of section 10.3: default is "draft for approval", automatic reply only if the
admin allows it. Addresses are per installation (domain configuration is the admin's),
nothing is hard-coded. Open dependency: the shape of the profile table is decided in #1105; this section only
requires the two nullable columns. Until old PR 1105 merges,
`brain-assist/assist/project_agents/mail.py` holds only the interface (a `ProjectAddress`
record and a resolver whose default answer is "no project"), documented and tested; no
address is read, created or answered.

### 11.7 Phasing

1. Virtual default agent and project chat default (no new tables).
2. Scope field on agents, "derive from agent" copy, Agents area in the project (web).
3. Mobile entry in ERI Chat, consult roster integration.
4. Email addresses per agent, after mail profiles merge.
5. Team: roles over agents, audit, per-agent permissions.

### 11.8 Open questions

1. A cap on extra agents per project and a cap on addresses.
2. Should an extra agent inherit the project's chat history as context or start clean?
3. Whether the global ERI may also write through a consulted project agent, or only
   read (proposal: read-only consult, writes via the main flow's approvals).

## 12. Review of 2026-12-06 (adversarial pass): what changed

- **Migration number** moved from 0028 to 0029: 0028 is claimed by old PR 1106.
- **Foreign keys** of the two new tables now cascade from `brain_projects`; with a plain
  FK every project that had a face would have failed to delete (HTTP 500). The
  migration is applied at startup like 0008 (`ensure_project_faces`) and the faces
  routes answer 503 until it is present.
- **`write_auto`** contradicted AGENTS.md hard rule 6; it is now the owner's `trusted`
  mark, never default, never for Drive, and not implemented here (10.3, 4.1).
- **Memory rule** made structural: interactive = authenticated principal; a conversation
  other members can read gets no memories; `family` follows the personal rule; writes
  made after memories were resolved need the exact-text approval preview (11.3).
- **Agent ids** are re-authorised on use (11.3).
- **Applying a template** claims its `brain_project_template_runs` row first and seeds
  only if the claim succeeded, in one transaction, so concurrent double submits are a
  no-op. It creates documents and goals only; milestones and routines are returned as
  suggestions because their stores (a milestones table, brain-assist routines) are not
  part of this work. Goals already present count against the cap of 5.
- **Connector plugins**: the read-only Drive client is GET-only (an AST test forbids
  write verbs, as for `GmailReadClient`); write methods refuse below `write_approved`;
  no OAuth client is shipped.
