## 764. Desktop apps: the session in the Keychain / Credential Manager (2026-11-29, branch `feat/desktop-keychain`)

Until now the only copy of the sign-in (§208) was the cookie jar of the web view, a folder in the app's data directory that a cleanup tool, a profile corruption or a
reinstall wipes. `src-tauri/src/session_store.rs` keeps a **backup copy** in the system's credential store (`keyring` 3.6: macOS Keychain, Windows Credential Manager; other
systems have no store and nothing changes). The web view stays the live session (the pages run on its cookies).

- **After a sign-in** the cookies are copied to the store (service = the app's bundle identifier, so each of the apps has its own; key = `session:<server origin>`).
- **At every start** (800 ms after launch, before the sign-in check of §208 decides the session is gone): if the web view has a session the copy is refreshed. This is also the
  **migration**: an existing install with a live session gets its copy at the next launch, nobody signs in again.
- If the web view has **no** session and the store has one for this server that is still valid (≥ 2 min left; names and values re-validated with the same rules as a claim), it is put back in
  the web view and the windows reload: no new login.
- «Sign out» deletes the copy. A different server address never restores another server's session.
- Windows credentials hold about 2.5 KB, so the snapshot is split in 900-byte chunks with a count entry; a torn write reads as «nothing».
- The store is only a backup: any refusal (no keychain, access denied, locked) is logged without values and the app behaves exactly as before.
- Not moved: the device grant of computer use (§673) stays in `device.json` (0600, per server); the store would mean a prompt on every reconnect attempt.

### 764.1 Ad-hoc signed builds and the Keychain prompt

macOS ties a Keychain item to the code identity that created it. An **ad-hoc signed** app changes identity at every build, so after an update the system may ask «ERI Chat wants to use your
confidential information» once (the person can press Always Allow); a **Developer ID signed** build (§762) keeps the identity and the item stays readable. The prompt only blocks the background thread of
this module, never the UI; and if it is denied the app simply keeps working on the web view.

### 764.2 Tests and what is verified

Verified 2026-11-29 on the Mac M3: `cargo test` 101 tests green, with an in-memory vault (chunking with multi-byte text, shrinking value leaves no old chunks, torn/odd blobs, what is restorable (expiry, other server,
foreign cookie names, dirty values), the Save/Restore/Nothing decision, JSON). **Not verified:** the real Keychain: the one test that talks to it (`cargo test -- --ignored system_vault`) was run over
ssh and the system answered «User interaction is not allowed» (the login keychain is not reachable from a non-GUI session), which also shows the refusal path returns an error instead of hanging;
Credential Manager; a restore into a real WKWebView/WebView2 (`set_cookie`) and the reload; the prompt after an ad-hoc update; Windows build.
