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
- only `category: ok` at `confidence: high`, past an independent IT/FR/EN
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


