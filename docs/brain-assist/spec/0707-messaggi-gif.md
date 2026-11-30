## 707. ERI Message: GIFs arrive as GIFs and a failed GIF send says why (2026-11-27, branch `fix/messaggi-gif`)

Two bugs: (A) a GIF sent from WhatsApp arrived as a normal video with controls; (B) sending a GIF from the picker
showed a bare error.

### 707.1 (A) Receiving: a bridge GIF is a GIF

- mautrix-whatsapp turns a WhatsApp GIF into an `m.video` (`video/mp4`) whose `info` carries `fi.mau.loop: true`
  (and normally `fi.mau.autoplay`, `fi.mau.hide_controls`, `fi.mau.no_audio`); the bridge binary also knows its own
  `fi.mau.gif` flag (`MauGIF`, `GifPlayback`). Checked in the bridge binary, no personal data read.
- `ChatMessage.mediaIsGif` is true for an `m.video` with `info.fi.mau.loop` or `info.fi.mau.gif` true (also on edits).
- **Bubble** (`GifVideoBubble`): plays by itself, looped, muted, no controls, with a «GIF» badge; a tap opens it full
  screen in the existing player. **Reduced motion** (system animations off), or a file above 8 MB: nothing moves, the
  first frame (or the placeholder) is shown and the tap plays it full screen. **List preview**: «GIF» instead of «Video».
- Not done: a bridge GIF that arrives as `m.image` `image/gif` is still drawn as a still picture (the image bubble
  decodes one frame); no separate data-saver switch (the app has none for media; the 8 MB cap and reduced motion are
  the only guards).

### 707.2 (B) Sending: what was found and what changed

- **Not reproduced** without the phone. The path is `ConversationViewModel.sendGif`: the file comes from brain-assist's
  proxy (`/v1/gifs/media/<token>`; `assist/gifs.py` fetches only https hosts under `GIF_MEDIA_HOSTS`, 15 MB cap, token
  valid one hour, 404 `gifs.expired` after), then upload + `m.video`/`m.image` to the homeserver. The server side is
  configured (`GIF_PROVIDER`, key file). Any failure ended in the chat's red line as the raw `e.message`; an exception
  without text left it empty or odd, and the «too big» case reused «Couldn't read that file». The word «ERRORE» does
  not exist anywhere in the app or in brain-assist, so it was not the app's own text.
- **Changed**: the failure is classified (`classifyGifFailure`) and says what to do: link gone («cerca di nuovo»),
  server could not download it, ERI unreachable, too big (with the limit in MB), chat refused it, otherwise
  «GIF non inviata: <motivo>». Every media send with an empty exception text now says «Invio non riuscito».
- **Outgoing GIF semantics**: an mp4 GIF is sent as `m.video` with `info` `fi.mau.gif`, `fi.mau.loop`,
  `fi.mau.autoplay`, `fi.mau.hide_controls`, `fi.mau.no_audio`, so the WhatsApp bridge (which reads `fi.mau.gif`) sends a GIF
  and a receiver of this app sees one. A forwarded GIF keeps the flags. `image/gif` and `image/webp` items still go as
  `m.image` (the bridge has no GIF flag for pictures). Whether WhatsApp shows a GIF to the real recipient was not
  verified.
- **To pin the original failure down, from the owner**: the chat (WhatsApp or SMS/RCS), which button (the GIF tab of the
  «+» picker), the time, and the exact red text now shown under the message list.

### 707.3 Tests and what is verified

`GifVideoTest` (flags on the way in and out, forward, ordinary video), `GifErrorsTest`; `:core:messaggi` and
`:app-messaggi` unit tests, lint, i18n-check. NOT verified: autoplay on a device, the real WhatsApp round trip,
reduced-motion on a phone.
