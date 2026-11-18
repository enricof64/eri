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
