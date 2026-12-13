## 894. Chat: the picked file spins until it is read (2026-12-12, branch `feat/attachment-chip-spinner`)

A PDF picked from a cloud or document provider (Drive, Nextcloud, the files app) can take seconds to open, and until now the chip looked ready while nothing had been read: the file was only opened at send, with no sign of life.

### 894.1 Behaviour (ERI Chat, Android and iOS, shared composer)

- The moment a file is added to the composer its bytes are read from the provider (`readAttachment`), once. The chip shows a progress circle while it reads (`AttachmentLoad.READING`), nothing once ready (`READY`), an error icon if it cannot be read (`FAILED`). A failed chip stays so the person sees which file; the X removes it, and a notice says «I could not read that file» once.
- The send button (and Enter) is disabled while any chip is `READING` or `FAILED`. A chip without a state (a host that does not track) counts as ready.
- The bytes read at the pick are kept up to 32 MB in total and go with the turn: the send does not read them again. A bigger file is verified at the pick and read again at send, one at a time, as before.
- The state follows the composer list, so removing, sending, switching chat or ending a temporary chat drops the state, the cache and any read still in flight.

### 894.2 Not changed

The WebSocket file messages of §13.1 (single message up to 512 KB, `file_start` / `file_chunk` / `file_end` above), the limits (5 files, 50 MB) and the server are untouched. Uploading while the person types (before send) is not done: the bytes still travel at send.

### 894.3 The web chat (`mem0-dashboard`, `js/chat/attachment-load.js`)

The web composer follows the same contract. A File added by the picker, a drop or a paste is read at once (`File.arrayBuffer()`); its chip shows a spinner (`reading`), nothing once ready, an error icon if the read fails (the chip stays, the X removes it, one toast «I could not read …»). The send control (and Enter) is off while any chip is `reading` or `failed`. The bytes read, up to 32 MB in all, go with the turn (`loads.take`): the send does not read them again, and a bigger file is read at send as before. Removing a chip or sending drops its state and cache; a read still in flight when its file leaves the list is ignored. The pure model is `attachment-load.js` (node:test: `tests/attachment-load.test.mjs`), the one tracker is `page/files.js`.

### 894.4 Desktop

The desktop apps (Tauri, SPEC §289) carry no chat code: they load the pages the server serves, so ERI Chat desktop gets §894.3 with the next server image and needs no release of its own.
