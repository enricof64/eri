# ERI Auto — what to declare in the Play Console

What the code does today (SPEC §901). Wording to verify against the console when the forms are open:
Google changes them. Nothing here is a legal opinion.

## Permissions

Declared in the manifest, and guarded by `AutoGuardTest` (a new one fails the build):

| Permission | Why | Play classification |
|---|---|---|
| `INTERNET`, `ACCESS_NETWORK_STATE` | talk to the user's ERI server | normal |
| `RECORD_AUDIO` | talk to ERI with the car's microphone | runtime, sensitive: prominent disclosure not needed beyond the in-app reason (the microphone is the core function); the phone page explains it |
| `MODIFY_AUDIO_SETTINGS` | audio focus and communication mode for the voice | normal |
| `CALL_PHONE` | place a call the user asked for, after a spoken «Confirm?» | runtime; **not** in the restricted SMS / Call Log group |
| `READ_CONTACTS` | find a number by name | runtime, sensitive: the address book stays on the phone, only the contact needed goes to the server |

**Not requested**, on purpose: `SEND_SMS`, `READ_SMS`, `READ_CALL_LOG`, `WRITE_CALL_LOG`, notification
access, `READ_CALENDAR`, `ACCESS_*_LOCATION`, `SYSTEM_ALERT_WINDOW`, `QUERY_ALL_PACKAGES`. So **no
Permissions Declaration Form** for SMS or Call Log is needed, which is the point of this app.

## Data safety (draft answers)

- **Data collected:** audio of what the user says to ERI (sent to the user's own server, processed to answer);
  messages the user dictates; the contact name and number asked for in a call. Not collected: location,
  files, photos, advertising ID, usage analytics, crash logs.
- **Data shared with third parties:** none by us. The user's server is run by the user.
- **Encrypted in transit:** yes (HTTPS / WSS).
- **Can the user ask for deletion:** «Sign out» erases the token from the phone; uninstalling erases everything
  on the phone; data on the server is the user's own.
- **Open question:** how Play classifies data sent to a server the user runs. If unsure, declare it as
  collected, encrypted in transit, not shared, deletable (see `docs/store/android-listing.md`, open question 3).

## App access (the reviewer needs a way in)

The app needs a server and a token, so the console asks for **access instructions** for the reviewers. Prepare
a **demo account on a demo ERI server** (fake data), reachable from the internet while the review lasts, and
paste: the server address, a token, and one line: «Open the app, paste the address and the token, grant the
permissions, then open Android Auto (or the Desktop Head Unit)». Do not use a personal server or token. An
internal test does not need this; a closed or open test, or production, does.

## Android Auto

- Category: `IOT` Car App (template screens only). In the console, the app form asks which car categories the
  app supports: check that the IOT category is accepted for a voice-conversation app. If Google refuses the
  category, the fallback is to keep the sideload route of ERI Chat (SPEC §183).
- The Car App Library review is separate and can add rounds: expect questions about driver distraction. The
  screen is a pane with two buttons; no text input; speech only.
