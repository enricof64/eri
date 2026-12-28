## 1005. The assistant as a real contact (2026-12-28, branch `assistant-contact-call-lowdata`)

A person can have the assistant in their phone's contacts like anybody else: the assistant's name, the ERI orb as its
picture, its WhatsApp/mobile number, a call endpoint, flagged as the assistant and as a favourite. It reaches the phone
through the contacts ERI already keeps for the person (eri-pim, CardDAV).

### 1005.1 Contract

* **Opt-in per person**: the app setting `assistant_contact_enabled` (default `false`, `PUT /v1/app/settings`). Off removes
  only the markers from the card; the contact stays the person's. Instance-wide switch: `ASSISTANT_CONTACT_SYNC` (default on).
* **The card** (`assist/assistant_contact.py` decides, eri-pim writes): `FN`/`N` = the assistant's name for that person
  (`assistant_identity.name_for`); `PHOTO` = the orb, a 256 px PNG derived from `design/icons/options/png/B-orb-brain-dark.png`
  (`assist/assets/assistant-contact-photo.png`, 39 KB); `TEL;TYPE=cell` = the assistant's number; `IMPP;X-ERI-KIND=call` =
  the call endpoint (`ASSISTANT_VOIP_URI`, default `sip:assistant@eri.invalid`, which the phone app recognises and handles as a
  self-managed call); markers `X-ERI-ASSISTANT:1` (stable: "this card is the assistant") and `X-ERI-FAVORITE:1`.
* **The number is not in the repo.** `ASSISTANT_PHONE_E164` (E.164) or, if unset, the linked device of wa-bridge
  (`GET /status` `self_jid`; a `@lid` is not a number and is refused). It is masked in logs and never returned by a route of
  ours. No number: the card goes without one and gets it at the next reconcile.
* **Starred.** vCard has no standard starred field and CardDAV clients do not carry one, so the server writes
  `X-ERI-FAVORITE:1` and the phone app (ERI Telefono) stars the contact locally from it. Favourites in the car come from the
  phone's starred contacts; that last hop is the app's, not the server's.
* **eri-pim route** `POST /v1/pim/people/assistant-card` (via brain-api's `/v1/pim/{rest}` passthrough, `PIM_API=on`; body
  `{user_id, enabled, name, phone?, photo_b64?, voip?}`; answer `{action, contact_id, matched_by, kept}` with `action` one of
  `created`, `adopted`, `updated`, `unchanged`, `unflagged`, `absent`):
  * **Finding.** The marker first; else a card that carries the assistant's number (E.164 key) is **adopted** (the "ERI"
    contact the person made by hand). **Never by name alone** (a real person called like the assistant is not touched) and
    never the person's own `self` card. No match: a new vCard 4.0.
  * **What it owns.** The name (renamed when the assistant is renamed), the picture (only while it is still the picture ERI
    wrote, recorded as `X-ERI-PHOTO-SUM`; a photo the person chose is kept and reported in `kept`), the markers. The number
    and the call endpoint are **added when missing and never rewritten**; nothing else is touched and nothing is removed.
    vCard 3.0 cards get a 3.0 photo (`ENCODING=b`).
  * **Quiet.** No change in the bytes = no write (every write resyncs every phone). A concurrent edit (`If-Match` on the card
    etag) is retried once from the new card, then a 409.
* **When it runs.** The person's switch, a rename (`PUT /v1/me/assistant-name`), and a reconcile loop
  (`ASSISTANT_CONTACT_RECONCILE_S`, default 6 h, first run 90 s after start) for instance-level changes. A contact service
  that is off or down only means "not now" (logged as a count, no number).

### 1005.2 For the Android agent (ERI Telefono)

Read the card by the marker `X-ERI-ASSISTANT` (sync account), star it locally when `X-ERI-FAVORITE` is present, show the
`IMPP` with `X-ERI-KIND=call` as the in-app call action, and write the switch with `assistant_contact_enabled`.

### 1005.3 Tests and what is verified

Rust (`assistant_card::tests`, in a `tmp-eri-rust-*` container): adoption of a hand-made card keeps its note and number, a
second run changes nothing, rename, person's photo kept / ERI's photo renewed, 3.0 photo, unflag leaves the contact, matching
by number never by name, picture shape. Python (`tests/test_assistant_contact.py`): body, name following the assistant,
number sources and masking (no number in logs), opt-in, reconcile, a down service never raises, the settings switch.
**Not verified:** the route against a real Postgres (no database test was run), a real CardDAV sync to a phone, the starred
flag on a device and in a car, and the adoption of the owner's actual hand-made contact.
