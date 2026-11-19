## 409. ERI Note on iOS: the account card, the token banner and a sync error you can act on (2026-11-18, branch `feat/ios-note-account`)

Row «Account» and row «Sync (error text)» of the iOS parity table (`docs/design/2026-11-16-ios-parity-note.md`, Update 2026-11-18). On iOS
the person could not sign out, switch profile or change a token that the server had stopped accepting: the notes just stopped syncing with
a raw error code. This section gives ERI Note iOS what Android already has. Nothing changes on the server; Android is unchanged.

### 409.1 Contract

- **Account card** under the settings card: who is signed in, the server, the token's first characters (never the token), the connection
  state, «Change token» (paste or QR), «Log out», the other profiles with «Switch» and «Remove». It is the shared `AccountSection` of
  `:core:onboarding` that ERI Chat, Task and Android Note already use, with the shared `AccountDialogs` at the root.
- **Token banner.** `SessionWatch` sees every authenticated answer (the HTTP client has the observer, as Chat); when the server says 401 a
  banner on top of every screen says the token is not valid and offers «Change token» (`WithTokenBanner`).
- **Logging out (`NotesLogoutHooks`, in `:core:notes`, tested).** The dialog counts the notes not sent yet (from the open session, or from the
  profile's file when it is not the open one), offers «Sync first» (only for the active profile: the sync uses its token), or «Log out and
  discard». The notes of the profile are **deleted from the phone** with it (they stay on the server): there is no «keep them on this phone»
  yet, because Android's `KeptNotes` index (server + user, so the same account adopts the file again) has no iOS counterpart; the dialog does
  not offer the choice (`canKeepLocal = false`).
- **Sync error text.** The sync row of Settings shows what the person can do instead of the raw code, from the last sync error and from
  `GET /v1/notes/status`: store not linked, shared account, notes app off, token refused (and where to change it), else «Sync error: <code>».
  Same texts as Android, now also in `:core:notes` (en and it); `NotesRemote.status()` is a new default-null method (`ApiNotesRemote` calls the API).
- Not done: «keep the notes on this phone» at logout; the Notifiche card (needs APNs).

### 409.2 Tests and what is verified

- `NotesAccountTest` (commonTest): the problem choice for every error code and server status; the logout hooks count unsent notes of an open
  and of a closed profile, do not sync a profile that is not active, never offer to keep, and delete the right profile.
- JVM `:core:notes:testDebugUnitTest`; `compileKotlinIosSimulatorArm64` for `:core:notes` and `:app-ios-note`; `:app-notes:compileDebugKotlin`.

### 409.3 Mac checklist (ERI Note)

1. Settings (gear in the list header): under the card an «Account» card shows the profile, server, token prefix and status.
2. Change the token on the server (revoke it), open the app: a banner says the token is refused; «Change token» opens the dialog; paste the
   new token; the banner goes away and the notes sync.
3. Write a note offline, Settings → Log out: the dialog says «1 note not synced yet»; «Sync first» (online) sends it and logs out; the offline
   case offers «Log out and discard»; after logout the pairing screen shows; log in again: the notes come back from the server.
4. With two profiles: «Switch» changes the notes list; «Remove» on the other one asks and deletes only its notes.
5. With a server where Notes is not linked: Settings → Sync says so, in your language.
