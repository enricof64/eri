## 190. brain-assist reads Matrix with its own account; a Monica-fact job over Matrix, allowlisted and queued (2026-11-10, branch `feat/matrix-brain-read`)

ERI Messaggi (ADR, Matrix Synapse + mautrix-whatsapp/-gmessages) is step 3 of
its own roadmap: brain-assist needs to read Matrix before any intelligent
feature (draft replies, audio summaries, Monica facts) can exist. This round
does the read path and the first consumer only.

### 190.1 A dedicated Matrix account, never the owner's

`@brain-assist:<homeserver>`, created with `register_new_matrix_user
--no-admin` against `registration_shared_secret` (the same mechanism used for
the owner's own account) — it can read and write in rooms it is invited to,
nothing administrative. Logged in once with a fixed `device_id`
(`BRAIN-ASSIST`); the access token lives at `/config/ops/matrix_token` inside
the container (an existing bind mount, `/mnt/cache/appdata/brain-assist/ops`
on the host, 600 root-only — same convention as `OPS_APPROVAL_KEY_FILE`/
`MCP_SECRET_KEY_FILE`, nothing new invented). `MATRIX_TOKEN_FILE` (preferred)
or `MATRIX_TOKEN` in `brain-assist.env`; `MATRIX_HOMESERVER` has **no baked-in
default** — unlike the in-cluster service URLs elsewhere in `config.py`, a
self-hosted Matrix domain is real infrastructure and does not belong in a
public repo as a guessable default.

Verified live end-to-end (not against fixtures): the new account logged in,
created a private room, posted one event, and read it back through
`joined_rooms()` / `room_messages()` / `room_event()` — then left and forgot
the room. Separately verified against the real homeserver, read-only, with
the owner's own token (never used to create or invite): zero rooms currently
carry an `m.room.encryption` state event, and both bridges run with
`encryption.allow: false` — the bridged portals are genuinely unencrypted
today, which is why a plain REST client (no E2E, no device verification) is
the right amount of client for this job. If that ever changes, this client
starts seeing `m.room.encrypted` ciphertext it cannot read, not silently
wrong data.

### 190.2 The client (`assist/matrix/client.py`)

One HTTP call per method, through brain-assist's own shared pool
(`http.client()` — so it is covered by the same `httpx.MockTransport` test
infrastructure as everything else, not a parallel one): `joined_rooms()`,
`room_state(room_id)`, `room_messages(room_id, from_token, direction, limit)`
(one page of the timeline), `room_event(room_id, event_id)`, `join_room`,
`whoami()`, and `sync_once(since)` (a non-blocking `/sync`, used only to
discover pending invites cheaply). No sync loop, no E2E, no SDK.

### 190.3 Job `matrix-monica`: Monica facts from Matrix, not a second pipeline

The brief said "extend the existing Monica pipeline". There is no such
pipeline inside this repo: `wa-monica-fatti` (memory, PR #40) was a private,
one-shot script collection (`/mnt/cache/appdata/wa-analisi/`, outside any
service, outside git) that ran once over a static decrypted WhatsApp backup
in 2026-09/10 and already finished — `finalizza.py --classifica|--piano|
--scrivi` plus a human-reviewed `DA-DECIDERE.md`. It is left untouched; PR #40
itself was only the mem0-api note-pagination fix. What is ported here, into
`assist/matrix/monica_sync.py`, are that pipeline's **rules**, run
incrementally instead of once:

- a contact is matched by **phone**, never by name — reusing
  `assist.calls.phone_index()`/`lookup()` (built for P7 Chiamate, already
  the exact "last 9 digits" key `wa-analisi` used: not reimplemented a third
  time), itself backed by mem0-api's existing `GET /v1/crm/phone-index`;
- a 1:1 bridged portal is: exactly two JOINED members once the bridge bot and
  brain-assist itself are excluded, an `m.bridge` state event present (so a
  native Matrix room is never touched), and the channel is not a
  `@newsletter` broadcast; the phone comes from `m.bridge.content.channel`
  (`displayname`, format `+<digits> (…)`, falling back to `id` only when it
  is not an opaque `@lid`/connector id) — verified against a real WhatsApp
  LID portal (the ghost's own MXID carries no phone at all);
- (superseded by 190.4 on 2026-12-02: sensitive facts are now TAGGED, not queued)
  only `category: ok` at `confidence: high`, past an independent IT/FR/EN
  safety-word net (`SENSITIVE_WORDS`, written fresh for this repo, not a copy
  of `wa-analisi`'s private `PAROLE`), is written straight to Monica;
  everything else — lower confidence, a sensitive category, a keyword hit, or
  the classifier failing — goes to a `pending` queue in brain-assist's own
  sqlite (`/data/matrix_monica.db`, `MATRIX_MONICA_STATE_DB`), **never**
  Monica, mem0 or RAG;
- one note per contact (marker `[eri-messaggi]`), rewritten (delete +
  recreate — Monica's API has no note PATCH) instead of piling up, reusing
  `brain_app.contact_note()` and a new `contact_note_delete()` (mem0-api
  already had `DELETE /v1/crm/notes/{id}`; nothing called it before this);
- a room seen for the first time gets a **baseline run**: its current
  end-of-timeline token (`GET /messages?dir=b&limit=1`, no `from` — verified
  live that this defaults to "now" and that paginating forward from the
  returned `start` token picks up only what arrives afterwards) is stored and
  nothing is read, so turning this on never re-processes the room's history;
  later runs page forward from the stored token.

**Scope cut, written down rather than hidden:** no contradiction detection
and no "seen twice" promotion of a medium-confidence fact — both existed in
the one-shot pipeline because it saw a whole person's history at once; a
nightly delta cannot do either without re-reading what it just chose not to
re-read. Candidates for a later round once this has real traffic to tune
against. Also not built: `last_talked_to` (would need a new mem0-api field,
outside `brain-assist/`'s perimeter this round), and per-message event
pointers (one extraction call reads a whole batch, so a written fact points
at the batch's event range, not the exact message — precise enough to find
the conversation again, not to cite the line).

**Privacy (non-negotiable).** Raw message text lives in memory for one
extraction call (wrapped with `wrap_untrusted` — these are messages from
strangers over a bridge) and is then dropped: never written to the pending
queue (distilled fact + category + confidence + a `room_id`/event-range
pointer, never a quote), never into the Monica note body beyond that same
distilled text, never logged.

**Safety switches**, same shape as `mail_autoreply.mode()`: `MATRIX_MONICA_MODE`
defaults to `dry_run` — a request body can only ADD caution (`dry_run: true`
overrides a live mode), never remove it (`dry_run: false` cannot turn
`MODE=dry_run` into a live run). `MATRIX_MONICA_OWNER_MXID` gates auto-joining
an invite (empty, the default = no auto-join, accepting stays manual); no
mxid is hardcoded (`owner.py`'s rule: no names in the source).

Registered in `jobs.py` as `matrix-monica`. **Not yet added to the live host
cron** (`/boot/config/plugins/dynamix/brain-assist-jobs.cron`): the job name
does not exist in any deployed image yet, and `hc-run` would fail every night
until it does. Once an image with this job ships, the line is the same shape
as the others:

```
17 3 * * * bash /mnt/cache/appdata/brain-assist/cron-job.sh matrix-monica >/dev/null 2>&1
```

**Dry-run reality check:** brain-assist's own account is joined to zero
production rooms today (invited only into its own throw-away test room,
since left) — the owner inviting it into a real 1:1 chat is a deliberate later,
manual step, same as the brief asked. A live dry-run against the real
homeserver therefore honestly reports `rooms_total: 0`; the allowlist,
baseline, extraction, gating and idempotent-note logic are exercised by
`tests/test_matrix_monica_sync.py` against synthetic fixtures (fictional
contact, fictional phone), not against the owner's real chats.




### 190.4 Policy change (2026-12-02): block / tag / queue, one note per fact, exposure guard

The Monica CRM is the owner's personal CRM and the contact told him these things
himself. The old safety net (keywords + judge) dropped legal trouble, health,
pregnancies, children, addresses. It now **tags** them.

**BLOCK** (never stored; not even in the review queue, only counted): credentials
and API keys, card and IBAN numbers (Luhn / mod-97 checked), ID / passport / tax-code
(codice fiscale, NIR) numbers, one-time codes (deterministic regexes on the distilled
text, the model's own category `secret` as a second net); a fact about **someone who is
not the counterpart** (`about: other`: friends, colleagues, siblings read literally),
unless the counterpart said it about a close relative (`partner|child|parent`: then
the clause names the relation); and facts about the owner himself (`category: owner`).
Every chat line is labelled `A` (owner, collapsing his literal mxid and his own-number
ghosts) or `B` (the counterpart): only `B` lines are extractable. If the owner side
cannot be told (`MATRIX_MONICA_OWNER_MXID` unset) the room is skipped.

**TAG**: legal trouble, health, pregnancy, children, family events, money, intimate
life and postal addresses are WRITTEN as a neutral attributed note
«Mi ha detto il <data> che …» (the wording is built in code, the date is the batch's
message date) with `#sensibile` plus a sub-tag `#salute #legale #famiglia #denaro #intimo
#indirizzo` (the model's category, widened by a keyword net that can only add tags).

**QUEUE** (`review`, brain-assist's own `/data`, status `open`): ambiguous attribution
(`about: unclear`, or a pregnancy not clearly the counterpart's or the partner's), confidence
below high, a contradiction with Monica's own job/company field.

**One fact = one note.** Header on the first line:
`[eri-fact:<12 hex>] #sensibile #salute fonte=whatsapp-1:1 data=2026-11-04 [manual]`.
`fact_id` = HMAC-SHA256(`CRM_FACT_SALT`, contact + normalized text)[:12]: never the date, tags
or source, so the same fact is the same note (idempotent) and a paraphrase is a new fact.
The room/event pointers stay in the local review row, not in Monica. Shared parser:
`packages/brain_core/crm_facts.py` (fail closed: a marker with an unreadable header counts
as sensitive).

**State** (history DB, migration 17 `crm_fact_state`: ids and a body hash, never text):
`active` | `manual` (the owner edited the note, in ERI or in Monica: never overwritten)
| `tombstone` (the owner deleted it: never written again). Before each write the sync
re-reads the contact's notes (asking for the sensitive ones explicitly, otherwise it
would take them for deleted): a known `active` note that vanished becomes a tombstone,
one whose body hash changed becomes `manual`. If the notes read **failed**
(`notes_error: true` from mem0-api) nothing is reconciled.

**Dry-run keeps its own state.** In `dry_run` the job extracts and classifies for real but
writes nothing to Monica: it uses a separate cursor (`dry:<room>`) and records every decision
in `review` (status `dry`, or `open` for the queue), so a week of daily reports shows real counts.
The first live run starts from its own baseline. A review file
`/data/matrix_monica_review.md` (0600) and `GET /v1/app/monica-review` (owner, personal
context) list the facts; the **daily report** (`notify.notify`, source `job:matrix-monica`,
deep link `brain://contacts`) carries counts only: «Prova a vuoto: N fatti nuovi, N sensibili,
N in coda, N bloccati (N chat)». No name, room or fact text. Until the owner invites
the brain-assist account into a real 1:1 chat the counts are honestly zero.

**Exposure guard (default deny).** One decision in two places:
- mem0-api `GET /v1/crm/contacts/{id}` drops notes tagged `sensibile` unless
  `include_sensitive=true` **and** the caller is in the personal space **and** `user_id`
  is the CRM owner (`MONICA_OWNER`); it also returns `notes_error` and, per fact note, a parsed `fact`
  object. `PATCH /v1/crm/notes/{id}` (new, maps to Monica `PUT /api/notes/{id}`) edits text/tags,
  re-renders the header server-side (marker, fact_id, source, date survive) and marks it `manual`.
- brain-assist `crm_privacy.sensitive_allowed(principal, channel, user_id)`: only the owner,
  no work space, no shared chat folder, no shared-scope speaker, WhatsApp only in the `owner`
  role (not `partner`, `couple_group`, `secretary`). Opt-in only from the app's contact routes
  and the `contact_info` tool; the birthday job, the caller card, `messaging`, mem0-mcp and
  `/v1/ask`'s `crm` layer (names and descriptions only) never ask.
- mem0-ingest never copies a `sensibile` note into RAG or the Markdown mirror.
- vdirsyncer is untouched: Monica's vCard export carries no notes.
Known limit: mem0-ingest skips unchanged contacts by `updated_at`, which a note change may not
move, so an edit that *adds* the tag to an already indexed note reaches RAG's copy only when the
contact next changes (or via the forget cascade below).

**Old notes.** The one-note-per-contact notes written by the 2026-09 one-shot pipeline are not
touched. `monica_sync.legacy_plan(detail)` is a planner only (counts of bullet lines that would split
into fact notes); applying a migration needs the owner's go after a dry-run plan.

`last_talked_to` is **not** written: mem0-api's contact PATCH cannot carry it.

### 190.5 «Elimina e non riproporre»: forgetting one fact

`DELETE /v1/app/contacts/{id}/notes/{note_id}` (default `forget=true`) runs
`crm_forget.forget_fact`, idempotent and logged without content:
1. tombstone (salted id) first, so a failure half way still means «never again»;
2. the Monica note (already gone is fine);
3. the RAG document `monica:<contact>` (chunks + embeddings); the next ingest cycle rebuilds it from the
   notes Monica still has, and its Markdown mirror is overwritten then (up to one cycle: it is not erased on the spot);
4. mem0 memories **linked** by `metadata.provenance.fact_id`; memories that merely contain the same text
   are shown (`GET …/forget-preview`) and deleted only if the owner picks them (`POST …/forget`), never on a guess;
5. brain-assist's context caches.
Layers this pipeline does not feed (semantic graph: derived from memories only, so it follows 4;
weekly distillation, summaries, journal analysis: built from chat, not from Monica notes): nothing to erase.
`GET /v1/app/contacts/{id}/facts/{fact_id}/audit` counts hits per layer (zero = clean).
**Not erased**: past chat messages that quoted the fact (delete the conversation separately) and
database/file backups (restic, DB dumps), which keep it until they age out. No backup-purge procedure is
implemented here, so none is promised. Today no code path creates mem0 memories from Monica notes, so the
link of layer 4 is future-proofing plus the exact-text candidates.

### 190.6 Email: what exists, what reading the owner's mailbox would take (nothing built)

Exists today: brain-assist's himalaya (`assist/himalaya.py`, config `MAIL_HIMALAYA_CONFIG`, allowed subcommands
envelope list, message read/send/save, folder list) with `MAIL_ACCOUNTS_ENABLED`; in production it is
the assistant's own mailbox only (its mail autoreply job runs live); and the
per-person `email` connector (`packages/brain_core/connectors/email.py`: IMAP+SMTP with an app password, not a
document source, nothing ingested) whose mailboxes `assist/mailboxes.py` serves only to private conversations of
their owner. To read the owner's real mailbox for contact facts: the owner links it in Settings → Connected
modules (app password; OAuth is unsupported), a new job reads envelopes from known contacts' addresses only (match by
email field, like the phone match), runs the same extraction and `decide()` (the `A`/`B` labelling becomes From/To),
and needs its own dry-run state and review rows. Open points: threads quoting third parties (the `other` rule
applies), newsletters/automatic mail (skip by List-Id/Precedence), and that mail bodies carry many more
credentials than chats (the BLOCK regexes must run before anything is sent to a model, not after).

### 190.7 Fact cards in the Contacts tab

The dashboard Contacts tab shows each fact note as a card (text, source, date, tags, «modificato da te» when manual) with
**Edit** (`PATCH /v1/app/contacts/{id}/notes/{note_id}`) and **Elimina e non riproporre** (preview, then the cascade of §190.5, then
the audit result as a toast) and a «Sensibili» filter. The cards are read through brain-assist
(`GET /v1/app/contacts/{id}`, owner in a personal context); when that call is refused the section stays hidden, and the
plain notes list never shows fact notes. The confirmation dialog states what cannot be erased: chat messages that quoted the
fact and backups. The shared Compose contact detail (Android/iOS/desktop) is **not** done yet: the routes above are the whole
contract it needs.
