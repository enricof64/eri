# Google Drive connector (read only)

Status: **wired** (SPEC §862): consent, folder linking, ingest and the `drive_search` / `drive_read` tools. The step-by-step Google Cloud setup is in
[docs/operate/google-drive.md](../operate/google-drive.md). Below: what the connector is and its limits.

Original status: first connector plugin of the business-projects design
(`docs/design/2026-12-05-business-projects.md`, sections 4 and 10). It reads; it never
writes. Writing arrives later, behind the per-action approval card.

## What you get

- Link a Drive folder to a project; ERI lists the files under it, reads Google Docs and
  Slides as text, Sheets as CSV (first sheet only) and plain text files, and indexes them
  for the project's questions.
- Changes are picked up incrementally with the Drive `changes` feed; a file that moves out
  of the linked tree, or is trashed, is removed from the index.
- Binary files (PDF, images, Office files) are listed with their metadata; their text comes
  from the usual extractors of the ingest.

## You bring your own Google app

ERI ships **no** OAuth client id or secret. The installation registers its own Google Cloud
project (the same one Google Connect already uses for Calendar and Gmail), enables the Drive
API there, and the connector reuses the account the person has already connected. Nothing in
this repository or in the container image names a Google app.

Redirect URI: the one Google Connect already uses, `<WEB_PUBLIC_URL>/` with the trailing slash (see
[Google Calendar](../operate/google-calendar-mirror.md)). No new client and no new redirect URI.

## Scopes: the administrator's choice

| Choice | What it can see | What it implies |
|---|---|---|
| `drive.readonly` (**what ERI asks**) | every file the account can read | Restricted scope. A self-registered app in Testing mode has refresh tokens that expire after 7 days. In production it shows the unverified-app warning and a user cap unless Google verification and a security assessment are completed. Fine for a private install |
| `drive.file` with the Picker (not used) | only files the person picks or the app creates | Non-sensitive, no verification. It cannot see other or later files of a folder unless they are picked (test the folder behaviour first) |

Never request the full `drive` scope for reading.

## Permission level

The connector declares level `read` for `sync`. The installation ceiling and the project choice
can only lower it. `write_auto` does not exist in this code base; Drive never offers it.

## Cost, review, limits

- Cost: free (Google API quota).
- Review: restricted scopes need Google's verification for a public app; none for a private one.
- Limits: 2000 files per sync, 200 000 characters of text per file, folders 20 levels deep,
  Sheets export only the first sheet.
- Data that leaves: nothing. Requests go only to `www.googleapis.com`, redirects are not
  followed, and the access token is short-lived (the refresh token stays sealed in eri-brain-api).

## Without Google (manual fallback)

Put the files in a Nextcloud or local folder and link that folder to the project, or link
individual pages as URLs. Everything in the project works the same.
