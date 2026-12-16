# Nextcloud, calendar and tasks

Connect your own Nextcloud account. Each person links their own account, so ERI
uses only that person's files, calendar and tasks.

## What ERI does with it

- **Files** (`nextcloud`): the ingest (`eri-brain-ingest`, `_ingest_nextcloud_one`) imports
  your Nextcloud files into your memory. ERI can also upload files to Nextcloud
  (`nextcloud_upload` in `brain-assist/assist/attachments.py`).
- **Notes**: ERI Note works offline on your Nextcloud Notes (`apps/brain-android/docs/eri-note-and-task.md`).
- **Calendar** (`caldav`): events from a CalDAV calendar, from 45 days back to 400 days
  ahead. The ingest indexes them as source `calendar`; brain-assist reads and edits them
  with `calendar_free`, `calendar_add`, `calendar_move` and `agenda_brief`.
- **Tasks** (`tasks`): ERI Task and ERI's task tools store to-dos as VTODO in your CalDAV
  calendars, or in your own Vikunja if you already run one (optional; ERI does not install it).

## What you need

- The address of your Nextcloud server.
- A Nextcloud **app password**, not your login password. Field help: Nextcloud → Security
  → app password.

- Only if you use Vikunja for tasks: your Vikunja URL and an API token (permissions: tasks, projects,
  labels).

## Setup in the dashboard

1. Open the dashboard and go to **Settings → I miei collegamenti**.
2. Card **Nextcloud**: fill **URL server** (for example `https://nextcloud.example.com`),
   **Utente**, **Password app**. **Cartella radice** defaults to `/`. Press **Salva**.
3. Card **Calendario (CalDAV)**: on Nextcloud leave **URL CalDAV** empty, so it reuses the
   Nextcloud credentials. **Giorni indietro** (default 45) and **Giorni avanti** (default
   400). Press **Salva**.
4. Card **Attività (ERI Task)**: leave **Archivio** empty for CalDAV. For Vikunja, set
   **Archivio** to `vikunja`, then **URL Vikunja** and **Token API Vikunja** (it applies to you only).
   **Lista predefinita** is where tasks without a list go.

## Environment variables (alternative)

From `.env.example`, for the primary user only: `NEXTCLOUD_URL`, `NEXTCLOUD_USER`,
`NEXTCLOUD_PASSWORD`, `NEXTCLOUD_INGEST_PATH`. Calendar: `CALDAV_OWNER`,
`CALDAV_DAYS_BACK`, `CALDAV_DAYS_FORWARD`. Tasks have no environment fallback on purpose.

## How to test

There is no **Prova** button for these three cards. Save, then ask ERI for your agenda:
it uses `agenda_brief`.

## Limits

- Folder rules (`NC_USER_RULES`) apply only to the accounts listed in `NC_SHARED_ACCOUNTS`.
  On a personal account every file belongs to its owner.
- Only Nextcloud is verified as a CalDAV server. A URL that contains `/dav/` is used as
  it is; any other URL is treated as Nextcloud (`brain_core/connectors/caldav.py`).
- The `list()` and `fetch()` methods of the Nextcloud connector are not implemented. The
  ingest is a dedicated function in `eri-brain-ingest`.
- Recurring events are indexed only where an occurrence falls in the window.
