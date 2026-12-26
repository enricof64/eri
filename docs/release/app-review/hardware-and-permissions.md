[Review pack](README.md)

# Special hardware and sensitive permissions, and how a reviewer still sees them

A reviewer's device often has no SIM, no car, no second person to call and no bank. This page lists every device feature
or sensitive permission the ERI apps can ask for, which app asks, and what stands in for it in the review. "Demo mode" is
the in-app demo with invented data that needs no server; "recording" is a short screen recording the owner makes on a real
device and attaches to the store form (never stored in the repository).

The permissions below are read from each app's manifest (Android) and `Info.plist` (iOS) at the time of writing; re-check them
before a submission, because a permission added later must be added here and to the store's permission forms.

## Android

| App | Sensitive permissions it can ask for | Needed for the five-minute path | Stand-in |
|---|---|---|---|
| ERI Brain | microphone, camera (QR), location (also in the background, optional), contacts, calendar, call log, phone state, `CALL_PHONE`, `SEND_SMS`, notifications, biometrics, display over other apps, notification listener, the digital-assistant role | none (the path uses the keyboard) | recording of the Assist (voice) and of an approval card with the biometric prompt |
| ERI Chat | microphone, location, contacts, calendar, `CALL_PHONE`, `SEND_SMS`, notifications, biometrics, notification listener | none | recording of a voice message and of Android Auto (a car or the desktop head unit) |
| ERI Note | microphone (dictation), notifications | none | none needed |
| ERI Task | notifications, exact alarms, boot receiver (reminders) | none | none needed |
| ERI Files | notifications, foreground data-sync service (uploads) | none | demo mode |
| ERI Finance | none beyond the network; biometrics for the app lock (optional) | none | demo mode |
| ERI Mail | none beyond the network; biometrics for the app lock (optional) | none | demo mode |
| ERI Telefono | default phone role, call log (read and write), contacts (read and write), phone state and numbers, `CALL_PHONE`, microphone (call notes, experimental recording), Bluetooth, full-screen intent, notification listener | none | recording of a real incoming and outgoing call; the in-call preview button in the settings; the Brain card on the dialer |
| ERI Message | SMS (read and send), contacts, phone state, microphone, location (optional), notifications | none (an empty list is the expected state) | recording of sending and receiving an SMS on a device with a SIM |

**Play's permission declarations.** The call-log and SMS permissions (Telefono, Message, Brain, Chat) need a declaration form
and a short video that shows the feature; the recordings above are that video. The default phone role of Telefono and the SMS
role of Message are the "core functionality" the form asks for.

## iOS

| App | Usage descriptions in the app | Needed for the five-minute path | Stand-in |
|---|---|---|---|
| ERI Brain | Face ID | none | recording of an approval card with Face ID |
| ERI Chat | camera, microphone, location when in use, Face ID | none | recording of a voice message |
| ERI Note, ERI Task | notifications; the share extension and widgets use the App Group | none | none needed |
| ERI Files | notifications; photo library when uploading | none | demo mode |
| ERI Finance | Face ID (app lock) | none | demo mode (open it behind the lock, or skip the lock) |

Local-network access (for a server on the same Wi-Fi) is declared with its own usage text; the demo server is on the Internet,
so the reviewer is never asked for it.

## Biometrics

Biometrics protect the app lock and the approval cards. They are optional: every app works with the device passcode or with the
lock off. On a reviewer device with no biometrics enrolled the lock falls back to the passcode; the review notes say "skip the lock if asked".

## What cannot be shown with a stand-in

- A real **phone call** with the caller card (needs a SIM and a second phone): only the recording and the in-call preview.
- A real **SMS** exchange: only the recording.
- **Push notifications**: the demo server has no push key configured, so no notification arrives during the review; the apps work without push, and the notification path is shown in the recording.
- **Android Auto**: only the recording.
