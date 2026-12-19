# Connectors

A connector is one external service ERI can talk to, declared in **a single
file** in this folder. It answers three questions and nothing else: *what
exists* at the service, *what is it*, and *whose is it*. Everything around that
is written once, outside the connector: incremental windows, change detection,
deletion of what disappeared, the Markdown mirror, indexing, retries and
logging.

Some connectors are **sources** the brain reads (notes, files, feeds), some are
**accounts** the assistant acts with (mail, calendar, tasks, home), and a few
are **outbound** (notifications). A connector is either **per person** (each
user links their own account) or **shared** (one instance for everybody, with
documents attributed by a routing rule).

Tasks are a good example of the per-person choice: the task backend is chosen
by each person. It is CalDAV by default (it works with the credentials of your
calendar or Nextcloud); people who already run Vikunja can optionally point
their own connection at it with `backend = vikunja` in the `tasks` connector.

## Catalog

The table below is generated from the connector files by
`scripts/connectors-catalog.py`. Do not edit it by hand: run
`python3 scripts/connectors-catalog.py --write` after changing a connector
(CI runs `--check`).

<!-- connectors-catalog:start -->
| Connector | What it provides | Kind | Scope | Auth | Status |
| --- | --- | --- | --- | --- | --- |
| [`llm`](llm.py) | Turns your documents into memories, tags and summaries. | account | shared | token |  |
| [`embeddings`](embeddings.py) | Semantic search over your documents and memories. | account | shared | token |  |
| [`monica`](monica.py) | Contacts, birthdays and notes about people, in chat and in People. | source | per person | token |  |
| [`carddav`](carddav.py) | Contacts: your address book and Monica stay in step, in People and in chat. | account | per person | password |  |
| [`dawarich`](dawarich.py) | Questions like «where was I last Tuesday?» and the Map. | source | per person | token |  |
| [`immich`](immich.py) | Places, people and captions of your photos in search and the journal. | source | per person | token |  |
| [`wearables`](wearables.py) | Sleep, activity and vitals in ERI Health and the morning brief. | source | per person | token |  |
| [`hinotes`](hinotes.py) | Your voice recordings, transcribed and searchable. | source | per person | password |  |
| [`wealthfolio`](wealthfolio.py) | Net worth, accounts and investments in ERI Finance. | account | per person | password |  |
| [`caldav`](caldav.py) | Your calendar in chat and on Today: read, add and move events. | source | per person | password |  |
| [`hermes-push`](hermes_push.py) | Proactive notifications (reminders, the brief) sent to your phone. | outbound | per person | token |  |
| [`nextcloud`](nextcloud.py) | Your files in search, «save this to my cloud» and notes; tasks and calendar reuse its login. | source | per person | password |  |
| [`webdav`](webdav.py) | Your files in search, «save this to my cloud», project folders and agent backups, without Nextcloud. | source | per person | password |  |
| [`paperless`](paperless.py) | Scanned documents, searchable and quotable in chat. | source | shared | token |  |
| [`siyuan`](siyuan.py) | Your SiYuan wiki in search and memory. | source | shared | token |  |
| [`affine`](affine.py) | AFFiNE notes and whiteboards in search. | source | shared | token |  |
| [`linkding`](linkding.py) | Your bookmarks in search and chat. | source | per person | token |  |
| [`miniflux`](miniflux.py) | Articles from your feeds in search and chat. | source | per person | token |  |
| [`freshrss`](freshrss.py) | ERI News: the filtered news stream and the curated newsletter. | account | per person | password |  |
| [`local_folder`](local_folder.py) | The notes and documents in a folder of yours, in search and in chat. | source | per person | none |  |
| [`karakeep`](karakeep.py) | Saved links, notes and highlights in search and chat. | source | per person | token |  |
| [`mealie`](mealie.py) | ERI Chef: recipes, meal plan and shopping list in chat. | account | per person | token |  |
| [`email`](email.py) | ERI reads and sorts your mail and answers questions about it. | account | per person | password |  |
| [`pingvin`](pingvin.py) | Share links made as you, with your own Pingvin quota. | account | per person | password |  |
| [`home_assistant`](home_assistant.py) | Lights, climate, sensors and cameras from chat and voice. | account | per person | token |  |
| [`jellyfin`](jellyfin.py) | Films and series: ask what is new and what to watch (ERI media). | account | per person | password + token |  |
| [`radarr`](media_services.py) | Search and add films from chat (ERI media). | account | per person | token |  |
| [`sonarr`](media_services.py) | Search and add series from chat (ERI media). | account | per person | token |  |
| [`prowlarr`](media_services.py) | Release search across your indexers (ERI media). | account | per person | token |  |
| [`sabnzbd`](media_services.py) | Your Usenet download queue in chat (ERI media). | account | per person | token |  |
| [`deluge`](media_services.py) | Torrent status and control in chat (ERI media). | account | per person | password |  |
| [`aurral`](media_services.py) | Search and download music from chat (ERI media). | account | per person | token |  |
| [`slskd`](media_services.py) | Soulseek music downloads from chat (ERI media). | account | per person | token |  |
| [`navidrome`](media_services.py) | Your music and playlists in chat. | account | per person | password |  |
| [`jellyseerr`](media_services.py) | Request films and series from chat. | account | per person | token |  |
| [`audiobookshelf`](media_services.py) | Audiobooks and listening progress in chat. | account | per person | token |  |
| [`tasks`](tasks.py) | Tasks and reminders: ERI Task, the task tools in chat and the morning brief. | account | per person | password + token |  |
| [`notes`](notes.py) | ERI Note in the apps and on the web: where its notes are kept. | account | per person | none |  |
| [`trip`](trip.py) | TRIP: your trips, places and itineraries in chat. | account | per person | token |  |
<!-- connectors-catalog:end -->

## Add a connector: one file

1. Drop `<service>.py` in this folder. The registry discovers sibling modules
   by itself: no list to update, no compose file, no UI file.
2. Declare the metadata (`key`, `label`, `scope`, `fields`, ...) and implement
   `list()` and `fetch()`. The settings form is generated from the `fields`
   declarations.
3. Run `python3 packages/brain_core/connectors/test_registry.py`, then
   `python3 scripts/connectors-catalog.py --write` to refresh the catalog above.

The full contract, with a commented example and the house rules, is in
[CONTRIBUTING.md](CONTRIBUTING.md).

**AI-assisted tip.** Point Claude Code, Cursor or Gemini CLI at
[CONTRIBUTING.md](CONTRIBUTING.md) and an example such as
[miniflux.py](miniflux.py), then ask: "write a single-file ERI connector for
YOUR-SERVICE". Review the result against the house rules (no new dependencies,
no secrets in logs, offline tests).

For the simplest possible source, read [local_folder.py](local_folder.py): it
indexes a folder of notes (Obsidian, Logseq, a NAS share). Setup is described in
[the quickstart](../../../docs/install/quickstart.md#index-a-folder-of-notes-obsidian-logseq-nas).
