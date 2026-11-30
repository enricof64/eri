## 454. ERI Messaggi: GIFs through brain-assist, and built-in emoji stickers (2026-11-24, branch `feat/messaggi-gif-stickers`)

### Problem

No way to send a GIF or a sticker from the composer. The rule: the phone talks to no third party.

### Decision

A new button (smiley) in the composer, on every Matrix chat (not on phone-only SMS chats), opens a sheet with up to two tabs.

#### GIFs: a proxy in brain-assist (`assist/gifs.py`)

- `GET /v1/gifs/status`, `/v1/gifs/search?q=&limit=&page=`, `/v1/gifs/trending`, `GET /v1/gifs/media/{token}`; same bearer auth as every other `/v1` route.
- Off unless `GIF_PROVIDER=klipy` **and** a key (`GIF_API_KEY` or `GIF_API_KEY_FILE`, a root-only file like `MATRIX_TOKEN_FILE`). Off = every route answers **501** `gifs.not_configured`; the app probes `/v1/gifs/status` once per chat and hides the GIF tab on 404/501 (the sticker tab stays).
- The reply holds **no provider address**: each item has `url` / `preview_url` of the form `/v1/gifs/media/<token>`. The token (in memory, one hour, 4000 max) maps to the file the provider named; the media route downloads it for the app (15 MB cap). Only `https` hosts under `GIF_MEDIA_HOSTS` (default `klipy.com,klipy.co`, never an IP) are fetched, so the route cannot be used as a general fetcher. Items without files (ads) or on other hosts are dropped. (SPEC §708: `preview_url` is a small static picture when the provider has one; each item also carries an optional `urls` map, format -> proxy path, for `gif`/`webp`/`mp4`; `GET /v1/gifs/status` adds `server_upload`; `POST /v1/gifs/upload`, off unless `GIF_SERVER_UPLOAD=1`.)
- Nothing about the person is sent to the provider: no user id, no device id, no `customer_id`; the provider sees this server and the search words. The search text is not logged, and the key never appears in an error reply.
- The app sends the picked GIF as an ordinary `m.image` (GIF/WebP) or `m.video` (MP4) upload to the chat, with the chat's own size cap.

**Provider choice (checked 2026-11-24, WebSearch/WebFetch).** *Klipy*: `https://api.klipy.com/api/v1/<KEY>/gifs/{search,trending}` (`q`, `per_page` 8-50, `page`, `rating`), key in the path, advertised «lifetime free», a test key limited to 100 calls/minute, then a production-access request form in the Publisher panel; results may contain **ads** in place of GIFs (the proxy drops them). *Giphy* was not chosen: its documentation requires search and trending to be called **from the client side**, which is incompatible with a server proxy. The exact layout of each item's `files` (field names for gif/mp4/webp and sizes) could **not** be confirmed from the public pages, so `pick_media` reads any `{size: {format: {url,width,height}}}` nesting; it is tested only against a layout I assumed. **To do on first use: look at one real answer and adjust if the card is empty.**

**What the owner must do:** create a Klipy account and an API key (free), put it in a root-only file, set `GIF_PROVIDER=klipy` and `GIF_API_KEY_FILE=/run/secrets/gif_key` in the brain-assist container, restart; read Klipy's terms (ads, attribution, production access) before leaving it on. Costs: none announced. Optional: `GIF_RATING` (default `pg-13`), `GIF_MEDIA_HOSTS`.

#### Stickers: built-in emoji pack, drawn on the phone

The simplest clean way: 48 big emoji (`STICKER_EMOJI`) drawn by the phone itself, with its own emoji font, into a transparent 512 px PNG (`EmojiStickerRenderer`). No image files in the APK, so no third-party artwork and no licence to reconcile with AGPL. «Your own stickers» (saved PNG/WebP) was left out: it needs storage and a manager UI.

- On **WhatsApp chats** the PNG is uploaded and sent as an `m.sticker` event (`stickerContent`); on **SMS/RCS** chats, which have no stickers, as a plain `m.image`.
- Incoming and own `m.sticker` events are now shown (as an image); before they were ignored.

### Tests

`brain-assist/tests/test_gifs.py` (off without config, key from file, auth, provider URLs and key never in a reply, ads/foreign hosts dropped, media proxied, host allow-list, upstream failure, file picking); `BrainApiTest` (status 501/404, query, proxy-only paths); `StickerPackTest`.

### Limits

Not verified on a device nor against the real provider or the WhatsApp bridge: whether mautrix-whatsapp turns a PNG `m.sticker` into a WhatsApp sticker (it normally wants WebP) is untested; if it rejects it the fallback is to send stickers as `m.image` (change `stickerAsEvent`). GIF previews in the grid are still pictures (first frame).
