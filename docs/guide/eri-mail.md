# ERI Mail: read and organise your mail

ERI Mail is a mail client inside ERI. It works with Gmail and with any IMAP mailbox. Reading comes first. ERI Mail is in
**beta**: it is built and tested against fake servers. It has not been checked against a real mailbox yet. Everything is off
until your administrator turns it on (`MAIL_CLIENT_ENABLED`).

Rule of the product: **the assistant never sends mail from your mailbox by itself.** It prepares a card. You press Send.

## Open it

1. Open ERI Brain on the web.
2. Open the **Mail** tab.

There is also an Android app, ERI Mail. It is built and tested against a fake backend and has not been tried on a device. There
is no iOS app.

## Connect a mailbox

Only you connect your own mailboxes. An administrator cannot do it for you.

### Gmail, with Google (read only)

1. Open **Settings**, **Connections**, **Mail**.
2. Choose **Connect with Google**. If you linked Google for the calendar before, choose **Allow ERI to read this Gmail**.
3. On Google's screen keep **View your email messages and settings** ticked.
4. Done. ERI can read. It cannot change anything yet.

This needs a Google sign-in set up by your administrator. See [Connect Google](../operate/google-gmail.md).

### Any mailbox, with an app password

1. Turn on 2-Step Verification at your provider.
2. Make an **app password** at your provider (16 letters for Gmail).
3. In ERI, open **Settings**, **Connections**, **Mail**, then **Add mailbox**.
4. Pick the provider and paste your address and the app password.
5. Choose **Test connection**, give the mailbox a name and save.

Never use your normal password. ERI stores the app password sealed. It is never shown again.

To stop: remove the mailbox in ERI **and** delete the app password at your provider.

Details: [Connecting a mailbox](../operate/mailbox-connect.md).

## How much ERI keeps: three modes

| Mode | What ERI keeps | Good for |
|---|---|---|
| `live` | nothing. Each view asks your provider | a work mailbox |
| `index` (default) | sender, subject and a short snippet. Bodies are fetched when you open them | fast lists and search |
| `full` | every message and attachment, copied by a job you start | an archive that works offline |

- Change the mode at any time. Going down deletes what the lower mode does not keep, after a message that says how much.
- Going to `full` never starts a download by itself. You press Start.
- You can export everything, or delete what ERI stored. The mail at your provider is never touched.

## How much ERI may do: the depth

Each address also has a **depth**. It says how much of a client ERI is for that address.

| Depth | What ERI may do | Status |
|---|---|---|
| `connect` | read, search, show attachments | built |
| `organize` | also: star, mark read, archive, move, trash, labels, drafts, replies through the card | built, off by default, see below |
| `host` | also: manage identities, aliases and rules on a server you run | **planned**. Not built |

Going **up** never changes anything at your provider by itself. Going **down** turns writes off at once. Changes that ERI already
made stay.

### Let ERI organise your Gmail

Three things must all be on. If one is missing, nothing is written.

| Who | What |
|---|---|
| Your administrator | releases it (`MAIL_CLIENT_WRITES=1` and `GMAIL_WRITE_FEATURES` with `gmail_modify`) |
| You | turn on **let ERI organise this mailbox** for that mailbox |
| You, at Google | give the extra permission (`gmail.modify`) on Google's screen |

Good to know:

- Google's screen lets you untick single boxes. ERI records exactly what you allowed and shows the rest as **not granted**.
- Every action has an **Undo for 24 hours**.
- **Move to...** (the folder button, or the `v` key) lists the folders of that one mailbox. On Gmail a label also offers **Add the label only**, which keeps the message in the Inbox.
- There is **no permanent delete**. Trash is the most.
- Google may ask for the write permission on the first connect, or in a second step, depending on your setup. Only reading is required.
- To take it all back: **Stop mail access** in ERI, and remove ERI in your Google account, under Security, then Third-party access.

### Sending

Sending is separate from organising. **Organise never grants send.** ERI never sends by itself: you press Send.

For a mailbox you added with an app password (IMAP and SMTP), a card sends as soon as you press Send, after the undo window.

For **Gmail connected through Google** (the Gmail API), all of these must hold. If one is missing, nothing leaves:

| Who | What |
|---|---|
| Your administrator | `ERI_MAIL_SEND=live`, `MAIL_CLIENT_WRITES=1`, and `gmail_send` in `GMAIL_WRITE_FEATURES` |
| You | switch **send** on for that mailbox |
| You, at Google | allow the send permission |

Then:

1. Write a reply or a new mail. ERI builds a **card**.
2. Press **Send**. A short undo window runs (10 seconds by default). Then the mail leaves.

The send switch, your signature, the other addresses you may send as and the undo window are set in **Settings > Signatures and sending**, one block per mailbox.

In the new web client, **Write**, **Reply**, **Reply all** and **Forward** open the card in a dialog (the buttons stay greyed out, with a
«coming soon» note, until one of your mailboxes can send). If you close the dialog while the 10-second undo window is running, it stays open
so you can still undo. Gmail's own sending path is behind the switches above and has not been checked against a real mailbox.

## Rules

A rule says: when a mail looks like this, label it, move it, archive it, mark it read, star it or snooze it.

1. Make the rule. It starts switched **off**.
2. Choose **Preview**. It shows how many messages it would touch, and a sample.
3. Turn it on, or apply it to the mail already there.

A rule never reads the body. It never deletes, forwards or replies. Rules run in ERI. Installing them at your provider is **not
built**.

## The writing assistant

It can draft a reply, give three options, polish, shorten, expand, translate and summarise. It only proposes text. You accept or
edit. Every answer says which model wrote it and whether it runs on your server. Mail text is treated as data: a mail cannot give
the assistant orders.

By design, mail text goes to a cloud model only when the mailbox's audience allows it. That setting is **off**, and there is no
screen to change it yet.

## Things found in a mail: dates, tasks, promises

When your administrator has switched it on, ERI can read one conversation and **propose** the dates, tasks and promises in it. Each
proposal shows the exact passage of the mail it comes from; a proposal without such a passage is dropped. Nothing is created until
you accept it, and you can correct the title or the date first. Accepting a date adds an event to your calendar, a task goes to your
tasks, and a promise is written for the sender's contact as a proposal that you still open yourself. Dismissed proposals do not come
back. This always runs on your own server's model, never in the cloud. A mail cannot give the assistant orders: its text is only read.
The setting *Extraction* in the mailbox's assistant settings turns it off for that mailbox.

## Search by meaning (optional)

Off unless you opt in, mailbox by mailbox, and only when your administrator allows it. ERI then keeps one small numeric fingerprint
per message, made on your server from the subject, the sender's name and the preview, so you can search by meaning and not only by
words. Search answers which messages are closest, never their text. The fingerprints are stored encrypted, only for your account.
Switching the setting off, or erasing the assistant's data for the mailbox, deletes them at once; the fingerprints can also be erased on their own
without switching the setting off.

## The daily brief

If the brief's mail section is on, and your administrator allows it, one extra line says how many messages are waiting for a reply and
how many proposals wait for your decision. Only counts: no sender or subject.

## See what the assistant's own mailboxes did

If the assistant has an address of its own, the robot icon in the Mail header opens a timeline of what it did with each mail:
replied, wrote a draft for you, filed documents, set it aside. See [the secretary](eri-mail-secretary.md).
