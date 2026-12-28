# Web Messages (Matrix) - host steps

The dashboard's Messages tab can show every channel (WhatsApp, SMS/RCS, Instagram, Matrix rooms) by talking to your Matrix
homeserver directly from the browser, like the phone app. It is OFF until you configure it. Spec: SPEC 833.

## 1. Enable it

Set one variable on the dashboard service and recreate it:

    MATRIX_HOMESERVER_ORIGIN=https://matrix.example.org

One `http(s)://host[:port]` origin, no path, no wildcard (anything else is dropped at start). It becomes the only extra
`connect-src` entry of the page CSP and the `matrixHomeserver` value of `/config.js`. Without it the tab shows the SMS copy only.

## 2. CORS on the homeserver (required)

The page origin (the dashboard's public address, scheme+host+port) is different from the homeserver's, so the browser enforces
CORS. Synapse answers CORS headers itself for `/_matrix/*` (including `OPTIONS`) when it is reached directly. If a reverse proxy
in front of Synapse strips or does not forward them, add, for the dashboard origin only (not `*`):

    Access-Control-Allow-Origin: https://dashboard.example.org
    Access-Control-Allow-Methods: GET, POST, PUT, DELETE, OPTIONS
    Access-Control-Allow-Headers: Authorization, Content-Type
    Access-Control-Expose-Headers: Content-Type, Content-Length
    Vary: Origin

and answer `OPTIONS` on `/_matrix/` with 204. The routes used: `/_matrix/client/v3/{login,logout,sync,account/whoami,rooms/*}`,
`/_matrix/client/v1/media/{config,download,thumbnail}` (authenticated media, Synapse 1.11x+; the legacy
`/_matrix/media/v3/{config,download,thumbnail}` is used only if the server does not know the new ones) and
`/_matrix/media/v3/upload`. Make sure the reverse proxy allows request bodies up to your `max_upload_size` on the upload route.

`.well-known` is not needed: the origin is configured, not discovered.

If you also serve the page on its own address ([messages-web-client.md](messages-web-client.md)), that origin must be allowed too (a second `Access-Control-Allow-Origin` value chosen by `Origin`, never `*`).

## 3. Accounts and devices

Everyone signs in with the account they already use in the ERI Messaggi app (username + password, `m.login.password`). Each sign-in
creates a device named "ERI Messaggi (web)" that you can see and remove from your Matrix client; "Sign out of messages" removes it.
If your homeserver only allows SSO/OIDC logins there is no password flow to use: the tab cannot sign in (it says so) and needs a
follow-up (SSO redirect).

## 4. What it cannot do

Encrypted rooms are not decrypted in the browser (the tab says "open on your phone"). Bridged chats are normally unencrypted
(bridge default); check `m.room.encryption` on rooms you care about. WhatsApp only fully supports `audio/ogg;codecs=opus` voice notes:
Chrome records WebM/Opus, which the bridge has to convert; if voice notes arrive broken, that conversion is the first place to look.

## 5. Security notes

- Token: `sessionStorage` of the tab only (so every origin, and every browser tab, signs in on its own). A script running in the dashboard could read it: that is why the CSP keeps `script-src 'self'`.
- Passwords are sent to the configured homeserver only (never to the dashboard server).
- The dashboard server never sees message text, tokens or media for this feature.
- Revoke access: remove the "ERI Messaggi (web)" devices on the account.
