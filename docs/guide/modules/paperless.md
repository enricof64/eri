# Paperless-ngx (shared documents)

Italiano: [paperless.it.md](paperless.it.md)

Paperless is a **shared** connector: one instance and one token for the whole installation.
Only an administrator can change it.

## What ERI does with it

- The ingest (`ingest_paperless` in `mem0-ingest`) imports the text Paperless has already extracted
  (`content`) for each document. ERI does no OCR of its own.
- Each document is attributed to one user by routing. Per `.env.example`, the owner comes from the
  document owner (`PAPERLESS_USER_MAP`), and the tag rule (`PAPERLESS_TAG_USERS`) is an explicit override.
  A document with no match goes to `PAPERLESS_UNMATCHED`, which defaults to `quarantine` (not indexed).
- Brain-assist can upload files to Paperless (`paperless_upload` in `brain-assist/assist/attachments.py`).

## What you need

- The URL of your Paperless-ngx instance.
- An **API token** of the Paperless user that ERI reads with. The repository does not say how to create
  it; see the Paperless-ngx documentation.
- Administrator rights in ERI, to change the shared connector.

## Setup in the dashboard

1. Go to **Settings → I miei collegamenti** and open the card **Paperless-ngx**. If you are not an
   administrator, you cannot save it.
2. **Instance URL**: the address of the instance.
3. **API token**: paste the token. It is shown masked afterwards.
4. Press **Salva**. The routing is set on the server, with the variables below, not on this card.

## Environment variables (alternative)

From `.env.example`: `PAPERLESS_URL`, `PAPERLESS_TOKEN`. Routing: `PAPERLESS_USER_MAP` (format
`utente_brain=utente_paperless`), `PAPERLESS_TAG_USERS`, `PAPERLESS_UNOWNED_USER` (documents with no owner),
`PAPERLESS_UNMATCHED` (`quarantine` or a user). Never send an unmatched document to someone else in silence.

## How to test

There is no **Prova** button. Tag one test document with a routing tag, then check it after the next ingest run.

## Limits

- One token for everybody: access is decided by routing, not by the token.
- The routing rule in `brain_core/connectors/paperless.py` (`owner()`) is still a TODO. The routing
  that applies today is the server variables above.
- Unmatched documents are quarantined and not indexed, unless you set `PAPERLESS_UNMATCHED` to a user.
- The connector's own `list()` and `fetch()` are not implemented; the work is done by `ingest_paperless`.
