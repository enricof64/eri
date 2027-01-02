[Review pack](README.md)

# ERI Note: review notes

**Platforms:** iOS and Android. Every figure, name, address and file in the demo is invented.

## Where to type the server address and the credentials

On the first screen open *New profile* and fill the fields: *Server* `<DEMO_ADDRESS>` (it must start with `https://`: the app accepts plain `http://` only for a LAN or VPN address), *Profile name* (optional: left empty it is taken from the server) and *Token* (type it or use *Paste*: `<REVIEW_TOKEN>`), then tap *Connect*.

Credentials: the block of the [review pack](README.md#the-credentials-block-the-same-in-every-app) (address `<DEMO_ADDRESS>`, token `<REVIEW_TOKEN>`).

## The five-minute path

1. **Notes list**: eleven sample notes in folders (Work, Personal, Kitchen, Home, Travel). Open *Product meeting, notes*.
2. **Edit**: change a line and go back; the note syncs (and is reset at night).
3. **New note**: create one with a title and a Markdown list; mark it as a favourite.
4. **Search**: search for `tomato` to find the recipe note.
5. **Offline**: switch the phone to flight mode, edit a note, switch back: the change syncs.
6. **Sign out**: from the settings.

The assistant's language model on the demo server gives a fixed reply: a screen that waits for a smart answer shows the same sentence every time. That is the demo, not a defect.

## Special hardware and permissions

Dictation uses the microphone (optional); nothing else.

## What leaves the device

Notes are sent to the server address typed at sign-in, nowhere else. Dictation audio goes to that server's speech-to-text (not configured on the demo).

## Sign out and delete

*Settings → Sign out*: the device token is revoked on the server and the local copy removed. No account in the app. The review account holds invented data and is reset every night; the person who runs the server removes it at the end of the review.

## Text for the store form

> ERI Note is the client of a self-hosted server. Use the demo server below (invented data). Address: `<DEMO_ADDRESS>`. Token: `<REVIEW_TOKEN>` (valid until `<DATE>`). Sign in as described above; the five-minute path walks every main screen.
