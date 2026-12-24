[Index](../../README.md)

# App Review pack: what to give the App Store and Google Play reviewers

ERI apps need an ERI server: there is no cloud service behind them. A store reviewer therefore needs a server to
sign in to. This pack is what the owner copies into the store forms (App Store Connect *App Review Information*,
Google Play *App access*) so that the reviewers can open every screen with **invented data only**.

The server is the demo server: [../../operate/demo-server.md](../../operate/demo-server.md) (the isolated stack, the
review account, the nightly reset). Nothing in this pack is a real address or credential; the owner fills the two
placeholders at submission time and keeps the real values in a password manager, never in the repository.

| Page | What it holds |
|---|---|
| this page | the shared review notes, the credentials block, the order of work for a submission |
| [brain.md](brain.md), [chat.md](chat.md), [note.md](note.md), [task.md](task.md), [files.md](files.md), [finance.md](finance.md), [mail.md](mail.md), [phone.md](phone.md), [message.md](message.md) | per app: where to type the address and the credentials, the five-minute path, what needs special hardware and how to see it anyway, what leaves the device, sign out and delete |
| [hardware-and-permissions.md](hardware-and-permissions.md) | every sensitive permission and device feature, per app, with the demo mode or video that stands in for it |
| [privacy-statements.md](privacy-statements.md) | the statements for the privacy questionnaires, what data leaves the device, account deletion |

## Which apps go where

| App | App Store (iOS) | Google Play (Android) |
|---|---|---|
| ERI Brain, ERI Chat, ERI Note, ERI Task | yes | yes |
| ERI Files, ERI Finance | yes | yes |
| ERI Mail | not yet (no iOS host) | yes |
| ERI Telefono, ERI Message | no (Android only) | yes; both ask for sensitive permissions, see [hardware-and-permissions.md](hardware-and-permissions.md) |

(The iOS targets are the ones with an `apps/brain-ios/` host; the table follows the repository. Re-check it before a submission.)

## The credentials block (the same in every app)

Fill the two values from `scripts/demo-server.sh reviewer create` (a file with mode 600 on the demo host). Rotate after each review round.

```
ERI is a self-hosted app: it needs a server, and this is our demo server. It holds invented data only (a fictional household).
Server address : <DEMO_ADDRESS>            e.g. https://demo.example
Account        : demo-reviewer             (a fictional person; not an administrator)
Token          : <REVIEW_TOKEN>            (valid until <DATE>)
```

How to sign in, in every app: open *New profile* on the first screen, fill *Profile name* (anything), *Server* (the **address**, which must start with `https://`) and *Token*, tap *Connect*. There is no username and password: the token is the credential (the same kind
a phone gets from the server's *Connect an app* page, which is a single-use QR code that expires in five minutes, which
is why the review uses a pasted token instead). The ERI Files app asks for the same address for the account and, if it
shows a second field, the *Files address* (`<DEMO_FILES_ADDRESS>`, given in its page).

If the review window is longer than the token's life, the owner mints a new one with `scripts/demo-server.sh reviewer rotate`
and updates the notes: a review in progress loses its sign-in when the token is rotated, so rotate between rounds.

## Shared text for the *Notes* field

> ERI is open-source software that the user runs on their own server; the app is its client. For this review we provide a
> demo server with an invented household (two fictional people and their data). Sign in with the address and the token
> above. Every screen works on that data; the assistant's language model on the demo server is a fixed-reply stub, so
> its answers are canned: search, documents, tasks, notes, calendar, mail and files do not need a model and work as
> they do on a real server. The demo is reset every night, so changes you make are temporary. The app does not create accounts and
> does not collect data for the developer; the data it shows is read from the demo server only. Per-app steps and the
> permissions the app can ask for are in the notes of each app.

## What the demo may not have

The demo seeds every module whose backend the stack runs, and says plainly when it does not ([runbook, section 6](../../operate/demo-server.md)).
Before pasting a page into a form, run `scripts/demo-smoke.sh` and **delete the lines of the five-minute paths whose module it reports as skipped**
(tasks, contacts, calendar, Files, Finance, the Matrix chat of ERI Message: on a fresh demo only the Brain, notes, chat and mail answer with data). A reviewer who finds a screen empty on the demo asks about it;
a path that never promised it does not. The person in the data is a fictional household whose first member is called Alice: the review
account is her twin, so memories and documents mention that name.

## Order of work for a submission

1. On the demo host: `scripts/demo-server.sh hard-reset` (clean data, new credentials), then `scripts/demo-smoke.sh` against it.
2. Copy the credentials into the store forms (one block, the same for every app of that store).
3. Open each app once on a real device with those credentials and walk its five-minute path (the page of the app). Fix the page where reality differs.
4. Attach the screen recordings for the permissions that need one ([hardware-and-permissions.md](hardware-and-permissions.md)).
5. Keep the demo up until the store has answered; rotate the token afterwards.
