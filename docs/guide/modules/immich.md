# Immich (photo metadata)

Italiano: [immich.it.md](immich.it.md)

ERI reads the **metadata** of your Immich photos, day by day. The photos themselves are not indexed.

## What ERI does with it

- The ingest (`ingest_immich` in `mem0-ingest/ingest_core/sources/immich.py`) asks Immich for the assets taken in the
  last *Giorni da importare* days (`POST /api/search/metadata`, with `x-api-key`). It writes one
  document per day, `immich-YYYY-MM-DD`, with places, people and captions.
- The app shows photo thumbnails through a proxy on the server (`GET /v1/app/photos/thumb/{asset_id}`,
  SPEC). The API key stays on the server.

## What you need

- The address of your Immich instance.
- An **API key** from Immich → Account → API Keys (the field help says so).
- The repository does not list the permissions the key needs yet. Give the key
  the narrowest permission that lets it search metadata, then check it with a test run.

## Setup in the dashboard

1. Go to **Settings → I miei collegamenti** and open the card **Immich**.
2. **URL istanza**: the address of your Immich, for example `https://immich.example.com`.
3. **API key**: paste the key. After saving it is shown masked (first 4 characters only, if it is 12 or more).
4. **Giorni da importare**: default 45. Press **Salva**.

## Environment variables (alternative)

From `.env.example`, for the primary user: `IMMICH_URL`, `IMMICH_API_KEY`, `IMMICH_DAYS` (window in days).
`IMMICH_OWNER` sets who owns those credentials.

## How to test

The Immich card has no **Prova** button. After the next ingest run, check its log: a bad URL or key
shows up as `Immich search page <n>: HTTP <code>` (warning in `mem0-ingest`).

## Limits

- Metadata only: the photo files themselves are not indexed.
- Only the last *Giorni da importare* days are scanned. Older days are not imported.
- One document per day, not one per photo.
- Results are paginated at 1000 items per page. The ingest handles that.
- The connector's own `list()` and `fetch()` are not implemented; the work is done by `ingest_immich`.
