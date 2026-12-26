# The filing assistant: switches, jobs and what each one does (SPEC §999)

Everything is **off by default** and needs the person's own switch (Settings > Files > Organisation) on top of the operator's.

| Switch | Default | What it opens |
|---|---|---|
| `FILING_MODE` | `off` | `propose`: settings, space policy, cards, the weekly session; nothing moves except by the person's tap. `live`: `auto`/`silent` spaces may file by themselves, but only after the gate below |
| `FILING_CUSTODIAN` | `0` | the four tools of the Files custodian agent (`files_tree`, `files_where`, `files_cards`, `files_propose`); the preset cannot be installed without them |
| `FILING_DIGEST` | `0` | the daily line and the weekly invitation, the only parts that ring a phone |
| `FILING_SHADOW_DAYS` | `14` | shadow period before a space may go to `auto` |
| `FILING_AUDIT_CALLS`, `FILING_AUDIT_FILES` | `120`, `40` | bounds of one audit run |

## Jobs (host cron, through the internal jobs route like every other job)

```
*/15 * * * *  hc-run filing-scan      # inbox folders -> decision cards; moves nothing
*/15 * * * *  hc-run filing-digest    # the 18:30 line, the Sunday invitation, the circuit breaker
 17 3 * * 6   hc-run filing-audit     # the night before the weekly session: ONE batch of findings, read-only
```

All three return `ok` and do nothing while `FILING_MODE=off`, or for a person who has not turned the filer on.

## What the person gets

* **One daily line** at `digest.time` (18:30 by default): `3 documents filed, 1 to confirm`. Counts only, **push only** (never WhatsApp, no fallback),
  nothing on a quiet day. At most 3 cards a day are open; the rest wait for the weekly session.
* **The weekly session** (Sunday morning by default, 5 minutes with a timer): waiting cards, then groups of the same kind (one tap, every item listed with its
  fingerprint), at most two rule questions, at most one audit batch. **Renames happen only here.** It stops at the limit with a sentence and a count.
* **On the web** (Files > *To tidy*, shown only where the filer is on): the cards one at a time (*Yes, put it there*, *Another place* with the folders of the policy only, *Never move it* = the server's `keep`, *Later*) and the weekly session with its timer. A warned document needs the explicit *anyway* tick before anything moves.
* **Stop**: `POST /v1/filing/stop` (the phrase «smetti di archiviare» in chat or voice, after a one-line confirmation) turns the filer off. It never undoes.

## On the phone

ERI Brain, section **Documenti**: while the filer is on and something waits, a *To tidy* row appears under the header (nothing is drawn otherwise). It opens one card at a time (*Yes, put it there*, *Another place* from the policy's folders only, *Never move it* = the server's `keep`, *Later*) or, when something waits for the weekly session, the session with its timer. A warned document needs the explicit *anyway* tick. Strings are in the app's IT and EN resources. The iOS shell shares the same code (`core/brainshell`, `core/network`, `core/model`); it is compiled for the common metadata only on Linux.

## When a space may file by itself

`auto` and `silent` are refused (`409 filing.gate_not_passed`) for a space until it has been in shadow for `FILING_SHADOW_DAYS` and at least **50** answers of the
person, on items the deterministic layers alone would have filed, agree at **95%** or more. The default threshold is **0.92** and the model alone never reaches it.
The numbers are in `GET /v1/filing/status` (`gate.spaces`). If more than **10%** of a space's own acts of the last 7 days (at least 10) were undone or moved back, the
space goes back to `ask` by itself, the person is told once, and the settings' audit says so.

## Rules that are in code, not in a prompt

* A legal document into a space somebody else can see always warns, whatever the space policy lists; the default button keeps it where it is.
* Photos stay out of the filer: only a picture the pipeline classifies as a document (scan, receipt, letter) is filed.
* No archive rotation exists unless the space's owner wrote a rule for it (`archive_rotation`); it moves only into an archive folder that already exists, never deeper than three levels, never across spaces.
* `.eri-filing.json` is changed only by the owner of the space, from their own session; the filer and the custodian agent read it and never write it. A rule learned from corrections is written only when the owner says yes in the session.

## More sources, the import lane, and the chat switch

* **`eri_mailbox`**: a mail profile with the `archive_attachments` action (the «Inbox for documents» preset). Its archive sink is now the filer: a file that came out of
  the attachment gate from an allow-listed or trusted sender, or that the owner confirmed, becomes a decision card (nothing is saved until the tap; the file is fetched
  again through the gate and its sha256 must match). With `FILING_MODE=off`, or for a person who has not turned the filer on, the sink answers «no archive» as before.
* **`chat_export`**: a chat file the person asked to keep is saved, create-only, into the `To sort` folder of their own space and proposed from there. The chat tool
  `files_keep_chat` exists only with `FILING_CHAT_EXPORT=1`; `adapters.stage_chat_file` is the function other chat features call.
* **`import_backlog`**: a dropped folder in `To sort`, or more than `FILING_BURST` new files at once, is marked (ids only, names sealed), never turned into cards, never
  in the daily digest. The weekly session offers at most **one** folder-level group per session; a yes moves the folder (undoable), a no closes it for good.
* **Stop phrase in chat and voice**: «smetti di archiviare» / «stop filing» is answered by code at the start of the turn with one line and a Yes/No; the next message
  decides. Active only while `FILING_MODE` is not `off` and the person has the filer on.

