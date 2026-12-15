# Adding a connector

A connector is **a single file** in this folder. No list to
update, no compose file to touch, no UI file to modify: the
registry discovers the sibling modules by itself and indexes the subclasses of
`Connector`. A pull request that adds a service is one new file plus, if
needed, a test.

```
packages/brain_core/connectors/
├── base.py            Connector, DocRef, Document, Connection, field()
├── registry.py        auto-discovery + catalog/validate/mask/…
├── nextcloud.py       ┐
├── paperless.py       ├─ one file per external service
├── …                  ┘
├── test_registry.py   offline tests (no network, no database)
└── CONTRIBUTING.md    this file
```

## In three steps

1. Copy the template below into `<service>.py`.
2. Fill in the metadata and implement `list()`, `fetch()`, and `owner()` if the
   service is shared.
3. Run the tests:
   ```bash
   python3 packages/brain_core/connectors/test_registry.py
   ```

The connector appears in the settings when the service restarts. No
migration is needed: the credentials are rows keyed by the connector's key.

## Complete, commented example

```python
"""Readeck: saved articles for deferred reading."""

import hashlib

import httpx

from .base import Connection, Connector, DocRef, Document, SCOPE_PER_USER, field


class Readeck(Connector):
    # ── identity ────────────────────────────────────────────────────────────
    # `key` ends up in the database and in the API URLs: choose it once and
    # never change it. Lowercase, no spaces. The file name may differ
    # (hermes_push.py → key "hermes-push"): `key` rules.
    key = "readeck"
    label = "Readeck"           # how it appears in the settings
    icon = "🔖"                  # one character, not an image: no assets
    category = "note"           # groups the cards in the UI
    summary = "Saved articles and their text content."
    docs = "https://readeck.org/"        # link to the service, optional
    order = 130                 # position in the catalogue; omit it and you end up last

    # per_user  = everyone has their own account, and owns what they import
    # shared    = one instance for everyone, and attribution happens by rule
    scope = SCOPE_PER_USER

    # ── configuration ───────────────────────────────────────────────────────
    # The order of the fields is the order of the form. Types: text · url · secret · int · bool.
    # `secret` never comes back in clear from the API: it is masked on read.
    # Put `required=True` only on what the connector cannot run without:
    # it is what makes it look "incomplete" to the user.
    fields = [
        field("url", "Instance URL", "url", required=True,
              placeholder="http://readeck:8000"),
        field("token", "API token", "secret", required=True,
              help="Readeck → Profile → API tokens."),
        field("days", "Days to import", "int", default="90"),
    ]

    # Map field → historical environment variable. It only serves those migrating from a
    # compose-based configuration: the registry wins, the environment is the fallback.
    # A new connector can leave it empty.
    env = {"url": "READECK_URL", "token": "READECK_TOKEN"}

    # Who reads this connector. Purely informative (documents the catalogue).
    consumers = ["eri-brain-ingest"]

    # Only if the recorded source differs from the key, like `caldav` which
    # writes `calendar`. When in doubt, leave it out.
    # source = "readeck"

    # ── execution ───────────────────────────────────────────────────────────
    async def list(self, conn: Connection) -> list:
        """What exists at the source, in the cheapest possible way.

        Rules that pay off:
        - STABLE `ref_id` from one round to the next: it becomes the doc_id in the RAG, and
          an id that changes produces duplicates instead of updates.
        - fill `version` with whatever the source offers to notice a change
          without downloading (ETag, updated_at, hash). It is what makes the
          cycle incremental: without it, everything is downloaded again every time.
        - `source_date` is the date OF THE DOCUMENT, not today's. The distiller
          uses it for `valid_from`: without it, a 2019 contract appears valid from
          today.
        - one paginated call, not one per item.
        """
        days = conn.int_("days", 90)      # int_ does not blow up on a dirty value
        async with httpx.AsyncClient(
                base_url=conn.get("url"), timeout=60,
                headers={"Authorization": f"Bearer {conn.get('token')}"}) as c:
            r = await c.get("/api/bookmarks", params={"limit": 500})
            r.raise_for_status()
            return [DocRef(ref_id=f"readeck-{b['id']}",
                           title=b.get("title") or b["id"],
                           version=b.get("updated") or "",
                           source_date=(b.get("created") or "")[:10],
                           url=b.get("url") or "")
                    for b in r.json().get("items", [])]

    async def fetch(self, conn: Connection, ref: DocRef) -> Document:
        """The content of ONE reference. It is the only expensive step, and it is called
        only for what has really changed.

        Returning `text=""` is legitimate (an empty note, an image without
        text) and means "nothing to index": the pipeline records the version
        anyway, so the file is not downloaded again in the next round.
        """
        async with httpx.AsyncClient(
                base_url=conn.get("url"), timeout=60,
                headers={"Authorization": f"Bearer {conn.get('token')}"}) as c:
            r = await c.get(f"/api/bookmarks/{ref.ref_id.removeprefix('readeck-')}/article")
            r.raise_for_status()
            text = r.text.strip()
        return Document(ref_id=ref.ref_id, title=ref.title, text=text,
                        file_type="text", source_date=ref.source_date,
                        content_hash=hashlib.md5(text.encode()).hexdigest(),
                        metadata={"url": ref.url})

    # `owner()` must be overridden ONLY in shared connectors, to apply the
    # routing rule (folder, tag, workspace, notebook). In a per-user
    # connector the default is already right: whoever owns the credentials
    # owns the documents.
```

## What does NOT belong in the connector

The temptation is to write the whole cycle inside it, as `ingest.py` used to. The
reason this folder exists is that this pipeline is written
once. These stay **outside** the connector:

- incremental window and periodic `full scan`;
- comparison with the existing index and skipping what has not changed;
- detection of stale items and deletion;
- markdown mirror, queueing to the RAG, auto-tag, distillation into memories;
- retry, logging, connection cache.

The connector answers three questions (*what is there*, *what is it*, *whose is it*) and
nothing else.

## Sharing between users

A connection has an owner and a `shared_with` list: a family Nextcloud is configured
once and shared, instead of making everyone paste the same password. Use
`conn.readers` (owner first, lowercase, deduplicated) when you need to know who can
read; `conn.owner` remains the owner of what is imported.

## House rules

- **No new dependencies.** Standard library plus `httpx`, which is already there.
  One more official SDK for a connector is one more update that can
  break the whole ingest.
- **Comments in Italian, docstrings in English** (historical rule of this folder; new
  files may use English for both, see AGENTS.md).
- Comment the *why*, not the *what*. Traps won at a high price (a
  parameter that the API omits if you do not ask for it, a `Depth: infinity` that WebDAV
  servers truncate) go next to the code that avoids them, otherwise
  someone will "simplify" them away.
- **No secrets in logs**, and no `print`.
- **No imports from the services.** This is a library: if you need something from
  `server.py` or `ingest.py`, it must be moved to `brain_core`, not imported.
- Tests must run **without network and without database**. If your connector
  deserves a test of its own, call it `test_<service>.py` and pass fake replies.
