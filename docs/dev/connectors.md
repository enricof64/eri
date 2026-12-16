# Adding a connector

A **connector** describes one external service: which credentials a person
enters, how they are shown, and, for data sources, how documents are listed and
fetched. Every connector is one file in `packages/brain_core/connectors/`. The
registry (`registry.py`) discovers files by themselves, so there is no list to
update, no compose change and no UI change. The settings screen in the
dashboard and the API both read the catalog.

**Read [`packages/brain_core/connectors/CONTRIBUTING.md`](../../packages/brain_core/connectors/CONTRIBUTING.md) first.**
It has a fully commented template and a list of known traps. This page tells
you where a connector fits in the system, and what the template does *not*
tell you.

## Three kinds of connector

| Kind | Example | Who reads it |
|---|---|---|
| **Data source** (ingest) | `linkding.py`, `paperless.py`, `nextcloud.py` | `eri-brain-ingest`, which imports documents into RAG under the owner's name |
| **Credentials for a tool** | `mealie.py`, `wealthfolio.py`, `wearables.py`, `email.py`, `home_assistant.py` | brain-assist and tool servers, through the credential broker (SPEC §32) |
| **Configuration only** | `llm.py`, `embeddings.py` | the services that read model settings |

The kind is recorded in `consumers`, a list of the services that read this
connector. `test_registry.py` sorts the keys into `LEGACY_SOURCE_KEYS`,
`NEW_SOURCE_KEYS` and `TOOL_KEYS`. Add your key to the right set.

## Per-user or shared

- **`scope = SCOPE_PER_USER`** (the default, and almost always the right one).
  - Each person links their own account.
  - Credentials are stored as one row per person in `brain_user_services`. A
    connector with `multi = True` stores one row per account, as
    `<key>:<id>`.
  - Imported documents belong to the person whose credentials fetched them.
  - A person can share a connection with others through `shared_with`.
- **`scope = SCOPE_SHARED`**. Use this only for a service that genuinely has
  one instance for everybody, such as a household Paperless.
  - An admin configures it (`brain_service_config`).
  - Ownership of each document comes from a routing rule (`routing`) and the
    connector's `owner()` method. Typical rules use a folder, tag, notebook or
    workspace.
  - Never default the owner to a fixed person.

Credentials are encrypted at rest: `secret` fields, and any field whose name
looks like `token`, `password`, `secret` or `key`. The cipher is AES-256-GCM,
keyed by `CONNECTOR_KEY_FILE`; see `packages/brain_core/connector_crypto.py`.
The API only ever returns `mask()`ed copies. Do not invent another storage
place for credentials.

## Skeleton

This is the shape of a real connector, `linkding.py`, cut down:

```python
"""Linkding — bookmarks, with the tags and notes the user wrote on them."""
from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Linkding(Connector):
    key = "linkding"                 # stable: stored in the database
    label = "Linkding"
    icon = "🔗"                      # one character
    category = "note"
    scope = SCOPE_PER_USER
    summary = "Bookmarks with their tags, descriptions and personal notes."
    docs = "https://linkding.link/"
    order = 140

    fields = [
        field("url", "Instance URL", "url", required=True, placeholder="http://linkding:9090"),
        field("token", "API token", "secret", required=True,
              help="Linkding → Settings → Integrations → REST API."),
        field("archived", "Include archived bookmarks", "bool", default="false"),
    ]
    env = {}                         # legacy env vars per field; new connectors leave it empty
    consumers = ["eri-brain-ingest"]

    async def list(self, conn: Connection) -> list:
        import httpx                 # lazy: the registry imports every module at startup
        ...                          # paginate; return [DocRef(ref_id=stable_id, version=etag_or_updated_at, ...)]

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        import httpx
        ...                          # return Document(ref_id=..., title=..., text=...); text="" means "nothing to index"
```

Rules that bite:

- **Imports.** Import `httpx` and any SDK **inside** the methods. The registry
  imports every sibling module at startup, and one failing import takes down
  the whole catalog.
- **`ref_id` must be stable** across runs. It becomes the RAG `doc_id`, and a
  changing id produces duplicates instead of updates.
