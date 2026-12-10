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
- **Where the data goes.** Requests go only to `www.googleapis.com`. The refresh token stays sealed in mem0-api; ERI services get an access token of about an hour,
  per call. File text is indexed in ERI's own search under that person, like any other document, and reaches the model only inside untrusted blocks.
- **Stopping.** «Stop Drive access» forgets the linked folders and removes their files from ERI's search at the next ingest cycle (every 6 hours). Google keeps the
  permission until the person removes ERI in *Google Account → Security → Third-party access* (the card says so). Disconnecting the Google account revokes everything.

## What the person does and sees

Settings → Connections → Google → the account → **Google Drive**: *Allow ERI to read this Drive* → on Google's screen keep the Drive box ticked (granular consent) → back in ERI:
paste a folder's link (or its id) or **Browse my Drive**, optionally type a project name, **Link folder**. The row shows *Waiting for the first sync*, then *Synced* with how many files
were seen and indexed, or *Last sync failed: will retry* / *Reconnect this Google account*. **Unlink** removes that folder's files from ERI's search.
In chat, ERI has `drive_search` and `drive_read` for the person's own Drive.

## Troubleshooting

| What you see | Cause | Fix |
|---|---|---|
| «the Google Drive API is not enabled in the Google Cloud project of this install» | step 1 skipped | enable the Drive API in the project that owns the OAuth client |
| Google refuses the consent: *access blocked / app not configured for this scope* | scope not on the consent screen | step 2 |
| «Google did not give ERI permission to read your Drive» | the Drive box was unticked | press Allow again and keep it ticked |
| «Google no longer accepts this connection» after about a week | project still in *Testing* | step 3, then **Reconnect** |
| folder stays *Waiting for the first sync* | the ingest cycle has not run yet (every 6 hours) or mem0-ingest cannot reach mem0-api | wait, or check the mem0-ingest log for `Drive[` lines |
| a file is missing | it is a binary other than PDF/DOCX, over 20 MB, or beyond the first 2,000 files of the folder | open it in Drive; link a smaller sub-folder |
