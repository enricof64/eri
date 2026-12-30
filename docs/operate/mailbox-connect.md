[Index](README.md)

# Connecting a mailbox (Gmail first)

Each person connects **their own** mailboxes in *Settings → Connections → Mail*.
ERI reads and sorts that mail for them; it never sends from a personal mailbox
on its own: it prepares the e-mail card and the person presses Send.

## For the person: Gmail, step by step

> **Quicker, if your install has «Connect with Google»:** *Settings → Connections → Mail → Connect with Google* lets ERI read your
> Gmail (read only) with no app password, on the Google account you already linked for the calendar. See
> [google-gmail.md](google-gmail.md). The app password below is the alternative, and the only way to *send* from Gmail. Linking the same Gmail both ways is fine: ERI shows ONE mailbox (read through Google, attachments included) and uses the app password only to send.

1. Turn on **2-Step Verification** on your Google account (without it Google does
   not offer app passwords).
2. Open <https://myaccount.google.com/apppasswords>, name the password ("ERI"),
   create it: 16 letters. Copy it (Google shows it once; spaces do not matter).
3. In ERI: *Add mailbox* → Gmail → paste your address and the app password →
   **Test connection** → give the mailbox a name → done.

Never use your normal Google password. Google's page may be missing if your
account uses security keys only for 2-Step Verification, is a work/school
account managed by an administrator, or has Advanced Protection. Changing your
Google password revokes every app password.

Same flow for iCloud (app-specific password at account.apple.com), Yahoo
(app password on the account-security page), Fastmail (Settings → Privacy &
Security → app passwords; not on Basic plans) and *Other* (type the IMAP and
SMTP server yourself; TLS only).

## What the card stores and shows

- Per person and per mailbox, one row `email:<id>` in `brain_user_services`
  (the existing connector storage; no separate table, no migration): address,
  provider, server settings, and the app password **sealed with the connector
  key** (`CONNECTOR_KEY_FILE`, AES-256-GCM bound to person + row + field).
- The password is never returned by any API (the list shows `…`), never logged,
  never in prompts, tool results or chat history. Editing a mailbox means
  re-entering the password.
- The address is shown to its owner only; an administrator opening the profile
  sees only the name, provider, last-test result and a redacted address, never a server, login or
  secret.
- **Only the owner connects, edits or tests a mailbox**, from her own signed-in session. An
  administrator acting on someone else, or an MCP token, that tries gets `403 mail.owner_only` («each
  person connects their own mailboxes: ask them to open Settings → Connections → Mail») and
  nothing is stored. To help someone, sit with her in *her* session. The one thing an
  administrator keeps is **removing** a member's mailbox (revoking access): it deletes the stored
  secret, is recorded in the audit log (`instance.delete`) and shows in the person's own activity
  log. She should also revoke the app password at the provider.
- The test result (time, ok/failed, a short code) is stored beside the row.

## How to revoke

Remove the mailbox in ERI (it deletes the stored secret) **and** delete the app
password at the provider (Google: the same app-passwords page, Remove; Yahoo:
changing the main password does not revoke it, delete it explicitly).

## What the test does (and does not)

IMAP login plus the capability list, SMTP login, logout. It does not open a
folder, read a message or send one. TLS is mandatory and verified (993/465
implicit, 143/587 with required STARTTLS); a server without STARTTLS is refused,
never used in clear. The host is resolved once and refused unless every address
is public (loopback, link-local/metadata, private ranges refused); the
connection goes to that IP. Operators with a mail server on a private network
list it in `MAIL_ALLOW_PRIVATE_CIDRS` (comma separated CIDRs; loopback and
link-local stay refused). Extra ports: `MAIL_EXTRA_IMAP_PORTS` /
`MAIL_EXTRA_SMTP_PORTS`. At most 8 tests per person per 10 minutes (per
process).

## Operator notes

- No migration is needed: this feature uses the existing `brain_user_services`
  rows and the connector crypto (`python -m brain_core.connector_crypto status`
  includes them). Make sure a connector key is deployed, otherwise secrets are
  stored in clear exactly like every other connector.
- The install's own mailboxes (the himalaya `config.toml`: the assistant's mailbox
  and the legacy owner's) are **not** migrated. Proposal: for each legacy
  mailbox the owner adds it through the card with the same short name (a card
  mailbox wins over a legacy one with the same name), then removes it from
  `config.toml`; keep the assistant's own mailbox (`MAIL_AUTOREPLY_ACCOUNT`)
  there.
- Adding a provider is one entry in `packages/brain_core/mail_providers.py`
  (hosts, TLS, steps in it/en, deep link, failure hints) and its test.

## Assistant mailbox auto-reply: safety knobs

The `mail-autoreply` job (off unless `MAIL_AUTOREPLY_MODE=live`; any other value, `off` included,
means dry run) never gives the model tools or Brain data. Beyond that, in code:

