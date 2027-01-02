[Review pack](README.md)

# ERI Chat: review notes

**Platforms:** iOS and Android (Android Auto only here). Every figure, name, address and file in the demo is invented.

## Where to type the server address and the credentials

On the first screen open *New profile* and fill the fields: *Server* `<DEMO_ADDRESS>` (it must start with `https://`: the app accepts plain `http://` only for a LAN or VPN address), *Profile name* (optional: left empty it is taken from the server) and *Token* (type it or use *Paste*: `<REVIEW_TOKEN>`), then tap *Connect*.

Credentials: the block of the [review pack](README.md#the-credentials-block-the-same-in-every-app) (address `<DEMO_ADDRESS>`, token `<REVIEW_TOKEN>`).

## The five-minute path

1. **Conversations**: the list shows six sample conversations (for example *What does my boiler contract say about cancellation?*). Open one: the turns are stored text.
2. **New chat**: send *Hello*. The reply streams in word by word and says it is the demo server's fixed answer: this is the demo model, not an error.
3. **Projects and agents**: open the projects list and the agents gallery (a fresh demo has the built-in ones).
4. **Attachments**: attach a photo or a file from the device to a message; the text of a file is read by the server, no model is needed to see it arrive.
5. **Settings**: model choice shows the demo model only; cloud models (bring your own key) are switched off on the demo server.
6. **Sign out**: from the profile menu.

The assistant's language model on the demo server gives a fixed reply: a screen that waits for a smart answer shows the same sentence every time. That is the demo, not a defect.

## Special hardware and permissions

Voice (microphone), camera for attachments and QR, location (optional, for the weather and place questions) and biometrics (app lock, approval cards). Android Auto is Android-only and needs a car or the desktop head unit: the review video in [hardware-and-permissions.md](hardware-and-permissions.md) stands in.

## What leaves the device

The messages go to the server address typed at sign-in. With the demo model nothing is sent further: the demo server has no outgoing route. (On a real server a person may choose a cloud model with their own key; that switch is off on the demo and is the user's choice, never a default.)

## Sign out and delete

*Profile menu → Sign out*; local data is deleted and the server revokes the device token. There is no account to delete in the app. The review account holds invented data and is reset every night; the person who runs the server removes it at the end of the review.

## Text for the store form

> ERI Chat is the client of a self-hosted server. Use the demo server below (invented data). Address: `<DEMO_ADDRESS>`. Token: `<REVIEW_TOKEN>` (valid until `<DATE>`). Sign in as described above; the five-minute path walks every main screen.
