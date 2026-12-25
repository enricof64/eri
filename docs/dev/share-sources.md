[Index](README.md)

# Share sources: sharing things that are not in ERI Files

ERI Share only publishes read-only **bundles made by the Files server** from items of ERI Files. The gateway never holds a credential of another
service and never fetches a URL, and that does not change. So anything else (an artifact of a chat, a Brain document, later a mail attachment,
a photo, a finance export) is **first copied into the person's own Files**, then shared like any other file:

```
ShareSource.resolve(principal, ref, options) -> Resolved(payloads, title, source_ref)     bytes, authorised as the person
materialize_and_share(principal, kind, ref, days, password, max_downloads)
    PUT <personal space>/<folder>/<name>   (the person's own Files session, If-None-Match: *)   then   POST /v1/share-links
```

Code: `brain-assist/assist/share_sources.py` (registry, copy, link, ledger) and `share_adapters.py` (the adapters).

## Contract of an adapter

| Member | Meaning |
|---|---|
| `kind` | the registry key (`artifact`, `files`, `brain_document`) |
| `policy` | `Policy(default_days, max_days, zip_allowed, scan_required, max_bytes)`. `default_days`, `max_days` and `max_bytes` are enforced here. **`zip_allowed` and `scan_required` are declared, not enforced yet**: every link made through this layer is a `files` link, so the gateway's and the Files server's rules for that producer apply (the scan is always on, fail closed). They become real with a producer of their own (a finance export: 14 days, no zip) |
| `materializes` | `False` only for `files` (already in Files: no copy; that is the existing `share_stage files=[…]` path of the tool, not a second implementation) |
| `resolve(principal, ref, options)` | returns `Resolved(payloads=[Payload(name, data, mime)], title, source_ref, extras)` or raises `ApiError` |

Rules every adapter must keep:

1. **The person's own access, never broader.** `resolve` runs the same check as reading the thing (`visible()` for an artifact, `Principal.ensure` plus
   the Brain's own check for a document, the mailbox's rules for a mail). Not allowed looks like not found.
2. **Size-capped:** `SHARE_SOURCE_MAX_MB` (default 50) per payload, lowered by `policy.max_bytes`.
3. **Scanned like the rest:** the Files server scans every snapshot and fails closed. A mail attachment goes through the attachment gate **before** it is copied.
4. **No overwrite, no duplicates:** a taken name becomes `name (2).ext`; the same source with the same bytes shared again reuses the file saved before
   (ledger `share_sources.sqlite`: person, kind, `source_ref`, sha256, file id; never a password).
5. **No active content on the share host:** links are `mode: download`.
6. **Untrusted text** (mail, documents) is data: names are cleaned with `spec.clean_filename`, never echoed from the server.

`SHARE_SOURCE_FOLDER` (default `Condivisi dalla chat`, up to 4 segments) is the folder in the person's personal space, created when missing.

## Adding one

Write a class with `kind`, `policy`, `materializes`, `resolve`; call `share_sources.register(...)` in `share_adapters.register_all()`. The REST routes of the
artifact (`artifact_share.py`) and the assistant tool (`share_stage` with `artifact_id` / `document_id`) are the model: a new source gets a stage argument
in `tools/share.py` and, if a screen needs it, its own route file. Planned next (the ones marked * are in `share_producers.py`, below): mail attachment (through the gate, only from
messages the person can read), Paperless/archive document, Brain note, Immich item or album, finance export, files and images generated in chat.

## REST (artifacts)

| Route | |
|---|---|
| `GET /v1/artifact-share/config` | `{enabled, reason, max_days, default_days, folder, password_min}`; `reason`: `not_configured`, `not_allowed`, `links_off`. Clients show the action only when `enabled`; the reason is for a settings page |
| `GET /v1/artifacts/{id}/share-links` | the person's live links for this artifact |
| `POST /v1/artifacts/{id}/share-links` | `{version?, days?, password?, max_downloads?}` -> 201 `{share:{id,url,expires}, password, generated, saved:[{name,path,reused}], extras, days}`; the password is in this answer only |
| `DELETE /v1/artifacts/{id}/share-links/{share_id}` | revoke |

Errors use stable codes a client localises: `share.scan_unavailable`, `share.unscanned`, `share.blocked`, `share.quota`, `share.too_large`,
`share.disabled` (public links are off), `share.not_allowed`, `share.not_configured`, `share.days`, `share.password`, `share.ephemeral`, `share.not_shareable`.
When the link fails after the copy, the file stays in Files and the message names its path.

## Second producers and read-only adapters (`share_producers.py`)

All off unless their own switch is on (`1`/`true`/`yes`/`on`); a switched-off kind answers 409 `share.source_off`. The assistant offers them through
`share_stage` with `source_kind` + `source_ref` (only the kinds that are on appear in the tool), always staged, previewed and approved by the person;
no job or agent reaches them on its own. Each is read-only toward its source and hands bytes to `materialize_and_share`, so expiry, scan, hold and
limits are the Files server's.

| Kind | Switch | `ref` | Policy | Notes |
|---|---|---|---|---|
| `finance_report` | `SHARE_PRODUCER_FINANCE` | `net-worth`, `allocation`, `overview`, `cashflow`, `goals` | 7 days, max 14, no zip | the person's own finance view as escaped Markdown; `extras` carries `contains_net_worth` for the warning |
| `brain_export` | `SHARE_PRODUCER_BRAIN` | up to 20 document ids, comma separated | 7 days, max 30 | one Markdown dossier; each document goes through the Brain's own check |
| `mail_attachment` | `SHARE_SOURCE_MAIL` | `mailbox/message/attachment` | 7 days, max 30, 10 MiB | only the person's own mailbox; goes through the attachment gate (channel `share`) BEFORE it is copied; refused if the gate is not set up |
| `paperless` | `SHARE_SOURCE_PAPERLESS` | document number | 7 days, max 30 | the original file, after the Brain's check |
| `photo` | `SHARE_SOURCE_PHOTOS` | photo id | 7 days, max 30 | the person's own library key; the original file |

Gaps G9 and G10 of [share-gaps.md](share-gaps.md) are closed by these kinds. Still true: they are `files` links for the gateway (no separate producer tag
in the bundle area), so the per-producer quota of the design page is not enforced here.