- **`version` is the cheap change detector** (ETag, `updated_at`).
  `source_date` is the document's own date, not the import date.
- **What stays out of the connector:**
  - incremental windows and diffing;
  - stale-document deletion;
  - the markdown mirror;
  - RAG queueing, tagging and distillation;
  - retries and caching.

  The pipeline owns all of these.
- **Dependencies, logging, network.** Use the standard library plus `httpx`.
  No secrets in logs, no `print`, no imports from services (`server.py`,
  `ingest.py`).
- **URLs.** A URL a person types is used as-is from inside the Docker network.
  A connector that follows links found *in* documents must not follow them
  to private addresses. `email.py` shows an `ipaddress` check; see
  [security.md](security.md#4-ssrf).

## Making the data actually arrive (current state)

The `list()`/`fetch()` interface is the target design, but **the scheduler in
`eri-brain-ingest/ingest_core/cycle.py` does not call it generically yet**. Today `run_all()`
runs one hand-written function per source (`ingest_paperless`,
`ingest_nextcloud`, `ingest_dawarich`…). Linkding, Miniflux and Karakeep
implement `list()`/`fetch()` and are tested, but no scheduled job calls them
yet. `local_folder` is the exception: it is wired to `run_all()` through
`eri-brain-ingest/ingest_core/sources/local_folder.py`, which is a worked example of a
connector whose `list()`/`fetch()` are called by a source function (the connector
stays a library; the source owns state, deletion and RAG queueing).

So for a new data source you either:

1. Write the connector file (catalog, credentials, `list`/`fetch`, offline
   test), **and** add an `ingest_<key>()` function plus a `("<key>", ingest_<key>)`
   entry to `run_all()`. Follow the per-user pattern of the existing functions:

   ```python
   async def ingest_example():
       """One run per person who linked their own account."""
       for owner, cfg in connections("example"):          # [(user_id, config)], registry first, env fallback
           if not is_configured(cfg.get("url"), cfg.get("token")):
               continue
           try:
               await _ingest_example_one(owner, cfg)          # rag_ingest(text, source="example", title=..., doc_id=..., user=owner)
           except Exception as e:
               log.error(f"Example[{owner}] error: {e}")       # never log cfg
   ```

   Keep scan windows and the "known documents" view **per owner**
   (`rag_fetch_known(source, only_user=owner)`). Otherwise one person's run
   marks another person's documents as stale and deletes them.

2. Or contribute the generic driver that calls `Connector.list()`/`fetch()`
   for every per-user connection. That is the more valuable PR. Discuss it in
   an issue first.

A **tool-credential** connector needs no ingest code. Declare it, then:

- brain-assist built-in tools read it for the caller (see
  `brain-assist/assist/caller.py` and `docstores.py`);
- or a tool server declares it in `x-second-brain` and receives it through the
  broker. See [tool-servers.md](tool-servers.md).

## Tests

```bash
python3 packages/brain_core/connectors/test_registry.py      # or: cd packages && python -m pytest brain_core -q
```

`test_registry.py` checks the following for every connector:

- the scope is valid and `order` does not collide;
- the icon is a single character and the field types are known;
- every `env` key names a real field.

Put the connector's own tests in `packages/brain_core/connectors/test_<key>.py`
(see `test_email.py` and `test_caldav.py`). Feed the pure transforms with fake
JSON, and stub HTTP with `httpx.MockTransport`. No network.

## Checklist

- [ ] One file in `packages/brain_core/connectors/`. The `key` is stable and lowercase, and its docstring is in English.
- [ ] `scope` is chosen deliberately. Shared connectors have a routing rule and never fall back to a named person.
- [ ] Every secret field has type `secret`. Nothing in `env` points at a variable that holds a person's name.
- [ ] The key is added to the right set in `test_registry.py`, and an offline `test_<key>.py` exists.
- [ ] For data sources, an `ingest_<key>()` function exists and is scheduled in `run_all()`, with per-owner windows.
- [ ] The README connector table, and the SPEC if brain-assist uses the connector, are updated.
