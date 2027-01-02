[Review pack](README.md)

# ERI Finance: review notes

**Platforms:** iOS and Android. Every figure, name, address and file in the demo is invented.

## Where to type the server address and the credentials

On the first screen open *New profile* and fill the fields: *Server* `<DEMO_ADDRESS>` (it must start with `https://`: the app accepts plain `http://` only for a LAN or VPN address), *Profile name* (optional: left empty it is taken from the server) and *Token* (type it or use *Paste*: `<REVIEW_TOKEN>`), then tap *Connect*. The app has an **app lock** (biometrics or the device passcode): set it up or skip it when asked; the demo opens behind the lock like real data. **There is a demo mode with invented figures** (*Try the demo* on the first screen, and *Leave the demo* in the profile menu); it needs no server.

Credentials: the block of the [review pack](README.md#the-credentials-block-the-same-in-every-app) (address `<DEMO_ADDRESS>`, token `<REVIEW_TOKEN>`).

## The five-minute path

1. **Home / Today**: net worth with its basis line, the accounts grouped by kind (current accounts, savings).
2. **Budget and cash flow**: eighteen months of invented movements; the monthly income looks like a payslip (net amount); open a month.
3. **Spending and categories**: the biggest categories (rent, groceries, utilities); search a movement (`Rent`).
4. **Household**: the joint account is counted once; sharing is a switch per person.
5. **Assets (Beni)**: the section appears only when the server holds assets (on the demo it may be empty: that is expected).
6. **Profile menu**: *Settings* (app lock), *About*, *Sign out* or *Leave the demo*.

The assistant's language model on the demo server gives a fixed reply: a screen that waits for a smart answer shows the same sentence every time. That is the demo, not a defect.

## Special hardware and permissions

Face ID / Touch ID / fingerprint for the app lock (optional; the device passcode works as the fallback). Nothing else. If the reviewer's device has no biometrics, skip the lock.

## What leaves the device

Figures are read from the server address typed at sign-in; nothing is sent to a bank, an aggregator or a third party by the app. The cached figures are sealed on the device and deleted on sign-out. The demo mode holds invented figures in the app.

## Sign out and delete

*Profile menu → Sign out* revokes the device token and deletes the cached figures; *Leave the demo* closes the demo. No account in the app; linking a bank is a web job on the server and is not part of the demo. The review account holds invented data and is reset every night; the person who runs the server removes it at the end of the review.

## Text for the store form

> ERI Finance is the client of a self-hosted server. Use the demo server below (invented data). Address: `<DEMO_ADDRESS>`. Token: `<REVIEW_TOKEN>` (valid until `<DATE>`). Sign in as described above; the five-minute path walks every main screen.
