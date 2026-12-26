# ERI Share: send a file to someone outside ERI

ERI Share turns a file or a folder from [ERI Files](eri-files.md) into a link for a person who has no account. The link always has
a **password** and an **end date**. You can see how it was used and stop it whenever you like.

It is an optional feature. Your administrator turns it on (see the [operator page](../operate/eri-share.md)). If you do not see
**Share with link**, ask them.

Only a person who **manages the space** can make a link.

## Make a link

1. In ERI Files (web or Android), pick a file or a folder.
2. Choose **Share with link**.
3. Set **Expires after**. The default is **7 days**. The longest is **90 days**. Your administrator may set a lower ceiling. The
   screen offers only what your server allows.
4. Set a **password**. ERI can make a strong one for you and shows it **once**. Or type your own: at least 12 characters.
5. Optional: write a short **note** for the person.
6. Optional: tick **Show images in the page and hide "download everything"**.
7. Choose **Create link**.
8. Copy the link and the password. Send them by **two different channels**. For example, the link by e-mail and the password by
   message.

| Setting | What you can choose |
|---|---|
| Expiry | 1 day up to 90 days (default 7) |
| Password | always on. Generated, or your own (12 characters or more) |
| Download limit | optional. In the chat screen above, and in the API. The Files screen has no field for it |
| Note | a short text the person sees |

### What a link holds

- A **snapshot**: a copy of the files as they were at that moment. If you change the file later, the link does not change.
- The link cannot reach anything else in your space.
- A folder is also offered as one ZIP file.
- A download limit counts one use per visitor session and per file (a ZIP counts as one). A resumed download or a retry does not use it twice. A second visitor with the same password uses it again.

### Make a link from chat

For a document, code or page the assistant made:

1. Open the document and choose **Share with a link** in its toolbar.
2. ERI saves a copy in your own Files, in a folder for things shared from chat. It never replaces a file.
3. Set **Expires after**, the password (made for you, or your own) and an optional **Download limit**.
4. Choose **Create link**. Copy the link and the password. The password is shown once.

This works only when your server has public links set up. The screen says so if not.

## What the receiver sees

1. The receiver opens the link. A page asks for the password.
2. The page title is personal: "**Alice shared files with you**". If your administrator turned the name off, the title is neutral.
3. After the right password the page lists the files with their sizes. There is a button to download each one, and a button to
   **Download all as ZIP**.
4. It shows the end date, in plain words ("expires soon"), and your note.

Good to know:

- The page speaks **English, Italian or French**. It follows the receiver's browser language. Any other language gets English.
- The page has no ads, no tracking and no outside fonts. Search engines are told to ignore it.
- A correct password gives a session that lasts about 2 hours.

## Wrong passwords

The page gives the **same answer** for a wrong password, an unknown link, an expired link and a revoked link. So nobody can learn
whether a link exists.

If someone guesses wrong again and again:

| Step | What happens |
|---|---|
| The first few wrong tries | normal answer |
| More wrong tries | each wait is longer (up to 15 minutes) |
| 20 wrong tries from one address in 15 minutes | that address is blocked for 15 minutes |

- There is **never a permanent lock**.
- A stranger who has the link cannot lock out the real receiver. The link-wide limit on failures does not apply to an address that
  opened the link with the right password in the last 24 hours. The per-address delay still applies to everyone.
- You see the number of wrong passwords in the list of your links.

## Your links

The list shows each link with its state (**Active**, **Expired**, **Revoked**), its end date, the downloads and the wrong
passwords. For each link you can:

| Action | What it does |
|---|---|
| **Extend** | Sets a new end date, up to 30 days from today. It never goes past the longest life from the day you made the link. For longer, make a new link |
| **New password** | Makes a new password. The old one stops at once and open sessions end |
| **Revoke** | Stops the link on the next request. The copy is deleted |
| Access report | First and last time it was opened, downloads, failed attempts. A visitor is shown only as a shortened network address. Nothing names the person |

When a link ends, its copy is removed. Anyone who manages the space can also list and revoke its links.

## What is scanned

Every file is scanned for viruses **before** the link exists.

| Case | What happens |
|---|---|
| The scan finds a problem | No link. The file is named |
| The scanner is not available | No link. ERI says so. Try again later |
| A file is too big for the scanner | Your server decides. Either no link is made, or the link is made and the file is marked **not scanned** on the page and in your list. Tell the receiver |
| The disk is nearly full | No link |

Your server may also limit the size of one link, the number of active links and the links per hour. If you hit one, the message
says which.

## Report a link

Every link page has **Report this link** at the bottom. It opens the page **Legal and abuse**.

1. The page shows the abuse address of your server. It appears only when your administrator set one (`ERI_SHARE_CONTACT`).
2. Choose the address. Your mail program opens a message. The subject holds the link number.
3. Write what is wrong and send it.

The abuse address is a mailbox that your administrator runs. Optionally (`MAIL_ABUSE_AUTOREPLY`) a fixed reply says the report was
received. See [the abuse address](../operate/share-abuse.md).

- The gateway can **hold** a reported link. A held link shows a neutral notice to visitors. Nothing is deleted. The owner is told (if the server has a notify address) and can
  **release** it or **revoke** it. Today the hold comes from a request to the gateway, not from a button on the link page, and the
  apps have no **release** button yet. Ask your administrator. A button for visitors is **planned**.
- If you get a report about your link, revoke it when in doubt.

## What to remember

- Anyone holding the link **and** the password can download until the end date or until you revoke.
- A short password sent in the same message as the link protects very little.
- A link is a copy. Revoke it when the job is done.
