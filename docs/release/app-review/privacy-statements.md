[Review pack](README.md)

# Privacy statements for the store questionnaires

These are statements about **what the apps do**, written so the owner can paste them into the App Store *App Privacy* answers and
Google Play *Data safety* form. They are not legal advice; the owner reads them against the build being submitted. The privacy
policy of the project is [../../legal/PRIVACY.md](../../legal/PRIVACY.md).

## In one paragraph

ERI apps are clients of a server that the user (or a person they trust) runs. The developer does not operate a service, has no server
that the apps talk to, and receives **no data** from the apps: no analytics, no advertising identifier, no crash reporter that sends
to the developer. All data the apps show is read from, and written to, the server address the person typed at sign-in.

## Statements

| Question | Statement |
|---|---|
| Does the developer collect data from the app? | No. The apps send data only to the server whose address the person entered. |
| Is any data shared with third parties? | Not by the developer. The person's own server may, if its owner configures it, talk to the services that owner chooses (for example a cloud model with the owner's key); that is the owner's setting, off by default, and off on the demo server. |
| Tracking | No tracking across apps or websites; no advertising identifier. |
| Account creation | The apps do not create accounts. An account is made on the server by whoever runs it; the app only signs in with a token. |
| Data types the app *processes* on the person's behalf | The content the person stores on their server: notes, tasks, chats, files, mail, contacts, calendar, finance figures. Each stays on that server; the apps keep an optional sealed cache on the device. |
| Contacts, call log, SMS (Telefono, Message, Brain, Chat) | Used on the device for the dialer, the caller card and messaging, and to look a number up on the person's own server. Not sent to the developer. |
| Location | Optional (Chat, Brain, Message); sent only to the person's own server when they use a place question. |
| Photos, files | Only what the person chooses to upload, to their own server. |
| Audio | Only when the person records a voice message or dictates; sent to the speech-to-text of their own server. Call recording (Telefono) is experimental, off by default and stays on the device. |
| Biometrics | Used through the system prompt for the app lock and approvals; the app never sees the biometric data. |
| Data encrypted in transit | Yes, when the server is reached over HTTPS (the demo server is). |
| Data at rest on the device | Tokens in the platform keystore; Finance and Mail caches sealed with a key kept in the keystore. |

## What data leaves the device in the review

Only requests to `<DEMO_ADDRESS>` (and `<DEMO_FILES_ADDRESS>` for the Files app): the invented household's data, in both directions.
The demo server itself has **no route to the Internet**; its model is a fixed-reply stub, so nothing a reviewer types is sent to any
model provider or any other party. The demo has no push key, no mail account, no bank link and no cloud model.

## Account deletion

The apps have no account of their own to delete, so there is no *Delete account* button in them. What a person can do:

| What | How |
|---|---|
| Stop the app's access and remove its data from the phone | *Sign out* in the app: the server revokes the device token first, then the app deletes its local copy and cache. The device also disappears from the *Connected devices* list on the server. |
| Revoke a device from another device | On the server's web dashboard, *Connected devices* (the same list). |
| Erase the person's data on the server | The server's administrator runs the erase function for that person (`POST /v1/admin/erase`, layer by layer, with a dry run; see [../../privacy/retention-and-erasure.md](../../privacy/retention-and-erasure.md)). This is a server operation, by design: the data is on the person's own server. |
| On the demo server | The review account holds invented data, is wiped every night and is removed with its token when the review ends (`scripts/demo-reviewer.py revoke`). |

Both stores accept this answer when the app cannot create an account and the data lives on a server the user controls; the store
form that asks for a deletion URL is answered with the server's documentation page above. The owner decides the wording at submission.

## Tracking domains and SDKs

The apps include no third-party analytics or advertising SDK. They use the platform's push service (APNs on iOS; Android users
may use UnifiedPush through their own server), which receives a device token and the notification text relayed by the person's own
server, not by the developer.
