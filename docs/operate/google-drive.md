[Index](README.md)

# Google Drive through «Connect Google» (read only)

A person who already linked a Google account (calendar and/or Gmail) can let ERI **read their Google Drive** with one more click, and link
Drive folders (optionally to a project) so ERI can answer from their files. It is the same account and the same OAuth client: one more
*feature* (`drive_readonly`) asked by incremental authorization. SPEC §862. ERI **only reads** Drive: it never creates, changes, moves,
shares or deletes anything.

## What the operator does in Google Cloud (once)

Prerequisite: «Connect Google» already works ([google-calendar-mirror.md](google-calendar-mirror.md)): connector key, `WEB_PUBLIC_URL`,
an OAuth client of type *Web application*. Then, in the **same Google Cloud project**:

1. **APIs & Services → Library → Google Drive API → Enable.** If you skip this, Google accepts the sign-in but every Drive call answers
   `accessNotConfigured` (HTTP 403); ERI then tells the person that the operator must enable the Drive API.
2. **Google Auth Platform → Data Access** (older consoles: *OAuth consent screen → Scopes*) → **Add or remove scopes** → add
   `https://www.googleapis.com/auth/drive.readonly` (shown as «See and download all your Google Drive files») → Save. Keep the calendar and
   Gmail scopes already there. No new client and no new redirect URI.
3. **Google Auth Platform → Audience** (older: *Publishing status*): keep **In production**, not *Testing*.
4. Nothing to restart. The next time a person presses **Allow ERI to read this Drive** (Settings → Connections → Google), Google asks only for the new
   permission, on the same account. People who never linked Google start with **Connect Google account** and can tick Drive there.

The exact menu names change between console versions; the three things to find are *Drive API enabled*, *the `drive.readonly` scope on the
consent screen* and *publishing status In production*.

## Things to know

- **`drive.readonly` is a *restricted* scope** (like `gmail.readonly`): in *Testing* status refresh tokens expire after 7 days (the account turns to
  «reconnect»); *In production, unverified* shows the «Google hasn't verified this app» warning and is capped at 100 users, which is fine for a
  household or a small team. Offering it to the public needs Google's verification and a security assessment: this project does not ship a shared Google
  client, each installation brings its own (see [google-gmail.md](google-gmail.md)).
- **Why not `drive.file`?** It only sees files the person picks or the app creates, and cannot see the other files of a folder. ERI's folder link needs the whole
  folder, so the install asks for `drive.readonly`. Never the full `drive` scope.
- **Where the data goes.** Requests go only to `www.googleapis.com`. The refresh token stays sealed in eri-brain-api; ERI services get an access token of about an hour,
  per call. File text is indexed in ERI's own search under that person, like any other document, and reaches the model only inside untrusted blocks.
- **Stopping.** «Stop Drive access» forgets the linked folders and removes their files from ERI's search at the next ingest cycle (every 6 hours). Google keeps the
  permission until the person removes ERI in *Google Account → Security → Third-party access* (the card says so). Disconnecting the Google account revokes everything.

## What the person does and sees

Settings → Connections → Google → the account → **Google Drive**: *Allow ERI to read this Drive* → on Google's screen keep the Drive box ticked (granular consent) → back in ERI:
paste a folder's link (or its id) or **Browse my Drive**, optionally type a project name, **Link folder**. The row shows *Waiting for the first sync*, then *Synced* with how many files
were seen and indexed, or *Last sync failed: will retry* / *Reconnect this Google account*. **Unlink** removes that folder's files from ERI's search.
In chat, ERI has `drive_search` and `drive_read` for the person's own Drive.

## Google's MCP servers, 2027-02-01 and the quota (SPEC §866)

On 2026-11-24 Google announced that from **2027-02-01** AI agents and similar tools must reach Workspace data through Google's official remote MCP servers
(or the Workspace CLI) instead of the REST APIs, and that agent traffic on the REST APIs falls under Standard-tier quotas (about 5,000 requests per day per
project per product), with paid tiers from **2027-04-01**. ERI can reach Drive and Gmail through those servers, read only, behind one setting; nothing changes until you set it.

| Setting (brain-assist) | Meaning |
|---|---|
| `GOOGLE_ACCESS=rest` (default) | ERI's chat tools use the REST APIs, as before |
| `GOOGLE_ACCESS=auto` | MCP first; on a connection, authorization or «not enabled» failure it logs `google-access: ... falling back to REST` and uses REST. **Safe to turn on before the Cloud steps are done** |
| `GOOGLE_ACCESS=mcp` | MCP only; a failure is shown to the person, no fallback. Use it once `auto` shows no fallback lines |
| `GOOGLE_MCP_VARIANT=v1self` (default) | Google's endpoint for hosts without approval prompts (what ERI is). `v1` is the primary endpoint |
| `GOOGLE_INGEST_ACCESS=rest` (eri-brain-ingest) | background Drive indexing; stays on REST, see below |

