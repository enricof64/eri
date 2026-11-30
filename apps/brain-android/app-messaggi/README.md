# ERI Message

A unified chat list + conversation over the personal Matrix homeserver (LAN/Tailscale only),
bridging the owner's two personal WhatsApp accounts and his two SMS/RCS numbers
(`mautrix-whatsapp` + `mautrix-gmessages`). Talks to the plain Matrix Client-Server REST API
directly over `ktor` — no `matrix-rust-sdk` Kotlin bindings (those pull in native UniFFI
bindings and sliding-sync machinery built for E2EE clients; both bridges run with
`encryption.allow: false`, so none of that is needed here).

## Native-SMS bypass (composer "SMS IT (solo SMS)" chip)

`mautrix-gmessages` always sends through whatever SIM Google Messages itself decided for that
conversation — there is no API, bridge-side, to override it per message (checked against the
bridge's own source: `chatinfo.go`, `handlematrix.go`, `startchat.go` carry no SIM field at
all). The only way to actually choose a SIM is to bypass the bridge entirely and send through
Android's own `SmsManager` on a specific `subscriptionId` — see `NativeSmsSender`/`NativeSmsSims`.

What this round deliberately does NOT build:

- **No echo into Matrix.** When a native SMS is sent from an app that is not the default SMS
  app, Android still writes the event into the system SMS provider; it's plausible (not yet
  verified on a real device) that Google Messages notices it on its own and the bridge then
  mirrors it into Matrix automatically — in which case building our own echo on top would create
  a visible duplicate. This needs confirming on a real device before an echo (if still needed at
  all) gets built. Today, a native send only shows a local, ephemeral "pending/sent" bubble
  (`PendingSms`/`PendingSmsStore`), merged into the real conversation when one already exists for
  that number, or into its own transitional screen (`PendingComposeHost`) when it doesn't.
- **No "echo to Matrix" HTTP endpoint on brain-assist** was built for the same reason — premature
  before the point above is settled.

## Router hand-off (`room_id` / `compose_number` launch extras)

Two unrelated producers can launch `MainActivity` with one of these two extras (see
`LaunchTarget`): a notification tap (`room_id`, a different PR) and `app-phone`'s "ERI Message"
contact-card row (`compose_number`). Both go through the exact same one-shot
`MessaggiContainer.pendingLaunch` + `MessaggiApp` routing effect, consumed once and only once
(see `MainActivity`'s `savedInstanceState == null` guard and `onNewIntent`).
