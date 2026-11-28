## 721. ERI Messaggi: link Instagram from the app (2026-11-28, branch `feat/msg-instagram-login`)

The app side of SPEC §719 (server proxy of the bridge provisioning API): a guided login, the state of each linked
account, unlink, and a banner when the link has expired. Google Messages keeps its own status and re-link (§352/§363).

### 721.1 Contract

- The app asks `GET /v1/messaging/bridges` (on start, on every resume, after a login or unlink). Only bridges
  that offer a login method the app knows (`cookies`, `password`, `android`) and are not `gmessages` are managed here;
  an install without the Instagram bridge gets an empty list and the app shows nothing new.
- **Settings › «Account collegati»** (only with an ERI profile linked): one row per bridge with the state (`connected`,
  `expired`, `not_linked`, `unknown`), the account's name when the bridge knows it (the Instagram handle; no
  credential ever), and one action: «Collega» / «Ricollega» (when not connected), «Scollega» (when linked, after a
  confirmation). Unlinking calls `POST .../logout {confirm:true}`: the bridge stops syncing, the Instagram account is
  untouched.
- **Banner** under the chat-list header, non-dismissable, only for a confirmed `expired` link (same rule as §363): «Il collegamento a
  Instagram è scaduto: i messaggi non arrivano» + «Ricollega».
- **Guided login** (one overlay, same mechanism as the Google re-link):
  1. Two plain lines before anything else: not an official connection, Meta may ask to verify the account and, rarely, limit it;
     use an account you can afford to unlock.
  2. Method: **the site's own sign-in in a WebView** (default; `cookies` flow) or **username and password** (`password`,
     else `android`). The WebView starts with an empty, isolated cookie jar (emptied before, right after reading and on
     leaving), uses the user agent the bridge names when it names one, reads the cookies only once every required name
     is present (names from the server's step; `sessionid`, `ds_user_id`, `csrftoken` when it names none), sends them once
     and clears the jar. A paste-the-cookies fallback (Cookie header, cURL or JSON from a computer) goes through the same call.
  3. Username/password and any further step (the 2FA code) are one generic form built from the fields the server
     declares; a refused value (`login.rejected`) returns to the same form with a message (the flow is still alive).
     A `wait` step (approval in the Instagram app, a checkpoint) shows the bridge's own instruction (and an emoji or code
     when it gives one) and long-polls until done.
  4. Leaving the screen abandons the pending login on the bridge (`login/cancel`).
- Credentials: kept in memory of the form only (`remember`, not `rememberSaveable`: never written to saved state), sent once, not
  stored, not logged, never in an exception. The server never echoes them (§719).
- Strings in English and Italian (`composeResources`). iOS: the screens are Android-only like the Google re-link;
  the model and API additions are common code and compile for iOS.
- Not done on purpose: login for Google Messages through this generic flow (kept as it is); a checkpoint that needs a
  captcha or a web page the bridge cannot hand over (the person must clear it on instagram.com, then link again).

### 721.2 Tests and what is verified

- `BridgeLoginTest` (JVM): decoding of the server shapes, step to screen mapping (input, 2FA, cookies, wait, done), cookie gate (whole names),
  problem codes, banner rule, which bridges are managed, methods offered.
- NOT verified: a real Instagram login (field ids, texts, checkpoint behaviour come from the bridge's documented schema), the WebView
  on a device (does Instagram accept a WebView sign-in from this phone? the paste fallback exists for when it does not).