**What the operator does in Google Cloud (once, same project as «Connect Google»)**

1. **Enable the MCP services:** `gcloud services enable drivemcp.googleapis.com gmailmcp.googleapis.com` (or open each one in *APIs & Services → Library*). Keep
   `drive.googleapis.com` and `gmail.googleapis.com` enabled too: the MCP servers use them, and so does the REST fallback.
2. **Mark the OAuth client as an agent:** *Google Auth Platform → Clients →* your *Web application* client → tick **Use this client for an AI-powered agent** → Save. Without it Google answers
   `invalid token` / «The caller does not have permission» on `tools/call`, even though sign-in works. No new client and no new redirect URI; people do not have to reconnect.
3. **Scopes** on the consent screen (*Data Access*): `https://www.googleapis.com/auth/drive.readonly` and `https://www.googleapis.com/auth/gmail.readonly`. ERI uses only these two for reading; the other
   scopes Google lists for its MCP servers (`drive.file`, `gmail.compose`, `gmail.modify`, `gmail.settings.basic`) are for writing and ERI does not call a tool that needs them.
4. **Audience: *In production*** (not *Testing*, where refresh tokens expire after 7 days).
5. Set `GOOGLE_ACCESS=auto` for brain-assist and restart it. Check **`GET /v1/google/access`** (administrator): `access_mode`, whether `tools/list` answers (it needs no token, so it only proves
   the endpoint is up) and a one-call probe of your own account; `first_error` says what is missing. When both products show `probe.ok: true` and the log has no `falling back to REST` lines, you can set `mcp`.

**Chat tools only.** The switch covers `drive_search`, `drive_read` and, for a Google-connected mailbox, `mail_search` and `mail_read`. Attachment downloads, reply drafting peeks and the bulk triage scans stay on REST (the Gmail MCP has no
attachment download and a triage scan is one request per message). Over MCP the text of a Google Sheet is Google's own text rendering, not CSV.

**The background indexer and the open question.** Google says «AI agents and similar tools». The chat tools are an agent; whether eri-brain-ingest, which indexes your linked Drive folders every 6 hours into ERI's search, is
one is not settled by what Google published. It stays on REST (`GOOGLE_INGEST_ACCESS`; `mcp`/`auto` are accepted but have no effect yet: the MCP road for it is not built, SPEC §866.5). Rough REST quota maths for a household,
per project and product, as estimates: nothing changed → about 70 requests per cycle for 2,000 files in 60 folders, so ~300 a day (6% of 5,000); each changed file ~2 requests; a first import of N files ~2N once (2,000 files ≈ 4,000, spread
over several days by the 150-files-per-folder-per-cycle cap); each chat use ~2. A bulk mail triage scan costs one request per message (up to 2,000 per scan). If after 2027-02-01 Google counts the indexer and you hit the cap:
link fewer or smaller folders, or accept a paid tier from 2027-04-01.

| What you see | Cause | Fix |
|---|---|---|
| «the Google Drive MCP service is not enabled in the Google Cloud project» | step 1 skipped | enable `drivemcp.googleapis.com` / `gmailmcp.googleapis.com` |
| «Google refused the Drive MCP call: ... tick «Use this client for an AI-powered agent»» | step 2 or scopes (step 3) | tick the box on the OAuth client |
| `google-access: ... falling back to REST` in the brain-assist log (auto) | one of the above, or an outage | `GET /v1/google/access` shows which |
| «Google asked for a human approval for this action» | Google wants a click ERI cannot give | use `v1self` (default); the answer is not retried over REST |

## Troubleshooting

| What you see | Cause | Fix |
|---|---|---|
| «the Google Drive API is not enabled in the Google Cloud project of this install» | step 1 skipped | enable the Drive API in the project that owns the OAuth client |
| Google refuses the consent: *access blocked / app not configured for this scope* | scope not on the consent screen | step 2 |
| «Google did not give ERI permission to read your Drive» | the Drive box was unticked | press Allow again and keep it ticked |
| «Google no longer accepts this connection» after about a week | project still in *Testing* | step 3, then **Reconnect** |
| folder stays *Waiting for the first sync* | the ingest cycle has not run yet (every 6 hours) or eri-brain-ingest cannot reach eri-brain-api | wait, or check the eri-brain-ingest log for `Drive[` lines |
| a file is missing | it is a binary other than PDF/DOCX, over 20 MB, or beyond the first 2,000 files of the folder | open it in Drive; link a smaller sub-folder |
