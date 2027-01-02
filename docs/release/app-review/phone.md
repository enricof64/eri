[Review pack](README.md)

# ERI Phone: review notes

**Platforms:** Android only. Every figure, name, address and file in the demo is invented.

## Where to type the server address and the credentials

On the first screen open *New profile* and fill the fields: *Server* `<DEMO_ADDRESS>` (it must start with `https://`: the app accepts plain `http://` only for a LAN or VPN address), *Profile name* (optional: left empty it is taken from the server) and *Token* (type it or use *Paste*: `<REVIEW_TOKEN>`), then tap *Connect*.

Credentials: the block of the [review pack](README.md#the-credentials-block-the-same-in-every-app) (address `<DEMO_ADDRESS>`, token `<REVIEW_TOKEN>`).

## The five-minute path

1. **Dialer**: the keypad and the contact search; typing `Carla` finds the invented contact (+1 555 0111).
2. **Contact card**: the card shows the notes and past interactions from the server (the *Brain card*).
3. **Call log and settings**: the call log is the device's own; on a review device it is probably empty.
4. **Preview of the in-call screen**: the settings have a demo button for the in-call screen (labelled in Italian, *Anteprima schermata in chiamata*): it shows the caller card without a real call.
5. **Sign out**: from the settings.

The assistant's language model on the demo server gives a fixed reply: a screen that waits for a smart answer shows the same sentence every time. That is the demo, not a defect.

## Special hardware and permissions

This is a dialer: it asks to become the default phone app and for the call-log, contacts, phone-state, microphone (call notes and the experimental recording) and notification permissions. A review device without a SIM cannot place or receive a call: see [hardware-and-permissions.md](hardware-and-permissions.md) for the screen recording of a real call and the in-app preview that needs no call.

## What leaves the device

The number of an incoming caller is looked up on the server address typed at sign-in (the person's own contacts), so the card can show who it is. Call recordings, if the person turns that experimental switch on, stay on the device. Nothing goes to a third party.

## Sign out and delete

*Settings → Sign out* revokes the token; the default phone role is changed in the device's own settings. The review account holds invented data and is reset every night; the person who runs the server removes it at the end of the review.

## Text for the store form

> ERI Phone is the client of a self-hosted server. Use the demo server below (invented data). Address: `<DEMO_ADDRESS>`. Token: `<REVIEW_TOKEN>` (valid until `<DATE>`). Sign in as described above; the five-minute path walks every main screen.
