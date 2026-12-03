## 833. Web Messages over the Matrix homeserver (2026-12-03, branch `web-messages`)

Owner decision: the web Messages tab talks DIRECTLY to the Matrix homeserver, exactly like the ERI Messaggi phone app
(`core/messaggi` `MatrixApi`), instead of through new brain-assist routes. Extends 440 (web SMS reply) and 360.7 (SMS copy).

### 833.1 Contract

- **Off by default.** `MATRIX_HOMESERVER_ORIGIN` (dashboard env, one `https://host[:port]`, no path, no wildcard; `gen-config.sh`
  drops anything else) feeds `config.js` (`matrixHomeserver`) and the page CSP `connect-src 'self' <origin>`. Unset: the tab
  is the SMS-copy view of 360.7/440 with a note, and the CSP is unchanged. `img-src`/`media-src` need nothing new: media is
  fetched with `fetch` and shown from `blob:` URLs.
- **Login = the phone app's.** `POST /_matrix/client/v3/login` with `m.login.password`, device name «ERI Messaggi (web)». The
  mobile app has no ERI endpoint that hands out credentials and no OIDC/SSO flow: the person types the account they already use
  there. So the web asks for username and password too (same account; reader grants or admins never get someone else's rooms
  because the browser only holds the token of whoever typed it). The tab refuses to show Matrix while the dashboard is impersonating.
- **Token policy.** Access token in `sessionStorage` of the tab (dies with the tab), never `localStorage`/cookie, never logged; the
  password is never stored; sign-out calls `/logout` (device removed) and clears the tab. Message text lives only in memory;
  object URLs are revoked on sign-out. No service worker caches any of it.
- **Client** (`js/matrix/client.js`, ~200 lines of `fetch`, no SDK: matrix-js-sdk is ~1 MB+ with a crypto stack we do not use and
  the dashboard has no build step): sync with the phone app's `lazy_load_members` filter, `/messages` pagination, `send`
  (`m.relates_to.m.in_reply_to` for quotes), `redact`, `receipt/m.read`, authenticated media `v1/media/download|thumbnail`
  (legacy route only when the server answers 404/400/405, never after 401/403), `upload` over XHR (progress) with the `m.upload.size`
  cap from `/config`, voice with `MediaRecorder` (ogg/opus, else webm/opus, else mp4), sent as `m.audio` + `org.matrix.msc3245.voice`
  + `org.matrix.msc1767.audio.duration`, like the phone app.
- **Channels** from `m.bridge protocol.id`: `whatsapp`, `gmessages*` (SMS/RCS), `instagram` (or bridge name/bot), anything else
  or no bridge = native Matrix. Hidden, as on the phone: spaces, WhatsApp status, bridge-bot DMs.
- **E2EE.** Rooms with `m.room.encryption` (and `m.room.encrypted` events) are not decrypted in the browser: the row shows a lock, the
  thread says «open on your phone», no composer.
- **UI.** Channel chips with counts, rows with avatar (room/ghost picture via authenticated media, else initials/person icon and a
  stable colour), unread from `notification_count`, thread with day separators, quote strip, per-message menu (right click,
  long press, «⋮»): reply, copy, delete (redact, own messages), retry/discard for failed sends; send states sending/sent/failed/read;
  attach by button, paste or drag and drop; voice button with timer and cancel; image lightbox is an `<img>` in a `<dialog>`;
  audio/video native controls; files are always downloads (`application/octet-stream`). Media is shown only if its leading bytes
  are a known container (png/jpeg/gif/webp, ogg/webm/mp4/mp3): SVG/HTML are never rendered. Text is escaped, links http(s) only.
- **Not done on purpose:** E2EE, reactions display, edit composer, typing indicators, push, forwarding, link previews, GIF/stickers,
  pin/archive/mute actions (only read from tags).

### 833.2 Tests and what is verified

- Node tests with a fake homeserver (`tests/matrix-client.test.mjs`): login, error handling, sync request, send/reply/redact/receipt,
  media content shape, media URL fallback rules, upload cap/progress, channel mapping, list/unread/filter, encrypted rooms,
  edits/redactions/replies, local-echo send states and retry, pagination, sniffing, no browser storage/logging. `config-js.test.mjs`
  covers the origin sanitising and the CSP entry.
- **Not verified:** any run against a real Synapse, CORS from the real dashboard origin, the real WhatsApp/gmessages/Instagram
  bridges' handling of web-recorded webm/opus and of replies, `MediaRecorder` across browsers, mobile layout on a device.
- Host steps: `docs/operate/web-messages.md`.
