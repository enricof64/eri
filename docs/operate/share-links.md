[Index](README.md)

# Share links: public download links on your own Pingvin Share X

ERI can turn files into a public download link on **your** [Pingvin Share X](https://github.com/smp46/pingvin-share-x) (tested with v2.1.1). It always shows
a preview first (the files with their sizes and where they come from, the expiry, a password, a download limit) and creates the link only after the
person says yes. Contract: [SPEC §861](../brain-assist/spec/0861-share-links-pingvin.md).

## What the host sets up

1. **A service account in Pingvin.** In Pingvin's admin area create a user (for example `eri_service`; usernames take letters, digits, `_` and `.`).
   It must be **a normal user, not an administrator** (administrators skip Pingvin's maximum-expiry rule), **without two-factor** (ERI cannot answer
   a TOTP prompt and refuses such an account), activated, with sharing allowed. Give it a long random password.
2. **The password in a file**, mounted into `brain-assist` (a Docker or Compose secret): `PINGVIN_PASSWORD_FILE=/run/secrets/pingvin_password`.
   Never put the password in a variable, in git or in a log.
3. **Environment of `brain-assist`** (names only here; values stay on the host):

| Variable | Meaning |
|---|---|
| `PINGVIN_URL` | internal URL ERI calls (the container name and port); empty = the tools are not offered |
| `PINGVIN_PUBLIC_URL` | public base of the links people receive; defaults to `PINGVIN_URL` |
| `PINGVIN_USER` | the service account's username |
| `PINGVIN_PASSWORD_FILE` | the file holding its password (`PINGVIN_PASSWORD` works too, but a file is better) |
| `SHARE_OWNERS` | ERI user ids that may create links; default the installation's owner only |
| `SHARE_MAX_EXPIRY_DAYS` | longest life of a link, default 30; there are no permanent links |
| `SHARE_MAX_FILE_MB`, `SHARE_MAX_TOTAL_MB`, `SHARE_MAX_FILES` | limits per file, per link, per link (defaults 100, 300, 20) |
| `SHARE_LINKS_STORE` | the ownership ledger, default `/data/share_links.sqlite` |

4. **The attachment gate** (`ATTACH_GATE_URL`, `ATTACH_GATE_TOKEN`, profile `attachments`) must be up: every file is scanned before it leaves, and
   without the gate ERI offers nothing. Restart `brain-assist`.
5. Pingvin's own settings still apply: its maximum share size, storage quota and maximum expiry. Keep them at least as strict as ERI's.

## Security notes

- A link is public. Cloudflare and Caddy in front of Pingvin only carry it; the secret is the share id (16 random characters, ~96 bits) and the optional
  password. Anyone holding the link can download until it expires or is revoked. Tell people to send a password by a different channel than the link.
- Links expire: 7 days by default, 30 at most. `share_revoke` ends one early; Pingvin deletes the expired ones and their files.
- **Who:** only the people in `SHARE_OWNERS`, only in their own private conversation. Not the secretary, not a couple group, not a `family` or channel token.
  Files are the caller's own: their file provider (today their Nextcloud account), the files attached to the conversation, Paperless documents the Brain lets them read. A file
  tagged `nobrain` in Nextcloud is never shared.
- **One account, many people:** Pingvin sees only `eri_service`. Who created what is the ledger in `/data/share_links.sqlite`; people list and revoke only
  their own. Do not hand out the service account's password; links made by hand in Pingvin's UI under that account are not in the ledger and ERI cannot revoke them.
- All or nothing: if any approved file is missing, changed since the preview or blocked by the scan, nothing is shared.

## The card, passwords and «as me» (SPEC §863)

- **Files card.** The web chat shows each staged file with a preview and a tick box; untick what should not leave. Tap a thumbnail to read the file in the
  chat. HEIC photos and PDF first pages preview through Nextcloud's or Paperless' own renderer; a chat attachment of those types shows an icon only.
- **Password.** ERI asks whether you want one. If yes you type it on a secure card (needs `SECRET_CARD=1`); ERI never sees it, and it is not stored
  anywhere: it goes from the card to Pingvin when the link is made. After you approve, the link and the password appear on a card with copy buttons, once.
- **As ERI or as me.** By default links are made by ERI's service account. If you add your own account (Settings → Connected modules → Pingvin Share: URL,
  username, password; the password is stored sealed like every other connector secret and only your own conversation can use it) you can ask for a link
  «as me»: it then appears under your account in Pingvin. Administrator accounts work; ERI still enforces `SHARE_MAX_EXPIRY_DAYS`, never makes a permanent
  link and refuses accounts with two-factor. To let another person (for example a partner) create links, add their ERI id to `SHARE_OWNERS` and have them
  link their own Pingvin account the same way.
- **Apps.** The Android and iOS chat apps do not draw these cards yet: there ERI describes the files in words and asks for a plain «yes», and a generated
  password is shown in the answer.