- **Fail-closed sender check**: the mail needs the `Authentication-Results` of your own MX with a
  positive `dkim=pass` or `spf=pass` aligned with the From domain, and no DMARC failure. A missing header
  is a rejection. `MAIL_AUTOREPLY_REQUIRE_AUTH=0` relaxes this to "reject explicit failures only";
  `MAIL_AUTOREPLY_AUTHSERV_ID` pins the header to your MX's authserv-id.
  With the id pinned the header is also read only when it is the topmost one, written right after the
  topmost `Received:` line of your own server (one trace block, no other `Received:` between them), nothing
  above that `Received:` is an Authentication-Results line, and that `Received:` is not an authenticated
  submission (ESMTPSA, `authenticated`); a message with no `Received:` at all is rejected. **Also
  configure the receiving server to remove any sender-supplied `Authentication-Results` header, on
  every listener**: the code check is the second lock, not the first (a sender-written header carrying
  your id directly below your own `Received:` block cannot be told from yours if yours is missing).
  Verify once with a test message that carries an extra `Authentication-Results` line.
  **`MAIL_AUTOREPLY_AUTHSERV_ID` is required while `MAIL_AUTOREPLY_REQUIRE_AUTH` is on** (the default): without our authserv-id nothing proves who
  wrote the header, so no pass is believed and every stranger is dropped as unauthenticated. The header is read by its RFC 8601 grammar
  (authserv-id, `method=result`, `ptype.property`); a `dkim=pass`/`spf=pass` with no `header.d` / `smtp.mailfrom` domain does not count, and text
  inside comments or property values is never a result. For the **owner and partner levels** set `MAIL_AUTOREPLY_MX_HOSTS` to the host name your
  MX writes after `by` in the `Received:` line it adds (comma separated for several): the topmost `Received:` must name it, so a stamp that sits
  below a relay hop you do not control, or on mail that reached you with no stamp of yours, never grants those levels. The address the
  `Received:` line says the message connected from must also lie outside your own networks (loopback, private, link-local, ULA, CGNAT): a host
  on your network can write a stamp of its own. If your edge (a reverse proxy, a port forward) makes outside mail look private, list its address or
  range in `MAIL_AUTOREPLY_TRUSTED_RELAYS`. Unset `MAIL_AUTOREPLY_MX_HOSTS` means they are never granted: owner mail and the document intake wait
  (deferred, shown in the intake health) until it is set, so **set it on deploy**. Per-sender caps count the mailbox with `+tag` and case dropped, the thread cooldown is keyed on sender plus subject (not on the
  `References` header), and the state files are written with mode 0600.
- Limits: `MAIL_AUTOREPLY_MAX_PER_HOUR` (10), `MAX_PER_DAY` (20), `SENDER_PER_DAY` (3), `MAX_PER_RUN` (5),
  one reply per thread per 24 h. The state file is shared by all of them and written atomically.
- `MAIL_AUTOREPLY_ALLOW` (only these) and `MAIL_AUTOREPLY_DENY` (never these, wins): comma-separated
  addresses or domains, subdomains included.
- The reply goes only to the From address; a Reply-To is never followed.
- Every discarded mail is recorded (reason, sender domain, time; no subject or body) and the owner gets
  one daily summary notification. Sender-controlled text in notifications is stripped of control characters
  and URLs.

Several addresses with their own purposes (repository support, collaboration, a documents inbox) are configured as
[mail profiles](mail-profiles.md).

## Outlook.com / Microsoft 365: what is needed later

Declared in the catalog (`microsoft`, `auth: ["oauth2"]`, `available: false`),
not built. Microsoft no longer accepts passwords or app passwords for IMAP/SMTP
on these accounts, so it needs OAuth. To build it (all of this still has to be
verified against Microsoft's current documentation before coding):

1. An **Entra ID app registration** (multi-tenant + personal accounts), a redirect
   URI on the dashboard host, a client secret or certificate kept in the
   secrets store.
2. Scopes for protocol access (delegated `IMAP.AccessAsUser.All`,
   `SMTP.Send`, `offline_access` on the Outlook resource) **or** Microsoft Graph
   (`Mail.ReadWrite`, `Mail.Send`) which would replace IMAP/SMTP by a different
   client. Decide which: the protocol route keeps himalaya unchanged; Graph
   needs a new mail backend.
3. **XOAUTH2** for IMAP/SMTP: the client authenticates with an access token
   (`user=<address>^Aauth=Bearer <token>^A^A`), tokens last about an hour, so
   `mail_auth.Credential.refresh()` must exchange the stored refresh token for a
   new access token before each use. himalaya has an OAuth 2.0 auth mode with a
   command-based token; whether its current version can call a refresh hook
   (instead of a static secret) must be checked.
4. Reuse the Google-connect model (SPEC §310): a start/callback pair of routes,
   the refresh token sealed with connector crypto, per-person rows, features
   chosen per person and account, revocation on disconnect.
5. Flip `available` to true, add `oauth2` to the implemented methods in
   `mail_auth.py` and a test with a fake token endpoint.
