[Review pack](README.md)

# ERI Task: review notes

**Platforms:** iOS and Android. Every figure, name, address and file in the demo is invented.

## Where to type the server address and the credentials

On the first screen open *New profile* and fill the fields: *Server* `<DEMO_ADDRESS>` (it must start with `https://`: the app accepts plain `http://` only for a LAN or VPN address), *Profile name* (optional: left empty it is taken from the server) and *Token* (type it or use *Paste*: `<REVIEW_TOKEN>`), then tap *Connect*.

Credentials: the block of the [review pack](README.md#the-credentials-block-the-same-in-every-app) (address `<DEMO_ADDRESS>`, token `<REVIEW_TOKEN>`).

## The five-minute path

1. **Today / Upcoming**: about ten tasks of the demo person, one overdue (*Read the notes of the product meeting*).
2. **Complete** a task by tapping its circle; undo it.
3. **Add**: create *Buy bread* due tomorrow with a priority; it appears under the right day.
4. **Labels and lists**: filter by the label `home` or `work`.
5. **Due dates and priorities**: open a task, change its due date and priority; the list reorders.
6. **Sign out**: from the settings.

The assistant's language model on the demo server gives a fixed reply: a screen that waits for a smart answer shows the same sentence every time. That is the demo, not a defect.

## Special hardware and permissions

Reminders use local notifications and, on Android, exact alarms (the permission is only asked when a reminder is set). Nothing else.

## What leaves the device

Tasks go to the server address typed at sign-in only.

## Sign out and delete

*Settings → Sign out*: the token is revoked; local data removed. No account in the app. The review account holds invented data and is reset every night; the person who runs the server removes it at the end of the review.

## Text for the store form

> ERI Task is the client of a self-hosted server. Use the demo server below (invented data). Address: `<DEMO_ADDRESS>`. Token: `<REVIEW_TOKEN>` (valid until `<DATE>`). Sign in as described above; the five-minute path walks every main screen.