## Choosing the provider: `SHARE_PROVIDER`

The same tools (`share_stage`, `share_create`, `share_list`, `share_revoke`) can make their links in two places. `SHARE_PROVIDER` picks one:

| Value | Links are made by | Needs |
|---|---|---|
| `external` (default, also when unset or mistyped) | the external share service described above | everything above, unchanged |
| `eri` | ERI Share: the Files server's `POST /v1/share-links`, served to the public by the `eri-share` gateway ([`share-gateway.md`](share-gateway.md)) | `SHARE_FILES_URL` (the Files server's internal address; `MAIL_FILING_FILES_URL` is used when it is empty) and `ERI_FILES_PUBLIC_LINKS=1` on the Files server |

With `eri`:

- **As the person.** Every call carries a short-lived Files session of the person who asked (the one the apps use), never a service
  credential: the Files server decides who owns the link, who may publish from a space (the owner of the space) and who may revoke.
  Listing shows only the person's own active links.
  The Files server must therefore verify brain-assist's sessions: `ERI_FILES_SESSION_JWKS_URL` points at brain-assist's
  `/v1/broker/jwks` (the same setting the apps need); without it every call answers 401 and the tool says the session was refused.
- **What can be shared:** items already in ERI Files (a file or a folder of one space), named `files=["<space>/<path>"]`. A file attached to
  the chat, or kept in Nextcloud or Paperless, is not copied into Files by this tool: save it to Files first. One link holds one space.
- **No bytes pass through the assistant.** The Files server takes the snapshot and scans every file with the attachment gate; if a file
  cannot be scanned the link is not created, and the assistant says so in a fixed sentence (no file name from the server is repeated).
  The scan is on unless the Files server has `ERI_FILES_SHARE_SCAN=0`; then the answer says the link is not scanned.
- **Always a password, at least 12 characters** (generated unless the person types one on the card), and a life of 1 to 90 days
  (7 by default). `SHARE_MAX_EXPIRY_DAYS`, `SHARE_MAX_FILE_MB`, `SHARE_MAX_TOTAL_MB` and `SHARE_MAX_FILES` belong to the external provider
  only: with `eri` the limits are the Files server's own, off unless set (`ERI_FILES_SHARE_*` in the gateway page).
- **Approval is the same.** A preview card first, the link only after the person says yes in a later turn; revoking is two steps too.
- **No «as me» account:** every link is the person's own, made by ERI Share.
- The local ledger (`SHARE_LINKS_STORE`) is not used: the Files index is the record.

Switching providers does not move links. The ones made by the external service stay there until they expire or are revoked in that service
(with `external` selected again `share_list` shows them); the cutover steps are in section 6 of the gateway page.

## Check it works

Ask ERI to share a small file from Nextcloud for one day with a password. You should see the preview card, then the link and the password after you
approve; open the link in a private window, enter the password, download; then ask ERI to revoke it and reload the link (it must answer not found).

## Sharing a chat artifact or a Brain document (ERI Share)

With `SHARE_PROVIDER=eri` an artifact of ERI Chat (a document, code, a page) can be shared with a link from the artifact's toolbar («Condividi con link»)
or by asking the assistant. It is first **saved into the person's own ERI Files** (folder `Condivisi dalla chat` of their personal space, created when
missing, never overwriting: `name (2).ext`; set another with `SHARE_SOURCE_FOLDER`), then shared from there: expiry 1 to 90 days (default 7), a password
(generated and shown once, or chosen, 12+ characters) and an optional download limit. A Markdown document also gets a PDF when the converter is set up
(`CONVERT_URL`); without it the link carries the Markdown only. Needs `ERI_FILES_PUBLIC_LINKS=1` on the Files server, the person in `SHARE_OWNERS` and
the share gateway; when any is missing the action is hidden and the app points here. Links of one artifact can be listed and revoked from the same sheet.
`SHARE_SOURCE_MAX_MB` (default 50) caps one file, `SHARE_SOURCES_STORE` is the ledger of copies and links (no passwords). Design for other sources:
[`../dev/share-sources.md`](../dev/share-sources.md).

### Other things a person can share (all off by default)

Each switch below (`1`, `true`, `yes` or `on`) lets the assistant offer that kind of item for a link, always after a preview and the person's approval.
Everything is copied into the person's own ERI Files first and shared like any other file.

| Variable | Shares |
|---|---|
| `SHARE_PRODUCER_FINANCE` | a report of the person's own finance views (net worth, allocation...), at most 14 days |
| `SHARE_PRODUCER_BRAIN` | a dossier of up to 20 Second Brain documents the person may read |
| `SHARE_SOURCE_MAIL` | one attachment of a message in the person's own mailbox; needs the attachment gate, and is scanned before it is copied |
| `SHARE_SOURCE_PAPERLESS` | the original file of a Paperless document the person may read |
| `SHARE_SOURCE_PHOTOS` | one photo of the person's own photo library |

