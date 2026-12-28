# Privacy and security

What ERI Brain does with your data and what protects it, in one page. Every statement
points at the file or the page that says it in detail; where something is **not**
guaranteed, this page says so.

## Where your data lives

- **On your machine.** The database, the document chunks, the Markdown mirror and the
  conversation history are in Docker volumes of your own installation. Nothing is sent to
  a service operated by this project.
- **Your model, your choice.** Any OpenAI-compatible endpoint works, including one you run
  yourself ([`docs/install/models.md`](install/models.md) runs a local model for you). Prompts
  go to the endpoint you configure and nowhere else.
- **Cloud models are opt-in, per person.** A person may add their own API key (Anthropic,
  OpenRouter, other OpenAI-compatible providers), keep it private or share it with the
  household with a monthly budget. When the local model is busy the assistant only *offers*
  an API model with a card: nothing leaves the server without a click.
  `PAID_OPENROUTER_ZDR=on` restricts OpenRouter keys to zero-retention endpoints
  ([configuration](operate/configuration.md)).
- **Services that call out.** Everything that leaves the machine is in the table below. A
  blank in the *Switch off* column means it cannot be turned off without losing the feature.

  | Service | What it sees | Default | Switch off / self-host |
  |---|---|---|---|
  | Your model provider (only if you add a cloud key) | the conversation of the turn, retrieved memories and documents, tool results | off until a key is added; background jobs refuse a non-local model while `private_data_models=local_only` (the default) | do not add a key; `CLOUD_MODELS` names aliases that must count as cloud |
  | Open-Meteo | the place of a forecast, rounded to 2 decimals (~1 km) | on, no key | leave the weather tool off |
  | Nominatim (OpenStreetMap) | the point of a reverse geocoding, 4 decimals (~11 m) for an address, 3 or 2 for a street or a district; the text of a place search | on | `NOMINATIM_URL` (self-hosted), empty = off |
  | Overpass (OpenStreetMap) | the point and radius of a «near me» search, 4 decimals | on | `OVERPASS_URL` |
  | Photon (komoot) | a point from the GPS timeline, 4 decimals, to name a place | on | `PHOTON_URL`, empty = off |
  | OSRM | the two ends of a route | off until `OSRM_URL` is set | self-host |
  | Klipy | the search text of the GIF picker (through the server's own proxy, never the device) | off until `GIF_PROVIDER=klipy` and a key are set | unset them |
  | SearXNG and the sites it reads | the web query, and the URL of every page the reader opens | on when `SEARXNG_URL` is set (the bundled container) | unset `SEARXNG_URL`; `RESEARCH_READER_URL` (a third-party page reader) is off unless set |
  | Map tiles | the area being looked at, to the basemap provider an administrator chose | none, or the self-hosted tiles (`MAP_TILES_URL`), unless an administrator sets an external provider | choose `none` or `self` in the map settings |
  | Apple Push (APNs) | the notification text **only when the device registered with `preview: true`**; otherwise a generic line, a device token and the app id | generic text (default since 2026-12) | do not register the device |
  | ntfy / UnifiedPush / Web Push | an encrypted payload (RFC 8291) and a topic hash; no text | on for registered devices | self-hosted ntfy |
  | GitHub, Hugging Face | update checks and on-device model downloads, chosen by the person | on request | do not use them |
  | Third-party MCP servers | whatever the tool's arguments carry, to the server the person added | off until added | remove the connection |

  A hostile or curious reader of those services' logs learns the points and queries above and
  nothing else: there is no analytics, crash reporter or telemetry from ERI to its author.
- **Web search after private data was read.** Once a turn has read mail, calendar, documents or memories, the web
  tools are refused for the rest of that turn, because the query text could carry what was read. With
  `PUBLIC_SEARCH_SUBAGENT=1` a gated `public_web_search` stays available: a server-side check refuses addresses,
  numbers and keys, sends names and numbers only if the person typed them in this conversation, and otherwise shows
  the exact text and waits for a yes in a later message. Details: [web search](install/web-search.md#public-search-after-a-private-read).
- **A cloud model in a conversation.** The turn's text, retrieved memories, documents and tool
  results go to the provider of the model the person picked. Finance and health tools are
  refused on a non-local model unless the install allows cloud models for private data
  (`private_data_models=allow_cloud`). A shared key means the shared texts sit in the key
  owner's provider account.
- **Reports and tickets.** A «Not right» report copies the question and answer into its
  ticket only if the person agreed when reporting; otherwise the ticket carries the category,
  severity and the general fix.

## Per person, not per installation

- **Isolation is the default.** A new user sees themselves and nothing else. Visibility grows
  only through explicit grants (`member` of a shared container such as a family scope,
  `reader` of another account), one row each, neither transitive
  ([Authentication](guide/authentication.md), [scopes](../packages/brain_core/scopes/README.md)).
- **Agents act as you.** No agent holds a service account. brain-assist sends a short-lived
  signed identity (Ed25519, two minutes, bound to one server) and only to servers the operator
  trusts the caller's *own* connector configuration. Someone who has not linked their mailbox
  gets "connect your account", never the administrator's ([Assistant and agents](guide/assistant.md)).
- **Other people's e-mail addresses are never listed**, not even for an administrator, and
  every administrator action on someone else's connections lands in an audit table.
- **Writes ask first.** Anything that writes (mail, calendar, files, server actions) shows an
  approval card; effectful tools carry idempotency keys so a re-sent turn never repeats an
  e-mail.

## Credentials

- **Sealed at rest.** Secret fields of connectors are encrypted with AES-256-GCM once a key
  is configured (`CONNECTOR_KEY_FILE`), bound to their owner, row and field so a copied
  ciphertext does not decrypt. `./install.sh` generates the key; installs made before it adopt
  it with `./install.sh --harden` ([`connector_crypto.py`](../packages/brain_core/connector_crypto.py)).
  **Back the key up**: without it the stored credentials cannot be read.
- **Tool-server secrets** are encrypted too, behind an SSRF guard for outbound calls.
- **Internal tokens** are generated by the installer; example or weak values are refused
  (`ERI_ALLOW_WEAK_SECRETS=1` is for throw-away test stacks only).

## Network exposure

- By default every published port is bound to `127.0.0.1`.
- The dashboard's LAN port grants **administrator rights by design** (it is the emergency path
  when OIDC is down). Do not expose it beyond a trusted network; anything reachable from outside
  must go through the authenticating proxy ([deploy guides](deploy/README.md)).
- Identity is decided by *which port* a request arrived on, not by headers a client can forge
  (the reasoning is at the top of [`eri-brain-dashboard/nginx.conf`](../eri-brain-dashboard/nginx.conf)).
- API documentation endpoints (`/docs`, `/openapi.json`) are off unless `ERI_API_DOCS=1`;
  REST authentication is `enforce` by default.
- **The public booking page** (`/b/*`, [booking](operate/booking.md)) is the one unauthenticated surface of the assistant besides pairing and signed links. It is served from a **dedicated host** that answers only `/b/`; every other path there, and `/b/` on every other host, is a 404. It sets a strict CSP, loads nothing from a third party, answers every «not found» identically, rate-limits per address and per owner, and uses a self-hosted proof of work (no Turnstile).
- **ERI mails someone who is not its user in exactly one case:** the confirmation of a booking, from a mailbox the owner chose for that booking type, to the address the visitor typed into the form, with a fixed text that never contains what the visitor typed, capped per recipient, per owner and per day ([ADR 0012](adr/0012-visitor-booking-confirmation-mail.md)). A type with no sender chosen sends nothing.
- More: [hardening](operate/hardening.md).

## Retention and deletion

- **Erasing a person, a space or a project.** `DELETE /v1/users/{id}` only *deactivates*. The
  real erasure is a second, deliberate step by an administrator: `POST /v1/admin/erase`, a dry
  run that lists what each layer would remove, repeated with `confirm` set to the exact id to do
  it. It covers memories, the diary, the graph cache and graph files, the document index, the
  Markdown mirror, the assistant's own stores (chats, calls, notes, push registrations,
  reports), notes, SMS, tokens and settings, and keeps a tombstone so the id cannot be reused.
  What it cannot reach is in every answer (`not_erased`): backups, what the person put in a
  shared scope, and the source systems. Details: [retention and erasure](privacy/retention-and-erasure.md).
  A module that is not installed (brain-assist absent: `ERI_MODULES` without `assist`, or an empty
  `ASSIST_URL`) is reported under `skipped` and does not make the run `partial`; a module that is
  configured but unreachable still does, and holds the tombstone back. Export does the same
  (`skipped` in `MANIFEST.json`).
