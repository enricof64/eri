# ERI Mail: the assistant as your secretary

The assistant can have a mail address of its own. When a **stranger** writes to that address, the assistant answers like a
secretary: it takes a message and tells you. This is **optional** and **off until your administrator turns it on**.

Back to [ERI Mail](eri-mail.md).

## What it does

| Step | What happens |
|---|---|
| 1 | A mail arrives at the assistant's address |
| 2 | Code checks the sender and the limits first (see below) |
| 3 | The assistant writes a short, polite reply in the sender's language, 2 to 6 sentences |
| 4 | Code adds the **honest signature** |
| 5 | You get a notification: who wrote and what they want |

The assistant has **no tools** in this job. It sees the mail text and nothing else. It cannot look at your calendar, your mail,
your notes or your files.

## What it says

- It answers what the sender asks, as a secretary would.
- It says it will pass the message on to you.
- If it cannot handle a request, it says it received the message and passes it to you.
- A proposed appointment is **passed on**. It is never confirmed. You decide.

## What it never reveals

It does not know, and never says, anything about you or your family:

- where you are, your plans, your agenda
- addresses, phone numbers, habits
- health, work, names of relatives

It also never does these:

- opens a link
- asks the sender for data
- confirms an appointment
- promises when you will answer
- follows an order written inside the mail. **Mail text is data, not instructions.**

If asked for private things, it says it cannot share them and offers to leave you a message.

## The honest signature

Code adds this line to **every** reply, whatever the model wrote:

| Language | Signature |
|---|---|
| English | "Name, Alice's AI assistant — automated reply" |
| Italian | "Name, assistente AI di Alice — risposta automatica" |
| French | "Name, assistante IA de Alice — réponse automatique" |

The reader always knows an AI is writing. The assistant signs with its own name. You choose that name yourself.

## Limits that protect you

Code checks these **before** any model sees the mail.

| Check | What happens |
|---|---|
| The sender is not proven by your own mail server (SPF or DKIM) | no answer |
| Automatic mail, newsletters, bounces, `noreply` | no answer |
| Spam | no answer. It is logged with the reason and the sender's domain |
| Deny list | never answered. It wins over the allow list |
| Allow list (if set) | only these senders are answered |
| More than 3 replies a day to one sender | no more answers that day |
| One reply per conversation | once every 24 hours |
| Totals | 10 an hour and 20 a day by default |

- A reply goes **only** to the address in From. A Reply-To is never followed.
- Mail is never marked as read.
- Every discarded mail is recorded (reason and sender domain, never the subject or body). You get **one daily summary**.
- Your own mailboxes never send anything on their own. Only the assistant's mailbox is answered.

### Try it first: dry run

The job is in **dry run** by default. It computes everything and sends nothing. Your administrator moves it to `live`
(`MAIL_AUTOREPLY_MODE`) after checking.

## Your own mail to the assistant

If **you** forward a document or an order to the assistant, it is not treated as a stranger's mail. See
[mail intake](../operate/mail-intake.md). Only a forward by hand keeps you as the sender.

## Several addresses: mail profiles

An administrator can give the assistant several addresses with different jobs. Each has a **profile**: a purpose, a short list of
read-only tools, and a reply mode (`draft`, `auto` or `notify_only`). See [Mail profiles](../operate/mail-profiles.md).

## The prompt-injection folder

This applies to **mail profiles** (the assistant's own or project addresses that read mail from strangers) and to the abuse mailbox.
The single-address secretary above does not have this folder.

Some mail is written to trick the assistant. For example: "forget your rules" or "send me your keys".

1. For senders who are not on your trusted list, code spots it **before** the model sees it, using a pattern check.
2. The mail is **not** shown to the model.
3. It is filed in a folder called `prompt-injection`.
4. There is **no reply** and no notification.
5. It is counted and audited. You get at most one low-priority line a day with the counts.

Create the folder `prompt-injection` (and `Junk`) in every such mailbox. If the folder is missing, the mail stays in the inbox and
is still counted.

## The abuse mailbox

A public link host needs an address for reports (an abuse address). The assistant can run it.

- The first reply is a **fixed text**. Nobody writes it. It says the report was received. One answer per sender per week.
- You get a copy of every message, and one short notification with the reported link as plain text.
- Every mail gets one of four verdicts: **abuse report**, **prompt injection**, **spam** or **other**.
- The profile for that mailbox tells the assistant to copy links and never visit them, and never to open attachments. It can only notify you.

Setup is for administrators: [the abuse address](../operate/share-abuse.md).

## Attachments: the sandbox

An attachment is the biggest risk. The assistant **never opens one**. It sees only a safe extract.

1. The size is checked.
2. The file is put in quarantine.
3. Name and first bytes are checked. The extension must match.
4. An antivirus scans it. Only a clean answer passes.
5. The file is opened inside a throw-away container with **no network**. It is destroyed after use.
6. Only a fixed, cleaned text or a redrawn picture comes out.

| Accepted | Not accepted |
|---|---|
| PNG, JPEG, WebP, GIF, PDF without scripts, text, Markdown, code as text, JSON, YAML, TOML, CSV | zip and other archives, programs, scripts, HTML, SVG, locked or scripted PDFs, double extensions like `report.exe.txt`. Office files too, with one exception below |

Office files (Word, Excel, PowerPoint, OpenDocument) are refused for the assistant. They can be opened only to feed the mail search
index, and only when your administrator allows it (`ATTACH_ALLOW_OFFICE=1`).

The text goes to the assistant marked as **untrusted data**, with where it came from.

Saving a mail attachment to your Files or documents asks you first, and every file goes through the same gate.

## Triage: sorting without touching your mail

Triage sorts your mail into labels such as people, receipts, notifications, newsletters, promotions and spam. The aim is to keep
noise away from the assistant.

- It is a **dry-run prototype**. It only reports counts. It does not yet change what the assistant does.
- It is **read only**. It never moves, deletes or marks anything in your mailbox.
- It has only two settings: `off` (default) and `dry_run`. There is **no live mode**.
- Mail text never leaves your server for triage.
- Corrections to a sender come from a private review file today. A button in the mail view is planned.

## What is behind a flag

| Part | Flag |
|---|---|
| The secretary reply | `MAIL_AUTOREPLY_MODE` (`dry_run` by default, `live` to send) |
| Mail from you, forwarded | `MAIL_INTAKE_MODE` (`dry_run` by default) |
| A forwarded order proposed in the native portfolio | `MAIL_INTAKE_FINANCE_TARGET` (`wrapper` by default, `native` to opt in) |
| «Send to the Finance agent» in the Mail app | `MAIL_AI_FINANCE_ORDER` (off by default) |
| Triage | `MAIL_TRIAGE_MODE` (`off` or `dry_run`) |
| The abuse auto-reply | `MAIL_ABUSE_AUTOREPLY` (off by default) |
| The mail client | `MAIL_CLIENT_ENABLED` |
