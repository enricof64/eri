## 360. ERI Messaggi: SMS read from the phone itself, merged with the bridge without duplicates (2026-11-18, branch `feat/messaggi-sms-locale`)

ERI Messaggi gets SMS/RCS only through the `mautrix-gmessages` Matrix bridge, which needs Google session
cookies and an internet connection (and has been unpaired since 2026-11-05: nothing that arrives in Google
Messages reaches the app). This section adds a second, local source: the Telephony provider of the phone.
Rolled out in three PRs: (1) reader + permission + switch, (2) unified conversations and de-duplication,
(3) offline behaviour, read state and notifications. This text is extended by each PR.

### 360.1 Contract (PR 1: the local source)

- A switch «Read SMS from this phone» in Settings, OFF until the person turns it on. Turning it on without
  the permission first shows an in-app rationale screen (it/en: what is read, what is never done); only its
  «Continue» button raises the system prompt for `READ_SMS`. A denial leaves the switch off and offers «Open
  app settings». Revoking the permission later (system settings) is noticed on the next app start/foreground:
  the switch shows «permission revoked», the in-memory copy is dropped and the app falls back to the bridge.
- Permissions: `READ_SMS` only. NOT requested: `RECEIVE_SMS` (a `ContentObserver` plus a catch-up read cover
  new messages; receiving belongs to the default SMS app), `WRITE_SMS` and the default-SMS-app role (the app
  never writes the provider), `READ_PHONE_NUMBERS`. `READ_PHONE_STATE` and `SEND_SMS` were already declared
  for the native-SMS composer chip.
- Reader: `content://sms` (inbox/sent/outbox/failed/queued; drafts skipped) and the text of `content://mms`
  (`mms.date` is in seconds, `sms.date` in milliseconds; the sender/recipient comes from `mms/<id>/addr`,
  the text from the `text/plain` parts; group MMS and parts other than text are not shown). Read-only.
- Freshness: a `ContentObserver` on `content://mms-sms/` while the app is in the foreground, debounced
  (Google Messages writes a row and then flips `read`/`seen`, one incoming SMS fires several changes), plus a
  catch-up read on app start/foreground. Only a bounded window is read (3000 SMS + 300 MMS); a conversation
  the person opens loads its whole provider thread.
- Privacy: the messages live only in memory (`LocalSmsRepository`), are never persisted by the app, never sent
  to any server, never logged, and are dropped when the switch goes off or the permission is lost. The
  existing Matrix room data is untouched.
- Conversation key (`SmsAddress.key`): a phone number is normalised region-aware (SIM/network/locale country:
  `+33`, `+39`, national forms included) and keyed by its last 9 digits (the rule `PendingSms` and
  `ChatRoom.contactPhoneCandidate` already use); a short code (`38656`) and an alphanumeric sender id
  (`LA POSTE`) are kept as exact strings (`s:`/`a:` prefixes, case kept).

### 360.2 Tests and what is verified

- Unit tests: normalisation (+33/+39 and national formats, short codes, alphanumeric, body NFC/whitespace) and
  the repository against fakes (observer burst coalescing, permission denied, revoked, off by default, pause/
  resume, thread load). `@Preview`s of the rationale screen (light/dark) and of the settings card.
- Not verified here: the real `ContentResolver` reads (the module has no Robolectric: the reader is a thin
  adapter over the interfaces tested) and the real permission prompt, which need a phone.

### 360.3 Contract (PR 2: one conversation per correspondent, no duplicates)

- The chat list is the bridge's rooms plus this phone's SMS threads, joined by the conversation key of
  360.1, in the view model only: nothing is written into Matrix rooms and nothing into the provider. A local
  thread attaches to a non-group SMS/RCS bridge room by (1) the key of the room's phone candidate, (2) the
  key of the room's display name (alphanumeric sender id, short code), (3) the contact name the address book
  gives the thread's address. WhatsApp rooms and group rooms never take part. A thread with no room becomes
  a synthetic room `local-sms:<key>` (category «SMS/RCS» added when the bridge space is missing); it has no
  Matrix behind it, so pin/archive/mute/edit/reactions/media/location are no-ops there, and replies go out as
  native SMS on the SIM the thread used (`sub_id`), then the Italian SIM, then any active SIM.
- De-duplication inside a conversation: same direction, same normalised body (NFC, whitespace collapsed) and
  timestamp within ±120 s (Matrix `origin_server_ts` against the provider `date` and, for incoming, `date_sent`;
  the closer one). One-to-one greedy on the smallest time difference: two identical messages a few seconds apart
  pair up as two. The Matrix event always wins; a message only on the phone stays, marked «from this phone». A
  media-only MMS matches a bridge media event of the same direction in the window, else it shows a placeholder.
  `m.notice` never matches.
