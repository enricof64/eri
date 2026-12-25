# ERI Share: send a file to someone outside ERI

ERI Share turns a file or a folder from [ERI Files](eri-files.md) into a link you can send to a person who has no account. The
link always has a password and an end date, and you can see who opened it and stop it whenever you like. It is an optional
feature: your administrator turns it on (see the [operator page](../operate/eri-share.md)). If you do not see "Share with a
link", ask them.

## Make a link

1. In ERI Files (web or Android) pick a file or a folder and choose **Share with a link**. In ERI Chat you can also ask the
   assistant, or use **Share with a link** in the toolbar of a document it wrote.
2. Choose how long it should last. The default is **7 days**. The longest is **90 days**, and your administrator may set a lower
   ceiling; the screen only offers what your server allows.
3. A **password** is always set. ERI makes a long one for you and shows it once, or you can type your own (at least 12
   characters). Send the password by a different channel than the link, for example the link by e-mail and the password by
   message.
4. Optionally limit the number of downloads and add a short note for the person.

A link gives a **snapshot**: a copy of the files as they were at that moment. Changing the file afterwards does not change what
the link shows, and the link cannot reach anything else in your space. A folder is offered as a single ZIP download too.

Things you can share from chat: a document, code or page the assistant made, or a document from your Brain. ERI first saves a
copy in your own Files (folder "Condivisi dalla chat", never replacing a file) and shares that.

## What is checked

- **Virus scan.** Every file is scanned before the link exists. If the scanner is unavailable the link is not created, and ERI
  tells you so. If a file is too big for the scanner, the link may still be made, and that file is marked **not scanned** on the
  page and in your list, so tell the person. If the scanner refuses a file, the link is not made and the file is named.
- **Limits.** Depending on your server there may be a size limit per link, a number of active links, a total space and a limit on
  links per hour. If you hit one, the answer says which. Your administrator can give one person different limits.
- **Free space.** A link is refused when it would leave the disk nearly full.

## Your links

The list shows each link with its state (active, expired, revoked), its end date, how many times it was opened and whether
anyone typed a wrong password. You can:

- **Extend** it (never beyond the ceiling counted from the day you made it; for longer, make a new link).
- **Change the password** (this ends sessions that are already open).
- **Revoke** it. It stops on the next request, and the snapshot is deleted.
- Open the **access report**: when it was first and last opened, downloads, failed attempts. The network address of a visitor
  is shortened, and nothing identifies the person.

When a link ends, its copy is removed. Anyone who manages the space a link came from can also list and revoke it.

## If someone reports a link

Every link page has a small "Report this link" and a page with the abuse contact of your server. A report **puts the link on
hold at once**: visitors see a neutral notice, nothing is deleted, and you are notified (never with the link itself). You then
either **release** it, if the report was wrong, or **revoke** it. A hold is cheap on purpose: it costs you one tap. A newer
report holds the link again.

## What to remember

- Anyone holding the link **and** the password can download until the end date or until you revoke.
- Wrong guesses are slowed down, but a short password sent in the same message as the link protects little.
