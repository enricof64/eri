## 708. ERI Message: faster GIF picker and send (2026-11-27, branch `perf/messaggi-gif-speed`)

The owner: GIFs work now but loading the picker and sending are very slow. Measured from the server: search 0.06 s,
provider download 10-30 ms, outgoing event in the WhatsApp bridge 2.7 s. The bottleneck is the phone's own round trip
(mobile data / VPN) and how many bytes travel: 24 animated previews of 22-100 KB each (the app draws only the first
frame), a GIF of 135 KB-2.7 MB downloaded to the phone and then uploaded again to the homeserver.

### 708.1 Contract (additive: the old fields are unchanged)

- **Light previews.** `preview_url` is now a small static picture when the provider has one: jpg, then png, then
  webp, then the xs gif (`pick_media`; the old rule took the smallest size whatever the format).
- **Several formats.** Each item has an optional `urls`: format (`gif`, `webp`, `mp4`) -> proxy path, the best file of
  each format (medium size). `url`/`mime` stay the main file (gif > webp > mp4), so an old app is unaffected.
  An old server simply has no `urls`; the app then sends `url`.
- **WhatsApp sends the mp4.** WhatsApp converts every GIF to mp4 anyway, so on a WhatsApp chat the app sends
  `urls.mp4` (usually 5-10 times smaller) as `m.video` with the GIF flags of §707; SMS/RCS keep gif/webp.
- **Picker.** Previews load with at most 6 downloads at once, from memory (120), then from a disk cache
  (`cacheDir/gif-previews`, keyed by the GIF id so it survives the one-hour link, trimmed to ~400 files / 40 MB),
  then the proxy. A page's previews start right after the search answers, before the grid is laid out. The grid cells
  already reserve their square, so nothing jumps. No next-page prefetch: the picker has no pagination.
- **Progress.** A local «Invio GIF…» bubble with a spinner and «Annulla» shows at once on the tap (`gifSending`);
  cancel drops the transfer (nothing was sent yet while it shows). Timings (download, upload+send, or server
  upload and event; bytes; mime; no ids, no text) go to the debug log, tag `MessaggiGif`.

### 708.2 Phase 2: no double trip (`GIF_SERVER_UPLOAD`, default OFF)

- `POST /v1/gifs/upload {path}`: the server downloads the file from the provider and uploads it to the homeserver
  (`MatrixClient.upload_media`), returning `{mxc, size, mime, filename}`; the phone then sends only the event
  (`sendForwardedContent` with the reply target, `m.video`+GIF flags or `m.image`). `GET /v1/gifs/status` reports
  `server_upload`; the app uses the endpoint only when it is true and **falls back to the phone path on any error**.
- **Who and how much**: 404 `gifs.upload_off` unless `GIF_SERVER_UPLOAD=1`; the primary user only (the profile whose
  Matrix token this server already holds: `scope.primary_only` otherwise); `path` must be one of OUR proxy tokens
  (so only the allowed provider hosts, never a free URL); 15 MB cap; budget `GIF_UPLOAD_MAX_PER_HOUR` (default 60,
  429); one audit log line per upload (user, bytes, mime; no file content, no search text); the Matrix token is
  never in a reply.
- **Identity**: the upload is made with the owner's own Matrix token (the one the web SMS reply already uses), i.e. the
  same account the phone uploads with, so the bridge fetches it exactly like a file the owner sent himself. It was
  NOT verified live that the bridge downloads such a file and that a real chat shows it: do that on the first
  enabling (set `GIF_SERVER_UPLOAD=1`, send one GIF to a test chat, check it arrives); if it fails the app falls back
  only on an upload error, not on a bridge-side failure, so keep the flag off until it has been seen once.
- Env (brain-assist container): `GIF_SERVER_UPLOAD` (1/true to enable), `GIF_UPLOAD_MAX_PER_HOUR`.

### 708.3 Tests and what is verified

Server (`tests/test_gifs.py`): variants and static-preview choice, `urls` reach the client without a provider URL,
upload off by default, upload happy path (type, name, size, no token or provider address in the reply), foreign path /
expired link / no token / other user refused, hourly budget, homeserver 413 reported. App: `GifModelsTest` (optional
fields decode), unit tests of core and app-messaggi, lint. NOT verified: the real speed gain on the phone (the owner can
compare picker load and send time; asked: Wi-Fi or mobile data, VPN?), the bridge fetching a server-uploaded file, the
disk cache trimming on a device.
