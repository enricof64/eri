# Connectors and models

Moved out of the README: the connector model (sources and accounts), how to add one, and how to bring your own model. The generated catalog of every connector is in [`packages/brain_core/connectors/README.md`](../../packages/brain_core/connectors/README.md).

## Connectors

A connector answers three questions — *what exists*, *what is it*, *whose is
it* — and nothing else. The incremental window, the change detection, the
deletion of stale documents, the Markdown mirror, the retries: all of that is
written once, in the pipeline.

**Per-user** connectors mean everyone connects their own account and owns what
they import. **Shared** connectors are one instance for the whole deployment,
where ownership is decided by a routing rule instead of by credentials.

### Sources the brain reads

| | Connector | What it brings in | Scope |
|---|---|---|---|
| ☁ | [Nextcloud](https://nextcloud.com/) | Files and folders over WebDAV | Per-user — folder rules still available on a shared account |
| 🗄 | [Paperless-ngx](https://docs.paperless-ngx.com/) | Scanned and archived documents | Shared — routed **by tag** |
| 📷 | [Immich](https://immich.app/) | Photo metadata day by day: places, people, captions | Per-user |
| 🌍 | [Dawarich](https://dawarich.app/) | Location timeline: where you were and when | Per-user |
| ☺ | [Monica CRM](https://www.monicahq.com/) | Contacts, notes, recurrences, reminders | Per-user |
| 📚 | [SiYuan](https://b3log.org/siyuan/en/) | Personal wiki | Shared — routed **by notebook**, each notebook decides whether it also distils memories |
| ▦ | [AFFiNE](https://affine.pro/) | Notes and whiteboards | Shared — routed **by workspace** |
| 🔗 | [Linkding](https://linkding.link/) | Bookmarks with their tags, descriptions and personal notes | Per-user |
| 📰 | [Miniflux](https://miniflux.app/) | Articles from the RSS feeds you follow, as readable text | Per-user |
| 📌 | [Karakeep](https://docs.karakeep.app/) | Saved links, text notes and the passages you highlighted | Per-user |
| 📁 | Folder of notes | An Obsidian vault, a Logseq graph, a NAS share or any folder of Markdown, text, PDF and Word files, read-only, with no other service | Per-user |
| 🎙 | HiNotes | Recordings and transcripts from the HiDock voice recorder | Per-user |
| € | Wealthfolio | Accounts, holdings, net worth | Per-user |
| ▦ | Calendar (CalDAV) | Past and upcoming appointments, anchored in time | Per-user |
| ❤ | Open Wearables | Sleep, activity and vitals from wearable devices | Per-user |
| 🔔 | Push notifications | Outbound webhook for proactive messages — the one connector that writes *out* instead of reading in | Per-user |
| 🧠 | Generative model | The model the brain thinks with: distillation, auto-tagging, summaries, entity extraction | Shared |
| 🧭 | Embedding model | Turns documents into vectors for semantic search | Shared |

### Accounts the assistant and agents act with

These ingest nothing: they hold each person's credentials so that the
assistant's tools and the agents work *as that person*, and the service itself
decides what they may see.

| Connector | Used by |
|---|---|
| E-mail (IMAP + SMTP, any number of mailboxes) | Mail tools in brain-assist (read, triage; send only after confirmation), and tool servers that declare the `email` connector |
| Home Assistant | Home tools: state, control, camera snapshots, with the person's own HA token |
| Mealie | The Chef agent |
| Jellyfin, Radarr, Sonarr, Prowlarr, SABnzbd, Deluge, Aurral, slskd, Navidrome, Jellyseerr, Audiobookshelf | The media agent |
| Tasks | Which task store a person uses (stores register themselves, see *Adding a Task Backend*): CalDAV VTODO by default (bundled Radicale, Nextcloud or any CalDAV server). Optional, for whoever already runs Vikunja: in *Connected modules*, connector `tasks`, set `backend = vikunja` plus `vikunja_url` and `vikunja_token`; it then takes precedence over CalDAV for that person only (the URL can also default install-wide through the `VIKUNJA_URL` env of brain-assist). The old install-wide Vikunja account (`TASKS_LEGACY_VIKUNJA`) was removed on 2026-10-13 |

Credentials go in the dashboard (**Settings → My connections**) or in the
environment. The resolution order is always registry first, environment second,
so an existing deployment configured through `.env` keeps working and can move
to the UI one service at a time. Secret fields are **encrypted at rest** with
AES-256-GCM once a key is configured (`CONNECTOR_KEY_FILE`; generate one with
`python -m brain_core.connector_crypto genkey`), bound to their owner, row and
field so a ciphertext copied elsewhere does not decrypt —
[`packages/brain_core/connector_crypto.py`](../../packages/brain_core/connector_crypto.py).

### Adding a connector is one file

Drop a `<service>.py` into `packages/brain_core/connectors/`. There is no list
to update, no compose file to touch, no UI code to change: the registry
discovers sibling modules and indexes the `Connector` subclasses, and the
settings form is generated from the field declarations.

A fully commented template, the house rules, and the traps worth knowing are in
[`packages/brain_core/connectors/CONTRIBUTING.md`](../../packages/brain_core/connectors/CONTRIBUTING.md).

> [!TIP]
> Point Claude Code, Cursor or Gemini CLI at `CONTRIBUTING.md` and an example such as
> [`miniflux.py`](../../packages/brain_core/connectors/miniflux.py), and ask: *«write a single-file ERI connector
> for `YOUR-SERVICE`»*. The template, the traps and the offline-test style are all in those two files.

### Adding a Task Backend (2 files)

A task store (Todoist, Microsoft To Do, ...) is an adapter plus, if it needs its own credentials,
a connector. Nothing else is edited (no resolver, route, feature list or Dockerfile line).

1. **The adapter**: `brain-assist/assist/tasks/<slug>.py`, a class with the
   `TaskBackend` methods (`assist/tasks/backend.py`) and, at the bottom, the registration:

   ```python
   async def _build(ctx):                      # ctx.cfg = the person's `tasks` connector
       token = str(ctx.cfg.get("myservice_token") or "").strip()   # or: await ctx.conf("myservice")
       return MyBackend(token, ctx.tz) if token else None          # None = not linked

   STORE = StoreSpec("myservice", "My Service", _build)
   ```

   Declare what it cannot do in `Capabilities` (the app hides it; the API answers 501
   `tasks.unsupported`). The slug is public API: it never changes once shipped.
2. **The connector** (only if it has its own credentials):
   `packages/brain_core/connectors/<slug>.py`, as in "Adding a connector is one file". The person
   then sets `backend = <slug>` in *Attivita (ERI Task)*.

[`vikunja.py`](../../brain-assist/assist/tasks/vikunja.py) is the reference (adapter, mapping,
`_build`, `STORE`). Run `tests/test_tasks_registry.py` (a module that is neither an adapter nor
listed in `registry._SKIP` fails it) and add the store to `BACKENDS` in
`tests/test_tasks_contract.py`. Details: SPEC 36.12.

Want to try ERI on your own notes with nothing else to install? The
[`local_folder`](../../packages/brain_core/connectors/local_folder.py) connector reads a plain
folder (an Obsidian vault, a Logseq graph, a NAS share) read-only:
[how to set it up](../install/quickstart.md#index-a-folder-of-notes-obsidian-logseq-nas).

---

## Bring your own model

**Any OpenAI-compatible endpoint works.** The code only needs
`/v1/chat/completions` and `/v1/embeddings` — plus `/v1/audio/transcriptions`
and `/v1/audio/speech` if you want voice — which is why this runs equally well
against OpenAI, Ollama, llama.cpp, vLLM, LiteLLM, OpenRouter, or whatever you
have behind a gateway. You configure it in the dashboard: base URL, key, model
name. You can even point the bulk work (distillation, auto-tagging) at a cheaper
model than the one used for answers, and the assistant keeps a small model
registry so each agent can use a different one.

> [!WARNING]
> The **embedding** model is different. Pick it at installation and leave it
> alone. Every chunk already indexed is a vector of a fixed width produced by
> one specific model; change the model and the width may no longer fit the
> column, and even at equal width the coordinates mean something else — search
> starts returning confident nonsense instead of failing loudly. Changing it is
> a migration: it means re-embedding the entire corpus.
