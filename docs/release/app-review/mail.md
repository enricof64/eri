[Review pack](README.md)

# ERI Mail: review notes

**Platforms:** Android (no iOS host yet). Every figure, name, address and file in the demo is invented.

## Where to type the server address and the credentials

On the first screen open *New profile* and fill the fields: *Server* `<DEMO_ADDRESS>` (it must start with `https://`: the app accepts plain `http://` only for a LAN or VPN address), *Profile name* (optional: left empty it is taken from the server) and *Token* (type it or use *Paste*: `<REVIEW_TOKEN>`), then tap *Connect*. The app has an **app lock** (biometrics or device passcode, optional). **A demo with invented mail is available on the first screen** and needs no server.

Credentials: the block of the [review pack](README.md#the-credentials-block-the-same-in-every-app) (address `<DEMO_ADDRESS>`, token `<REVIEW_TOKEN>`).

## The five-minute path

1. **Inbox**: one read-only archive labelled *Demo archive (Reviewer)* with about two hundred invented messages; open a conversation.
2. **Invitations**: messages named *Invitation: …* carry a calendar invitation; open one to see the details.
3. **Attachments**: a message with a text or a PNG attachment (the photos are small generated images); open it.
4. **Search**: search `Lake Verdana` or `inspection`.
5. **Triage**: archive, star and snooze a message (device-side snooze).
6. **Settings → Sign out**.

The assistant's language model on the demo server gives a fixed reply: a screen that waits for a smart answer shows the same sentence every time. That is the demo, not a defect.

## Special hardware and permissions

Biometrics for the app lock (optional). Nothing else.

## What leaves the device

Mail is read from the server address typed at sign-in, which holds the invented archives; the app never talks to a mail provider. The demo server has no mail account and cannot send mail (the archives are read-only).

## Sign out and delete

*Settings → Sign out* revokes the device token and deletes the sealed local cache. No account in the app. The review account holds invented data and is reset every night; the person who runs the server removes it at the end of the review.

## Text for the store form

> ERI Mail is the client of a self-hosted server. Use the demo server below (invented data). Address: `<DEMO_ADDRESS>`. Token: `<REVIEW_TOKEN>` (valid until `<DATE>`). Sign in as described above; the five-minute path walks every main screen.
