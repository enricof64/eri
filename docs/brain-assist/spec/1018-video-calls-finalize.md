## 1018. Video calls: entry points, call page contract, recorder gate (2026-12-31, branch `feat/video-calls-finalize`)

Consolidates what ships for video calls and fixes the client entry points. The
server side is already specified by the code and `docs/operate/video-calls.md`;
this section is the short contract the apps follow.

### 1018.1 Contract

- **Flag.** `VIDEO_CALLS_ENABLED` (server) is off by default. Clients read it from `GET /v1/capabilities` /
  `GET /v1/me` (`video_calls`, also under `modules` / `features`). Anything missing, odd or failed means off: no
  entry point is drawn, except the keypad slot below, which stays as a greyed placeholder so the row never moves.
- **Calls.** `POST /v1/calls/video` returns `call_id`, `host_url`, `guest_url`. Both URLs carry a signed token; the
  end-to-end key travels in the URL fragment and no server sees it. Clients never log, toast or persist the URLs.
  `GET`/`DELETE /v1/calls/video/{id}`, `POST .../rotate` complete the lifecycle.
- **Call UI.** The call itself is the server's web page (`/c/<id>`), opened in the system browser (host) or by the
  guest from any browser. It shows an encryption badge and, when recording, a recording notice to every participant
  (default on; only the host can hide it, per call). Controls on that page have 48 px touch targets.
- **Recording.** Off by default (`VIDEO_CALLS_RECORDING_ENABLED`, per call `recording: "off"|"host"`). The host's
  button answers 503 `video.recorder_unavailable` until a recorder backend exists; nothing is shown as recording
  that is not. See `docs/dev/video-call-recording.md` for the hidden-participant recorder (slice 2, not built).
- **Phone keypad (this change).** The video slot beside the call orb is live only when the flag is on:
  empty number = create a call and open the host page; a typed number = create a call and offer SMS / messaging /
  copy of the guest link for that number. Flag off = the previous greyed "Video (soon)" placeholder, same layout.

### 1018.2 Tests and what is verified

- `VideoKeypadActionTest` (core/phone): the slot's three states. `test_video_calls.py` covers the server.
- Not verified on a device: the keypad slot with the flag on, the browser hand-off, the guest page on a phone.
- Not built: the recorder backend, per-track transcription, the CRM call entry and the "Calls" note (slice 2).

