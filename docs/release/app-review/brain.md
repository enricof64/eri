[Review pack](README.md)

# ERI Brain: review notes

**Platforms:** iOS and Android. Every figure, name, address and file in the demo is invented.

## Where to type the server address and the credentials

On the first screen open *New profile* and fill the fields: *Server* `<DEMO_ADDRESS>` (it must start with `https://`: the app accepts plain `http://` only for a LAN or VPN address), *Profile name* (optional: left empty it is taken from the server) and *Token* (type it or use *Paste*: `<REVIEW_TOKEN>`), then tap *Connect*. The *QR* option is not used in the review (the code expires in five minutes).

Credentials: the block of the [review pack](README.md#the-credentials-block-the-same-in-every-app) (address `<DEMO_ADDRESS>`, token `<REVIEW_TOKEN>`).

## The five-minute path

1. **Today**: the first screen shows the day: tasks due, the next calendar events, birthdays of contacts and the weekly Sunday dinner (contacts and calendar appear when the demo has those backends, see the [runbook](../../operate/demo-server.md)).
2. **Search**: search for `boiler`. The memories and the document *Boiler maintenance contract* appear with their source. Open the document and read the clause on cancellation.
3. **Ask**: ask *What does the boiler contract say about cancellation?* The sources of the answer are listed; the wording of the reply is the demo model's fixed text (see the note below).
4. **Memories and Journal**: open the memories list and the journal; add one memory in your own space (not in the shared *Family* one); it is removed by the nightly reset.
5. **Tasks, Calendar, Contacts**: open each section; one task is overdue on purpose; open a contact to see notes and past interactions.
6. **Settings**: the connected devices list shows this phone; *Sign out* removes it (the token is revoked on the server).

The assistant's language model on the demo server gives a fixed reply: a screen that waits for a smart answer shows the same sentence every time. That is the demo, not a defect.

## Special hardware and permissions

The **Assist** (voice, opened with the side key on Android) needs the microphone; **QR pairing** needs the camera; **approval cards** and the app lock use biometrics; **calls and SMS from the assistant** need the phone permissions. None is needed to walk the path above; see [hardware-and-permissions.md](hardware-and-permissions.md) for the screen recording that stands in for each.

## What leaves the device

Requests to the server address typed at sign-in (the demo server) only. Voice audio, if the reviewer uses the microphone, goes to that server's speech-to-text, which on the demo is not configured: the Assist answers that voice is off. Push notifications are not configured on the demo server, so no push token is registered with the platform's push service for it.

## Sign out and delete

*Settings → Sign out* (or *Remove profile*): the app asks the server to revoke its device token before forgetting it, then deletes its local copy. The app has no account creation; the demo person is deleted by the nightly job. The review account holds invented data and is reset every night; the person who runs the server removes it at the end of the review.

## Text for the store form

> ERI Brain is the client of a self-hosted server. Use the demo server below (invented data). Address: `<DEMO_ADDRESS>`. Token: `<REVIEW_TOKEN>` (valid until `<DATE>`). Sign in as described above; the five-minute path walks every main screen.
