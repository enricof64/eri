[Index](README.md)

# Video calls with a link

A person makes a link in an app or in the dashboard (Messages, **Video call**), sends it to anybody, and the guest talks in an ordinary browser: no account, no app, nothing to install. Calls are **end-to-end encrypted by default**.

It is **off by default** and needs a separate media server (LiveKit, Apache-2.0, a pinned image run as its own container; none of its code is in this repository). Variables: [env reference](env/assist-security-and-stores.md#video-calls-links-to-a-call-with-a-guest). Recording design: [video-call-recording.md](../dev/video-call-recording.md).

## How it fits together

```
guest browser ──https──> Caddy (calls.example.org) ──> brain-assist  /c/<call>        the page, the join API
guest browser ──wss────> Caddy (rtc.example.org)   ──> livekit:7880                   signalling
guest browser ──UDP 7882 / TCP 7881 (or TURN)────────> livekit                        the media
brain-assist ──http, network `video`──────────────────> livekit:7880                  create/delete a room, count people
```

- **brain-assist** keeps the calls (SQLite), checks the link, the password and the waiting room, and mints a short-lived LiveKit token. It never touches media.
- **livekit** does the media, simulcast and TURN. It sits on its own Docker network (`video`) and reaches nothing else.
- **The link** is `https://<VIDEO_CALL_BASE_URL>/c/<call_id>?t=<signed token>#<key>`. The token proves the link was made by this server and has not expired; the part after `#` is the end-to-end key. A browser never sends the part after `#` to any server. The page reads both, removes them from the address bar and keeps them in that tab only.

## What the end-to-end encryption does and does not cover

- Audio and video are encrypted in the browsers; the media server forwards bytes it cannot read.
- The key is generated when the link is made, returned once to the host's app (inside the host and guest links) and **never stored, logged or audited** by this server. It is not sent to LiveKit.
- That also means: **the server cannot show a link again**. The dashboard keeps the links of calls made in the open tab only; after a reload the call is listed but its link is gone. End it and make a new one.
- **Rotating** the guest link (`POST .../rotate`) makes every older guest link stop working. The server has no key, so the host's client hands it back in the request (`e2ee_key`); without it the new link comes back with no `#` part and the response says `e2ee_key_required`.
- Not covered: who is in the room, names, timing and the signalling are visible to the media server (your own server). Anybody holding a link holds its key: send it only to the person.
- A wrong key does not make the call fail loudly: the guest sees black video and hears nothing. The page refuses to join an encrypted call without a key (it says the link is incomplete).
- Turning encryption off (`e2ee: false`) is possible per call and is shown in the page.

## What the host must do to turn it on (nothing here has been done)

1. **Keys.** Create the key file once: `docker run --rm livekit/livekit-server generate-keys`, put the single line `<key>: <secret>` in a file, `chmod 600`. LiveKit refuses a key file that others can read. Set `LIVEKIT_KEYS_FILE` to its path. It is read by both containers; no secret goes in `.env`.
2. **Container.** Copy `install/video-livekit.yaml`, adjust it, and start the overlay: `docker compose -f docker-compose.yml -f docker-compose.video.yml --profile video up -d livekit`. The image is pinned by tag and digest (`docs/dev/third-party.md`, row `img-livekit`); it is never updated automatically.
3. **brain-assist.** In `.env`: `VIDEO_CALLS_ENABLED=1`, `VIDEO_CALL_BASE_URL=https://calls.example.org`, `LIVEKIT_URL=wss://rtc.example.org`, then restart brain-assist (the overlay adds the `video` network and the key file). Check `docker compose ... config -q` first.
4. **DNS and TLS (Caddy).** Two names: the page (`calls.example.org` to brain-assist, **only** `/c/` there: the server answers 404 to everything else on that host) and the signalling (`rtc.example.org` to `livekit:7880`, WebSocket). They must differ from the booking host. The page host must be reachable from the internet; the dashboard stays where it is.
5. **Ports.** Media needs **one UDP port (7882)** and **TCP 7881** reachable on the server's public address, forwarded to the `livekit` container. `LIVEKIT_MEDIA_BIND` (default `127.0.0.1`) decides which address the ports are bound to: until you change it nothing is reachable from outside. A UDP port forwarded for an older call service can be reused; this change does not touch any firewall. `rtc.use_external_ip: true` in the config learns the public address; if that is wrong set the container's `NODE_IP`.
6. **Optional TURN.** Guests behind networks that block UDP fall back to TCP 7881. For the strictest networks enable the embedded TURN in the config (`turn:`), which needs a certificate and a name, and ideally TURN over TLS on 443; see the LiveKit docs. Off by default.
7. **Tailscale-only mode.** Leave the ports unforwarded, bind `LIVEKIT_MEDIA_BIND` to the machine's tailnet address and use tailnet names in `VIDEO_CALL_BASE_URL` and `LIVEKIT_URL`: calls then work only for people on the tailnet. Nothing else changes.
8. **Smoke test.** Make a call from the dashboard, open the guest link in a second browser (a private window), turn the microphone on in both. Then end the call and check the link answers "ended".

## What the apps and the messages web app read

- **Capability flags.** `GET /v1/capabilities` and `GET /v1/me` both carry `video_calls` (top level and `modules.video_calls`) and `video_calls_e2ee_off`. `video_calls` is true only when `VIDEO_CALLS_ENABLED` is on, the media server is configured and the kill switch is off; the apps hide the feature otherwise. `video_calls_e2ee_off` is true only with `VIDEO_CALLS_E2EE_OFF=1`; otherwise the apps keep encryption locked on and the server refuses `e2ee: false`.
- **Where the call page lives.** The page itself is served standalone at `VIDEO_CALL_BASE_URL` (`/c/<call_id>`): that is where a guest, and the host with their own link, join. The messages web app owns the route `#/call/<id>`: for a call of this server (`vc_...`) it shows the call's status, the waiting room (let in / refuse), a refresh and **End**; the join itself opens the standalone page. Links, and so the encryption key, are known only to the tab that made the call.

## Limits and abuse protection

| What | Default |
|---|---|
| A link lives | `VIDEO_CALL_TTL_S` 1 h, at most `VIDEO_CALL_MAX_TTL_S` 24 h; the sweeper closes the room when time is up |
| People at once | `VIDEO_CALL_MAX_PARTICIPANTS` 8 (the room's cap); one link never mints more than three times that many join tokens |
| Calls per person | 20 per hour, 5 active |
| Join attempts | 20 per minute per address; 5 wrong passwords per address and call in 10 minutes lock that address out of that call |
| Join token | up to 1 hour, never beyond the call |
| Audit | one row per event (`created`, `joined_guest`, `joined_host`, `lobby_wait`, `rotated`, `ended`, `expired`, `blocked:*`): codes and ids, never a name or an address |
| Kill switch | `PUT /v1/calls/video/kill {"killed": true}` (administrators): no new calls, no joins, every room closed |
| The page | one shell for every id (it does not say whether a call exists); strict CSP, no framing, no referrer, `noindex`; the link token travels in a POST body |

## For the host: using it

1. Messages, **Video call**: title, minutes, an optional extra password, waiting room, **Make a link**.
2. **Copy guest link** and send it. **Open the call** joins you from your own link.
3. A guest who has the link joins by typing a name (optional) and pressing **Join**; no password is needed unless you set one. With the waiting room on, you see who is waiting and let them in or refuse.
4. **New guest link** replaces the guest link; **End** closes the call for everybody.

## For the guest

Open the link. Press **Join** (or **Join with audio only**). Allow the camera and microphone when the browser asks. If the connection is weak, use **Audio only** or **Low bandwidth**. **Leave** ends your part. If the host is recording, the page says so at the top.

## Contract of the host API (stable: the apps depend on it)

`POST /v1/calls/video` with `{title?, ttl_s?, e2ee (default true), password?, lobby (default false), recording: "off"|"host" (default "off"), contact_ref?}` returns `{call_id, host_url, guest_url, expires_at, features}`; `expires_at` is epoch seconds (an integer). `features` has `e2ee`, `password`, `lobby`, `recording`, `recording_indicator`, `max_participants`. An additive optional field `recording_indicator` (default true) says whether guests are told while it records.

`GET /v1/calls/video` (the person's active calls), `GET|DELETE /v1/calls/video/{call_id}`, `POST .../rotate`, `POST .../recording {action: "start"|"stop", e2ee_key?, indicator?}`, `GET .../lobby`, `POST .../lobby/{wait_id} {admit}`. Errors are `{"error": {"code", "message"}}`; every code starts with `video.` or `call.`.

## Not done yet

- A push to the host when a guest waits in the lobby: the dashboard polls every 8 seconds.
- The recorder participant (the record button answers 503 until it exists).
- A native join (apps connecting with the LiveKit SDK instead of opening the page).
