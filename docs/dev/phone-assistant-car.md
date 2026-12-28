# ERI Phone: the assistant as a callable contact (for the car)

Opt-in switch in ERI Phone, Settings: **Show <assistant name> as a contact (for the car)**. Off by default.

## Why a contact

Android Auto's phone screen is not our app. It is driven by the device's **starred contacts**, the call log and
**Telecom calls**. The in-app Favourites tile is invisible to it. So, when the switch is on:

1. **One starred contact** is written to the phone-only account (no sync adapter ever uploads it). Display name = the
   assistant's current name, photo = the app icon, one number: a reserved synthetic number (`AssistantCarContact`).
   It is found again by `RawContacts.SOURCE_ID`, renamed when the assistant is renamed (checked at start, on every
   resume and after the name refresh), and removed when the switch goes off, the profile signs out, or a permission or
   the role is lost.
2. A call to that number is caught by a **CallRedirectionService** (`ROLE_CALL_REDIRECTION`, API 29+) before any
   connection exists: `cancelCall()`, so nothing is dialled.
3. The service then places a **self-managed Telecom call** (`PhoneAccount.CAPABILITY_SELF_MANAGED`, address
   `eri:assistant`, no SIM). That is what the car and Bluetooth show as a call, named after the assistant. Hang-up and
   mute from the car arrive in `Connection.onDisconnect()` / `onCallAudioStateChanged()` and end the voice session.
4. Audio: Telecom owns the mode and the route, so `CommunicationRoute(telecomManaged = true)` does nothing (the docs say
   not to use `setCommunicationDevice` / SCO with Telecom). The microphone session runs in a foreground service
   (`phoneCall|microphone`) with a call notification and a hang-up action.

The tile in the app keeps working as before (in-app call screen); only the car path uses Telecom.

## Evidence (developer.android.com)

* Self-managed calls are shown to remote surfaces: "Remote devices (smartwatches, Bluetooth headsets, Android Auto) are
  capable of call management without direct phone interaction" (Core-Telecom guide); the platform route is the same
  `ConnectionService`. Telecom owns audio: "Don't use `AudioManager#setCommunicationDevice` or `startBluetoothSco` ...
  when using Telecom".
* `TelecomManager.METADATA_INCLUDE_SELF_MANAGED_CALLS`: an `InCallService` that asks for it is told of self-managed calls,
  "an example use-case is exposing these calls to an automotive device via its companion app".
* `CallRedirectionService`: API 29, `BIND_CALL_REDIRECTION_SERVICE`, `cancelCall()` answers within 5 s, not asked for
  emergency calls, `allowInteractiveResponse` is false in car mode.
* Same pattern already ships in ERI Chat (`UrgentCallConnectionService`).

## Safety rules

* The reserved number uses the ITU's unassigned `+999` code: if the redirection were ever not running, the carrier has
  nothing to route. The contact is created only while the redirection role is held, and removed when it is lost.
* The number is never shown, sent or logged anywhere outside the phone; it is filtered out of the app's own lists.
* `READ_CONTACTS` / `WRITE_CONTACTS` / `RECORD_AUDIO` and the role are asked only when the switch goes on, after a
  one-line rationale.
* Trade-off: the contact is visible in the normal Contacts app (a starred entry named after the assistant). Hiding it
  (`UNGROUPED_VISIBLE=false`) would very likely hide it from Android Auto too, so it is left visible. If the app is
  uninstalled while the switch is on, Android does not remove a local-account contact: delete it by hand (a call to it
  then fails harmlessly, see above).
* Relation to the 07/11 decision "Android Auto only in ERI Chat": that is about the media/messaging **templates** (the
  car app). This is the **phone-calling** surface, the car's own dialer, which needs no car app and no template.

## What cannot be verified without a car

No Desktop Head Unit run was possible. Unknown until tried: whether Android Auto's Favourites row shows a
local-account starred contact; whether its call UI shows a self-managed call and sends hang-up; whether the foreground
microphone service may start from the redirection callback on the owner's Android version.

## On-device test (phone + car, or DHU)

1. Settings, ERI section: switch on the car contact; grant contacts, microphone and the call-redirection role.
2. The Contacts app shows one starred entry with the assistant's name. Rename the assistant on the server, reopen ERI
   Phone: the entry follows. Switch off: it disappears.
3. Tap the entry in the Contacts app: no cellular call; a call with the assistant starts (notification with hang-up).
4. Connect to the car (or `desktop-head-unit`): open the phone Favourites; the assistant should be listed; tap it; speak;
   hang up from the car: the session ends.
5. `adb logcat -s EriCarCall EriCarContact AssistantCall`: `contact created|updated|removed`, `assistant contact called`,
   `hang-up from the system`. Failures log `placeCall refused`, `foreground refused`, `call service not started`.
6. Revoke the role while the switch is on and reopen the app: the contact is removed.
