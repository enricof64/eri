# eri-brain-ingest

The worker that pulls documents from the sources a person has connected, extracts their text and sends it to the
document index ([`eri-rag-api`](../eri-rag-api/README.md)) under that person's name. It has no HTTP API of its own:
`python ingest.py` starts a scheduler (`ingest_core/scheduler.py`) and nothing else. Design of the connector side:
[`docs/dev/connectors.md`](../docs/dev/connectors.md).

## What and when

- **Schedule**: one cron job per day at `INGEST_HOUR` (default `1`, i.e. 01:00), `max_instances=1`. The hour is
  first read from eri-brain-api (`GET /v1/internal/settings/ingest`, so it can be changed from the dashboard and
  is re-read every 10 minutes); `INGEST_HOUR` is only the fallback when that API does not answer. A cycle that
  was skipped (container down at the hour) is made up shortly after start. The weekly distillation runs in a
  separate one-shot process (`INGEST_ENRICH_MODE`, default `subprocess`).
- **Sources** live one module each in `ingest_core/sources/`: `paperless`, `nextcloud`, `webdav`, `local_folder`,
  `gdrive`, `affine`, `notes`, `calendar`, `immich`, `monica`, `pim` (off unless `INGEST_PIM=on`), `feeds`, `digest`. The nightly loop is
  `ingest_core/cycle.py`.
- **Extraction** (`ingest_core/extract*.py`, `extractors/`): PDF with page numbers, office documents, e-mail
  files, images by OCR (through the OCR proxy), audio and video by transcription. The memory extraction checks text against
  `ingest_core/secrets.py` so that credentials never become memories.

## Whose documents

Every document is written under a person's scope. Credentials come from the per-person connections kept by
eri-brain-api (`GET /v1/internal/connections/<service>`, cached `CONN_CACHE_TTL` seconds, `ingest_core/scopes.py`);
for a source configured only in this service's environment the `<SERVICE>_OWNER` variables say whose it is. A
person that was erased is removed from the local Markdown mirror at the start of each cycle (`ingest_core/erased.py`).

## Configuration

URLs and tokens are read in `ingest_core/config.py`; every variable is documented in
[`docs/operate/env/ingest.md`](../docs/operate/env/ingest.md).

## Tests

```bash
cd eri-brain-ingest && python -m pytest . -q
```

`fixtures/` holds small invented PDFs and mail files that the extractor tests read to measure the text they
produce. The folder is in `skip_paths` of `.privacy-guard.json` **on purpose**: binary and layout-test files
cannot be scanned as text, and they contain only made-up content.
