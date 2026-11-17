# Google calendar mirror (operator guide)

«Connect Google» lets each person link as many Google accounts as they like and
mirror chosen calendars into **their own Nextcloud**, as calendars named
«Google – <name>». It is a **one-way, read-only mirror**: Google is the source,
a Nextcloud edit in a mirrored calendar is reverted at the next reconcile, and
nothing is ever written to Google. The scope requested is
`https://www.googleapis.com/auth/calendar.readonly` (plus `openid email` to tell
accounts apart).

> Everything described here is in: linking, the sync worker and the dashboard card (Settings → Connected
> modules → Google, for every person, about their own accounts). `GOOGLE_SYNC=0` switches the worker off;
> it also stays off until Google and the connector key are configured. The «needs reconnect» push uses
> `ASSIST_INTERNAL_TOKEN` (already needed for tasks). Administrators see a «Google setup» note on the card
> with the exact redirect URI and what is still missing.

## What you need

1. A usable connector key (`CONNECTOR_KEY_FILE`, see `docs/deploy/backup-restore.md` §6).
   Without it «Connect Google» refuses: refresh tokens are never stored in clear.
2. The dashboard reachable over **https** at a public host name, set as
   `WEB_PUBLIC_URL` (bare address, no path).
3. People sign in through the OIDC port (Pocket ID or another provider). The
   LAN admin port cannot link accounts: it has no person behind it.
4. Each person who mirrors needs their own Nextcloud connection (Settings → Connected
   modules → Nextcloud). The mirror writes only to **that person's** account, never to a
   shared one, and only to calendars it created itself.

## Create the Google OAuth client (once, by the operator)

In the [Google Cloud console](https://console.cloud.google.com/) (the menu is called
«Google Auth Platform» in current versions, «APIs & Services → OAuth consent screen /
Credentials» in older ones):

1. Create or pick a project. **APIs & Services → Library → Google Calendar API → Enable.**
2. **OAuth consent screen / Branding**: app name (what people will see), support e-mail,
   user type **External**. Add the scope `…/auth/calendar.readonly` (a *sensitive* scope).
3. **Clients → Create client → Application type: Web application.**
   - **Authorized redirect URIs**: exactly `<WEB_PUBLIC_URL>/` (with the trailing slash),
     for example `https://eri.example.org/`. The administrator view
     `GET /v1/google/setup` prints the exact value your install will send.
   - Authorized JavaScript origins: not needed.
   - Copy the client id and secret. The id goes in `GOOGLE_OAUTH_CLIENT_ID`; the secret in a
     600 file (`secrets/connectors/google-client-secret`) referenced by
     `GOOGLE_OAUTH_CLIENT_SECRET_FILE`. Never in git.
4. **Audience / Publishing status**: choose **In production** (see below), not «Testing».
5. Restart mem0-api. The Google card in the dashboard now offers «Connect Google».

The person's **browser** must be able to open the redirect URI: a private network is fine
(the browser follows the redirect, Google never calls it), as long as the host name resolves
for that person (for example a VPN-only name). Google's documented rules for redirect URIs
(verified): https required (localhost exempt), no raw IP addresses, the top-level domain must
be on the public suffix list, no userinfo, no fragment, no wildcard, and an **exact** match
with the registered URI including the trailing slash. Whether a host that only resolves on a
private network is accepted is not addressed by that page (not verified here). Google's web
server doc does not mention PKCE; ERI sends an S256 `code_challenge` (and keeps the client
secret) — if Google ignored it nothing breaks, but this was not verified against a real Google.

## Testing vs in production, 100 users, token lifetime

- Google documents that an external app left in **Testing** gets refresh tokens that
  **expire after 7 days** (when it asks for more than name/e-mail/profile). Publish it
  **In production** so tokens last.
- An app **in production but unverified** shows a «Google hasn't verified this app» screen
  (people click Advanced → continue). Verification is needed only for a public product.
  We could **not confirm** from Google's documentation (a) how long refresh tokens of an
  unverified production app live, nor (b) the 100-user cap that is commonly quoted for
  unverified apps. Plan for both: the system never fails silently.
- Other documented causes of «token no longer valid»: the person revokes access in their
  Google account, six months without use, an admin restriction, or more than 100 refresh
  tokens for one account and client (the oldest dies).

## When a connection stops working (`needs reconnect`)

When Google answers `invalid_grant` the account is marked **needs reconnect**; the worker
stops using it (it never crashes), the dashboard card shows «Reconnect», brain-assist's
integrations list reports it, and the person gets **one** notification. Reconnecting keeps
the chosen calendars and the mirrored calendars. Mirrored events stay in Nextcloud meanwhile.

## Migrating the old manual `vdirsyncer` mirror

1. Each person signs in and links the Google account in the dashboard (Settings → Connected
   modules → Google). The primary calendar is selected by default.
2. The new mirror creates its **own** calendar, «Google – <name>». The old `vdirsyncer`
   calendar stays untouched, so both exist in parallel: compare, then
3. stop the old container (`gcal-sync-<person>`), and delete the old calendar in Nextcloud
   when satisfied. Remove the old OAuth client's Desktop credentials in Google Cloud if no
   longer used.

## Which Nextcloud account the mirror writes to

Only the person's **own** connection. The mirror refuses (`nextcloud.shared_account`, shown on the card)
when the connection is flagged `shared_account`, when the person is listed in `NC_SHARED_ACCOUNTS`, or
when it resolves to the install's environment account (`NEXTCLOUD_*`) and that person is not
`CALDAV_OWNER`: the ingest files that account's calendar under the shared scope, so mirrored events
would become visible to the whole household. The environment account is used only for `CALDAV_OWNER`
itself, and only when `CALDAV_OWNER` is a person, not the shared scope.

## Not verified against real systems

A real Google account and a real Nextcloud were not available while this was written. Known open points:
Nextcloud's calendar **trashbin** may block `MKCALENDAR` on a slug whose calendar the person deleted (the
card would show `dav.mkcalendar`; empty the trashbin to recover); Sabre's behaviour on the generated
`RECURRENCE-ID` / `EXDATE` output was modelled, not observed; Google's default reminders are not copied.

## Privacy and security notes

- Per person: nobody, not even an administrator, can list, link or disconnect another
  person's Google accounts; the account e-mail is shown to its owner only.
- Refresh tokens and e-mails are AES-256-GCM sealed in `brain_google_accounts.secrets`
  bound to (person, account, field); `python -m brain_core.connector_crypto rotate` covers
  them. They are never returned by any API, logged, or put in a URL; disconnecting revokes
  the grant at Google with a POST body.
- Calendar events are copied to the database table `brain_google_events` (needed to rebuild
  recurring series) and to Nextcloud. Disconnect with «remove mirrored calendars» deletes the
  Nextcloud calendars the mirror created; its rows are removed with them.
