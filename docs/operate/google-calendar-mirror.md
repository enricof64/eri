# Google calendar mirror (operator guide)

«Connect Google» lets each person link as many Google accounts as they like and
mirror chosen calendars into **their own Nextcloud**, as calendars named
«Google – <name>». **By default it is a one-way, read-only mirror**: Google is the source,
a Nextcloud edit in a mirrored calendar is reverted at the next reconcile, and
nothing is written to Google. The scope requested is
`https://www.googleapis.com/auth/calendar.readonly` (plus `openid email` to tell
accounts apart). Since the second version each person can additionally **allow changes
from ERI** and set a calendar to **Two-way**: see «Two-way sync» below (SPEC §317).

> The same connection can also let ERI read the person's Gmail, read only: see [google-gmail.md](google-gmail.md) (one more
> API to enable and one more scope on the consent screen).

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
   user type **External**. Add the scope `…/auth/calendar.readonly` (a *sensitive* scope) and, for two-way sync, the
   scope `https://www.googleapis.com/auth/calendar` (also sensitive; see «Two-way sync»).
3. **Clients → Create client → Application type: Web application.**
   - **Authorized redirect URIs**: exactly `<WEB_PUBLIC_URL>/` (with the trailing slash),
     for example `https://eri.example.org/`. The administrator view
     `GET /v1/google/setup` prints the exact value your install will send.
   - Authorized JavaScript origins: not needed.
   - Copy the client id and secret. The id goes in `GOOGLE_OAUTH_CLIENT_ID`; the secret in a
     600 file (`secrets/connectors/google-client-secret`) referenced by
     `GOOGLE_OAUTH_CLIENT_SECRET_FILE`. Never in git.
4. **Audience / Publishing status**: choose **In production** (see below), not «Testing».
5. Restart eri-brain-api. The Google card in the dashboard now offers «Connect Google».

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
  unverified apps. Plan for both: the system never fails silently. The Gmail read-only feature (a *restricted* scope)
  adds the verification and security-assessment requirement for public distribution: see [google-gmail.md](google-gmail.md).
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

   The lead-only container `gcal-sync-<person>` (vdirsyncer, read-only) is **not** touched by
   anything in this guide: it keeps running until you stop it yourself. Do not point a two-way
   pair at the calendar it fills; two-way pairs always use their own `Google – <name>` calendar.

## Which Nextcloud account the mirror writes to

Only the person's **own** connection. The mirror refuses (`nextcloud.shared_account`, shown on the card)
when the connection is flagged `shared_account`, when the person is listed in `NC_SHARED_ACCOUNTS`, or
when it resolves to the install's environment account (`NEXTCLOUD_*`) and that person is not
`CALDAV_OWNER`: the ingest files that account's calendar under the shared scope, so mirrored events
would become visible to the whole household. The environment account is used only for `CALDAV_OWNER`
itself, and only when `CALDAV_OWNER` is a person, not the shared scope.

## Two-way sync (second version, SPEC §317)

Opt-in twice: the account **allows changes** (a second Google consent) and the calendar is set to **Two-way**.
Nothing changes for anyone who does neither.

### What to add to the OAuth consent screen (once, by the operator)

Add the scope **`https://www.googleapis.com/auth/calendar`** next to `…/calendar.readonly` (Google Auth Platform → Data
Access → Add or remove scopes; it is a *sensitive* scope, like the read-only one, and needs the same «In production»
publishing status). No new client and no new redirect URI. Google's consent screen for a person who clicks **Allow changes
from ERI** shows ERI asking to *see, edit, share and permanently delete all the calendars you can access*: that is Google's
fixed wording for this scope, and ERI only writes to the calendars the person sets to Two-way. Without the scope on the consent
screen Google refuses the request and the account simply stays read-only.

### What the person does and sees

1. Settings → Connected modules → Google → the account → **Allow changes from ERI** (Google's permission screen opens;
   tick every box). The account keeps working read-only until this succeeds; if a box is left unticked nothing changes.
2. Per calendar: the **Sync** select, **Read-only** or **Two-way** (read-only Google calendars cannot be chosen).
3. Two-way always starts as a **preview**: «Would change in Google: create 3, update 2, delete 0» (and the same for Nextcloud).
   Nothing is written until **Apply** is pressed. A later sync that would delete more than 10 events or 20 % of the calendar
   (or everything at once) is held as «Waiting for your review» with a notification, and runs only on **Apply anyway**.
4. Events the person cannot edit in Google (invitations, other organisers, read-only calendars) stay read-only: a change made
   in Nextcloud on them is undone, and counted as «not yours to edit».
5. New events in the paired calendar, including the ones ERI Agenda creates through CalDAV when the calendar is named
   (`calendar: "Google – <name>"`), are created in Google. Events created in other Nextcloud calendars are not synced.
   Attendees and organisers stay text: nothing is invited, and Nextcloud never sends a message.

### Switches and roll back

| What | Effect |
|---|---|
| `GOOGLE_WRITE=0` (environment of eri-brain-api, restart) | nothing is written to Google anywhere; consent and the mode switch are refused; edits wait as «pending» |
| **Stop allowing changes** (card) | that account stops writing at once; its two-way pairs go back behind a dry run. Google keeps the broader permission until the person removes it in their Google account (myaccount.google.com → Security → third-party access) or reconnects |
| the calendar's **Read-only** | that pair stops writing; nothing is deleted; Nextcloud-only events stay |
| migration 0017 rollback (`packages/brain_core/db/rollback/0017_google_twoway.sql`) | forgets the identity map and the pair state; every pair is a plain one-way mirror again. Nothing already written to Google or Nextcloud is touched. Run it with `GOOGLE_WRITE=0` set and eri-brain-api stopped |

A pair that was two-way is never handed back to the one-way engine by the app (that engine deletes objects it did not write);
after a manual rollback, switch the old pairs' Nextcloud calendars off or empty them first.

### Migrating from the manual vdirsyncer mirror

Connect the account in ERI, tick the same calendar, leave it **Read-only** first and compare it with the old calendar for a few
days. Then, if you want two-way, switch the calendar to Two-way and read the preview: switching a populated mirror must show
`update 0 / create 0 / delete 0` for Google (Nextcloud may be rewritten once to the new format). Stopping the old container is a
separate manual step; this guide does not do it.

## Not verified against real systems

A real Google account and a real Nextcloud were not available while this was written (nor for the two-way version: see SPEC §317.7
for exactly what the fakes cannot prove). Known open points:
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
