[Index](README.md)

# The assistant rings you for something urgent

When a person has asked for it, the assistant can call their phone like an incoming call (full screen over the lock screen, on a headset or a car kit) to say one short thing that cannot wait. This is rare on purpose: a few calls a day at most, never at night unless you said so, never because of anything somebody else wrote.

Android only for now (ERI Chat). Design and reasons: [`docs/dev/assistant-initiated-call.md`](../dev/assistant-initiated-call.md).

## Turn it on

Two switches, both needed. The feature is off until both are on.

1. **The server** (administrator): set `URGENT_CALL_ENABLED=1` for `brain-assist` and restart it. Variables: [env reference](env/assist-security-and-stores.md#urgent-call-the-assistant-rings-the-person).
2. **Each person**, in ERI Chat settings: *Let {assistant} call me for urgent things* (default off). It is the setting `urgent_call_enabled`; the server refuses every call while it is false. The same screen shows the quiet hours and the daily limit, and a hint when Android has taken away the full-screen permission.

A call also needs a phone with ERI Chat that registered its push **with encryption keys** (any current build does). A phone without keys never gets a call: the encryption is what proves the message came from the server.

## The policy (enforced in one place: `assist/urgent_call.py`)

| Rule | Value |
|---|---|
| Quiet hours | 23:00-07:00 in the person's timezone (the instance timezone unless the person sets their own). Inside them only an automation the person registered with the quiet-hours opt-in rings. |
| Daily limit | 3 calls per local day per person. |
| Cooldown | 30 minutes between two calls; one call in flight at a time; the same reason is not rung twice in 6 hours. |
| Missed call | One automatic retry 10 minutes later. The retry is the same call: exempt from the cooldown, not counted in the daily limit, but it checks the kill switch, the person's switch, quiet hours and cancel again. |
| After the retry (or a decline, or a blocked retry) | A chat message with the short reason, plus a normal notification. |
| Declined | A decline is a "no": no retry. |
| Lifetime | A ring lives 90 seconds. A late push is dropped by the push service and refused by the app. |
| Text | Only a short plain reason (80 characters at most, no links, addresses, long numbers or markup). Details are said only after the person answers. |

### Who may trigger it

- **The person's own explicit request**: a turn of the person themself in ERI Chat, or their own client calling `POST /v1/app/urgent-call/request` with a personal token.
- **An automation the person registered**: `PUT /v1/app/urgent-call/automations/{id}` (a personal token; no model tool can do this) with `ring_in_quiet_hours` true or false. The automation then calls `POST /v1/app/urgent-call/request` with `{"reason": "...", "automation_id": "{id}"}`. Give automations their own personal token so a leaked one can be revoked alone.
- **Never** a turn that read anything from outside: the model tool refuses when the turn is unattended, came through WhatsApp or the secretary, runs in a work space, shared chat or project agent, read the person's mail/calendar/Brain, ran a web or browser tool, or holds any tool result wrapped as external data. An "all" token (an integration) is refused on every route.

## What reaches the phone

A data push `type=urgent_call` with `call_id`, the short `reason`, `expires_at` and the attempt number, sent only to the person's ERI Chat registrations that hold encryption keys, with TTL 90 s and high priority. It does not go through `notify()`: no archive row, no digest, no WhatsApp or other-app fallback. No private detail is ever in it.

The app reports back with `POST /v1/app/urgent-call/{call_id}/result` (`answered`, `declined` or `missed`); the server also decides `missed` itself 20 seconds after expiry if the app never reports (phone off).

## Stopping it

- A person: `POST /v1/app/urgent-call/cancel` (the pending call and its retry; the phone is told to stop ringing), or switch the setting off.
- An administrator, for everybody: `PUT /v1/app/urgent-call/kill {"killed": true}` (administrator token), or unset `URGENT_CALL_ENABLED`.

## Audit

One row per decision in `urgent_audit`, readable by the person with `GET /v1/app/urgent-call/audit`: `requested`, `blocked:<code>`, `sent`, `retried`, `answered`, `declined`, `missed`, `cancelled`, `fallback`. Block codes: `killed`, `person_off`, `tainted`, `unknown_automation`, `bad_reason`, `no_encrypted_device`, `quiet_hours`, `in_flight`, `cooldown`, `duplicate`, `daily_limit`, `not_a_person`. Rows carry the call id, the trigger kind and the automation id, never the reason text.

## Ringing through Do Not Disturb

The app never changes Do Not Disturb. The ring is a call-style notification (category *call*) with the assistant as its person, so Android filters it with the system's *calls* exception. Settings → Urgent calls says whether it can ring through right now (read from the system policy) and offers two ways, no dangerous permission either way:

1. **A contact (recommended).** The button *Add the assistant as a contact* opens the system new-contact screen already filled in (the assistant's name and a placeholder address, `assistant@eri.invalid`; the reserved `.invalid` domain can never receive mail). Save it, star it, and allow calls from starred contacts in Do Not Disturb. The call's person carries the same address, which is how Android matches it to the contact. If the app already holds the contacts permission it also shows whether the contact exists and is starred; it never asks for that permission.
2. **A channel override.** The button opens the call channel's own settings, where *Override Do Not Disturb* can be switched on. It works for every Do Not Disturb setting, including «no calls», but it is a broader exception than a starred contact.

How Android applies these rules differs between versions and manufacturers; the missed-call chat message and notification arrive either way.

## What is not covered

- The app needs `USE_FULL_SCREEN_INTENT` only for the notification fallback; on Android 14 and later it can be revoked in system settings, and ERI Chat shows a hint when it is.
- Battery optimisation of the push distributor can delay any push; exempt it if calls arrive late.
- iOS (CallKit and a VoIP push) is not built.