- Known weak cases (kept conservative: a message shown twice beats a message hidden): a body the bridge
  rewrites (RCS/SMS fallback text, MMS subject), an edited RCS message against its SMS original, a backfill that
  stamps old messages with the import time, a bridge room with no phone candidate whose name is not the
  contact's name, group MMS (not shown at all), a conversation whose number the bridge stores in another country
  format than the SIM region (the key is the last 9 digits: two numbers of different countries with the same
  last 9 digits would merge).
- Sent SMS: a non-default app's `SmsManager` send is recorded by the system in the provider, so the pending
  overlay bubble disappears as soon as the matching outgoing row exists (same body, ±10 min).
- Privacy: phone SMS bodies are excluded from every ERI assist call (summary, ask, draft reply, per-message
  summary): `buildChatAssistMessages` drops them and the per-message actions are hidden on them.
- Read state: the app keeps a per-conversation «read up to» mark (hashed key, no text); the provider's `read`
  flag is not written (this app is not, and cannot be, the default SMS app).

### 360.4 Tests and what is verified (PR 2)

- Unit tests of the merge and of the unified list with fixtures: alphanumeric sender, short code, +33/+39 formats,
  same body twice, opposite directions, edits, `date_sent`, media-only MMS, pinned-first ordering.
- Not verified here: the screens on a device (no emulator run), the real Google Messages/bridge overlap, and
  scroll position when a local row is replaced by its Matrix event.

### 360.5 Contract (PR 3: offline, notifications, notes)

- Offline / bridge down: the chat list never waits on Matrix when the phone's SMS are loaded («Syncing…» is
  skipped); the red «Sync problem» line is replaced by a calm note «Offline: showing SMS from this phone. RCS chats
  need the Google Messages link.»; when the bridge has no SMS/RCS account at all, the note is «RCS chats need the
  Google Messages link; SMS works from this phone.». Search covers the phone's SMS text (last 200 messages per
  conversation). A conversation that also exists on the phone defaults to sending as a native SMS while the bridge
  is not delivering, unless the person picked a channel for it. «Not delivering» is NOT only a Matrix sync error:
  with the homeserver healthy and the Google Messages link dead, the signal is that the newest incoming message of
  the conversation exists only on the phone and is older than 5 minutes (`SmsBridgeHealth`); a dedupe miss can
  falsely flip a room to native, which is harmless (SMS still reaches the recipient). The same signal (or no SMS/RCS
  account space at all) shows the RCS note. `SEND_SMS` is requested at send time when needed.
- Read state: opening a conversation (or «mark as read» in the list) records a per-conversation «read up to» mark
  in this app only (hashed key). The provider's `read` flag is NOT written: this app cannot be the default SMS app.
  A phone-only incoming SMS counts as unread when the provider says unread AND it is newer than the mark.
- Notifications (opt-in, OFF by default, a second switch inside the card; Google Messages as the default SMS app
  already notifies for every SMS): a periodic job (30 min, battery not low) enqueued ONLY while both switches are on
  and the permission is held, cancelled otherwise; it notifies once per conversation for unread phone SMS newer
  than the moment the switch was turned on, with a private lock-screen version.
- No second notification for the same message, in either direction: a ledger of `hash(contact + normalised text)` +
  timestamp (no text), one entry per notification, written by both notifiers and checked by the other; the local one
  waits 2 minutes so a bridge push about to arrive goes first. A bridge push (matched on contact title, text and time, any room kind; a no-op while the
  feature is off) for a message the phone already holds as read/seen (provider flag or in-app mark) is dropped, so the bridge's backfill of the gap does not
  re-notify messages read days ago (it can still raise the bridge rooms' own unread counters: those are the server's).
