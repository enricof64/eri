# Owner actions: what the repository cannot do

Everything here needs the host, a contract or a legal or product decision. Nothing in the code or in this pull request performs it.
Items are ordered by value.

## Deploy and verify (host)

1. **Deploy** the images of this change when ready (brain-assist, eri-brain-api, eri-rag-api, eri-brain-ingest, eri-brain-dashboard). The Compose
   files now carry a log-rotation block; `docker compose up -d` recreates the containers to apply it.
2. **Add `ASSIST_INTERNAL_TOKEN` to eri-brain-api's environment** if it is not there (the erase and export routes call brain-assist with it) and check
   that `INTERNAL_TOKEN` of brain-assist is the same value.
3. **Rotate or truncate the existing Docker logs** once: `max-size` applies to new containers; old `*-json.log` files stay large
   until the container is recreated. Check `/var/lib/docker/containers/*/*-json.log` sizes.
4. **Run the dry run of the erase on a test person** (`POST /v1/admin/erase`, no `confirm`) and read the counts before the first live
   use.
5. **Switch the retention job to live** (`RETENTION_MODE=live` on brain-assist and eri-brain-api) after reading a few nights of the
   `dry_run` report (`docs/operate/retention.md`). Two classes are new: `feedback` (180 days) and `supersession` (365 days): choose the
   numbers.
6. **Clean the old change-log lines** that still hold the text of deleted or corrected memories (written before this change): list them
   with `SELECT id, left(payload->>'data', 40) FROM mem0_memories WHERE payload->'tags' @> '["supersession"]'` and delete what you do not want
   (or wait for the 365-day class). Check whether mem0 keeps a history file (`~/.mem0/history.db`) in the container and whether it is on
   a volume: this change clears it on delete, but an existing file may hold old text.
7. **Check the Markdown mirror volume** is not in the file backups you expect to be erased, and decide whether to exclude it.
8. **Sweep old logs by hand** for personal text written before this change (memory discards, STT text, extraction output).
9. Set `CLOUD_MODELS` / `LOCAL_MODELS` to match your LiteLLM aliases: an alias that LiteLLM
   routes off the machine but looks local must be listed in `CLOUD_MODELS`, otherwise the gate treats it as local.
10. Encrypt the database dumps and the offsite backups (`backup-restore.md`), and decide how long backups live, since erased data
    stays in them until then.

## Legal and product decisions

11. **Controller identity and contact point** for the record of processing and the breach procedure (name, address, DPO or "not required").
12. **Lawful bases** and retention numbers in `records-of-processing.md`; sign the DPIA.
13. **Shared scopes:** when a person is erased, keep what they put in the family or project scope (current rule), or anonymise it.
14. **Third parties** (callers, correspondents, contacts): the notice and the call announcement, if ERI is used outside a household.
15. **A DPA** with each cloud model provider a person or the install uses; the list of sub-processors; standard contractual clauses if
    a provider is outside the EEA. A DPA template for ERI Team customers.
16. **Repository:** the `code-sandbox` image redistributes a proprietary SDK (`THIRD_PARTY_NOTICES.md`): install it at run time, ask
    upstream to make it optional, or publish that image privately. Until decided, do not publish it.
17. **Model licence:** the reference everyday driver is under a small-business licence; for any team edition use an Apache-2.0 model as
    the reference (`docs/legal/licensing-notes.md`, addendum 2026-12-04).
18. **Source link:** the dashboard's "Source code" link points at the public repository; point it at your fork if you publish one (a courtesy since the move to MPL-2.0).

## Client work this change cannot do (apps)

19. **iOS and Android apps:** a switch for notification previews (the server default is now "no preview", so iOS shows a generic text
    until an app registers with `preview: true`); a consent checkbox on «Not right» that sends `share_text` (the server default is
    "do not copy the conversation into the ticket"); a screen for export and for the person's own erase request.
20. **Tool classes on a cloud turn model:** finance and health tools are now refused; mail, camera and location tools are not. They need
    a confirmation per class in the apps before the server can refuse or ask.
21. **Temporary chat page** (`docs/operate/temporary-chat.md`) says the app does not warn about a cloud model; SPEC 73.7 says it asks
    before the first cloud turn. Reconcile the two once the apps decide.

## Not touched on purpose

Production, `llama-swap`, the `qwen4-test` containers, GPUs, secrets and any deployment.