- **Export.** `GET /v1/me/export` returns your data as one ZIP (access and portability,
  GDPR art. 15 and 20); an administrator can do it for a person at `/v1/admin/export/user/{id}`.
- **Correcting or deleting a memory** does not copy its text anywhere: the change log only says
  that a memory was removed or corrected, and its graph entities go with it.
- **Raw data expires after a number of days** you choose per class (calls, diary text, raw coding
  events, «Not right» reports, the change log of replaced facts, SMS). Off by default until
  the host sets `RETENTION_MODE=live` (it starts as `dry_run`: nothing is deleted).
  [Retention](operate/retention.md).
- Chat history is kept forever by default; `CHAT_HISTORY_RETENTION_DAYS` (and a per-person
  setting) limits it. Deleted chats and tickets stay in the trash for `TRASH_RETENTION_DAYS`
  (30 by default).
- Documents are mirrored as Markdown with YAML front matter, so your corpus stays portable
  even if you discard the vector database. The mirror is *not* regenerable by re-running the
  ingest (it is incremental).
- Logs: containers keep 3 files of 10 MB, and the logs hold identifiers, sizes and error
  classes, not the text of a memory, a question, a title or a transcription.
- Variables and defaults: [configuration](operate/configuration.md#complete-variable-list-generated).

## Backups

Erasure removes data from the live system; **copies in backups live until they age out** (database dumps 14 days; offsite snapshots by their own policy).

The shipped scripts dump PostgreSQL (and the optional Monica database) nightly and a restore
drill checks them. **Other state is not covered** (graph, Markdown mirror, agentmemory,
connector key). The inventory of what is and is not protected is in
[Backup and restore](deploy/backup-restore.md); read it before relying on it.

## The Live Brain View

The optional view that lights up recalled memories sends ids and labels only, never text, is
owner-only and off by default ([SPEC §221](brain-assist/spec/0221-live-brain-view-the-event-bus-the-owner-only-stream-and-the.md)).

## What this page does not claim

ERI does not claim that mail is only ever processed by a local model, that a mailbox is
connected read-only, or that a deployment is audited. Mail tools read and triage with the
model you configured, and send only after confirmation. If you need a stricter policy, point
the installation at a local model and review the [hardening guide](operate/hardening.md).
There has been no independent security audit; report problems as described in
[SECURITY.md](../SECURITY.md).

## The repository itself

No personal data belongs in the repository: a `privacy-guard` hook checks every commit and push
([`docs/dev/privacy-guard.md`](dev/privacy-guard.md)).