- Known limits: the two notifiers match on the contact title and the text, so a contact whose name the bridge and the
  address book spell differently is not recognised as the same; a notification for a message only Google Messages
  holds is not suppressed (that one is Google's).

### 360.6 Tests and what is verified (PR 3)

- Unit tests: notification policy and ledger semantics (grace period, one-to-one consumption, read/seen suppression,
  two identical messages), read marks (monotonic, hashed, restart). `@Preview`s of the offline and RCS notes.
- Not verified here: the WorkManager job and the notification on a device, `SEND_SMS` at send time, airplane mode.


### 360.7 Owner decision: the server keeps a copy (PR 4A server, PR 4B app)

The owner wants the server to hold a copy of everything the app shows, so the online dashboard sees it too. This
reverses the «never uploaded» stance of 360.1/360.3 for the SMS read from the phone: PRs 1-3 upload nothing; the
app sync (4B) is a separate, clearly labelled switch and changes the rationale text.

**Server (4A).**
- Table `brain_phone_sms` (migration `0018_phone_sms.sql`, rollback `rollback/0018_phone_sms.sql`): one row per message,
  `PRIMARY KEY (user_id, msg_id)`, `msg_id = sha256(conversation key | direction | normalised body | second of the
  provider timestamp)`. The migration is NOT applied automatically in production. Operator: `python3
  packages/brain_core/db/migrate.py --dry-run` (prints the plan, writes nothing), then `python3 .../migrate.py`; undo
  with `psql "$DATABASE_URL" -v ON_ERROR_STOP=1 --single-transaction -f packages/brain_core/db/rollback/0018_phone_sms.sql`.
  Before it runs the routes answer 503 `phone_sms.not_migrated`.
- mem0-api `/v1/phone-sms`: `POST /batch` (<= 200 messages, idempotent upsert, `inserted` counts only new rows),
  `GET /status`, `GET /conversations`, `GET /conversations/{key}/messages`, `GET /search?q=`, `DELETE /conversations/{key}`,
  `DELETE /` (right to erasure). Every route resolves the person with `norm_user` / `require_writable_user`: the actor
  behind the request, so a member cannot name another person and the dashboard (service token + signed-in e-mail) gets
  the signed-in person's copy only; shared scopes (family) are refused. Optional retention
  `PHONE_SMS_RETENTION_DAYS` (0 = keep) trims the sender's old rows on each batch. No message text in logs or errors.
- brain-assist `/v1/messaging/phone-sms` (POST batch, GET status, DELETE): what the app calls; forwards to mem0-api for
  the caller's OWN profile (the body has no user field).
- De-duplication against the bridge: the server never sees Matrix, so its copy is the phone's complete set of SMS
  (the ones the bridge also delivered included): one row per message whatever the app re-sends. If the server ever
  ingests the bridge, the same hash key applies. Two identical texts in different seconds are two messages; the same
  text re-read within one second is one (known weak case).
- Dashboard: a «Messaggi» tab (conversations, thread, search, delete one / all) shows the signed-in person's copy.
- Tests: mem0-api `tests/test_phone_sms.py` (isolation between people, idempotence, search, erasure, retention, no text
  in logs), brain-assist `tests/test_messaging.py`, migration static + dry-run plan test. Fixtures are synthetic.

**App (4B).** A local queue with a «synced up to» watermark, batch upload with resume after offline, no loop (the
server never writes to the phone), a clear switch and status in Settings.

### 360.8 App side of the server copy (PR 4B)

- Settings, inside the «Read SMS from this phone» card (visible only while that is on): the switch «Copy my SMS to my
  private server» (OFF by default), an explanation (copied to your own private server so the web dashboard shows
  them too; only you read your copy; deletable), a calm status line (last copy time, or «waiting for a connection»,
  «link ERI», «the server will retry»: a code, never a text) and «Delete my SMS copy on the server» (with confirmation;
  it erases the server copy and switches the copy off, so nothing is copied back). The rationale screen and the card
  status no longer say «never uploaded»: they say nothing leaves the phone unless this switch is turned on.
- Queue and resume (`PhoneSmsSync`): the queue is the provider rows newer than a persisted «synced up to» watermark;
  batches of 200, oldest first; the watermark advances only after a batch was accepted, so an interruption (offline,
  server down, app killed) resumes at the first unsent batch. Each pass also re-sends the 24 h before the watermark
  (the server upserts by a content hash, so it is harmless). Only the window the app already read (3000 SMS + 300
  MMS texts, plus threads the person opened) is copied; older history stays on the phone.
- When it runs: the switch, «Read SMS from this phone» and a linked ERI profile must all be on. Foreground: after
  a change of the phone's SMS (debounced 5 s). Background: a WorkManager job every hour, needs a network and a battery
  not low, enqueued only while everything is on and cancelled otherwise. No linked profile = no network call, status
  «link ERI».
- No loop: the sync only uploads. Nothing the server returns is written to the provider, the conversation list or
  the read marks.
- Tests: JVM tests of the queue (batching, order, watermark only after acceptance, resume after an interruption,
  nothing new = nothing sent, overlap window, blank bodies, direction), error classification, and the three API
  calls' request shapes. Not verified: the real upload from a phone, WorkManager, the Settings screens on a device.
