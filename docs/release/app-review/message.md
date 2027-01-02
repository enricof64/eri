[Review pack](README.md)

# ERI Message: review notes

**Platforms:** Android only. Every figure, name, address and file in the demo is invented.

## Where to type the server address and the credentials

On the first screen open *New profile* and fill the fields: *Server* `<DEMO_ADDRESS>` (it must start with `https://`: the app accepts plain `http://` only for a LAN or VPN address), *Profile name* (optional: left empty it is taken from the server) and *Token* (type it or use *Paste*: `<REVIEW_TOKEN>`), then tap *Connect*. The app talks to a **Matrix home server** for its chat list; the demo server version of this release does not include one, so the chat list is empty (see below).

Credentials: the block of the [review pack](README.md#the-credentials-block-the-same-in-every-app) (address `<DEMO_ADDRESS>`, token `<REVIEW_TOKEN>`).

## The five-minute path

1. **Sign-in**: the profile is accepted and the app opens on an empty list: that is the expected state on the demo.
2. **SMS**: if the review device has a SIM and the reviewer allows SMS, the app can send and read text messages on the device (native SMS path); with no SIM, skip.
3. **Settings**: the link-preview switch, the SMS copy to the server (off by default) and *Sign out*.

The assistant's language model on the demo server gives a fixed reply: a screen that waits for a smart answer shows the same sentence every time. That is the demo, not a defect.

## Special hardware and permissions

SMS (read and send), contacts, phone state, notifications, microphone (voice messages), location (optional). A device without a SIM cannot show the SMS parts: see [hardware-and-permissions.md](hardware-and-permissions.md) for the screen recording.

## What leaves the device

Chat traffic goes to the Matrix home server of the user; on the demo none is configured. The copy of SMS to the person's own server is **off until switched on** and is not on in the demo. Link previews go through the user's own home server.

## Sign out and delete

*Settings → Sign out*; no account in the app. The review account holds invented data and is reset every night; the person who runs the server removes it at the end of the review.

## Text for the store form

> ERI Message is the client of a self-hosted server. Use the demo server below (invented data). Address: `<DEMO_ADDRESS>`. Token: `<REVIEW_TOKEN>` (valid until `<DATE>`). Sign in as described above; the five-minute path walks every main screen.
